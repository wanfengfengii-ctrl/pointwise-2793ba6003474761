import json

from contracts import Conflict, Invalid, slot_number, transaction
from editions.auditions import read_audition
from editions.freeze import get_frozen_edition


def initialize_proofs(db):
    db.execute('''CREATE TABLE IF NOT EXISTS edition_proofs (
        edition_id TEXT PRIMARY KEY REFERENCES editions(edition_id),
        reviewed_slots TEXT NOT NULL
    )''')


def confirm_proof(db, edition_id, slots):
    if not isinstance(slots, (list, tuple)):
        raise Invalid('invalid_proof_slots')
    reviewed = sorted(slot_number(slot) for slot in slots)
    audition = read_audition(db, edition_id)
    if reviewed != [part.slot for part in audition]:
        raise Invalid('proof_must_cover_edition')
    with transaction(db, write=True):
        db.execute(
            '''INSERT INTO edition_proofs (edition_id, reviewed_slots) VALUES (?, ?)
               ON CONFLICT (edition_id) DO NOTHING''',
            (edition_id, json.dumps(reviewed)),
        )
    return {'edition_id': edition_id, 'slots': reviewed, 'status': 'approved'}


def get_approved_edition(db, edition_id):
    manifest = get_frozen_edition(db, edition_id)
    approved = db.execute(
        'SELECT 1 FROM edition_proofs WHERE edition_id = ?', (edition_id,),
    ).fetchone()
    if approved is None:
        raise Conflict('edition_not_approved')
    return manifest
