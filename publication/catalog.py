from dataclasses import dataclass

from contracts import identifier


@dataclass(frozen=True)
class ConfirmedRelease:
    book_id: str
    edition_id: str
    receipt: str
    initial_edition_id: str
    initial_receipt: str


def initialize_catalog(db):
    db.execute('''CREATE TABLE IF NOT EXISTS releases (
        book_id TEXT PRIMARY KEY,
        edition_id TEXT NOT NULL,
        receipt TEXT NOT NULL,
        initial_edition_id TEXT NOT NULL,
        initial_receipt TEXT NOT NULL
    )''')


def get_confirmed_release(db, book_id):
    identifier(book_id)
    row = db.execute(
        '''SELECT edition_id, receipt, initial_edition_id, initial_receipt
           FROM releases WHERE book_id = ?''',
        (book_id,),
    ).fetchone()
    return ConfirmedRelease(book_id, *row) if row is not None else None


def store_confirmed_release(db, book_id, edition_id, receipt, *, initial=False):
    if initial:
        db.execute(
            '''INSERT INTO releases
               (book_id, edition_id, receipt, initial_edition_id, initial_receipt)
               VALUES (?, ?, ?, ?, ?)''',
            (book_id, edition_id, receipt, edition_id, receipt),
        )
    else:
        db.execute(
            'UPDATE releases SET edition_id = ?, receipt = ? WHERE book_id = ?',
            (edition_id, receipt, book_id),
        )
