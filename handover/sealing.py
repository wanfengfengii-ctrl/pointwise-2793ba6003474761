from contracts import Conflict, identifier, transaction
from delivery.joints import settled_in_edition
from handover.completeness import get_handover_coverage
from handover.provenance import build_packet_lines
from handover.snapshots import bind_seal_request, get_session_packet, store_packet


def seal_session(handover, delivery, session_id, request_id, reconcile=None):
    identifier(session_id)
    if reconcile is not None:
        reconcile()
    with transaction(handover, write=True):
        bind_seal_request(handover, request_id, session_id)
        existing = get_session_packet(handover, session_id)
        if existing is not None:
            return existing.result()
        coverage = get_handover_coverage(delivery, session_id)
        settled = settled_in_edition(delivery, session_id, coverage.session.edition_id)
        if settled is not None:
            raise Conflict('joint_settled', joint_id=settled)
        if coverage.missing_slots:
            return {
                'status': 'missing', 'session_id': session_id,
                'missing_slots': coverage.missing_slots,
            }
        lines = build_packet_lines(coverage.deliveries)
        return store_packet(handover, session_id, lines).result()
