import json
from dataclasses import asdict, dataclass

from recordings.origins import SourceSpan


@dataclass(frozen=True)
class DeliveredSegment:
    session_id: str
    slot: int
    data: bytes
    edition_id: str
    origin: SourceSpan
    receipt: str


def initialize_deliveries(db):
    db.execute('''CREATE TABLE IF NOT EXISTS deliveries (
        session_id TEXT NOT NULL REFERENCES sessions(session_id),
        slot INTEGER NOT NULL CHECK (slot >= 0),
        data BLOB NOT NULL,
        edition_id TEXT NOT NULL,
        origin TEXT NOT NULL,
        receipt TEXT NOT NULL UNIQUE,
        PRIMARY KEY (session_id, slot)
    )''')


def record_delivery(db, session_id, edition_id, segment, request_id):
    row = DeliveredSegment(
        session_id, segment.slot, segment.data, edition_id, segment.origin,
        f'segment:{request_id}',
    )
    db.execute(
        '''INSERT INTO deliveries (session_id, slot, data, edition_id, origin, receipt)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (row.session_id, row.slot, row.data, row.edition_id,
         json.dumps(asdict(row.origin)), row.receipt),
    )
    return row


def delivered_from_row(session_id, row):
    slot, data, edition, origin, receipt = row
    return DeliveredSegment(
        session_id, slot, data, edition, SourceSpan.from_record(json.loads(origin)), receipt,
    )


def get_delivery(db, session_id, slot):
    row = db.execute(
        '''SELECT slot, data, edition_id, origin, receipt
           FROM deliveries WHERE session_id = ? AND slot = ?''',
        (session_id, slot),
    ).fetchone()
    return delivered_from_row(session_id, row) if row is not None else None


def list_deliveries(db, session_id):
    rows = db.execute(
        '''SELECT slot, data, edition_id, origin, receipt
           FROM deliveries WHERE session_id = ? ORDER BY slot''',
        (session_id,),
    )
    return tuple(delivered_from_row(session_id, row) for row in rows)
