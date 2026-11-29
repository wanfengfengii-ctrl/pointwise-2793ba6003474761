from http.client import RemoteDisconnected

from publication.http import request_json
from tests.support import Once, ServiceCase, claim_input


class DeliveryTests(ServiceCase):
    def test_out_of_order_receipt(self):
        with self.service():
            self.prepare()
            self.open_session()
            last = self.claim('visitor', 2, 'third')
            first = self.claim('visitor', 0, 'first')
            self.assertEqual((last['data'], first['data']), ('03', '01'))
        with self.service():
            self.assertEqual(self.claim('visitor', 2, 'third'), last)
            self.assertEqual(self.get('/claim-status', {'request_id': 'third'}), last)
            self.assertEqual([part['slot'] for part in self.claims('visitor')], [0, 2])
            self.assertEqual(last['edition_id'], 'v1')
            self.assertEqual(last['origin']['start'], 2)
            self.assertEqual(last['receipt'], 'segment:third')

    def test_request_parameter_conflict(self):
        with self.service():
            self.prepare()
            self.open_session()
            self.open_session('another')
            first = self.claim('visitor', 2, 'same')
        with self.service():
            self.assertEqual(self.claim('visitor', 0, 'same', 409), {'error': 'claim_request_conflict'})
            self.claim('another', 2, 'same', 409)
            self.assertEqual(self.claim('visitor', 2, 'same'), first)
            self.assertEqual([part['slot'] for part in self.claims('visitor')], [2])
            self.assertEqual(self.claims('another'), [])

    def test_lost_reply(self):
        gate = Once('claim_before_reply', 'lost')
        params = claim_input('visitor', 2, 'lost')
        with self.service(gate):
            self.prepare()
            self.open_session()
            with self.assertRaises(RemoteDisconnected):
                request_json(self.port, 'POST', '/claim', params)
            self.assertTrue(gate.hit)
        with self.service():
            committed = self.claims('visitor')
            self.assertEqual(len(committed), 1)
            self.assertEqual((committed[0]['slot'], committed[0]['data'], committed[0]['edition_id'],
                              committed[0]['receipt']), (2, '03', 'v1', 'segment:lost'))
            self.assertEqual(committed[0]['origin']['source_id'], 'old-tape')
            self.assertEqual(self.post('/claim', params), {'status': 'delivered', **committed[0]})
            self.assertEqual(self.claims('visitor'), committed)

    def test_same_slot(self):
        with self.service():
            self.prepare()
            self.open_session()
            first = self.claim('visitor', 1, 'first-copy')
            repeat = self.claim('visitor', 1, 'other-copy')
            self.assertEqual(first, repeat)
            self.assertEqual(self.get('/claim-status', {'request_id': 'other-copy'}), first)
            self.assertEqual(len(self.claims('visitor')), 1)
            self.assertEqual(first['receipt'], 'segment:first-copy')
            self.claim('visitor', 2, 'other-copy', 409)

    def test_resume_pending(self):
        gate = Once('claim_bound', 'held')
        params = claim_input('visitor', 0, 'held')
        with self.service(gate):
            self.prepare()
            self.open_session()
            with self.assertRaises(RemoteDisconnected):
                request_json(self.port, 'POST', '/claim', params)
            self.assertTrue(gate.hit)
        with self.service():
            self.assertEqual(self.claims('visitor'), [])
            pending = self.get('/claim-status', {'request_id': 'held'}, 202)
            self.assertEqual(pending, {'status': 'pending', **params})
            self.claim('visitor', 1, 'held', 409)
            received = self.post('/claim', params)
            self.assertEqual((received['data'], received['receipt']), ('01', 'segment:held'))
            self.assertEqual(self.post('/claim', params), received)
            self.assertEqual(len(self.claims('visitor')), 1)

    def test_invalid_slot(self):
        with self.service():
            self.prepare()
            self.open_session()
            for slot in (-1, 3, True, '0'):
                with self.subTest(slot=slot):
                    self.claim('visitor', slot, 'bad-slot', 400)
                    self.get('/claim-status', {'request_id': 'bad-slot'}, 404)
            self.assertEqual(self.claims('visitor'), [])
            self.assertEqual(self.claim('visitor', 0, 'bad-slot')['data'], '01')
