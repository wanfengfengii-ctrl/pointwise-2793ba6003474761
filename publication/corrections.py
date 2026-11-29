from contracts import Conflict, Invalid, Unknown, identifier, transaction
from delivery.cutover import inspect_release_delivery
from editions.freeze import get_frozen_edition
from editions.manifests import manifest_slots
from editions.proofing import get_approved_edition
from publication.catalog import get_confirmed_release, store_confirmed_release
from publication.requests import (
    bind_correction_request, get_correction_request, record_correction_result,
)


def register_request(publication, archive, book_id, edition_id, request_id):
    with transaction(publication, write=True):
        request = get_correction_request(publication, request_id)
        if request is not None:
            if (request.book_id, request.edition_id) != (book_id, edition_id):
                raise Conflict('correction_request_conflict')
            return request
        current = get_confirmed_release(publication, book_id)
        if current is None:
            raise Unknown('book_not_published')
        candidate = get_approved_edition(archive, edition_id)
        original = get_frozen_edition(archive, current.edition_id)
        if manifest_slots(candidate) != manifest_slots(original):
            raise Invalid('correction_slots_differ')
        return bind_correction_request(
            publication, request_id, book_id, edition_id, current.edition_id,
        )


def submit_correction(publication, archive, delivery, book_id, edition_id, request_id,
                      *, checkpoint=None, reconcile=None):
    identifier(book_id)
    identifier(edition_id)
    request = register_request(publication, archive, book_id, edition_id, request_id)
    if request.receipt is not None:
        return request.result()

    if reconcile is not None:
        reconcile()
    coverage = inspect_release_delivery(delivery, book_id, request.base_edition)
    incomplete = any(item.missing_slots for item in coverage)
    if checkpoint is not None and checkpoint('correction_inspected', request_id) is False:
        incomplete = True

    with transaction(publication, write=True):
        request = get_correction_request(publication, request_id)
        if request.receipt is not None or incomplete:
            return request.result()
        receipt = f'correction:{request_id}'
        store_confirmed_release(publication, book_id, edition_id, receipt)
        confirmed = record_correction_result(publication, request_id, receipt)
        if checkpoint is not None:
            checkpoint('correction_before_commit', request_id)
    return confirmed.result()
