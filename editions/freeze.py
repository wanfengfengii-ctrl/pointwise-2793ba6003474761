import json
from dataclasses import asdict

from contracts import Conflict, Unknown, identifier, transaction
from editions.composition import compose_slots
from editions.manifests import EditionManifest, ManifestSegment
from recordings.origins import SourceSpan


def initialize_editions(db):
    db.execute('''CREATE TABLE IF NOT EXISTS editions (
        edition_id TEXT PRIMARY KEY
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS edition_segments (
        edition_id TEXT NOT NULL REFERENCES editions(edition_id),
        slot INTEGER NOT NULL CHECK (slot >= 0),
        data BLOB NOT NULL,
        origin TEXT NOT NULL,
        PRIMARY KEY (edition_id, slot)
    )''')


def find_frozen_edition(db, edition_id):
    identifier(edition_id)
    header = db.execute(
        'SELECT edition_id FROM editions WHERE edition_id = ?', (edition_id,),
    ).fetchone()
    if header is None:
        return None
    rows = db.execute(
        '''SELECT slot, data, origin FROM edition_segments
           WHERE edition_id = ? ORDER BY slot''',
        (edition_id,),
    )
    segments = tuple(
        ManifestSegment(slot, data, SourceSpan.from_record(json.loads(origin)))
        for slot, data, origin in rows
    )
    return EditionManifest(edition_id, segments)


def get_frozen_edition(db, edition_id):
    manifest = find_frozen_edition(db, edition_id)
    if manifest is None:
        raise Unknown('unknown_edition')
    return manifest


def freeze_edition(db, edition_id, selections):
    manifest = compose_slots(db, edition_id, selections)
    with transaction(db, write=True):
        existing = find_frozen_edition(db, edition_id)
        if existing is not None:
            if existing != manifest:
                raise Conflict('edition_id_conflict')
            return existing
        db.execute('INSERT INTO editions (edition_id) VALUES (?)', (edition_id,))
        db.executemany(
            '''INSERT INTO edition_segments (edition_id, slot, data, origin)
               VALUES (?, ?, ?, ?)''',
            (
                (edition_id, part.slot, part.data, json.dumps(asdict(part.origin)))
                for part in manifest.segments
            ),
        )
    return manifest
