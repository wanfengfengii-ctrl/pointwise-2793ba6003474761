from publication.http import import_sample_sources, initialize_stores
from tests.support import FORMAT, Once, ServiceCase, correction_input, scenario


class HandoverTests(ServiceCase):
    def test_missing_segment_blocks_seal(self):
        with self.service():
            self.prepare()
            self.open_session()
            self.claim('visitor', 2, 'last')
            self.claim('visitor', 0, 'first')
            self.assertEqual(self.seal('visitor', 'seal', 202), {
                'status': 'missing', 'session_id': 'visitor', 'missing_slots': [1],
            })
            self.get('/read', {'packet_id': 'packet:visitor'}, 404)

    def test_pending_segment(self):
        gate = Once('claim_bound', 'held', interrupt=False)
        with self.service(gate):
            self.prepare()
            self.open_session()
            self.claim('visitor', 0, 'zero')
            pending = self.claim('visitor', 1, 'held', 202)
            self.assertEqual(pending['status'], 'pending')
            self.assertNotIn('receipt', pending)
            self.claim('visitor', 2, 'two')
            self.assertEqual([part['slot'] for part in self.claims('visitor')], [0, 2])
            blocked = self.seal('visitor', 'seal', 202)
            self.assertEqual(blocked['missing_slots'], [1])
            self.assertNotIn('packet_id', blocked)
        with self.service():
            self.assertEqual(self.seal('visitor', 'seal', 202), blocked)
            self.get('/read', {'packet_id': 'packet:visitor'}, 404)
            middle = self.claim('visitor', 1, 'held')
            packet = self.seal('visitor', 'seal')
            self.assertEqual([line['slot'] for line in packet['lines']], [0, 1, 2])
            self.assertEqual(packet['lines'][1]['receipt'], middle['receipt'])

    def test_sealed_packet_readback(self):
        with self.service():
            self.prepare()
            self.open_session()
            claims = self.collect('visitor')
            packet = self.seal('visitor', 'seal')
            self.assertEqual([line['slot'] for line in packet['lines']], [0, 1, 2])
            self.assertEqual([line['data'] for line in packet['lines']], ['01', '02', '03'])
            self.assertEqual([line['receipt'] for line in packet['lines']], [claims[i]['receipt'] for i in range(3)])
            self.assertEqual(self.post('/correct', correction_input())['status'], 'effective')
        with self.service():
            self.assertEqual(self.get('/read', {'packet_id': packet['packet_id']}), packet)
            self.assertEqual(self.seal('visitor', 'seal'), packet)
            self.assertEqual(self.seal('visitor', 'new-seal-number'), packet)
            self.assertEqual([line['edition_id'] for line in packet['lines']], ['v1'] * 3)

    def test_actual_origin(self):
        expected = [
            {'slot': slot, 'data': raw, 'edition_id': 'v1', 'receipt': f'segment:visitor-{slot}',
             'origin': {'source_id': 'old-tape', 'start': slot, 'end': slot + 1, 'format': FORMAT, 'unit': 'frame'}}
            for slot, raw in enumerate(('01', '02', '03'))
        ]
        with self.service():
            self.prepare()
            self.open_session()
            self.collect('visitor')
            actual = self.claims('visitor')
            self.assertEqual(actual, [{'session_id': 'visitor', **line} for line in expected])
            self.post('/correct', correction_input())
            self.assertEqual(self.current()['edition_id'], 'v2')
            packet = self.seal('visitor', 'late-seal')
            restored = self.get('/read', {'packet_id': packet['packet_id']})
            self.assertEqual(packet['lines'], expected)
            self.assertEqual(restored, packet)
        scenario('v8.actual_origin', {'claim_order': [2, 0, 1], 'current_at_seal': 'v2'},
                 [{'session_id': 'visitor', **line} for line in expected], actual,
                 expected, restored['lines'],
                 ['delivery/fulfillments.py', 'handover/provenance.py', 'handover/snapshots.py'],
                 '按旧原录 01、02、03 和各自原请求号逐段列出页，勘误在首次签发前完成。')

    def test_packet_identity(self):
        with self.service():
            self.prepare()
            self.open_session('older')
            self.collect('older')
            self.post('/correct', correction_input())
            old = self.seal('older', 'old-seal')
            self.open_session('newer')
            self.collect('newer')
            self.seal('newer', 'old-seal', 409)
            new = self.seal('newer', 'new-seal')
            self.assertNotEqual(old['packet_id'], new['packet_id'])
        with self.service():
            self.assertEqual(self.get('/read', {'packet_id': old['packet_id']}), old)
            self.assertEqual(self.get('/read', {'packet_id': new['packet_id']}), new)
            self.assertEqual([line['data'] for line in old['lines']], ['01', '02', '03'])
            self.assertEqual([line['data'] for line in new['lines']], ['04', '02', '05'])

    def test_init_preserves_state(self):
        with self.service():
            initial = self.prepare()
            self.open_session()
            claims = self.collect('visitor')
            packet = self.seal('visitor', 'seal')
            correction = self.post('/correct', correction_input())
        for _ in range(2):
            initialize_stores(self.root)
            import_sample_sources(self.root)
        with self.service():
            self.assertEqual(self.publish(), initial)
            self.assertEqual(self.current()['receipt'], correction['receipt'])
            self.assertEqual(self.post('/correct', correction_input()), correction)
            self.assertEqual(self.claim('visitor', 2, 'visitor-2'), claims[2])
            self.assertEqual(self.get('/read', {'packet_id': packet['packet_id']}), packet)
            self.assertEqual(self.get('/source', {'source_id': 'old-tape'})['data'], '010203')
            self.assertEqual(self.get('/source', {'source_id': 'first-interview'})['data'], '010203')

    def test_unknown_packet(self):
        with self.service():
            self.prepare()
            self.open_session()
            self.collect('visitor')
            self.seal('visitor', 'seal')
            self.assertEqual(self.get('/read', {'packet_id': 'packet:unlisted'}, 404), {'error': 'unknown_packet'})
