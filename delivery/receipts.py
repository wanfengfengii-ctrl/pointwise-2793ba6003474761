from dataclasses import dataclass

from contracts import Conflict, identifier


@dataclass(frozen=True)
class ClaimRequest:
    request_id: str
    session_id: str
    slot: int
    receipt: str | None


def initialize_claims(db):
    db.execute('''CREATE TABLE IF NOT EXISTS claim_requests (
        request_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id),
        slot INTEGER NOT NULL CHECK (slot >= 0),
        receipt TEXT REFERENCES deliveries(receipt)
    )''')


def get_claim_request(db, request_id):
    identifier(request_id)
    row = db.execute(
        'SELECT session_id, slot, receipt FROM claim_requests WHERE request_id = ?',
        (request_id,),
    ).fetchone()
    return ClaimRequest(request_id, *row) if row is not None else None


def bind_claim_request(db, request_id, session_id, slot):
    request = get_claim_request(db, request_id)
    if request is not None:
        if (request.session_id, request.slot) != (session_id, slot):
            raise Conflict('claim_request_conflict')
        return request
    db.execute(
        'INSERT INTO claim_requests (request_id, session_id, slot) VALUES (?, ?, ?)',
        (request_id, session_id, slot),
    )
    return ClaimRequest(request_id, session_id, slot, None)


def attach_claim_receipt(db, request_id, delivered):
    db.execute(
        '''UPDATE claim_requests SET receipt = ? WHERE request_id = ?
           AND session_id = ? AND slot = ? AND receipt IS NULL''',
        (delivered.receipt, request_id, delivered.session_id, delivered.slot),
    )
