import json
from dataclasses import dataclass

from contracts import Conflict, identifier
from handover.provenance import PacketLine


@dataclass(frozen=True)
class SealedPacket:
    packet_id: str
    session_id: str
    lines: tuple[PacketLine, ...]

    def result(self):
        return {
            'status': 'sealed', 'packet_id': self.packet_id, 'session_id': self.session_id,
            'lines': [line.to_record() for line in self.lines],
        }


def initialize_packets(db):
    db.execute('''CREATE TABLE IF NOT EXISTS packets (
        packet_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL UNIQUE,
        lines TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS seal_requests (
        request_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL
    )''')


def bind_seal_request(db, request_id, session_id):
    identifier(request_id)
    row = db.execute(
        'SELECT session_id FROM seal_requests WHERE request_id = ?', (request_id,),
    ).fetchone()
    if row is None:
        db.execute(
            'INSERT INTO seal_requests (request_id, session_id) VALUES (?, ?)',
            (request_id, session_id),
        )
    elif row[0] != session_id:
        raise Conflict('seal_request_conflict')


def store_packet(db, session_id, lines):
    packet_id = f'packet:{session_id}'
    db.execute(
        'INSERT INTO packets (packet_id, session_id, lines) VALUES (?, ?, ?)',
        (packet_id, session_id, json.dumps([line.to_record() for line in lines])),
    )
    return SealedPacket(packet_id, session_id, tuple(lines))


def packet_from_row(row):
    if row is None:
        return None
    packet_id, session_id, raw_lines = row
    lines = tuple(PacketLine.from_record(line) for line in json.loads(raw_lines))
    return SealedPacket(packet_id, session_id, lines)


def get_session_packet(db, session_id):
    return packet_from_row(db.execute(
        'SELECT packet_id, session_id, lines FROM packets WHERE session_id = ?',
        (session_id,),
    ).fetchone())


def get_packet_snapshot(db, packet_id):
    return packet_from_row(db.execute(
        'SELECT packet_id, session_id, lines FROM packets WHERE packet_id = ?', (packet_id,),
    ).fetchone())
