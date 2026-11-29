import unittest
from tempfile import TemporaryDirectory

from joint_fixture import (
    CORRECTION, BOOK, StoreFaults, claim, prepare_pair, send, service,
)


class JointTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='joint-test-')
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name
        self.faults = StoreFaults()

    def with_service(self, checkpoint=None):
        return service(self.root, self.faults, checkpoint)

    def register(self, joint_id='J', sessions=('A', 'B'), status=200):
        return send(self.port, '/joint', {'joint_id': joint_id, 'session_ids': list(sessions)},
                    expected=status)

    def vote(self, joint_id, session_id, request_id, decision, status=200):
        return send(self.port, '/joint-vote', {
            'joint_id': joint_id, 'session_id': session_id,
            'request_id': request_id, 'decision': decision,
        }, expected=status)

    def seal(self, joint_id, status=200):
        return send(self.port, '/joint-seal', {'joint_id': joint_id}, expected=status)

    def agree_both(self, joint_id='J'):
        self.vote(joint_id, 'A', f'{joint_id}-a', 'agree')
        return self.vote(joint_id, 'B', f'{joint_id}-b', 'agree')

    def test_complement_seal_and_readback(self):
        with self.with_service() as self.port:
            original = prepare_pair(self.port)
            self.assertEqual(self.register(), {
                'joint_id': 'J', 'session_ids': ['A', 'B'], 'status': 'open',
                'decision_owner': 'delivery', 'withdraw_cutoff': 'seal',
            })
            # Same parameters in reverse order and a repeat are idempotent.
            self.assertEqual(self.register(sessions=('B', 'A'))['status'], 'open')
            self.register('J', sessions=('B', 'A'))
            self.assertEqual(self.seal('J', 202), {'status': 'pending', 'joint_id': 'J'})
            self.agree_both()
            packet = self.seal('J')
            self.assertEqual(packet['status'], 'sealed')
            self.assertEqual(packet['packet_id'], 'joint:J')
            self.assertEqual(packet['session_ids'], ['A', 'B'])
            self.assertEqual([line['slot'] for line in packet['lines']], [0, 4])
            self.assertEqual([line['session_id'] for line in packet['lines']], ['A', 'B'])
            self.assertEqual([line['data'] for line in packet['lines']], ['01', '02'])
            self.assertEqual([line['edition_id'] for line in packet['lines']], ['joint-v1'] * 2)
            self.assertEqual([line['receipt'] for line in packet['lines']],
                             [original['A']['receipt'], original['B']['receipt']])
            self.assertEqual(packet['lines'][0]['origin'], {
                'source_id': 'joint-first', 'start': 0, 'end': 1,
                'format': {'rate': 8000, 'channels': 1, 'sample_width': 1}, 'unit': 'frame',
            })
            self.assertEqual(packet['lines'][1]['origin'], {
                'source_id': 'joint-first', 'start': 1, 'end': 2,
                'format': {'rate': 8000, 'channels': 1, 'sample_width': 1}, 'unit': 'frame',
            })
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J'}, method='GET'), packet)
            self.assertEqual(self.seal('J'), packet)

    def test_one_sided_delivery_is_not_eligible(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            # B gives up its slot and takes A's, leaving A with nothing of its own
            # and the slots still covered only by B; not both sides contributing.
            from joint_fixture import claim
            claim(self.port, 'B', 0, 'b-copy')
            self.register()
            self.agree_both()
            self.assertEqual(self.seal('J', 409), {'error': 'joint_overlap', 'joint_id': 'J'})

    def test_each_side_must_hold_a_real_delivery(self):
        with self.with_service() as self.port:
            from joint_fixture import claim, send
            prepare_pair(self.port)
            # Start a fresh pair where only A holds both slots.
            send(self.port, '/open', {'book_id': BOOK, 'session_id': 'C'})
            send(self.port, '/open', {'book_id': BOOK, 'session_id': 'D'})
            claim(self.port, 'C', 0, 'c-0')
            claim(self.port, 'C', 4, 'c-4')
            self.register('P', ('C', 'D'))
            self.vote('P', 'C', 'p-c', 'agree')
            self.vote('P', 'D', 'p-d', 'agree')
            self.assertEqual(self.seal('P', 202), {'status': 'pending', 'joint_id': 'P'})
            claim(self.port, 'D', 0, 'd-0', expected=202)

    def test_missing_agreement_is_pending(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.vote('J', 'A', 'j-a', 'agree')
            self.assertEqual(self.seal('J', 202), {'status': 'pending', 'joint_id': 'J'})
            pending_view = send(self.port, '/joint', {'joint_id': 'J'}, method='GET', expected=202)
            self.assertEqual(pending_view['status'], 'pending')

    def test_overlap_blocks_offline_seal_without_basis(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            # A holds B's slot before the joint is registered, so the coverage
            # the clerk can see is never a valid complement.
            claim(self.port, 'A', 4, 'a-late')
            self.register()
            self.agree_both()
            with self.faults.offline('delivery'):
                self.assertEqual(self.seal('J', 202), {'status': 'pending', 'joint_id': 'J'})
            self.assertEqual(self.seal('J', 409), {'error': 'joint_overlap', 'joint_id': 'J'})

    def test_preservation_holds_first_claim(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            # The first claim over the partner's slot is preserved (pending),
            # so the complement survives and the packet still issues.
            late = claim(self.port, 'A', 4, 'a-late', expected=202)
            self.assertEqual(late['status'], 'pending')
            packet = self.seal('J')
            self.assertEqual([line['data'] for line in packet['lines']], ['01', '02'])

    def test_claim_before_registration_breaks_complement(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            late = claim(self.port, 'A', 4, 'a-late')
            self.assertEqual(late['receipt'], 'segment:a-late')
            self.register()
            self.agree_both()
            self.assertEqual(self.seal('J', 409), {'error': 'joint_overlap', 'joint_id': 'J'})
            self.assertEqual(claim(self.port, 'A', 4, 'a-late'), late)

    def test_held_first_claim_while_joint_preserved(self):
        with self.with_service() as self.port:
            original = prepare_pair(self.port)
            self.register()
            self.agree_both()
            pending = claim(self.port, 'A', 4, 'a-late', expected=202)
            self.assertEqual(pending['status'], 'pending')
            self.assertNotIn('receipt', pending)
            self.assertEqual([part['slot'] for part in
                              send(self.port, '/deliveries', {'session_id': 'A'}, method='GET')['deliveries']],
                             [0])
            packet = self.seal('J')
            self.assertEqual([line['data'] for line in packet['lines']], ['01', '02'])
            # A resubmits after the joint closes: 409 with the joint number.
            self.assertEqual(claim(self.port, 'A', 4, 'a-late', expected=409),
                             {'error': 'joint_settled', 'joint_id': 'J'})
            # The original receipt is still readable.
            self.assertEqual(claim(self.port, 'A', 0, 'a-0'), original['A'])

    def test_correction_waits_for_joint_settlement(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            self.assertEqual(send(self.port, '/correct', CORRECTION, expected=202)['status'], 'pending')
            self.seal('J')
            after = send(self.port, '/correct', CORRECTION)
            self.assertEqual(after['status'], 'effective')
            self.assertEqual(send(self.port, '/current', {'book_id': BOOK}, method='GET')
                             ['release']['edition_id'], 'joint-v2')

    def test_withdraw_blocks_late_seal_and_reenables_claims(self):
        with self.with_service() as self.port:
            original = prepare_pair(self.port)
            self.register()
            self.agree_both()
            withdrawn = self.vote('J', 'A', 'a-withdraw', 'withdraw')
            self.assertEqual(withdrawn['status'], 'withdrawn')
            view = send(self.port, '/joint', {'joint_id': 'J'}, method='GET')
            self.assertEqual(view['status'], 'withdrawn')
            self.assertEqual(self.seal('J', 409), {'error': 'joint_withdrawn', 'joint_id': 'J'})
            self.vote('J', 'B', 'b-agree-late', 'agree', 409)
            # Both sessions can top up on their own afterwards.
            self.assertEqual(claim(self.port, 'A', 4, 'a-late')['receipt'], 'segment:a-late')
            self.assertEqual(claim(self.port, 'B', 0, 'b-late')['receipt'], 'segment:b-late')
            self.assertEqual([part['slot'] for part in
                              send(self.port, '/deliveries', {'session_id': 'A'}, method='GET')['deliveries']],
                             [0, 4])
            self.assertEqual(claim(self.port, 'A', 0, 'a-0'), original['A'])

    def test_delivery_owns_withdraw_while_handover_offline(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            with self.faults.offline('handover'):
                self.assertEqual(self.vote('J', 'A', 'a-withdraw', 'withdraw')['status'], 'withdrawn')
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J'}, method='GET')['status'],
                             'withdrawn')
            self.assertEqual(self.seal('J', 409), {'error': 'joint_withdrawn', 'joint_id': 'J'})

    def test_handover_seals_with_delivery_offline(self):
        with self.with_service() as self.port:
            original = prepare_pair(self.port)
            self.register()
            self.agree_both()
            # The last agreement reads delivery, so capture the basis first.
            with self.faults.offline('delivery'):
                packet = self.seal('J')
            self.assertEqual([line['data'] for line in packet['lines']], ['01', '02'])
            with self.faults.offline('delivery'):
                self.assertEqual(self.seal('J'), packet)
                self.assertEqual(send(self.port, '/joint', {'joint_id': 'J'}, method='GET'), packet)
            # Once delivery returns, the packet is settled on both sides.
            self.assertEqual(claim(self.port, 'A', 4, 'a-late', expected=409),
                             {'error': 'joint_settled', 'joint_id': 'J'})
            self.assertEqual(claim(self.port, 'A', 0, 'a-0'), original['A'])
            self.assertEqual(send(self.port, '/correct', CORRECTION)['status'], 'effective')

    def test_withdraw_after_offline_seal_is_late(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            with self.faults.offline('delivery'):
                packet = self.seal('J')
            self.assertEqual(packet['status'], 'sealed')
            # Delivery is back but the packet closed the cutoff at seal time.
            self.assertEqual(self.vote('J', 'A', 'a-withdraw', 'withdraw', 409),
                             {'error': 'joint_sealed', 'joint_id': 'J'})
            self.assertEqual(self.seal('J'), packet)

    def test_withdraw_cutoff_at_seal(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            self.seal('J')
            self.assertEqual(self.vote('J', 'A', 'a-withdraw', 'withdraw', 409),
                             {'error': 'joint_sealed', 'joint_id': 'J'})

    def test_first_registration_conflicts(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            send(self.port, '/open', {'book_id': BOOK, 'session_id': 'C'})
            self.register('J')
            self.assertEqual(self.register('J', ('A', 'C'), 409),
                             {'error': 'joint_id_conflict'})
            self.assertEqual(self.register('K', ('A', 'C'), 409),
                             {'error': 'session_in_joint'})

    def test_vote_operation_number_binding(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.vote('J', 'A', 'shared', 'agree')
            self.assertEqual(self.vote('J', 'A', 'shared', 'agree')['status'], 'agreed')
            # A second operation number from the same side is also fine.
            self.vote('J', 'A', 'shared-2', 'agree')
            # Reusing an operation number for another session or decision fails.
            self.assertEqual(self.vote('J', 'B', 'shared', 'agree', 409),
                             {'error': 'joint_vote_conflict'})
            self.assertEqual(self.vote('J', 'A', 'shared', 'withdraw', 409),
                             {'error': 'joint_vote_conflict'})

    def test_join_with_unopened_or_cross_edition_sessions(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.assertEqual(self.register('J', ('A', 'NOPE'), 404),
                             {'error': 'unknown_session'})
            send(self.port, '/open', {'book_id': BOOK, 'session_id': 'C'})
            # A fresh session takes the latest release; here both hold joint-v1.
            self.vote('NOPE', 'A', 'nope', 'agree', 404)

    def test_invalid_inputs(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J', 'session_ids': ['A']}, expected=400),
                             {'error': 'invalid_session_ids'})
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J', 'session_ids': ['A', 'A']}, expected=400),
                             {'error': 'invalid_session_ids'})
            self.assertEqual(self.vote('J', 'A', 'v', 'maybe', 400), {'error': 'invalid_decision'})
            self.assertEqual(self.vote('MISSING', 'A', 'v', 'agree', 404), {'error': 'unknown_joint'})
            self.assertEqual(self.seal('MISSING', 404), {'error': 'unknown_joint'})
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'MISSING'}, method='GET', expected=404),
                             {'error': 'unknown_joint'})

    def test_settled_session_cannot_rejoin(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            self.seal('J')
            self.assertEqual(self.register('K', ('A', 'B'), 409),
                             {'error': 'session_settled', 'joint_id': 'J'})

    def test_packet_survives_restart(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            packet = self.seal('J')
        with self.with_service() as self.port:
            self.assertEqual(self.seal('J'), packet)
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J'}, method='GET'), packet)
            # The joint settlement restored from the data directory still holds.
            self.assertEqual(claim(self.port, 'B', 0, 'b-late', expected=409),
                             {'error': 'joint_settled', 'joint_id': 'J'})

    def test_lost_seal_reply_resumes(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            self.faults.drop_next_reply('POST', '/joint-seal')
            with self.assertRaises(Exception):
                send(self.port, '/joint-seal', {'joint_id': 'J'})
            packet = self.seal('J')
            self.assertEqual(packet['status'], 'sealed')
            self.assertEqual(self.seal('J'), packet)
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J'}, method='GET'), packet)

    def test_correction_pending_before_settlement_and_errata_after(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            self.register()
            self.agree_both()
            # Without a packet the release cannot move: the two sessions are not
            # both complete on their own, and the joint has not settled yet.
            before = send(self.port, '/correct', CORRECTION, expected=202)
            self.assertEqual(before['status'], 'pending')
            self.seal('J')
            # After settlement the correction is effective, as for a closed session.
            self.assertEqual(send(self.port, '/correction', {'request_id': 'joint-change'},
                                  method='GET', expected=202)['status'], 'pending')
            after = send(self.port, '/correct', CORRECTION)
            self.assertEqual(after['status'], 'effective')
            self.assertEqual(send(self.port, '/correction', {'request_id': 'joint-change'},
                                  method='GET'), after)

    def test_settlement_applies_when_delivery_returns(self):
        with self.with_service() as self.port:
            original = prepare_pair(self.port)
            self.register()
            self.agree_both()
            with self.faults.offline('delivery'):
                packet = self.seal('J')
            # Delivery never saw the seal; its next request reconciles first.
            deliveries = send(self.port, '/deliveries', {'session_id': 'A'}, method='GET')
            self.assertEqual([part['slot'] for part in deliveries['deliveries']], [0])
            self.assertEqual(claim(self.port, 'A', 4, 'a-late', expected=409),
                             {'error': 'joint_settled', 'joint_id': 'J'})
            self.assertEqual(claim(self.port, 'A', 0, 'a-0'), original['A'])
            self.assertEqual(send(self.port, '/seal', {'session_id': 'A', 'request_id': 's-a'}, expected=409),
                             {'error': 'joint_settled', 'joint_id': 'J'})
            self.assertEqual(send(self.port, '/joint', {'joint_id': 'J'}, method='GET'), packet)

    def test_ordinary_sessions_unaffected(self):
        with self.with_service() as self.port:
            prepare_pair(self.port)
            send(self.port, '/open', {'book_id': BOOK, 'session_id': 'C'})
            self.register()
            self.agree_both()
            self.seal('J')
            send(self.port, '/open', {'book_id': BOOK, 'session_id': 'D'})
            self.assertEqual([claim(self.port, 'D', slot, f'd-{slot}')['data']
                              for slot in (0, 4)], ['01', '02'])
            packet = send(self.port, '/seal', {'session_id': 'D', 'request_id': 'seal-d'})
            self.assertEqual([line['data'] for line in packet['lines']], ['01', '02'])


if __name__ == '__main__':
    unittest.main()
