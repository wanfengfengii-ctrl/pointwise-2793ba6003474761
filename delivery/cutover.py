from dataclasses import dataclass

from contracts import transaction
from delivery.fulfillments import list_deliveries
from delivery.sessions import list_release_sessions


@dataclass(frozen=True)
class SessionDeliveryCoverage:
    session_id: str
    missing_slots: tuple[int, ...]


def inspect_release_delivery(db, book_id, edition_id):
    coverage = []
    with transaction(db):
        for session in list_release_sessions(db, book_id, edition_id):
            actual = {part.slot for part in list_deliveries(db, session.session_id)}
            missing = tuple(slot for slot in session.slots if slot not in actual)
            coverage.append(SessionDeliveryCoverage(session.session_id, missing))
    return tuple(coverage)
