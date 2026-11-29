from contracts import identifier, transaction
from handover.completeness import get_handover_coverage
from handover.provenance import build_packet_lines
from handover.snapshots import bind_seal_request, get_session_packet, store_packet


def seal_session(handover, delivery, session_id, request_id):
    identifier(session_id)
    with transaction(handover, write=True):
        bind_seal_request(handover, request_id, session_id)
        existing = get_session_packet(handover, session_id)
        if existing is not None:
            return existing.result()
        coverage = get_handover_coverage(delivery, session_id)
        if coverage.missing_slots:
            return {
                'status': 'missing', 'session_id': session_id,
                'missing_slots': coverage.missing_slots,
            }
        lines = build_packet_lines(coverage.deliveries)
        return store_packet(handover, session_id, lines).result()
