from dataclasses import dataclass

from contracts import Conflict, identifier


@dataclass(frozen=True)
class CorrectionRequest:
    request_id: str
    book_id: str
    edition_id: str
    base_edition: str
    receipt: str | None

    def result(self):
        response = {
            'status': 'pending' if self.receipt is None else 'effective',
            'request_id': self.request_id,
            'book_id': self.book_id,
            'edition_id': self.edition_id,
        }
        if self.receipt is not None:
            response['receipt'] = self.receipt
        return response


def initialize_corrections(db):
    db.execute('''CREATE TABLE IF NOT EXISTS correction_requests (
        request_id TEXT PRIMARY KEY,
        book_id TEXT NOT NULL REFERENCES releases(book_id),
        edition_id TEXT NOT NULL,
        base_edition TEXT NOT NULL,
        receipt TEXT UNIQUE
    )''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS one_pending_correction
        ON correction_requests (book_id) WHERE receipt IS NULL''')


def get_correction_request(db, request_id):
    identifier(request_id)
    row = db.execute(
        '''SELECT book_id, edition_id, base_edition, receipt
           FROM correction_requests WHERE request_id = ?''',
        (request_id,),
    ).fetchone()
    return CorrectionRequest(request_id, *row) if row is not None else None


def bind_correction_request(db, request_id, book_id, edition_id, base_edition):
    already_pending = db.execute(
        'SELECT 1 FROM correction_requests WHERE book_id = ? AND receipt IS NULL',
        (book_id,),
    ).fetchone()
    if already_pending:
        raise Conflict('another_correction_pending')
    db.execute(
        '''INSERT INTO correction_requests (request_id, book_id, edition_id, base_edition)
           VALUES (?, ?, ?, ?)''',
        (request_id, book_id, edition_id, base_edition),
    )
    return CorrectionRequest(request_id, book_id, edition_id, base_edition, None)


def record_correction_result(db, request_id, receipt):
    db.execute(
        '''UPDATE correction_requests SET receipt = ?
           WHERE request_id = ? AND receipt IS NULL''',
        (receipt, request_id),
    )
    return get_correction_request(db, request_id)
