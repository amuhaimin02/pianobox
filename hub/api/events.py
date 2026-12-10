"""Stream changes to shared device state with bounded Gunicorn thread usage."""

import json
import time
from contextlib import closing
from threading import BoundedSemaphore, Lock

from flask import Response, abort

INTERVAL = 0.75
KEY_INTERVAL = 0.04
HEARTBEAT = 15
slots = BoundedSemaphore(2)


class Sample:
    """Share the latest engine observation among requests in this worker."""

    def __init__(self):
        self.lock = Lock()
        self.expires = 0
        self.value = None

    def get(self, read, interval):
        with self.lock:
            if time.monotonic() >= self.expires:
                self.value = read()
                self.expires = time.monotonic() + interval
            return self.value


def frame(event, data):
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def updates(connect, snapshot, revisions, keys=None, keys_visible=None, authorized=None):
    # Keep the connection open without holding a read transaction across yields.
    with closing(connect()) as db:
        version = revisions(db)
        current = snapshot(db)
        age = current.pop("engine_age", None)
        yield frame("status", current | {"revisions": version}
                    | ({"engine_age": age} if age is not None else {}))
        heartbeat = time.monotonic() + HEARTBEAT
        next_status = time.monotonic() + INTERVAL
        current_keys = []
        while True:
            show_keys = keys is not None and (keys_visible is None or keys_visible(current))
            time.sleep(KEY_INTERVAL if show_keys else INTERVAL)
            if show_keys:
                try:
                    active = keys()
                except (OSError, ValueError):
                    active = []
                # The browser is sent a full snapshot, so a missed event cannot
                # leave a key stuck on. An empty set also clears held keys when
                # the engine goes offline.
                if not isinstance(active, list):
                    active = []
                if active != current_keys:
                    current_keys = active
                    yield frame("keys", {"keys": active})
            elif current_keys:
                current_keys = []
                yield frame("keys", {"keys": []})
            now = time.monotonic()
            if now >= next_status:
                revision = revisions(db)
                status = snapshot(db)
                # The age always changes. Keep it out of the equality check so
                # an idle device does not stream a status every interval, but
                # attach the current age to any status that is actually sent.
                age = status.pop("engine_age", None)
                if status != current:
                    current = status
                    yield frame("status", status | ({"engine_age": age} if age is not None else {}))
                if revision != version:
                    scopes = [name for name in revision if revision[name] != version.get(name)]
                    version = revision
                    yield frame("changed", {"scopes": scopes, "revisions": revision})
                next_status = now + INTERVAL
            if now >= heartbeat:
                if authorized is not None and not authorized():
                    return
                heartbeat = now + HEARTBEAT
                yield frame("heartbeat", {})


def event_stream(connect, snapshot, revisions, keys=None, keys_visible=None, authorized=None):
    if not slots.acquire(blocking=False):
        abort(503, "Too many tabs are open. Close one and try again.")
    response = Response(updates(connect, snapshot, revisions, keys, keys_visible, authorized),
                        mimetype="text/event-stream")
    response.headers["X-Accel-Buffering"] = "no"
    released = False

    @response.call_on_close
    def release():
        nonlocal released
        if not released:
            released = True
            slots.release()
    return response
