from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from publication.http import request_json
from tests.support import ServiceCase, claim_input


class HTTPConcurrencyTests(ServiceCase):
    def test_concurrent_claims_share_one_formal_delivery(self):
        with self.service() as port:
            self.prepare()
            self.open_session()
            together = Barrier(2, timeout=5)

            def claim_from_client(request_id):
                together.wait()
                return request_json(port, 'POST', '/claim', claim_input('visitor', 0, request_id))

            with ThreadPoolExecutor(max_workers=2) as workers:
                left, right = workers.map(claim_from_client, ('left', 'right'))
            self.assertEqual(left[0], 200)
            self.assertEqual(right, left)
            self.assertEqual(left[1]['data'], '01')
            self.assertIn(left[1]['receipt'], {'segment:left', 'segment:right'})
            self.assertEqual(self.get('/claim-status', {'request_id': 'left'}), left[1])
            self.assertEqual(self.get('/claim-status', {'request_id': 'right'}), left[1])
            self.assertEqual(len(self.claims('visitor')), 1)

    def test_unknown_route_and_invalid_fields_keep_session_unmodified(self):
        with self.service():
            self.prepare()
            self.open_session()
            self.assertEqual(self.get('/missing-route', {}, 404), {'error': 'unknown_endpoint'})
            self.assertEqual(self.post('/claim', {'session_id': 'visitor', 'slot': 2}, 400),
                             {'error': 'invalid_fields'})
            self.assertEqual(self.get('/audition', {'edition_id': 'v1', 'slot': '1.5'}, 400),
                             {'error': 'invalid_slot'})
            self.assertEqual(self.claims('visitor'), [])
            self.assertEqual(self.claim('visitor', 2, 'valid')['data'], '03')
