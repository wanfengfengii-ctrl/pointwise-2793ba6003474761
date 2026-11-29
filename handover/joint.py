"""Joint claim bookkeeping for the handover role: agreements, basis and packet.

Two sessions of one frozen edition each hold a disjoint slice of its slots.  The
handover clerk may seal them into one packet once both have agreed and the two
actual slices are disjoint and cover every slot.  Delivery keeps its own
decisions (see ``delivery.joints``); handover keeps the agreements and the
signed packet, and mirrors whatever it has already been told.
"""
import json
import sqlite3
from contextlib import ExitStack
from dataclasses import asdict

from contracts import Conflict, Invalid, Unknown, identifier, transaction
from delivery.fulfillments import list_deliveries
from delivery.joints import (
    get_decision, record_withdraw, reserve_party, settled_in_edition,
)
from delivery.sessions import get_session

DECISION_OWNER = 'delivery'
WITHDRAW_CUTOFF = 'seal'


def initialize_joints(db):
    db.execute('''CREATE TABLE IF NOT EXISTS joints (
        joint_id TEXT PRIMARY KEY,
        session_a TEXT NOT NULL,
        session_b TEXT NOT NULL,
        status TEXT NOT NULL,
        book_id TEXT NOT NULL,
        edition_id TEXT NOT NULL,
        packet_id TEXT,
        withdrawn_by TEXT
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_votes (
        request_id TEXT PRIMARY KEY,
        joint_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        decision TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_basis (
        joint_id TEXT PRIMARY KEY,
        lines TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS joint_packets (
        packet_id TEXT PRIMARY KEY,
        joint_id TEXT NOT NULL UNIQUE,
        lines TEXT NOT NULL
    )''')


def _joint_from_row(row):
    joint_id, session_a, session_b, status, book_id, edition_id, packet_id, withdrawn_by = row
    return {
        'joint_id': joint_id, 'session_ids': (session_a, session_b),
        'status': status, 'book_id': book_id, 'edition_id': edition_id,
        'packet_id': packet_id, 'withdrawn_by': withdrawn_by,
    }


def find_joint(db, joint_id):
    identifier(joint_id)
    return _joint_from_row(db.execute(
        '''SELECT joint_id, session_a, session_b, status, book_id, edition_id,
                  packet_id, withdrawn_by
           FROM joints WHERE joint_id = ?''',
        (joint_id,),
    ).fetchone() or (None,) * 8)


def get_joint(db, joint_id):
    joint = find_joint(db, joint_id)
    if joint['joint_id'] is None:
        raise Unknown('unknown_joint')
    return joint


def _pair(session_ids):
    if not isinstance(session_ids, (list, tuple)) or len(session_ids) != 2:
        raise Invalid('invalid_session_ids')
    first, second = session_ids
    identifier(first)
    identifier(second)
    if first == second:
        raise Invalid('invalid_session_ids')
    return tuple(sorted((first, second)))


def register_joint(handover, delivery, joint_id, session_ids):
    identifier(joint_id)
    members = _pair(session_ids)
    with ExitStack() as stack:
        stack.enter_context(transaction(delivery, write=True))
        stack.enter_context(transaction(handover, write=True))
        existing = find_joint(handover, joint_id)
        if existing['joint_id'] is not None:
            if set(existing['session_ids']) != set(members):
                raise Conflict('joint_id_conflict')
            return _view(existing)
        sessions = {member: get_session(delivery, member) for member in members}
        if sessions[members[0]].book_id != sessions[members[1]].book_id:
            raise Conflict('joint_book_mismatch')
        if sessions[members[0]].edition_id != sessions[members[1]].edition_id:
            raise Conflict('joint_edition_mismatch')
        for member in members:
            settled = settled_in_edition(
                delivery, member, sessions[members[0]].edition_id,
            )
            if settled is not None:
                raise Conflict('session_settled', joint_id=settled)
        session = sessions[members[0]]
        reserve_party(
            delivery, joint_id, members, session.book_id, session.edition_id, session.slots,
        )
        handover.execute(
            '''INSERT INTO joints
               (joint_id, session_a, session_b, status, book_id, edition_id)
               VALUES (?, ?, ?, 'open', ?, ?)''',
            (joint_id, members[0], members[1], session.book_id, session.edition_id),
        )
    joint = get_joint(handover, joint_id)
    _capture_basis(handover, delivery, joint)
    return _view(joint)


def _view(joint):
    response = {
        'joint_id': joint['joint_id'],
        'session_ids': list(joint['session_ids']),
        'status': joint['status'],
        'decision_owner': DECISION_OWNER,
        'withdraw_cutoff': WITHDRAW_CUTOFF,
    }
    if joint['withdrawn_by'] is not None:
        response['withdrawn_by'] = joint['withdrawn_by']
    return response


def _vote(db, request_id):
    """The vote an operation number was bound to, or None."""
    row = db.execute(
        'SELECT joint_id, session_id, decision FROM joint_votes WHERE request_id = ?',
        (request_id,),
    ).fetchone()
    return None if row is None else {
        'joint_id': row[0], 'session_id': row[1], 'decision': row[2],
    }


def _agreed(db, joint_id):
    rows = db.execute(
        '''SELECT DISTINCT session_id FROM joint_votes
           WHERE joint_id = ? AND decision = 'agree' ''',
        (joint_id,),
    )
    return {row[0] for row in rows}


def _vote_view(joint_id, session_id, request_id, status):
    return {
        'joint_id': joint_id, 'session_id': session_id,
        'request_id': request_id, 'status': status,
    }


def cast_vote(handover, delivery, joint_id, session_id, request_id, decision):
    identifier(session_id)
    identifier(request_id)
    if decision not in ('agree', 'withdraw'):
        raise Invalid('invalid_decision')
    if decision == 'withdraw':
        return _withdraw(handover, delivery, joint_id, session_id, request_id)
    return _agree(handover, delivery, joint_id, session_id, request_id)


def _agree(handover, delivery, joint_id, session_id, request_id):
    with transaction(handover, write=True):
        joint = get_joint(handover, joint_id)
        if session_id not in joint['session_ids']:
            raise Conflict('session_not_in_joint')
        previous = _vote(handover, request_id)
        if previous is not None:
            if (previous['joint_id'], previous['session_id'], previous['decision']) != (
                    joint_id, session_id, 'agree'):
                raise Conflict('joint_vote_conflict')
            if joint['status'] == 'withdrawn':
                raise Conflict('joint_withdrawn', joint_id=joint_id)
            return _vote_view(joint_id, session_id, request_id, 'agreed')
        if joint['status'] == 'withdrawn':
            raise Conflict('joint_withdrawn', joint_id=joint_id)
        if joint['status'] == 'sealed':
            raise Conflict('joint_sealed', joint_id=joint_id)
        handover.execute(
            '''INSERT INTO joint_votes (request_id, joint_id, session_id, decision)
               VALUES (?, ?, ?, 'agree')''',
            (request_id, joint_id, session_id),
        )
    _capture_basis(handover, delivery, joint)
    return _vote_view(joint_id, session_id, request_id, 'agreed')


def _withdraw(handover, delivery, joint_id, session_id, request_id):
    # The delivery role owns the decision and its cutoff, so this is decided
    # against the delivery store alone.  The handover side is mirrored only when
    # it is reachable; delivery down leaves the last word with handover instead.
    # Before deciding, fold in any packet the handover role already sealed while
    # delivery was down: the cutoff is that seal, so a later withdrawal fails.
    try:
        settle_delivery(handover, delivery)
    except sqlite3.OperationalError:
        pass
    # record_withdraw raises for unknown orders, foreign sessions, lost
    # decisions and already-sealed joints; it takes the delivery write lock.
    record_withdraw(delivery, joint_id, session_id, request_id)

    try:
        _mirror_withdraw(handover, joint_id, session_id, request_id)
    except sqlite3.OperationalError:
        pass
    return _vote_view(joint_id, session_id, request_id, 'withdrawn')


def _mirror_withdraw(handover, joint_id, session_id, request_id):
    with transaction(handover, write=True):
        joint = get_joint(handover, joint_id)
        if joint['status'] == 'sealed':
            raise Conflict('joint_sealed', joint_id=joint_id)
        if joint['status'] == 'withdrawn' and joint['withdrawn_by'] != session_id:
            raise Conflict('joint_withdrawn', joint_id=joint_id)
        previous = _vote(handover, request_id)
        if previous is not None and (
                previous['joint_id'], previous['session_id'], previous['decision']) != (
                joint_id, session_id, 'withdraw'):
            raise Conflict('joint_vote_conflict')
        handover.execute(
            '''INSERT INTO joint_votes (request_id, joint_id, session_id, decision)
               VALUES (?, ?, ?, 'withdraw')
               ON CONFLICT (request_id) DO NOTHING''',
            (request_id, joint_id, session_id),
        )
        handover.execute(
            '''UPDATE joints SET status = 'withdrawn', withdrawn_by = ?
               WHERE joint_id = ? AND status != 'sealed' ''',
            (session_id, joint_id),
        )


def _capture_basis(handover, delivery, joint):
    """Remember the latest coverage seen while delivery was reachable.

    A complete, disjoint coverage lets the clerk still seal if delivery goes
    down.  Any other observation drops the stored basis: a first claim that has
    already broken the complement must not be signed from an older snapshot.
    """
    try:
        lines = _live_lines(delivery, joint)
    except sqlite3.OperationalError:
        return
    except Conflict:
        lines = None
    with transaction(handover, write=True):
        if lines is None:
            handover.execute('DELETE FROM joint_basis WHERE joint_id = ?', (joint['joint_id'],))
            return
        handover.execute(
            '''INSERT INTO joint_basis (joint_id, lines) VALUES (?, ?)
               ON CONFLICT (joint_id) DO UPDATE SET lines = excluded.lines''',
            (joint['joint_id'], json.dumps(lines)),
        )


def _live_lines(delivery, joint):
    """Return ordered line records for full disjoint coverage, else None."""
    if get_decision(delivery, joint['joint_id']) is not None:
        return None
    seen = {}
    for member in joint['session_ids']:
        session = get_session(delivery, member)
        if session.book_id != joint['book_id'] or session.edition_id != joint['edition_id']:
            raise Conflict('joint_edition_mismatch')
        held = list_deliveries(delivery, member)
        if not held:
            # Each side must hold at least one actual delivery of its own.
            return None
        for part in held:
            if part.slot in seen:
                raise Conflict('joint_overlap', joint_id=joint['joint_id'])
            seen[part.slot] = (member, part)
    expected = tuple(session.slots)
    if any(slot not in seen for slot in expected):
        return None
    lines = []
    for slot in expected:
        member, part = seen[slot]
        lines.append({
            'slot': slot, 'session_id': member, 'data': part.data.hex(),
            'edition_id': part.edition_id, 'origin': asdict(part.origin),
            'receipt': part.receipt,
        })
    return lines


def request_seal(handover, delivery, joint_id):
    """Seal one joint packet.

    Delivery owns the withdraw decision and its cutoff is the seal.  To keep the
    two outcomes exclusive the delivery write lock is held together with the
    handover one, so a withdrawal cannot slip between the check and the commit.
    If delivery is unreachable, no withdrawal can be admitted either; the packet
    is then committed from the basis captured while both sides were reachable,
    and delivery settles it once it is back.
    """
    identifier(joint_id)
    with transaction(handover):
        get_joint(handover, joint_id)
    # Retry once if a concurrent writer won the lock race; only a genuine
    # delivery outage moves on to the handover-only branch.
    for _attempt in range(2):
        try:
            with ExitStack() as stack:
                stack.enter_context(transaction(delivery, write=True))
                stack.enter_context(transaction(handover, write=True))
                return _seal_locked(handover, delivery, joint_id, live=True)
        except sqlite3.OperationalError:
            pass
    with transaction(handover, write=True):
        return _seal_locked(handover, delivery, joint_id, live=False)


def _seal_locked(handover, delivery, joint_id, *, live):
    joint = get_joint(handover, joint_id)
    if joint['status'] == 'withdrawn':
        raise Conflict('joint_withdrawn', joint_id=joint_id)
    if joint['status'] == 'sealed':
        return _sealed(handover, joint)
    if _agreed(handover, joint_id) != set(joint['session_ids']):
        return {'status': 'pending', 'joint_id': joint_id}
    if live:
        decision = get_decision(delivery, joint_id)
        if decision is not None:
            handover.execute(
                """UPDATE joints SET status = 'withdrawn', withdrawn_by = ?
                   WHERE joint_id = ? AND status != 'sealed'""",
                (decision, joint_id),
            )
            raise Conflict('joint_withdrawn', joint_id=joint_id)
        lines = _live_lines(delivery, joint)
        if lines is None:
            missing = _missing_slots(delivery, joint)
            pending = {'status': 'pending', 'joint_id': joint_id}
            if missing:
                pending['missing_slots'] = missing
            return pending
    else:
        lines = _stored_basis(handover, joint_id)
        if lines is None:
            return {'status': 'pending', 'joint_id': joint_id}

    packet_id = f'joint:{joint_id}'
    handover.execute(
        'INSERT INTO joint_packets (packet_id, joint_id, lines) VALUES (?, ?, ?)',
        (packet_id, joint_id, json.dumps(lines)),
    )
    handover.execute(
        "UPDATE joints SET status = 'sealed', packet_id = ? WHERE joint_id = ?",
        (packet_id, joint_id),
    )
    if live:
        _record_seal_delivery(delivery, joint)
    return _sealed(handover, joint)


def _record_seal_delivery(delivery, joint):
    from delivery.joints import record_seal

    record_seal(delivery, joint['joint_id'], joint['session_ids'], joint['edition_id'])


def settle_delivery(handover, delivery):
    """Settle on the delivery side any packet handover sealed while it was down."""
    from delivery.joints import apply_seal_spec

    rows = handover.execute(
        "SELECT joint_id, session_a, session_b, edition_id FROM joints WHERE status = 'sealed'",
    ).fetchall()
    for joint_id, session_a, session_b, edition_id in rows:
        apply_seal_spec(delivery, joint_id, (session_a, session_b), edition_id)


def _missing_slots(delivery, joint):
    seen = set()
    for member in joint['session_ids']:
        seen.update(part.slot for part in list_deliveries(delivery, member))
    return [slot for slot in get_session(delivery, joint['session_ids'][0]).slots
            if slot not in seen]


def _stored_basis(handover, joint_id):
    row = handover.execute(
        'SELECT lines FROM joint_basis WHERE joint_id = ?', (joint_id,),
    ).fetchone()
    return None if row is None else json.loads(row[0])


def _mark_withdrawn(handover, joint_id, withdrawn_by):
    with transaction(handover, write=True):
        handover.execute(
            '''UPDATE joints SET status = 'withdrawn', withdrawn_by = ?
               WHERE joint_id = ? AND status != 'sealed' ''',
            (withdrawn_by, joint_id),
        )


def _sealed(handover, joint):
    row = handover.execute(
        'SELECT lines FROM joint_packets WHERE joint_id = ?', (joint['joint_id'],),
    ).fetchone()
    lines = [] if row is None else json.loads(row[0])
    return {
        'status': 'sealed', 'joint_id': joint['joint_id'],
        'packet_id': f"joint:{joint['joint_id']}",
        'session_ids': list(joint['session_ids']), 'lines': lines,
    }


def read_joint_packet(db, packet_id):
    """The sealed joint packet addressed as a packet, or None if unlisted."""
    if not packet_id.startswith('joint:'):
        return None
    joint_id = packet_id.removeprefix('joint:')
    joint = find_joint(db, joint_id)
    if joint['joint_id'] is None or joint['status'] != 'sealed':
        return None
    return _sealed(db, joint)


def view_joint(handover, delivery, joint_id):
    with transaction(handover):
        joint = get_joint(handover, joint_id)
    if joint['status'] != 'sealed':
        try:
            decision = get_decision(delivery, joint_id)
        except sqlite3.OperationalError:
            decision = None
        if decision is not None:
            _mark_withdrawn(handover, joint_id, decision)
            joint = get_joint(handover, joint_id)
    if joint['status'] == 'sealed':
        return _sealed(handover, joint)
    if joint['status'] == 'open':
        return {**_view(joint), 'status': 'pending'}
    return _view(joint)
