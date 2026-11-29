import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from contracts import InterruptedRequest
from publication.http import request_json, running_server


BOOK = 'river'
FORMAT = {'rate': 8000, 'channels': 1, 'sample_width': 1}


class Once:
    def __init__(self, phase, target, *, interrupt=True):
        self.phase = phase
        self.target = target
        self.interrupt = interrupt
        self.hit = False
        self.lock = Lock()

    def __call__(self, phase, request_id):
        if (phase, request_id) != (self.phase, self.target):
            return None
        with self.lock:
            if self.hit:
                return None
            self.hit = True
        if self.interrupt:
            raise InterruptedRequest()
        return False


def selection(slot, source_id, start, end):
    return {'slot': slot, 'source_id': source_id, 'start': start, 'end': end}


def claim_input(session_id, slot, request_id):
    return {'session_id': session_id, 'slot': slot, 'request_id': request_id}


def correction_input(edition='v2', request_id='change'):
    return {'book_id': BOOK, 'edition_id': edition, 'request_id': request_id}


def scenario(case_id, input_value, expected, actual, downstream_expected, downstream_actual,
             paths, oracle):
    record = {
        'case_id': case_id, 'input': input_value, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': paths, 'oracle': oracle,
    }
    print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False, separators=(',', ':')))


class ServiceCase(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='listening-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    @contextmanager
    def service(self, checkpoint=None):
        with running_server(self.root, checkpoint) as self.port:
            yield self.port

    def send(self, method, path, data, status=200):
        actual_status, value = request_json(self.port, method, path, data)
        self.assertEqual(actual_status, status, (method, path, data, value))
        return value

    def get(self, path, data, status=200):
        return self.send('GET', path, data, status)

    def post(self, path, data, status=200):
        return self.send('POST', path, data, status)

    def intake(self, source_id, data, sample_format=FORMAT, status=200):
        return self.post('/intake', {
            'source_id': source_id, 'data': data, 'format': sample_format,
        }, status)

    def freeze(self, edition_id, selections, status=200):
        return self.post('/proof', {'edition_id': edition_id, 'slots': selections}, status)

    def approve(self, edition_id, slots, status=200):
        return self.post('/approve', {'edition_id': edition_id, 'slots': slots}, status)

    def publish(self, edition_id='v1', status=200):
        return self.post('/publish', {'book_id': BOOK, 'edition_id': edition_id}, status)

    def prepare(self, *, publish=True):
        for edition, source, raw in (('v1', 'old-tape', '010203'), ('v2', 'new-tape', '040205')):
            self.intake(source, raw)
            self.freeze(edition, [selection(slot, source, slot, slot + 1) for slot in (2, 0, 1)])
            self.approve(edition, [0, 1, 2])
        if publish:
            return self.publish()
        return None

    def open_session(self, session_id='visitor', status=200):
        return self.post('/open', {'session_id': session_id, 'book_id': BOOK}, status)

    def claim(self, session_id, slot, request_id, status=200):
        return self.post('/claim', claim_input(session_id, slot, request_id), status)

    def claims(self, session_id):
        return self.get('/deliveries', {'session_id': session_id})['deliveries']

    def collect(self, session_id):
        return {slot: self.claim(session_id, slot, f'{session_id}-{slot}') for slot in (2, 0, 1)}

    def seal(self, session_id, request_id, status=200):
        return self.post('/seal', {'session_id': session_id, 'request_id': request_id}, status)

    def current(self):
        return self.get('/current', {'book_id': BOOK})['release']
