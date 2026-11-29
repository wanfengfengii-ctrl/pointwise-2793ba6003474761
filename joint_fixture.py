"""Sample requests and transport faults for the listening service."""
import argparse
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from http.client import RemoteDisconnected
from tempfile import TemporaryDirectory
from threading import Lock
from unittest.mock import patch
from urllib.parse import urlsplit

from publication import http


BOOK = "joint-example"
CORRECTION = {"book_id": BOOK, "edition_id": "joint-v2", "request_id": "joint-change"}


class OwnerUnavailable(sqlite3.OperationalError):
    sqlite_errorcode = sqlite3.SQLITE_BUSY


class GuardedSQLite:
    def __init__(self, obj, check):
        self._obj = obj
        self._check = check

    def _wrap(self, value):
        if isinstance(value, (sqlite3.Connection, sqlite3.Cursor)):
            return GuardedSQLite(value, self._check)
        return value

    def __getattr__(self, name):
        value = getattr(self._obj, name)
        if name in ("rollback", "close"):
            return value
        if isinstance(value, (sqlite3.Connection, sqlite3.Cursor)) or not callable(value):
            self._check()
            return self._wrap(value)

        def invoke(*args, **kwargs):
            self._check()
            return self._wrap(value(*args, **kwargs))

        return invoke

    def __iter__(self):
        return self

    def __next__(self):
        self._check()
        return next(self._obj)

    def __enter__(self):
        self._check()
        self._obj.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            try:
                self._check()
            except OwnerUnavailable:
                self._obj.rollback()
                raise
        return self._obj.__exit__(exc_type, exc, traceback)


class StoreFaults:
    def __init__(self):
        self._depth = {"delivery": 0, "handover": 0}
        self._drop = set()
        self._lock = Lock()

    @contextmanager
    def offline(self, owner):
        with self._lock:
            self._depth[owner] += 1
        try:
            yield
        finally:
            with self._lock:
                self._depth[owner] -= 1

    def _guard(self, owner, connection):
        def check():
            with self._lock:
                if self._depth[owner]:
                    raise OwnerUnavailable(f"{owner} unavailable")

        return GuardedSQLite(connection, check)

    def wrap(self, stores):
        return replace(stores, delivery=self._guard("delivery", stores.delivery),
                       handover=self._guard("handover", stores.handover))

    def drop_next_reply(self, method, path):
        with self._lock:
            self._drop.add((method, path))

    def check_reply(self, method, path):
        with self._lock:
            key = (method, path)
            if key in self._drop:
                self._drop.remove(key)
                raise ConnectionResetError("fixture dropped reply")


@contextmanager
def service(root, faults, checkpoint=None):
    open_unwrapped = http.open_stores
    handler_type = http.ListeningRequestHandler
    send_unwrapped = handler_type.send_response

    @contextmanager
    def open_guarded(data_dir):
        with open_unwrapped(data_dir) as stores:
            yield faults.wrap(stores)

    def send_guarded(handler, *args, **kwargs):
        faults.check_reply(handler.command, urlsplit(handler.path).path)
        return send_unwrapped(handler, *args, **kwargs)

    with http.running_server(root, checkpoint) as port:
        with patch.object(http, "open_stores", open_guarded), patch.object(
            handler_type, "send_response", send_guarded,
        ):
            yield port


def send(port, path, params, *, method="POST", expected=200):
    status, body = http.request_json(port, method, path, params)
    if status != expected:
        raise AssertionError((method, path, params, status, body, expected))
    return body


def claim(port, session, slot, request_id, *, expected=200):
    return send(port, "/claim", {"session_id": session, "slot": slot, "request_id": request_id},
                expected=expected)


def prepare_pair(port):
    sample_format = {"rate": 8000, "channels": 1, "sample_width": 1}
    for edition, source, data in (("joint-v1", "joint-first", "0102"),
                                  ("joint-v2", "joint-next", "0304")):
        send(port, "/intake", {"source_id": source, "data": data, "format": sample_format})
        spans = [{"slot": slot, "source_id": source, "start": index, "end": index + 1}
                 for index, slot in enumerate((0, 4))]
        send(port, "/proof", {"edition_id": edition, "slots": spans})
        send(port, "/approve", {"edition_id": edition, "slots": [0, 4]})
    send(port, "/publish", {"book_id": BOOK, "edition_id": "joint-v1"})
    for session in ("A", "B"):
        send(port, "/open", {"book_id": BOOK, "session_id": session})
    return {"A": claim(port, "A", 0, "a-0"), "B": claim(port, "B", 4, "b-4")}


def run_baseline(port, faults):
    original = prepare_pair(port)
    a = {"session_id": "A", "request_id": "seal-a"}
    b = {"session_id": "B", "request_id": "seal-b"}
    missing = [send(port, "/seal", payload, expected=202) for payload in (a, b)]
    assert [result["missing_slots"] for result in missing] == [[4], [0]]
    before = send(port, "/correct", CORRECTION, expected=202)
    assert before["status"] == "pending"
    with faults.offline("handover"):
        send(port, "/seal", a, expected=503)
        assert claim(port, "A", 0, "a-0") == original["A"]

    faults.drop_next_reply("POST", "/claim")
    try:
        claim(port, "A", 4, "a-late")
    except RemoteDisconnected:
        pass
    else:
        raise AssertionError("expected the first claim reply to be dropped")
    recovered = claim(port, "A", 4, "a-late")
    assert recovered["receipt"] == "segment:a-late"
    claim(port, "B", 0, "b-late")
    after = send(port, "/correct", CORRECTION)
    assert after["status"] == "effective"
    packet = send(port, "/seal", a)
    assert [line["data"] for line in packet["lines"]] == ["01", "02"]
    assert [line["receipt"] for line in packet["lines"]] == [original["A"]["receipt"], recovered["receipt"]]
    with faults.offline("delivery"):
        send(port, "/deliveries", {"session_id": "A"}, method="GET", expected=503)
        assert send(port, "/read", {"packet_id": packet["packet_id"]}, method="GET") == packet
    return {"original_receipts": original, "ordinary_missing": missing, "recovered_claim": recovered,
            "correction_before": before, "correction_after": after, "ordinary_packet": packet}


def joint_vote(port, joint_id, session_id, request_id, decision, *, expected=200):
    return send(port, "/joint-vote", {
        "joint_id": joint_id, "session_id": session_id,
        "request_id": request_id, "decision": decision,
    }, expected=expected)


def run_joint(port, faults):
    """Drive the joint example from complementary delivery to settled readback."""
    original = prepare_pair(port)
    registered = send(port, "/joint", {"joint_id": "J", "session_ids": ["A", "B"]})
    assert registered["status"] == "open"
    pending = send(port, "/joint-seal", {"joint_id": "J"}, expected=202)
    assert pending == {"status": "pending", "joint_id": "J"}
    joint_vote(port, "J", "A", "j-a", "agree")
    joint_vote(port, "J", "B", "j-b", "agree")
    packet = send(port, "/joint-seal", {"joint_id": "J"})
    assert packet["status"] == "sealed" and packet["packet_id"] == "joint:J"
    assert [line["slot"] for line in packet["lines"]] == [0, 4]
    assert [line["session_id"] for line in packet["lines"]] == ["A", "B"]
    assert [line["data"] for line in packet["lines"]] == ["01", "02"]
    assert [line["receipt"] for line in packet["lines"]] == [
        original["A"]["receipt"], original["B"]["receipt"]]
    correction = send(port, "/correct", CORRECTION)
    assert correction["status"] == "effective"
    reread = send(port, "/read", {"packet_id": packet["packet_id"]}, method="GET")
    assert reread == packet
    reregistered = send(port, "/joint", {"joint_id": "J", "session_ids": ["B", "A"]})
    assert reregistered["joint_id"] == "J" and reregistered["session_ids"] == ["A", "B"]
    return {"registered": registered, "joint_packet": packet, "correction": correction,
            "reread": reread}


def run_joint_withdrawal(port, faults):
    """Withdraw with delivery still owning the decision while handover is down."""
    prepare_pair(port)
    send(port, "/joint", {"joint_id": "W", "session_ids": ["A", "B"]})
    joint_vote(port, "W", "A", "w-a", "agree")
    joint_vote(port, "W", "B", "w-b", "agree")
    with faults.offline("handover"):
        withdrawn = joint_vote(port, "W", "A", "w-drop", "withdraw")
    assert withdrawn["status"] == "withdrawn"
    late = send(port, "/joint-seal", {"joint_id": "W"}, expected=409)
    assert late == {"error": "joint_withdrawn", "joint_id": "W"}
    refill = claim(port, "A", 4, "w-refill")
    assert refill["receipt"] == "segment:w-refill"
    return {"withdrawn": withdrawn, "late_seal": late, "refill": refill}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo")
    serve = commands.add_parser("serve")
    serve.add_argument("host")
    serve.add_argument("port", type=int)
    args = parser.parse_args()
    if args.command == "serve" and args.host != http.LOOPBACK:
        parser.error(f"host must be {http.LOOPBACK}")
    if args.command == "demo":
        faults = StoreFaults()
        results = {}
        for name, runner in (("baseline", run_baseline), ("joint", run_joint),
                             ("withdrawal", run_joint_withdrawal)):
            with TemporaryDirectory(prefix=f"listening-{name}-") as root:
                with service(root, faults) as port:
                    results[name] = runner(port, faults)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        with TemporaryDirectory(prefix="listening-joint-") as root:
            with http.ListeningServer(root, args.port) as server:
                print(f"Listening on {http.LOOPBACK}:{server.server_port}", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    return


if __name__ == "__main__":
    main()
