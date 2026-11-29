from contracts import Conflict, identifier, transaction
from editions.proofing import get_approved_edition
from publication.catalog import get_confirmed_release, store_confirmed_release


def publish_initial(publication, archive, book_id, edition_id):
    identifier(book_id)
    identifier(edition_id)
    with transaction(publication, write=True):
        current = get_confirmed_release(publication, book_id)
        if current is None:
            get_approved_edition(archive, edition_id)
            receipt = f'issue:{book_id}'
            store_confirmed_release(publication, book_id, edition_id, receipt, initial=True)
        else:
            if current.initial_edition_id != edition_id:
                raise Conflict('book_already_published')
            receipt = current.initial_receipt
    return {'book_id': book_id, 'edition_id': edition_id, 'receipt': receipt}
