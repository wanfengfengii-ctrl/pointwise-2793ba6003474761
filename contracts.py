from contextlib import contextmanager


MAX_SQL_INTEGER = (1 << 63) - 1


class BusinessError(Exception):
    def __init__(self, message='business_error', **details):
        super().__init__(message)
        self.details = details


class Invalid(BusinessError):
    status = 400


class Unknown(BusinessError):
    status = 404


class Conflict(BusinessError):
    status = 409


class InterruptedRequest(Exception):
    """Close the in-process HTTP connection at a configured checkpoint."""


def identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise Invalid('invalid_identifier')
    if not value.isprintable():
        raise Invalid('invalid_identifier')
    return value


def slot_number(value):
    if type(value) is not int or not 0 <= value <= MAX_SQL_INTEGER:
        raise Invalid('invalid_slot')
    return value


@contextmanager
def transaction(db, *, write=False):
    with db:
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield
