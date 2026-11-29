"""Delivery-side records for joint claims: parties, decisions and settlements.

The delivery role owns the withdraw decision and its cutoff (sealing), so the
durable decision lives here.  The handover role keeps its own agreements,
packet and basis.  The two roles commit independently; each keeps whatever it
has already completed, so a withdrawal and a signed packet remain mutually
exclusive.
"""
import json

from contracts import Conflict, transaction


def initialize_joint_delivery(db):
    db.execute('''CREATE TABLE IF NOT EXISTS joint_parties (
        session_id TEXT PRIMARY KEY REFERENCES sessions(session_id),
        joint_id TEXT NOT NULL,
        session_a TEXT NOT NULL,
        session_b TEXT NOT NULL,
        book_id TEXT NOT NULL,
        edition_id TEXT NOT NULL,
        slots TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_decisions (
        joint_id TEXT PRIMARY KEY,
        withdraw_session TEXT
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_withdraw_requests (
        request_id TEXT PRIMARY KEY,
        joint_id TEXT NOT NULL,
        session_id TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_seals (
        joint_id TEXT PRIMARY KEY,
        session_ids TEXT NOT NULL,
        edition_id TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_settlements (
        joint_id TEXT NOT NULL,
        session_id TEXT NOT NULL REFERENCES sessions(session_id),
        edition_id TEXT NOT NULL,
        PRIMARY KEY (joint_id, session_id)
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS joint_settlements_by_session
        ON joint_settlements (session_id)''')


def _party(row):
    if row is None:
        return None
    joint_id, session_a, session_b, book_id, edition_id, slots = row
    return {
        'joint_id': joint_id, 'session_ids': (session_a, session_b),
        'book_id': book_id, 'edition_id': edition_id, 'slots': tuple(json.loads(slots)),
    }


def get_party(db, joint_id):
    return _party(db.execute(
        '''SELECT joint_id, session_a, session_b, book_id, edition_id, slots
           FROM joint_parties WHERE joint_id = ? LIMIT 1''',
        (joint_id,),
    ).fetchone())


def party_for_session(db, session_id):
    return _party(db.execute(
        '''SELECT joint_id, session_a, session_b, book_id, edition_id, slots
           FROM joint_parties WHERE session_id = ?''',
        (session_id,),
    ).fetchone())


def settled_joint(db, session_id):
    row = db.execute(
        'SELECT joint_id FROM joint_settlements WHERE session_id = ?', (session_id,),
    ).fetchone()
    return None if row is None else row[0]


def settled_in_edition(db, session_id, edition_id):
    row = db.execute(
        '''SELECT joint_id FROM joint_settlements
           WHERE session_id = ? AND edition_id = ?''',
        (session_id, edition_id),
    ).fetchone()
    return None if row is None else row[0]


def get_decision(db, joint_id):
    row = db.execute(
        'SELECT withdraw_session FROM joint_decisions WHERE joint_id = ?', (joint_id,),
    ).fetchone()
    return None if row is None else row[0]


def get_withdraw_request(db, request_id):
    row = db.execute(
        'SELECT joint_id, session_id FROM joint_withdraw_requests WHERE request_id = ?',
        (request_id,),
    ).fetchone()
    return None if row is None else {'joint_id': row[0], 'session_id': row[1]}


def reserve_party(db, joint_id, members, book_id, edition_id, slots):
    """Reserve both sessions for the joint; the caller holds the write lock."""
    for member in members:
        if settled_joint(db, member) is not None:
            raise Conflict('session_settled', joint_id=settled_joint(db, member))
        existing = db.execute(
            'SELECT joint_id FROM joint_parties WHERE session_id = ?', (member,),
        ).fetchone()
        if existing is not None and existing[0] != joint_id:
            raise Conflict('session_in_joint')
    for member in members:
        db.execute(
            '''INSERT INTO joint_parties
               (session_id, joint_id, session_a, session_b, book_id, edition_id, slots)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (session_id) DO NOTHING''',
            (member, joint_id, members[0], members[1], book_id, edition_id,
             json.dumps(list(slots))),
        )


def record_withdraw(db, joint_id, session_id, request_id):
    with transaction(db, write=True):
        previous = get_withdraw_request(db, request_id)
        if previous is not None:
            if (previous['joint_id'], previous['session_id']) != (joint_id, session_id):
                raise Conflict('joint_vote_conflict')
            if get_decision(db, joint_id) == session_id:
                return
            raise Conflict('joint_withdrawn', joint_id=joint_id)

        if settlement_of(db, joint_id) is not None:
            raise Conflict('joint_sealed', joint_id=joint_id)
        decision = get_decision(db, joint_id)
        if decision is not None:
            if decision != session_id:
                raise Conflict('joint_withdrawn', joint_id=joint_id)
            db.execute(
                'INSERT INTO joint_withdraw_requests (request_id, joint_id, session_id) VALUES (?, ?, ?)',
                (request_id, joint_id, session_id),
            )
            return
        party = get_party(db, joint_id)
        if party is None:
            if settled_joint(db, session_id) is not None:
                raise Conflict('joint_sealed', joint_id=joint_id)
            raise Conflict('joint_withdrawn', joint_id=joint_id)
        if session_id not in party['session_ids']:
            raise Conflict('session_not_in_joint')
        db.execute(
            'INSERT INTO joint_withdraw_requests (request_id, joint_id, session_id) VALUES (?, ?, ?)',
            (request_id, joint_id, session_id),
        )
        db.execute(
            'INSERT INTO joint_decisions (joint_id, withdraw_session) VALUES (?, ?)',
            (joint_id, session_id),
        )
        db.execute('DELETE FROM joint_parties WHERE joint_id = ?', (joint_id,))


def settlement_of(db, joint_id):
    row = db.execute(
        'SELECT joint_id FROM joint_settlements WHERE joint_id = ? LIMIT 1', (joint_id,),
    ).fetchone()
    return None if row is None else row[0]


def seal_of(db, joint_id):
    row = db.execute(
        'SELECT session_ids, edition_id FROM joint_seals WHERE joint_id = ?', (joint_id,),
    ).fetchone()
    return None if row is None else (tuple(json.loads(row[0])), row[1])


def record_seal(db, joint_id, members, edition_id):
    """Close both sessions for the edition; the caller holds the delivery lock."""
    if get_decision(db, joint_id) is not None:
        raise Conflict('joint_withdrawn', joint_id=joint_id)
    if settlement_of(db, joint_id) is not None:
        return
    db.execute(
        '''INSERT INTO joint_seals (joint_id, session_ids, edition_id)
           VALUES (?, ?, ?) ON CONFLICT (joint_id) DO NOTHING''',
        (joint_id, json.dumps(list(members)), edition_id),
    )
    for member in members:
        db.execute(
            '''INSERT INTO joint_settlements (joint_id, session_id, edition_id)
               VALUES (?, ?, ?) ON CONFLICT (joint_id, session_id) DO NOTHING''',
            (joint_id, member, edition_id),
        )
    db.execute('DELETE FROM joint_parties WHERE joint_id = ?', (joint_id,))


def apply_seal_spec(db, joint_id, members, edition_id):
    """Settle a joint the handover role reported sealed while delivery was down."""
    with transaction(db, write=True):
        if get_decision(db, joint_id) is not None:
            return False
        db.execute(
            '''INSERT INTO joint_seals (joint_id, session_ids, edition_id)
               VALUES (?, ?, ?) ON CONFLICT (joint_id) DO NOTHING''',
            (joint_id, json.dumps(list(members)), edition_id),
        )
        if settlement_of(db, joint_id) is None:
            for member in members:
                db.execute(
                    '''INSERT INTO joint_settlements (joint_id, session_id, edition_id)
                       VALUES (?, ?, ?) ON CONFLICT (joint_id, session_id) DO NOTHING''',
                    (joint_id, member, edition_id),
                )
        db.execute('DELETE FROM joint_parties WHERE joint_id = ?', (joint_id,))
        return True


def active_joint(db, session_id):
    """The member's preserved joint, or None once withdrawn/settled/unknown."""
    party = party_for_session(db, session_id)
    if party is None:
        return None
    if settled_in_edition(db, session_id, party['edition_id']) is not None:
        return None
    if get_decision(db, party['joint_id']) is not None:
        return None
    if seal_of(db, party['joint_id']) is not None:
        return None
    return party


def held_by_joint(db, session_id, slot):
    """True when a first claim would break a preserved joint's complement."""
    party = active_joint(db, session_id)
    if party is None:
        return None
    from delivery.fulfillments import get_delivery

    partner = next(member for member in party['session_ids'] if member != session_id)
    if get_delivery(db, partner, slot) is None:
        return None
    return party['joint_id']
