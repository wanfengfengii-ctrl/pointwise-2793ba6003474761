from dataclasses import dataclass

from contracts import transaction
from delivery.fulfillments import DeliveredSegment, list_deliveries
from delivery.sessions import ListeningSession, get_session


@dataclass(frozen=True)
class HandoverCoverage:
    session: ListeningSession
    deliveries: tuple[DeliveredSegment, ...]
    missing_slots: tuple[int, ...]


def get_handover_coverage(db, session_id):
    with transaction(db):
        session = get_session(db, session_id)
        deliveries = list_deliveries(db, session_id)
        actual = {part.slot for part in deliveries}
        missing = tuple(slot for slot in session.slots if slot not in actual)
        return HandoverCoverage(session, deliveries, missing)
