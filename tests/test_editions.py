from publication.http import import_sample_sources, initialize_stores
from tests.support import FORMAT, ServiceCase, scenario, selection


class EditionTests(ServiceCase):
    def test_half_open_slice(self):
        sample_format = {'rate': 8000, 'channels': 2, 'sample_width': 1}
        origin = {
            'source_id': 'frames', 'start': 1, 'end': 3, 'format': sample_format, 'unit': 'frame',
        }
        plan = selection(0, 'frames', 1, 3)
        with self.service():
            registered = self.intake('frames', '101120213031', sample_format)
            self.assertEqual(registered['sample_range'], [0, 3])
            manifest = self.freeze('v1', [plan])
            expected = {'data': '20213031', 'origin': origin}
            self.assertEqual(manifest['segments'], [{'slot': 0, **expected}])
            heard = self.get('/audition', {'edition_id': 'v1', 'slot': 0})
            self.assertEqual(heard, {'edition_id': 'v1', 'slot': 0, **expected})
            self.approve('v1', [0])
            self.publish()
            self.open_session()
            delivered = self.claim('visitor', 0, 'one')
            actual = {key: heard[key] for key in ('data', 'origin')}
            downstream = {key: delivered[key] for key in ('data', 'edition_id', 'origin')}
            expected_delivery = {**expected, 'edition_id': 'v1'}
            self.assertEqual(downstream, expected_delivery)
        scenario('v1.sample_frames', {'raw': '101120213031', 'selection': plan},
                 expected, actual, expected_delivery, downstream,
                 ['recordings/samples.py', 'recordings/slicing.py', 'editions/auditions.py',
                  'delivery/segments.py'], '手工分为 1011、2021、3031 三帧，取后两帧。')

    def test_reject_out_of_range(self):
        with self.service():
            self.intake('three', '010203')
            first = selection(0, 'three', 0, 1)
            denied = self.freeze('v1', [first, selection(1, 'three', 1, 4)], 400)
            self.assertEqual(denied, {'error': 'invalid_frame_range'})
            self.get('/edition', {'edition_id': 'v1'}, 404)
            self.approve('v1', [0], 404)
            self.assertIsNone(self.current())
            self.freeze('v1', [first, selection(1, 'three', 2, 2)], 400)
            self.freeze('v1', [first, selection(1, 'missing', 0, 1)], 404)
            self.freeze('v1', [first, selection(1, 'three', True, 2)], 400)
            self.freeze('v1', [first, selection(0, 'three', 1, 2)], 400)
            self.assertEqual(self.get('/edition', {'edition_id': 'v1'}, 404), {'error': 'unknown_edition'})

    def test_slot_binding(self):
        with self.service():
            self.intake('a-tape', 'a0a1a2')
            self.intake('z-tape', 'b0b1b2')
            selections = [selection(2, 'a-tape', 0, 1), selection(0, 'z-tape', 1, 3)]
            frozen = self.freeze('v1', selections)
            self.assertEqual(frozen, self.freeze('v1', list(reversed(selections))))
            self.freeze('v1', [selection(0, 'a-tape', 0, 1)], 409)
            self.assertEqual([part['slot'] for part in frozen['segments']], [0, 2])
            self.assertEqual([part['data'] for part in frozen['segments']], ['b1b2', 'a0'])
            self.assertEqual([part['origin']['source_id'] for part in frozen['segments']], ['z-tape', 'a-tape'])
            self.assertEqual(
                [self.get('/audition', {'edition_id': 'v1', 'slot': slot})['data'] for slot in (0, 2)],
                ['b1b2', 'a0'],
            )
            self.approve('v1', [0], 400)
            self.approve('v1', [0, 0, 2], 400)
            self.approve('v1', [2, 0])
            self.publish()
            self.assertEqual(self.open_session()['slots'], [0, 2])
            self.assertEqual(self.claim('visitor', 2, 'later')['data'], 'a0')
            first = self.claim('visitor', 0, 'earlier')
            self.assertEqual(first['data'], 'b1b2')
            self.assertEqual((first['origin']['source_id'], first['origin']['start'], first['origin']['end']),
                             ('z-tape', 1, 3))

    def test_init_preserves_source(self):
        stereo = {'rate': 16000, 'channels': 2, 'sample_width': 1}
        with self.service():
            original = self.intake('outside-sample', '11223344', stereo)
            self.intake('first-interview', '9988')
            self.intake('outside-sample', '0011', stereo, 409)
        for _ in range(2):
            initialize_stores(self.root)
            import_sample_sources(self.root)
        with self.service():
            restored = self.get('/source', {'source_id': 'outside-sample'})
            self.assertEqual(restored['data'], '11223344')
            self.assertEqual(restored['format'], stereo)
            self.assertEqual(restored['sample_range'], [0, 2])
            self.assertEqual(self.intake('outside-sample', '11223344', stereo), original)
            self.assertEqual(self.get('/source', {'source_id': 'first-interview'})['data'], '9988')
            self.assertEqual(self.get('/source', {'source_id': 'corrected-interview'})['data'], '040205')
            frozen = self.freeze('from-custom', [selection(0, 'outside-sample', 1, 2)])
            self.assertEqual(frozen['segments'][0]['data'], '3344')
            self.assertEqual(frozen['segments'][0]['origin']['source_id'], 'outside-sample')

    def test_empty_recording(self):
        wide = {**FORMAT, 'sample_width': 2}
        for raw, sample_format, error in (
            ('', FORMAT, 'empty_recording'),
            ('010203', wide, 'incomplete_frame'),
            ('01', {**FORMAT, 'channels': True}, 'invalid_sample_format'),
            ('01', {**FORMAT, 'rate': 0}, 'invalid_sample_format'),
        ):
            with self.subTest(raw=raw, error=error), self.service():
                self.assertEqual(self.intake('bad', raw, sample_format, 400), {'error': error})
                self.get('/source', {'source_id': 'bad'}, 404)
                self.freeze('bad-edition', [selection(0, 'bad', 0, 1)], 404)
                self.get('/edition', {'edition_id': 'bad-edition'}, 404)
