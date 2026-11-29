from http.client import RemoteDisconnected

from publication.http import request_json
from tests.support import Once, ServiceCase, correction_input, selection


class PublicationTests(ServiceCase):
    def test_unapproved_edition(self):
        with self.service():
            self.intake('audio', '0102')
            self.freeze('v1', [selection(0, 'audio', 0, 2)])
            self.assertEqual(self.publish(status=409), {'error': 'edition_not_approved'})
            self.assertIsNone(self.current())
            self.assertEqual(self.open_session(status=404), {'error': 'book_not_published'})

    def test_proof_identity(self):
        with self.service():
            self.intake('audio', '0102')
            sections = [selection(0, 'audio', 0, 2)]
            self.freeze('v1', sections)
            self.freeze('copy', sections)
            self.approve('v1', [0])
            self.assertEqual(self.publish('copy', 409), {'error': 'edition_not_approved'})
            self.assertIsNone(self.current())
            self.open_session(status=404)
            initial = self.publish()
            self.assertEqual(self.publish(), initial)
            self.assertEqual(self.open_session()['edition_id'], 'v1')

    def test_new_session_after_correction(self):
        with self.service():
            initial = self.prepare()
            self.assertEqual(self.current()['edition_id'], 'v1')
            result = self.post('/correct', correction_input())
            self.assertEqual((result['status'], result['edition_id']), ('effective', 'v2'))
            self.assertEqual(self.current()['receipt'], result['receipt'])
            self.assertEqual(self.get('/correction', {'request_id': 'change'}), result)
            self.assertEqual(self.open_session()['edition_id'], 'v2')
            self.assertEqual(self.claim('visitor', 2, 'new-third')['data'], '05')
            self.assertEqual(self.publish(), initial)
            self.assertEqual(self.current()['edition_id'], 'v2')

    def test_pending_current(self):
        with self.service():
            self.prepare()
            self.open_session('first')
            self.claim('first', 2, 'initial-delivery')
            pending = self.post('/correct', correction_input(), 202)
            self.assertNotIn('receipt', pending)
            self.assertEqual(pending['status'], 'pending')
            self.assertEqual(self.get('/correction', {'request_id': 'change'}, 202), pending)
            self.assertEqual(self.current()['edition_id'], 'v1')
            self.assertEqual(self.open_session('waiting')['edition_id'], 'v1')
            old = self.claim('waiting', 0, 'waiting-first')
            self.assertEqual((old['data'], old['edition_id']), ('01', 'v1'))
            self.collect('first')
            self.assertEqual(self.post('/correct', correction_input(), 202), pending)
            self.collect('waiting')
            effective = self.post('/correct', correction_input())
            self.assertEqual(effective['status'], 'effective')
            self.assertEqual(self.open_session('later')['edition_id'], 'v2')

    def test_invalid_candidate(self):
        with self.service():
            self.prepare()
            self.freeze('unapproved', [selection(slot, 'old-tape', slot, slot + 1) for slot in range(3)])
            self.freeze('shifted', [selection(slot + 1, 'new-tape', slot, slot + 1) for slot in range(3)])
            self.approve('shifted', [1, 2, 3])
            self.assertEqual(self.post('/correct', correction_input('unapproved'), 409),
                             {'error': 'edition_not_approved'})
            self.assertEqual(self.post('/correct', correction_input('shifted'), 400),
                             {'error': 'correction_slots_differ'})
            self.get('/correction', {'request_id': 'change'}, 404)
            self.assertEqual(self.current()['edition_id'], 'v1')
            self.open_session()
            pending = self.post('/correct', correction_input(), 202)
            self.assertEqual(self.post('/correct', correction_input('shifted'), 409),
                             {'error': 'correction_request_conflict'})
            self.assertEqual(self.post('/correct', correction_input(request_id='another'), 409),
                             {'error': 'another_correction_pending'})
            self.get('/correction', {'request_id': 'another'}, 404)
            self.assertEqual(self.get('/correction', {'request_id': 'change'}, 202), pending)
            self.assertEqual(self.current()['edition_id'], 'v1')

    def test_confirmation_recovery(self):
        before_commit = Once('correction_before_commit', 'change')
        with self.service(before_commit):
            issued = self.prepare()
            with self.assertRaises(RemoteDisconnected):
                request_json(self.port, 'POST', '/correct', correction_input())
            self.assertTrue(before_commit.hit)
        before_reply = Once('correct_before_reply', 'change')
        with self.service(before_reply):
            self.assertEqual(self.current()['edition_id'], 'v1')
            self.assertEqual(self.current()['receipt'], issued['receipt'])
            pending = self.get('/correction', {'request_id': 'change'}, 202)
            self.assertEqual(pending['status'], 'pending')
            self.assertNotIn('receipt', pending)
            with self.assertRaises(RemoteDisconnected):
                request_json(self.port, 'POST', '/correct', correction_input())
            self.assertTrue(before_reply.hit)
        with self.service():
            effective = self.get('/correction', {'request_id': 'change'})
            self.assertEqual(effective['status'], 'effective')
            self.assertEqual(self.current()['edition_id'], 'v2')
            self.assertEqual(self.current()['receipt'], effective['receipt'])
            self.assertEqual(self.post('/correct', correction_input()), effective)
            self.assertEqual(self.open_session()['edition_id'], 'v2')
            self.assertEqual(self.claim('visitor', 0, 'after-restart')['data'], '04')
