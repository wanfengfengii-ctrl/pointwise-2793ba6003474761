import json
from dataclasses import dataclass

from contracts import Conflict, Unknown, identifier, transaction
from editions.freeze import get_frozen_edition
from editions.manifests import manifest_slots
from publication.catalog import get_confirmed_release


@dataclass(frozen=True)
class ListeningSession:
    session_id: str
    book_id: str
    edition_id: str
    slots: tuple[int, ...]


def initialize_sessions(db):
    db.execute('''CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        book_id TEXT NOT NULL,
        edition_id TEXT NOT NULL,
        slots TEXT NOT NULL
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS sessions_by_release
        ON sessions (book_id, edition_id, session_id)''')


def find_session(db, session_id):
    identifier(session_id)
    row = db.execute(
        'SELECT book_id, edition_id, slots FROM sessions WHERE session_id = ?',
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    book_id, edition_id, slots = row
    return ListeningSession(session_id, book_id, edition_id, tuple(json.loads(slots)))


def get_session(db, session_id):
    session = find_session(db, session_id)
    if session is None:
        raise Unknown('unknown_session')
    return session


def open_session(delivery, publication, archive, book_id, session_id):
    identifier(book_id)
    with transaction(delivery, write=True):
        session = find_session(delivery, session_id)
        if session is not None:
            if session.book_id != book_id:
                raise Conflict('session_id_conflict')
            return session
        current = get_confirmed_release(publication, book_id)
        if current is None:
            raise Unknown('book_not_published')
        edition = get_frozen_edition(archive, current.edition_id)
        slots = manifest_slots(edition)
        delivery.execute(
            'INSERT INTO sessions (session_id, book_id, edition_id, slots) VALUES (?, ?, ?, ?)',
            (session_id, book_id, current.edition_id, json.dumps(slots)),
        )
        return ListeningSession(session_id, book_id, current.edition_id, slots)


def list_release_sessions(db, book_id, edition_id):
    rows = db.execute(
        '''SELECT session_id, slots FROM sessions
           WHERE book_id = ? AND edition_id = ? ORDER BY session_id''',
        (book_id, edition_id),
    )
    return tuple(
        ListeningSession(session_id, book_id, edition_id, tuple(json.loads(slots)))
        for session_id, slots in rows
    )
