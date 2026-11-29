import argparse
import http.client
import json
import sqlite3
import threading
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass, is_dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit

from contracts import BusinessError, InterruptedRequest, Invalid, Unknown
from delivery.fulfillments import initialize_deliveries, list_deliveries
from delivery.joints import initialize_joint_delivery
from delivery.receipts import initialize_claims
from delivery.segments import claim_segment, get_claim_status
from delivery.sessions import get_session, initialize_sessions, open_session
from editions.auditions import read_audition
from editions.composition import SlotSelection
from editions.freeze import freeze_edition, get_frozen_edition, initialize_editions
from editions.proofing import confirm_proof, initialize_proofs
from handover.joint import (
    cast_vote, initialize_joints, register_joint, request_seal, settle_delivery, view_joint,
)
from handover.queries import read_packet
from handover.sealing import seal_session
from handover.snapshots import initialize_packets
from publication.catalog import get_confirmed_release, initialize_catalog
from publication.corrections import submit_correction
from publication.launch import publish_initial
from publication.requests import get_correction_request, initialize_corrections
from recordings.intake import initialize_sources, register_source
from recordings.queries import get_source
from recordings.samples import SampleFormat


LOOPBACK = '127.0.0.1'
MAX_BODY = 2 * 1024 * 1024
SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'sample.json'


@dataclass(frozen=True)
class Stores:
    archive: sqlite3.Connection
    publication: sqlite3.Connection
    delivery: sqlite3.Connection
    handover: sqlite3.Connection


@contextmanager
def open_stores(root):
    with ExitStack() as stack:
        connections = []
        for owner in ('archive', 'publication', 'delivery', 'handover'):
            connection = stack.enter_context(closing(sqlite3.connect(
                Path(root) / f'{owner}.sqlite3', timeout=10,
            )))
            connection.execute('PRAGMA foreign_keys = ON')
            connections.append(connection)
        yield Stores(*connections)


def initialize_stores(root):
    Path(root).mkdir(parents=True, exist_ok=True)
    with open_stores(root) as stores:
        initialize_sources(stores.archive)
        initialize_editions(stores.archive)
        initialize_proofs(stores.archive)
        initialize_catalog(stores.publication)
        initialize_corrections(stores.publication)
        initialize_sessions(stores.delivery)
        initialize_deliveries(stores.delivery)
        initialize_claims(stores.delivery)
        initialize_packets(stores.handover)
        initialize_joints(stores.handover)
        initialize_joint_delivery(stores.delivery)


def fields(value, *names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise Invalid('invalid_fields')
    return tuple(value[name] for name in names)


def json_value(value):
    if isinstance(value, bytes):
        return value.hex()
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f'Unsupported JSON value {type(value).__name__}')


def intake(archive, params, *, preserve_existing=False):
    source_id, raw, format_data = fields(params, 'source_id', 'data', 'format')
    rate, channels, width = fields(format_data, 'rate', 'channels', 'sample_width')
    if not isinstance(raw, str):
        raise Invalid('invalid_sample_bytes')
    try:
        data = bytes.fromhex(raw)
    except ValueError as error:
        raise Invalid('invalid_sample_bytes') from error
    return register_source(
        archive, source_id, data, SampleFormat(rate, channels, width),
        preserve_existing=preserve_existing,
    )


def source_view(archive, source_id):
    source = get_source(archive, source_id)
    return {**asdict(source), 'sample_range': source.sample_range}


def proof(archive, params):
    edition_id, slots = fields(params, 'edition_id', 'slots')
    if not isinstance(slots, list):
        raise Invalid('invalid_slots')
    selections = [
        SlotSelection(*fields(item, 'slot', 'source_id', 'start', 'end'))
        for item in slots
    ]
    return freeze_edition(archive, edition_id, selections)


def audition(archive, params):
    edition_id, raw_slot = fields(params, 'edition_id', 'slot')
    try:
        slot = int(raw_slot)
    except ValueError as error:
        raise Invalid('invalid_slot') from error
    return read_audition(archive, edition_id, slot)[0]


def correction_view(publication, request_id):
    request = get_correction_request(publication, request_id)
    if request is None:
        raise Unknown('unknown_correction')
    return request.result()


def deliveries_view(delivery, session_id):
    get_session(delivery, session_id)
    return {'session_id': session_id, 'deliveries': list_deliveries(delivery, session_id)}


def joint_view(handover, delivery, joint_id):
    return view_joint(handover, delivery, joint_id)


def reconcile_joints(handover, delivery):
    """Apply any packet the handover role already reported sealed."""
    try:
        settle_delivery(handover, delivery)
    except sqlite3.OperationalError:
        # The handover role is unreachable; its packets settle when it returns.
        pass


def dispatch(stores, method, path, params, checkpoint):
    archive = stores.archive
    publication = stores.publication
    delivery = stores.delivery
    handover = stores.handover

    def reconcile():
        reconcile_joints(handover, delivery)

    routes = {
        ('POST', '/intake'): lambda: intake(archive, params),
        ('GET', '/source'): lambda: source_view(archive, *fields(params, 'source_id')),
        ('POST', '/proof'): lambda: proof(archive, params),
        ('GET', '/edition'): lambda: get_frozen_edition(archive, *fields(params, 'edition_id')),
        ('GET', '/audition'): lambda: audition(archive, params),
        ('POST', '/approve'): lambda: confirm_proof(archive, *fields(params, 'edition_id', 'slots')),
        ('POST', '/publish'): lambda: publish_initial(
            publication, archive, *fields(params, 'book_id', 'edition_id'),
        ),
        ('GET', '/current'): lambda: {
            'release': get_confirmed_release(publication, *fields(params, 'book_id')),
        },
        ('POST', '/correct'): lambda: submit_correction(
            publication, archive, delivery, *fields(params, 'book_id', 'edition_id', 'request_id'),
            checkpoint=checkpoint, reconcile=reconcile,
        ),
        ('GET', '/correction'): lambda: correction_view(publication, *fields(params, 'request_id')),
        ('POST', '/open'): lambda: open_session(
            delivery, publication, archive, *fields(params, 'book_id', 'session_id'),
        ),
        ('POST', '/claim'): lambda: claim_segment(
            delivery, archive, *fields(params, 'session_id', 'slot', 'request_id'),
            checkpoint=checkpoint, reconcile=reconcile,
        ),
        ('GET', '/claim-status'): lambda: get_claim_status(delivery, *fields(params, 'request_id')),
        ('GET', '/deliveries'): lambda: deliveries_view(delivery, *fields(params, 'session_id')),
        ('POST', '/joint'): lambda: register_joint(
            handover, delivery, *fields(params, 'joint_id', 'session_ids'),
        ),
        ('POST', '/joint-vote'): lambda: cast_vote(
            handover, delivery,
            *fields(params, 'joint_id', 'session_id', 'request_id', 'decision'),
        ),
        ('POST', '/joint-seal'): lambda: request_seal(
            handover, delivery, *fields(params, 'joint_id'),
        ),
        ('GET', '/joint'): lambda: joint_view(handover, delivery, *fields(params, 'joint_id')),
        ('POST', '/seal'): lambda: seal_session(
            handover, delivery, *fields(params, 'session_id', 'request_id'), reconcile=reconcile,
        ),
        ('GET', '/read'): lambda: read_packet(handover, *fields(params, 'packet_id')),
    }
    action = routes.get((method, path))
    if action is None:
        raise Unknown('unknown_endpoint')
    result = action()
    if isinstance(result, dict) and result.get('status') in ('pending', 'missing'):
        return 202, result
    return 200, result


class ListeningRequestHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, format, *args):
        # Normal API calls need no access log on the local cabinet service.
        return

    def do_GET(self):
        self.handle_json()

    def do_POST(self):
        self.handle_json()

    def inputs(self, parts):
        if self.command == 'GET':
            try:
                parsed = parse_qs(parts.query, keep_blank_values=True, max_num_fields=16)
            except ValueError as error:
                raise Invalid('invalid_query') from error
            if any(len(values) != 1 for values in parsed.values()):
                raise Invalid('invalid_query')
            return {key: values[0] for key, values in parsed.items()}
        length = self.headers.get('Content-Length', '')
        if parts.query or not length.isascii() or not length.isdecimal() or len(length) > 8:
            raise Invalid('invalid_request_body')
        size = int(length)
        if not 0 < size <= MAX_BODY:
            raise Invalid('invalid_request_body')
        try:
            value = json.loads(self.rfile.read(size).decode('utf-8'))
        except (ValueError, RecursionError) as error:
            raise Invalid('invalid_json') from error
        if not isinstance(value, dict):
            raise Invalid('invalid_request_body')
        return value

    def handle_json(self):
        try:
            try:
                parts = urlsplit(self.path)
            except ValueError as error:
                raise Invalid('invalid_path') from error
            params = self.inputs(parts)
            checkpoint = self.server.checkpoint
            request_id = params.get('request_id') if self.command == 'POST' else None
            observe = checkpoint is not None and isinstance(request_id, str)
            operation = parts.path.removeprefix('/')
            if observe:
                checkpoint(f'{operation}_before_dispatch', request_id)
            with open_stores(self.server.root) as stores:
                status, result = dispatch(stores, self.command, parts.path, params, checkpoint)
            if observe:
                checkpoint(f'{operation}_before_reply', request_id)
        except InterruptedRequest:
            self.close_connection = True
            return
        except BusinessError as error:
            status, result = error.status, {'error': str(error), **error.details}
        except sqlite3.OperationalError as error:
            if (error.sqlite_errorcode & 255) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            status, result = 503, {'error': 'storage_busy'}
        payload = json.dumps(result, ensure_ascii=False, default=json_value).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


class ListeningServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, root, port, checkpoint=None):
        initialize_stores(root)
        self.root = Path(root)
        self.checkpoint = checkpoint
        super().__init__((LOOPBACK, port), ListeningRequestHandler)


@contextmanager
def running_server(root, checkpoint=None):
    with ListeningServer(root, 0, checkpoint) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def request_json(port, method, path, params=None):
    body, headers = None, {}
    if method == 'GET' and params:
        path = f'{path}?{urlencode(params)}'
    elif params is not None:
        body = json.dumps(params, ensure_ascii=False).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
    with closing(http.client.HTTPConnection(LOOPBACK, port, timeout=10)) as connection:
        connection.request(method, path, body=body, headers=headers)
        with connection.getresponse() as response:
            return response.status, json.load(response)


def load_sample():
    return json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))


def import_sample_sources(root):
    initialize_stores(root)
    with open_stores(root) as stores:
        return [intake(stores.archive, row, preserve_existing=True) for row in load_sample()['sources']]


def demo():
    example = load_sample()
    old, new = example['editions']
    book = example['book_id']
    with TemporaryDirectory(prefix='listening-demo-') as root:
        import_sample_sources(root)
        with running_server(root) as port:
            def call(path, params, method='POST'):
                status, value = request_json(port, method, path, params)
                if status != 200:
                    raise RuntimeError(f'{method} {path}: {status} {value}')
                return value

            for edition in (old, new):
                manifest = call('/proof', edition)
                positions = [part['slot'] for part in manifest['segments']]
                for slot in positions:
                    heard = call('/audition', {'edition_id': edition['edition_id'], 'slot': slot}, 'GET')
                    if heard['slot'] != slot:
                        raise RuntimeError('试听段位与固定版不一致')
                call('/approve', {'edition_id': edition['edition_id'], 'slots': positions})
            call('/publish', {'book_id': book, 'edition_id': old['edition_id']})
            packets = []
            for session_id, edition_id, expected, source_id in (
                ('morning', old['edition_id'], ['01', '02', '03'], 'first-interview'),
                ('afternoon', new['edition_id'], ['04', '02', '05'], 'corrected-interview'),
            ):
                session = call('/open', {'book_id': book, 'session_id': session_id})
                if session['edition_id'] != edition_id:
                    raise RuntimeError('会话未采用预期发行版')
                original = {}
                for slot in (2, 0, 1):
                    params = {'session_id': session_id, 'slot': slot, 'request_id': f'{session_id}-{slot}'}
                    original[slot] = call('/claim', params)
                replay = call('/claim', {'session_id': session_id, 'slot': 2, 'request_id': f'{session_id}-2'})
                if replay != original[2]:
                    raise RuntimeError('复领改变原执')
                if session_id == 'morning':
                    correction = call('/correct', {
                        'book_id': book, 'edition_id': new['edition_id'], 'request_id': 'correction-1',
                    })
                    if correction['status'] != 'effective':
                        raise RuntimeError('领齐后勘误未生效')
                packet = call('/seal', {'session_id': session_id, 'request_id': f'seal-{session_id}'})
                if [line['data'] for line in packet['lines']] != expected:
                    raise RuntimeError('结件段字节有误')
                for slot, line in enumerate(packet['lines']):
                    if (line['slot'], line['edition_id'], line['origin']['source_id']) != (slot, edition_id, source_id):
                        raise RuntimeError('结件段位或出处有误')
                    if line['receipt'] != original[slot]['receipt']:
                        raise RuntimeError('结件原执有误')
                packets.append(packet)
            old_read = call('/read', {'packet_id': packets[0]['packet_id']}, 'GET')
            if old_read != packets[0]:
                raise RuntimeError('旧件无法按号读回')
        print(json.dumps({'book_id': book, 'packets': packets}, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description='溪桥口述史馆听册服务')
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('init', 'import-sample', 'serve'):
        item = commands.add_parser(command)
        item.add_argument('data_dir', type=Path)
        if command == 'serve':
            item.add_argument('--port', type=int, default=8031)
    commands.add_parser('demo')
    args = parser.parse_args(argv)
    if args.command == 'init':
        initialize_stores(args.data_dir)
    elif args.command == 'import-sample':
        print(json.dumps(import_sample_sources(args.data_dir), ensure_ascii=False))
    elif args.command == 'demo':
        demo()
    else:
        if not 0 <= args.port <= 65535:
            parser.error('port must be between 0 and 65535')
        with ListeningServer(args.data_dir, args.port) as server:
            print(f'Listening on {LOOPBACK}:{server.server_port}', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return


if __name__ == '__main__':
    main()
