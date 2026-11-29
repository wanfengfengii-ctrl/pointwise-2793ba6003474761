from dataclasses import asdict

from contracts import Conflict, Invalid, Unknown, slot_number, transaction
from delivery.fulfillments import get_delivery, record_delivery
from delivery.joints import held_by_joint, settled_in_edition
from delivery.receipts import attach_claim_receipt, bind_claim_request, get_claim_request
from delivery.sessions import get_session
from editions.freeze import get_frozen_edition
from editions.manifests import get_manifest_slot


def pending_result(request):
    return {
        'status': 'pending', 'request_id': request.request_id,
        'session_id': request.session_id, 'slot': request.slot,
    }


def delivered_result(delivered):
    return {'status': 'delivered', **asdict(delivered)}


def get_claim_status(db, request_id):
    with transaction(db):
        request = get_claim_request(db, request_id)
        if request is None:
            raise Unknown('unknown_claim')
        if request.receipt is None:
            return pending_result(request)
        return delivered_result(get_delivery(db, request.session_id, request.slot))


def claim_segment(delivery, archive, session_id, slot, request_id, *, checkpoint=None,
                  reconcile=None):
    slot_number(slot)
    if reconcile is not None:
        reconcile()
    with transaction(delivery, write=True):
        previous = get_claim_request(delivery, request_id)
        if previous is not None and (previous.session_id, previous.slot) != (session_id, slot):
            raise Conflict('claim_request_conflict')
        session = get_session(delivery, session_id)
        if slot not in session.slots:
            raise Invalid('slot_not_in_session')
        request = bind_claim_request(delivery, request_id, session_id, slot)
        delivered = get_delivery(delivery, session_id, slot)
        if delivered is not None:
            if request.receipt is None:
                attach_claim_receipt(delivery, request_id, delivered)
            return delivered_result(delivered)
        settled = settled_in_edition(delivery, session_id, session.edition_id)
        if settled is not None:
            raise Conflict('joint_settled', joint_id=settled)
        held = held_by_joint(delivery, session_id, slot)

    if held is not None:
        # A first claim over a slot the joint partner already holds breaks the
        # complement; while the joint is preserved the request stays unfulfilled.
        if checkpoint is not None and checkpoint('claim_bound', request_id) is False:
            return get_claim_status(delivery, request_id)
        return pending_result(request)

    if checkpoint is not None and checkpoint('claim_bound', request_id) is False:
        return get_claim_status(delivery, request_id)

    with transaction(delivery, write=True):
        delivered = get_delivery(delivery, session_id, slot)
        if delivered is None:
            session = get_session(delivery, session_id)
            edition = get_frozen_edition(archive, session.edition_id)
            part = get_manifest_slot(edition, slot)
            delivered = record_delivery(delivery, session_id, edition.edition_id, part, request_id)
        attach_claim_receipt(delivery, request_id, delivered)
    return delivered_result(delivered)
