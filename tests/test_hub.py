"""Regression checks for the Hub, imports, selections, and presets."""

import base64
import io
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import tarfile
import tempfile
import time
import types
import unittest
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, call, patch

from api import app, auth, events
from runtime import (actions, audio_sleep, bluetooth, control_service, controls, general,
                     engine_service, jobs, library, metronome, performance, pitch, power,
                     recordings, recordings_settings, setup, state, tracking, tracks,
                     velocity, volumes, worker)
import wsgi


def sample():
    output = io.BytesIO()
    with wave.open(output, "wb") as file:
        file.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        file.writeframes(b"".join(struct.pack("<h", round(10000 * math.sin(2 * math.pi * 220 * i / 48000)))
                                  for i in range(144000)))
    return output.getvalue()


def package(entries=None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in (entries or {"tone.sfz": "<region> sample=media/tone.wav key=60",
                                          "media/tone.wav": sample()}).items():
            archive.writestr(name, content)
    return output.getvalue()


def two_instrument_package():
    return package({
        "a.sfz": "<region> sample=media/tone.wav key=60",
        "b.sfz": "<region> sample=media/tone.wav key=60",
        "media/tone.wav": sample(),
    })


def tar_package(compression=""):
    output = io.BytesIO()
    mode = f"w:{compression}" if compression else "w"
    with tarfile.open(fileobj=output, mode=mode) as archive:
        for name, content in ({"tone.sfz": "<region> sample=media/tone.wav key=60",
                               "media/tone.wav": sample()}).items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue()


class FakeDownload(io.BytesIO):
    def __init__(self, data, url="", headers=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))} | (headers or {})
        self.url = url

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class HubTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        paths = {"STATE": root, "WORK": root / "private/jobs", "LIBRARIES": root / "libraries",
                 "TRACKS": root / "tracks", "DB": root / "private/hub.db",
                 "RECORDINGS": root / "recordings", "EXPORTS": root / "private/exports",
                 "SNAPSHOT": root / "shared/engine.json", "RUNTIME": root / "run",
                 "PIN_FILE": root / "pin"}
        for name in ("LIBRARIES", "TRACKS", "RUNTIME"):
            paths[name].mkdir()
        paths["SNAPSHOT"].parent.mkdir()
        for module in (state, app, worker, auth):
            context = patch.multiple(module, **{key: value for key, value in paths.items() if hasattr(module, key)})
            context.start()
            self.addCleanup(context.stop)
        state.initialize()
        auth.reset_attempts()
        metronome.reset_taps()
        engine_service.OUTPUTS.update(at=0.0, value=None)
        self.client = app.create_app().test_client()

    def initialize_upload(self, data, name="Grand.zip"):
        response = self.client.post("/uploads", json={"name": name, "size": len(data)})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        return response.json

    def chunk(self, token, offset, data):
        return self.client.put(f"/uploads/{token}", data=data,
                               headers={"Upload-Offset": str(offset)})

    def import_file(self, data, name="Grand.zip", *, split=None):
        job = self.initialize_upload(data, name)
        token = job["id"]
        if split:
            self.assertEqual(self.chunk(token, 0, data[:split]).status_code, 200)
        self.assertEqual(self.chunk(token, split or 0, data[split or 0:]).status_code, 200)
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        worker.import_library(job)
        return token

    def import_track(self, data=b"audio", name="Song.mp3", info=None):
        response = self.client.post("/uploads", json={
            "name": name, "size": len(data), "kind": "track",
        })
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        token = response.json["id"]
        self.assertEqual(self.chunk(token, 0, data).status_code, 200)
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        with patch.object(worker, "track_info",
                          return_value=info or {"duration": 12.5, "extension": "wav"}):
            worker.import_track(job)
        with state.database() as db:
            return db.execute("SELECT * FROM tracks WHERE id=?", (token,)).fetchone()

    def write_recording(self, token="a" * 32, events=None, created=1_700_000_000, auto_record=False):
        meta = {"rate": 48000, "bpm": 120, "beats": 4, "created": created,
                "auto_record": auto_record,
                "selection": {"kind": "instrument", "id": 1}}
        recordings.write_file(state.RECORDINGS / f"{token}.json", meta,
                              events or [[0.0, 0x90, 60, 100], [0.5, 0x80, 60, 0]])
        return token

    def add_instrument(self, token, path, name):
        response = self.client.post("/instruments", json={
            "library": token, "path": path, "name": name,
        })
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        with state.database() as db:
            return db.execute("SELECT * FROM instruments WHERE id=?", (response.json["id"],)).fetchone()

    def clear_selection(self):
        with patch.object(app, "engine", return_value={"ok": True}):
            response = self.client.post("/play", json={"kind": "", "id": 0})
        self.assertEqual(response.status_code, 200)

    def control_payload(self, hotkey=None, actions=None, pedal_functions=None):
        values = controls.default_controls()
        if hotkey is not None:
            values["hotkey"] = hotkey
        values["actions"].update(actions or {})
        if pedal_functions is not None:
            values["pedal_functions"] = pedal_functions
        return values

    def set_pin(self, value="1234"):
        auth.PIN_FILE.write_text(value + "\n")
        auth.reset_attempts()

    def session_token(self, response):
        return response.headers["Set-Cookie"].split(auth.COOKIE + "=", 1)[1].split(";", 1)[0]

    def test_hub_without_pin_has_no_authentication(self):
        self.assertEqual(self.client.get("/status").status_code, 200)
        self.assertEqual(self.client.get("/health").json, {"ok": True})
        self.assertEqual(self.client.get("/auth/status").json,
                         {"required": False, "authenticated": True})
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 400)
        self.assertEqual(self.client.post("/auth/logout").status_code, 200)
        self.assertEqual(self.client.get("/login").status_code, 404)
        self.assertEqual(state.DB.stat().st_mode & 0o777, 0o600)

    def test_hub_pin_guards_api_and_creates_session(self):
        self.set_pin()
        self.assertEqual(self.client.get("/status").status_code, 401)
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/auth/status").json,
                         {"required": True, "authenticated": False})
        self.assertEqual(self.client.post("/auth/login", json={"pin": ""}).status_code, 400)
        self.assertEqual(self.client.post("/auth/login", json={"pin": 1234}).status_code, 400)
        self.assertEqual(self.client.post("/auth/login", json={"pin": "9999"}).status_code, 403)
        response = self.client.post("/auth/login", json={"pin": "1234"})
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["Set-Cookie"]
        self.assertIn("Max-Age=604800", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Path=/", cookie)
        self.assertIn("SameSite=Strict", cookie)
        token = self.session_token(response)
        self.assertGreater(len(token), 20)
        self.assertNotEqual(token, "1234")
        with state.database() as db:
            row = db.execute("SELECT token FROM auth_sessions").fetchone()
        self.assertNotEqual(row["token"], token)
        self.assertEqual(self.client.get("/status").status_code, 200)
        self.assertEqual(self.client.get("/auth/status").json,
                         {"required": True, "authenticated": True})
        self.assertEqual(self.client.post("/auth/logout").status_code, 200)
        self.assertEqual(self.client.get("/status").status_code, 401)
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM auth_sessions").fetchone())

    def test_hub_pin_accepts_leading_zeros(self):
        self.set_pin("0007")
        self.assertEqual(self.client.post("/auth/login", json={"pin": "0007"}).status_code, 200)
        self.assertEqual(self.client.get("/status").status_code, 200)

    def test_hub_session_survives_new_app(self):
        self.set_pin()
        token = self.session_token(self.client.post("/auth/login", json={"pin": "1234"}))
        other = app.create_app().test_client()
        other.set_cookie(auth.COOKIE, token)
        self.assertEqual(other.get("/status").status_code, 200)
        self.assertEqual(other.get("/auth/status").json,
                         {"required": True, "authenticated": True})

    def test_hub_session_expires(self):
        self.set_pin()
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 200)
        with state.database(write=True) as db:
            db.execute("UPDATE auth_sessions SET expires=?", (int(time.time()) - 1,))
        self.assertEqual(self.client.get("/status").status_code, 401)

    def test_hub_pin_change_invalidates_session(self):
        self.set_pin("1234")
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 200)
        self.set_pin("5678")
        self.assertEqual(self.client.get("/status").status_code, 401)
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 403)
        self.assertEqual(self.client.post("/auth/login", json={"pin": "5678"}).status_code, 200)
        self.assertEqual(self.client.get("/status").status_code, 200)

    def test_hub_pin_throttles_attempts(self):
        self.set_pin()
        with patch.object(auth, "ATTEMPT_LIMIT", 2):
            self.assertEqual(self.client.post("/auth/login", json={"pin": "0000"}).status_code, 403)
            self.assertEqual(self.client.post("/auth/login", json={"pin": "0000"}).status_code, 403)
            response = self.client.post("/auth/login", json={"pin": "1234"})
            self.assertEqual(response.status_code, 429)
            self.assertIn("Too many PIN attempts", response.json["error"])
        auth.reset_attempts()
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 200)

    def test_hub_pin_unreadable_fails_closed(self):
        auth.PIN_FILE.mkdir()
        self.assertEqual(self.client.get("/status").status_code, 401)
        self.assertEqual(self.client.get("/auth/status").json,
                         {"required": True, "authenticated": False})
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 403)

    def test_hub_pin_guards_events_and_downloads(self):
        self.set_pin()
        recording = self.write_recording()
        recordings.sync_recordings()
        self.assertEqual(self.client.get(f"/recordings/{recording}/midi").status_code, 401)
        self.assertEqual(self.client.get("/events").status_code, 401)
        self.assertEqual(self.client.post("/auth/login", json={"pin": "1234"}).status_code, 200)
        self.assertEqual(self.client.get(f"/recordings/{recording}/midi").status_code, 200)
        with patch.object(events, "INTERVAL", 0), patch.object(events, "KEY_INTERVAL", 0), \
             patch.object(app, "engine", return_value={"keys": []}):
            stream = self.client.get("/events", buffered=False)
            self.addCleanup(stream.close)
            self.assertEqual(stream.mimetype, "text/event-stream")

    def test_standalone_api_and_production_routing(self):
        standalone = self.client.get("/")
        self.assertEqual(standalone.status_code, 404)
        self.assertTrue(standalone.is_json)
        self.assertEqual(self.client.get("/live/summary").json,
                         {"libraries": 0, "instruments": 0, "presets": 0, "tracks": 0,
                          "recordings": 0, "selection": {"kind": "", "id": 0}})
        self.assertEqual(self.client.get("/library/summary").status_code, 404)
        self.assertEqual(self.client.get("/settings/display").status_code, 404)

        dist = Path(self.temporary.name) / "dist"
        dist.mkdir()
        web = wsgi.create_app(dist).test_client()
        self.assertEqual(web.get("/").status_code, 503)
        self.assertEqual(web.get("/api/status").status_code, 200)
        self.assertEqual(web.get("/api/health").json, {"ok": True})
        self.assertEqual(web.get("/api/auth/status").json,
                         {"required": False, "authenticated": True})
        (dist / "index.html").write_text("<title>PianoBox</title>")
        (dist / "assets").mkdir()
        (dist / "assets" / "app-1.js").write_text("export {}")
        for page in wsgi.PAGES:
            with web.get(page) as response:
                self.assertEqual(response.status_code, 200, page)
                self.assertEqual(response.data, b"<title>PianoBox</title>")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        for retired in ("/library", "/libraries", "/instruments", "/presets", "/samples",
                        "/settings/display", "/settings/performance", "/settings/velocity",
                        "/statistics", "/tracking"):
            self.assertEqual(web.get(retired).status_code, 404, retired)
        self.assertEqual(web.get("/play").status_code, 404)
        self.assertEqual(web.get("/recordings/abc/midi").status_code, 404)
        with web.get("/assets/app-1.js") as asset:
            self.assertEqual(asset.status_code, 200)
            self.assertIn("max-age=31536000", asset.headers["Cache-Control"])
        self.assertEqual(web.get("/assets/missing.js").status_code, 404)
        self.assertEqual(web.get("/not-a-view").status_code, 404)
        missing = web.get("/api/missing")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("error", missing.json)
        self.assertEqual(web.delete("/api/status").status_code, 405)

    def test_event_stream_admission_and_changes_from_other_connections(self):
        with patch.object(events, "INTERVAL", 0), patch.object(events, "KEY_INTERVAL", 0), \
             patch.object(app, "engine", return_value={"keys": []}):
            first = self.client.get("/events", buffered=False)
            self.addCleanup(first.close)
            second = self.client.get("/events", buffered=False)
            self.addCleanup(second.close)
            self.assertEqual(first.mimetype, "text/event-stream")
            first_frames = iter(first.response)
            second_frames = iter(second.response)
            self.assertIn(b'"volumes":{"master":50', next(first_frames))
            self.assertIn(b'"volumes":{"master":50', next(second_frames))
            self.assertEqual(self.client.get("/events").status_code, 503)
            job = self.initialize_upload(b"test")
            self.assertEqual(self.chunk(job["id"], 0, b"test").status_code, 200)
            with patch.object(control_service.state, "engine", return_value={"ok": True}):
                control_service.adjust_master_volume(10)
            for stream in (first_frames, second_frames):
                self.assertIn(b'"volumes":{"master":60', next(stream))
                self.assertIn(b"event: changed", next(stream))
            first.close()
            with self.client.get("/events", buffered=False) as reconnected:
                self.assertIn(b'"volumes":{"master":60', next(iter(reconnected.response)))

    def test_event_stream_reports_held_keys(self):
        held = [{"key": 60, "velocity": 100}]
        with patch.object(events, "INTERVAL", 0), patch.object(events, "KEY_INTERVAL", 0), \
             patch.object(app, "engine", side_effect=lambda *_: {"keys": held}):
            with self.client.get("/events", buffered=False) as response:
                frames = iter(response.response)
                self.assertIn(b'"volumes":{"master":50', next(frames))
                pressed = next(frames)
                self.assertIn(b"event: keys", pressed)
                self.assertIn(b'"key":60', pressed)
                held = []
                released = next(frames)
                self.assertIn(b"event: keys", released)
                self.assertIn(b'"keys":[]', released)

    def test_event_stream_omits_keys_when_display_keyboard_and_chords_are_off(self):
        held = [{"key": 60, "velocity": 100}]
        commands = []

        def fake_engine(command, **_arguments):
            commands.append(command)
            return {"keys": held} if command == "keys" else {}

        response = self.client.patch("/settings/general", json={"keyboard": False, "chords": False})
        self.assertEqual(response.status_code, 200)
        with patch.object(events, "INTERVAL", 0), patch.object(events, "KEY_INTERVAL", 0), \
             patch.object(events, "HEARTBEAT", 0), patch.object(app, "engine", side_effect=fake_engine):
            with self.client.get("/events", buffered=False) as stream:
                frames = iter(stream.response)
                self.assertIn(b'"general":{"keyboard":false,"chords":false,"cues":true}', next(frames))
                for _ in range(5):
                    self.assertNotIn(b"event: keys", next(frames))
        self.assertNotIn("keys", commands)

    def test_event_stream_keeps_keys_when_only_chords_are_visible(self):
        held = [{"key": 60, "velocity": 100}]
        commands = []

        def fake_engine(command, **_arguments):
            commands.append(command)
            return {"keys": held} if command == "keys" else {}

        response = self.client.patch("/settings/general", json={"keyboard": False})
        self.assertEqual(response.status_code, 200)
        with patch.object(events, "INTERVAL", 0), patch.object(events, "KEY_INTERVAL", 0), \
             patch.object(events, "HEARTBEAT", 0), patch.object(app, "engine", side_effect=fake_engine):
            with self.client.get("/events", buffered=False) as stream:
                frames = iter(stream.response)
                self.assertIn(b'"general":{"keyboard":false,"chords":true,"cues":true}', next(frames))
                for _ in range(5):
                    frame = next(frames)
                    if b"event: keys" in frame:
                        self.assertIn(b'"key":60', frame)
                        break
                else:
                    self.fail("keys were not streamed while chord display was on")
        self.assertIn("keys", commands)

    def test_general_setting_persists_and_validates(self):
        self.assertEqual(self.client.get("/settings/general").json,
                         {"keyboard": True, "chords": True, "cues": True})
        self.assertEqual(self.client.get("/settings").json["settings"]["general"],
                         {"keyboard": True, "chords": True, "cues": True})
        self.assertEqual(self.client.get("/status").json["general"],
                         {"keyboard": True, "chords": True, "cues": True})
        response = self.client.patch("/settings/general", json={"keyboard": False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"keyboard": False, "chords": True, "cues": True})
        self.assertEqual(self.client.get("/settings/general").json,
                         {"keyboard": False, "chords": True, "cues": True})
        self.assertEqual(self.client.get("/settings").json["settings"]["general"],
                         {"keyboard": False, "chords": True, "cues": True})
        self.assertEqual(self.client.get("/status").json["general"],
                         {"keyboard": False, "chords": True, "cues": True})
        with state.database() as db:
            self.assertEqual(state.settings(db)["general"],
                             {"keyboard": False, "chords": True, "cues": True})
        response = self.client.patch("/settings/general", json={"chords": False, "cues": False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"keyboard": False, "chords": False, "cues": False})
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["cues"], False)
        for payload in ({}, {"keyboard": "off"}, {"chords": "on"}, {"cues": "off"},
                        {"theme": "dark"}):
            self.assertEqual(self.client.patch("/settings/general", json=payload).status_code,
                             400, payload)

    def test_general_normalizes_current_settings(self):
        self.assertEqual(general.normalize({"keyboard": False, "chords": True}),
                         {"keyboard": False, "chords": True, "cues": True})
        self.assertEqual(general.normalize({"keyboard": False, "chords": True, "cues": False}),
                         {"keyboard": False, "chords": True, "cues": False})
        self.assertEqual(general.normalize({"keyboard": False}), general.defaults())
        self.assertEqual(general.normalize({"chords": False}), general.defaults())
        self.assertEqual(general.normalize({"keyboard": False, "chords": True, "cues": "off"}),
                         general.defaults())
        self.assertEqual(general.normalize(None), general.defaults())

    def test_missing_general_uses_defaults(self):
        with state.database(write=True) as db:
            loaded = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
            loaded.pop("general", None)
            db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(loaded),))
        with state.database() as db:
            self.assertEqual(state.settings(db)["general"], general.defaults())

    def test_setup_normalizes_current_settings(self):
        self.assertEqual(setup.normalize({"complete": True}), {"complete": True})
        self.assertEqual(setup.normalize({"complete": False}), {"complete": False})
        self.assertEqual(setup.normalize({"complete": 1}), setup.defaults())
        self.assertEqual(setup.normalize({}), setup.defaults())
        self.assertEqual(setup.normalize(None), setup.defaults())

    def test_system_information_and_power_controls(self):
        information = {
            "version": "1.2.3", "hostname": "pianobox", "model": "Test box",
            "os": "Debian GNU/Linux", "kernel": "6.12.0", "uptime": 120,
            "addresses": ["192.168.1.42"], "control": True,
        }
        with patch.object(app.system_state, "info", return_value=information):
            response = self.client.get("/system")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, information)
        for action in ("restart", "reboot", "shutdown"):
            with patch.object(app.system_state, action) as control:
                response = self.client.post("/system/" + action, json={"confirm": action})
            self.assertEqual(response.status_code, 202, action)
            self.assertTrue(response.json["ok"])
            control.assert_called_once_with()
            with patch.object(app.system_state, action) as control:
                response = self.client.post("/system/" + action, json={"confirm": "no"})
            self.assertEqual(response.status_code, 400, action)
            control.assert_not_called()
        with patch.object(app.system_state, "restart",
                          side_effect=app.system_state.SystemControlError("Unavailable")):
            response = self.client.post("/system/restart", json={"confirm": "restart"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["error"], "Unavailable")

    def test_velocity_reports_note_and_pedal_events(self):
        events = {
            "notes": [{"key": 60, "velocity": 100}],
            "pedals": [{"cc": 64, "value": 127}],
        }
        with patch.object(app, "engine", return_value=events) as engine:
            response = self.client.get("/velocity")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, events)
        engine.assert_called_once_with("notes")
        with patch.object(app, "engine", return_value=events) as engine:
            response = self.client.post("/velocity")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, events)
        engine.assert_called_once_with("notes", reset=True)

    def test_zip_import_and_instrument_lifecycle(self):
        token = self.import_file(package(), split=50)
        path = state.LIBRARIES / token / "media/tone.wav"
        self.assertTrue(path.exists())
        self.assertFalse((state.WORK / f"{token}.part").exists())
        before = self.client.get("/libraries").json["libraries"][0]
        self.assertEqual((before["id"], before["playable"], before["instruments"]), (token, 1, 0))
        self.assertEqual(before["entries"][0]["path"], "tone.sfz")

        item = self.add_instrument(token, "tone.sfz", "Tone")
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["selection"], {"kind": "instrument", "id": item["id"]})
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["selection"], values["selection"])
        self.assertEqual(snapshot["instruments"][str(item["id"])]["path"], f"{token}/tone.sfz")
        self.assertNotIn("startup", snapshot)
        catalogue = self.client.get("/instruments").json["instruments"]
        self.assertEqual(catalogue[0]["name"], "Tone")
        self.assertEqual(self.client.get("/libraries").json["libraries"][0]["instruments"], 1)

        duplicate = self.client.post("/instruments", json={
            "library": token, "path": "tone.sfz", "name": "Tone again",
        })
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn("already has an instrument", duplicate.json["error"])

        self.assertEqual(self.client.delete(f"/libraries/{token}").status_code, 409)
        self.assertTrue(path.exists())
        self.assertEqual(self.client.delete(f"/instruments/{item['id']}").status_code, 409)
        self.assertTrue(path.exists())
        self.clear_selection()
        self.assertEqual(self.client.delete(f"/instruments/{item['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/libraries/{token}").status_code, 200)
        self.assertFalse(path.exists())

    def test_create_instrument_with_default_name(self):
        token = self.import_file(package())
        response = self.client.post("/instruments", json={"library": token, "path": "tone.sfz"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.client.get("/instruments").json["instruments"][0]["name"], "tone")

    def test_create_instrument_saves_gain(self):
        token = self.import_file(two_instrument_package())
        response = self.client.post("/instruments", json={
            "library": token, "path": "a.sfz", "name": "First", "gain_db": -7.5,
        })
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        with state.database() as db:
            row = db.execute("SELECT gain_db FROM instruments WHERE id=?",
                             (response.json["id"],)).fetchone()
        self.assertEqual(row["gain_db"], -7.5)
        invalid = self.client.post("/instruments", json={
            "library": token, "path": "b.sfz", "gain_db": 21,
        })
        self.assertEqual(invalid.status_code, 400)
        defaulted = self.client.post("/instruments", json={"library": token, "path": "b.sfz"})
        self.assertEqual(defaulted.status_code, 201, defaulted.get_data(as_text=True))
        with state.database() as db:
            row = db.execute("SELECT gain_db FROM instruments WHERE id=?",
                             (defaulted.json["id"],)).fetchone()
        self.assertEqual(row["gain_db"], 0)

    def test_instrument_sample_can_change(self):
        token = self.import_file(two_instrument_package())
        item = self.add_instrument(token, "a.sfz", "First")
        response = self.client.patch(f"/instruments/{item['id']}", json={
            "name": "Second", "gain_db": 0, "library": token, "path": "b.sfz",
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        listed = self.client.get("/instruments").json["instruments"][0]
        self.assertEqual((listed["name"], listed["path"]), ("Second", "b.sfz"))
        other = self.add_instrument(token, "a.sfz", "Other")
        duplicate = self.client.patch(f"/instruments/{other['id']}", json={
            "name": "Other", "gain_db": 0, "library": token, "path": "b.sfz",
        })
        self.assertEqual(duplicate.status_code, 409)

    def test_sample_gain_suggestion_without_instrument(self):
        token = self.import_file(package())
        response = self.client.post("/suggest_gains", json={
            "library": token, "path": "tone.sfz",
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        job = response.json
        self.assertIsNone(job["instrument"])
        with state.database() as db:
            stored = db.execute("SELECT library,path FROM jobs WHERE id=?", (job["id"],)).fetchone()
        self.assertEqual((stored["library"], stored["path"]), (token, "tone.sfz"))
        again = self.client.post("/suggest_gains", json={"library": token, "path": "tone.sfz"})
        self.assertEqual(again.json["id"], job["id"])
        self.assertEqual(self.client.get(f"/suggest_gains/{job['id']}").json["status"], "queued")
        self.assertEqual(self.client.get("/instruments").json["suggest_gains"], {})
        invalid = self.client.post("/suggest_gains", json={"library": token, "path": "missing.sfz"})
        self.assertEqual(invalid.status_code, 400)

    def test_sound_preview(self):
        token = self.import_file(two_instrument_package())
        upper = self.add_instrument(token, "a.sfz", "Upper")
        preset = self.client.post("/presets", json={
            "name": "Split Grand", "split": 60,
            "slots": {"upper1": {"instrument": upper["id"], "gain_db": 0}},
        })
        self.assertEqual(preset.status_code, 201, preset.get_data(as_text=True))
        preset_id = preset.json["id"]

        with patch.object(app, "engine", return_value={"ok": True, "session": "7"}) as control:
            response = self.client.post("/sound-preview", json={
                "selection": {"kind": "instrument", "id": upper["id"]}})
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
            self.assertEqual(response.json, {"ok": True, "session": "7"})
            control.assert_called_once_with(
                "sound-preview", selection={"kind": "instrument", "id": upper["id"]})
        with patch.object(app, "engine", return_value={"ok": True, "session": "8"}) as control:
            response = self.client.post("/sound-preview", json={
                "selection": {"kind": "preset", "id": preset_id}})
            self.assertEqual(response.status_code, 200)
            control.assert_called_once_with(
                "sound-preview", selection={"kind": "preset", "id": preset_id})
        with patch.object(app, "engine", return_value={"ok": True, "session": "9"}) as control:
            response = self.client.post("/sound-preview", json={
                "sample": {"library": token, "path": "b.sfz", "gain_db": -3.5, "octave_shift": 1}})
            self.assertEqual(response.status_code, 200)
            control.assert_called_once_with("sound-preview", sample={
                "library": token, "path": "b.sfz", "gain_db": -3.5, "octave_shift": 1})

        with patch.object(app, "engine", return_value={"ok": True}) as control:
            both = self.client.post("/sound-preview", json={
                "selection": {"kind": "instrument", "id": upper["id"]},
                "sample": {"library": token, "path": "b.sfz"}})
            self.assertEqual(both.status_code, 400)
            neither = self.client.post("/sound-preview", json={})
            self.assertEqual(neither.status_code, 400)
            missing = self.client.post("/sound-preview", json={
                "selection": {"kind": "instrument", "id": 999}})
            self.assertEqual(missing.status_code, 404)
            bad_kind = self.client.post("/sound-preview", json={
                "selection": {"kind": "track", "id": upper["id"]}})
            self.assertEqual(bad_kind.status_code, 400)
            control.assert_not_called()

        with state.database(write=True) as db:
            row = db.execute("SELECT entries FROM libraries WHERE id=?", (token,)).fetchone()
            entries = json.loads(row["entries"]) + [
                {"path": "bad.sfz", "error": "This definition doesn’t contain any playable sounds."}]
            db.execute("UPDATE libraries SET entries=? WHERE id=?", (json.dumps(entries), token))
        with patch.object(app, "engine", return_value={"ok": True}) as control:
            failed = self.client.post("/sound-preview", json={
                "sample": {"library": token, "path": "bad.sfz"}})
            self.assertEqual(failed.status_code, 400)
            unknown = self.client.post("/sound-preview", json={
                "sample": {"library": "missing", "path": "b.sfz"}})
            self.assertEqual(unknown.status_code, 404)
            loud = self.client.post("/sound-preview", json={
                "sample": {"library": token, "path": "b.sfz", "gain_db": 21}})
            self.assertEqual(loud.status_code, 400)
            control.assert_not_called()

        with patch.object(app, "engine", return_value={
                "ok": False, "error": "Stop recording before previewing a sound."}):
            refused = self.client.post("/sound-preview", json={
                "selection": {"kind": "instrument", "id": upper["id"]}})
            self.assertEqual(refused.status_code, 409)
        with patch.object(app, "engine", side_effect=OSError("offline")):
            offline = self.client.post("/sound-preview", json={
                "selection": {"kind": "instrument", "id": upper["id"]}})
            self.assertEqual(offline.status_code, 503)

        with patch.object(app, "engine", return_value={"ok": True}) as control:
            stopped = self.client.post("/sound-preview/stop", json={"session": "9"})
            self.assertEqual(stopped.status_code, 200)
            control.assert_called_once_with("sound-preview-stop", session="9")
            bad_session = self.client.post("/sound-preview/stop", json={"session": "x"})
            self.assertEqual(bad_session.status_code, 400)
            control.assert_called_once_with("sound-preview-stop", session="9")

    def test_instrument_edit_and_suggest_gain_api(self):
        token = self.import_file(package())
        item = self.add_instrument(token, "tone.sfz", "Tone")
        response = self.client.patch(f"/instruments/{item['id']}", json={
            "name": "Concert Grand", "gain_db": -2.5,
        })
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            updated = db.execute("SELECT name,gain_db FROM instruments WHERE id=?",
                                 (item["id"],)).fetchone()
        self.assertEqual((updated["name"], updated["gain_db"]), ("Concert Grand", -2.5))
        listed = self.client.get("/instruments").json["instruments"][0]
        self.assertEqual(listed["name"], "Concert Grand")
        self.assertEqual(listed["gain_db"], -2.5)
        self.assertEqual(self.client.patch(f"/instruments/{item['id']}", json={
            "name": "Concert Grand", "gain_db": 21,
        }).status_code, 400)

        first = self.client.post(f"/instruments/{item['id']}/suggest_gain")
        self.assertEqual(first.status_code, 200)
        second = self.client.post(f"/instruments/{item['id']}/suggest_gain")
        self.assertEqual(first.json["id"], second.json["id"])
        self.assertEqual(self.client.get(f"/suggest_gains/{first.json['id']}").json["status"], "queued")
        listed = self.client.get("/instruments").json
        self.assertNotIn("scans", listed)
        self.assertEqual(listed["suggest_gains"][str(item["id"])]["id"], first.json["id"])

    def test_suggest_gain_report_is_exposed_beside_the_slider_value(self):
        token = self.import_file(package())
        item = self.add_instrument(token, "tone.sfz", "Tone")
        job = self.client.post(f"/instruments/{item['id']}/suggest_gain").json
        measurement = {"gain_db": "-2.5", "mode": "headroom",
                       "capped_by": "peak-headroom", "loudness_lufs": "-19.4"}
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='done', result=? WHERE id=?",
                       (json.dumps(measurement), job["id"]))
        fetched = self.client.get(f"/suggest_gains/{job['id']}").json
        self.assertEqual(fetched["status"], "done")
        self.assertEqual(fetched["result"], "-2.5")
        self.assertEqual(fetched["details"]["capped_by"], "peak-headroom")
        listed = self.client.get("/instruments").json["suggest_gains"][str(item["id"])]
        self.assertEqual(listed["result"], "-2.5")
        self.assertEqual(listed["details"]["mode"], "headroom")

        # Rows written before the report existed keep returning the bare value.
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET result='3' WHERE id=?", (job["id"],))
        legacy = self.client.get(f"/suggest_gains/{job['id']}").json
        self.assertEqual(legacy["result"], "3")
        self.assertEqual(legacy["details"], {})

    def test_presets_layers_split_and_snapshot(self):
        token = self.import_file(two_instrument_package())
        upper = self.add_instrument(token, "a.sfz", "Upper")
        lower = self.add_instrument(token, "b.sfz", "Lower")
        response = self.client.post("/presets", json={
            "name": "Split Grand", "split": 60,
            "slots": {"upper1": {"instrument": upper["id"], "gain_db": 0},
                      "upper2": {"instrument": lower["id"], "gain_db": -3},
                      "lower": {"instrument": lower["id"], "gain_db": -6}},
        })
        self.assertEqual(response.status_code, 201)
        with state.database() as db:
            preset = db.execute("SELECT * FROM presets").fetchone()
            slots = {row["slot"]: row for row in db.execute(
                "SELECT * FROM preset_slots WHERE preset=?", (preset["id"],))}
        self.assertEqual(preset["name"], "Split Grand")
        self.assertEqual(preset["split"], 60)
        self.assertEqual(set(slots), {"upper1", "upper2", "lower"})
        self.assertEqual(slots["lower"]["gain_db"], -6)
        snapshot = json.loads(state.SNAPSHOT.read_text())
        published = snapshot["presets"][str(preset["id"])]
        self.assertEqual(published["split"], 60)
        self.assertEqual(published["slots"]["upper2"],
                         {"instrument": lower["id"], "gain_db": -3, "octave_shift": 0})

        with patch.object(app, "engine", return_value={"ok": True}):
            selected = self.client.post("/play", json={"kind": "preset", "id": preset["id"]})
        self.assertEqual(selected.status_code, 200)
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["selection"], {"kind": "preset", "id": preset["id"]})
        self.assertEqual(self.client.get("/live/summary").json["selection"], values["selection"])
        listed = self.client.get("/presets").json
        self.assertEqual(listed["presets"][0]["name"], "Split Grand")
        self.assertEqual(listed["presets"][0]["slots"]["upper2"]["gain_db"], -3)

        blocked = self.client.delete(f"/presets/{preset['id']}")
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("This sound is in use", blocked.json["error"])
        used = self.client.delete(f"/instruments/{lower['id']}")
        self.assertEqual(used.status_code, 409)
        self.assertIn("used by a preset", used.json["error"])

        self.client.patch(f"/presets/{preset['id']}", json={
            "name": "Changed", "split": 64,
            "slots": {"upper1": {"instrument": upper["id"], "gain_db": 3}},
        })
        with state.database() as db:
            changed = db.execute("SELECT name,split FROM presets WHERE id=?", (preset["id"],)).fetchone()
            slot_count = db.execute("SELECT count(*) FROM preset_slots WHERE preset=?",
                                    (preset["id"],)).fetchone()[0]
        self.assertEqual((changed["name"], changed["split"]), ("Changed", 64))
        self.assertEqual(slot_count, 1)
        self.clear_selection()
        self.client.delete(f"/presets/{preset['id']}")
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM presets WHERE id=?", (preset["id"],)).fetchone())

    def test_preset_requires_upper1_and_valid_gain(self):
        token = self.import_file(package())
        item = self.add_instrument(token, "tone.sfz", "Tone")
        missing = self.client.post("/presets", json={"name": "Empty", "split": 60, "slots": {}})
        self.assertEqual(missing.status_code, 400)
        valid = self.client.post("/presets", json={
            "name": "Fine level", "split": 60,
            "slots": {"upper1": {"instrument": item["id"], "gain_db": -2.5}},
        })
        self.assertEqual(valid.status_code, 201)
        bad_level = self.client.post("/presets", json={
            "name": "Bad level", "split": 60,
            "slots": {"upper1": {"instrument": item["id"], "gain_db": 21}},
        })
        self.assertEqual(bad_level.status_code, 400)
        bad_split = self.client.post("/presets", json={
            "name": "Bad split", "split": 0, "slots": {"upper1": {"instrument": item["id"]}},
        })
        self.assertEqual(bad_split.status_code, 400)

    def test_selection_persists_when_audio_is_offline(self):
        token = self.import_file(package())
        item = self.add_instrument(token, "tone.sfz", "Tone")
        with patch.object(app, "engine", side_effect=OSError("offline")):
            response = self.client.post("/play", json={"kind": "instrument", "id": item["id"]})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json["engine_online"])
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["selection"], {"kind": "instrument", "id": item["id"]})
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["selection"], values["selection"])

    def test_reorder_libraries_instruments_and_presets(self):
        first = self.import_file(package(), name="First.zip")
        second = self.import_file(package(), name="Second.zip")
        response = self.client.post("/order", json={"kind": "libraries", "ids": [second, first]})
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            order = [row["id"] for row in db.execute("SELECT id FROM libraries ORDER BY position, id")]
        self.assertEqual(order, [second, first])
        self.assertEqual(self.client.post("/order", json={
            "kind": "libraries", "ids": [first]}).status_code, 409)

        one = self.add_instrument(first, "tone.sfz", "One")
        two = self.add_instrument(second, "tone.sfz", "Two")
        response = self.client.post("/order", json={
            "kind": "instruments", "ids": [two["id"], one["id"]]})
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            order = [row["id"] for row in state.instruments(db)]
        self.assertEqual(order, [two["id"], one["id"]])

        for name, instrument in (("One preset", one), ("Two preset", two)):
            response = self.client.post("/presets", json={
                "name": name, "split": 60, "slots": {"upper1": {"instrument": instrument["id"]}},
            })
            self.assertEqual(response.status_code, 201)
        with state.database() as db:
            presets = [row["id"] for row in db.execute("SELECT id FROM presets ORDER BY position, id")]
        response = self.client.post("/order", json={
            "kind": "presets", "ids": list(reversed(presets))})
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            order = [row["id"] for row in state.preset_rows(db)]
        self.assertEqual(order, list(reversed(presets)))
        published = json.loads(state.SNAPSHOT.read_text())
        shortcut = next(item for item in published["controls"]["actions"]
                        if item["code"] == controls.PRESET_BASE + 1)
        self.assertEqual(shortcut["preset"], order[0])
        self.assertEqual([item["id"] for item in self.client.get("/presets").json["presets"]], order)

    def test_jobs_only_show_pending_and_failures_until_dismissed(self):
        job = self.initialize_upload(b"hello")
        with state.database() as db:
            self.assertEqual(db.execute("SELECT kind FROM jobs WHERE id=?",
                                        (job["id"],)).fetchone()[0], "library")
        self.assertEqual(self.client.get("/jobs").json["jobs"][0]["status"], "uploading")
        self.assertEqual(self.client.delete(f"/jobs/{job['id']}").status_code, 200)
        self.assertEqual(self.client.get("/jobs").json["jobs"], [])
        with state.database(write=True) as db:
            db.execute("INSERT INTO jobs (id,kind,status,name,message) VALUES "
                       "('failed-job','library','failed','Broken.zip','The archive is invalid.')")
        failures = self.client.get("/jobs").json["jobs"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["status"], "failed")
        self.assertEqual(self.client.delete("/jobs/failed-job").status_code, 200)
        self.assertEqual(self.client.get("/jobs").json["jobs"], [])
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM jobs WHERE id='failed-job'").fetchone())
        with state.database(write=True) as db:
            db.execute("INSERT INTO jobs (id,kind,status,name,message,created) VALUES "
                       "('old-canceled','library','canceled','Old.zip','Canceled.',unixepoch()-1000)")
        jobs.cleanup_finished_jobs()
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM jobs WHERE id='old-canceled'").fetchone())

    def test_archive_and_sfz_path_checks(self):
        part = state.WORK / "malformed.zip"
        part.write_bytes(package({"../cannot-leave": "test"}))
        with self.assertRaisesRegex(ValueError, "safely unpack"):
            library.extract(part, state.WORK / "unpack", lambda *_: None)
        for path in ("../outside.wav", "/outside.wav", r"C:\outside.wav"):
            token = self.import_file(package({"problem.sfz": f"<region> sample={path} key=60"}),
                                     name="Bad.zip")
            with state.database() as db:
                record = db.execute("SELECT entries FROM libraries WHERE id=?", (token,)).fetchone()
            self.assertIsNotNone(json.loads(record["entries"])[0]["error"])
        token = self.import_file(package({"missing.sfz": "<region> sample=missing.wav"}))
        self.assertTrue(any(row["entries"] and row["invalid"]
                            for row in self.client.get("/libraries").json["libraries"]))

    def test_unencrypted_7z(self):
        encoder = shutil.which("7zz") or shutil.which("7z")
        if encoder is None:
            self.skipTest("Install 7zip to generate the integration fixture.")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tone.sfz").write_text("<region> sample=tone.wav key=60")
            (root / "tone.wav").write_bytes(sample())
            subprocess.run([encoder, "a", "test.7z", "tone.sfz", "tone.wav"], cwd=root, check=True,
                           stdout=subprocess.DEVNULL)
            token = self.import_file((root / "test.7z").read_bytes(), "Test.7z")
        self.assertTrue((state.LIBRARIES / token / "tone.wav").exists())

    def test_unencrypted_rar(self):
        encoder = shutil.which("rar")
        if encoder is None:
            self.skipTest("Install rar to generate the integration fixture.")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tone.sfz").write_text("<region> sample=tone.wav key=60")
            (root / "tone.wav").write_bytes(sample())
            subprocess.run([encoder, "a", "-idq", "test.rar", "tone.sfz", "tone.wav"], cwd=root,
                           check=True, stdout=subprocess.DEVNULL)
            token = self.import_file((root / "test.rar").read_bytes(), "Test.rar")
        self.assertTrue((state.LIBRARIES / token / "tone.wav").exists())

    def test_archive_is_detected_from_content(self):
        token = self.import_file(package(), name="Grand.backup")
        self.assertTrue((state.LIBRARIES / token / "media/tone.wav").exists())
        with state.database() as db:
            name = db.execute("SELECT name FROM libraries WHERE id=?", (token,)).fetchone()[0]
        self.assertEqual(name, "Grand")
        part = state.WORK / "not-an-archive"
        part.write_bytes(b"<html>not an archive</html>")
        with self.assertRaisesRegex(ValueError, "readable ZIP"):
            library.extract(part, state.WORK / "unpack", lambda *_: None)

    def test_compressed_tar_archives(self):
        for compression, name in (("gz", "Grand.tar.gz"), ("bz2", "Grand.tar.bz2"),
                                  ("xz", "Grand.tar.xz")):
            token = self.import_file(tar_package(compression), name=name)
            self.assertTrue((state.LIBRARIES / token / "media/tone.wav").exists())
            with state.database() as db:
                imported = db.execute("SELECT name FROM libraries WHERE id=?",
                                      (token,)).fetchone()
            self.assertEqual(imported["name"], "Grand")

    def test_archive_display_names(self):
        self.assertEqual(library.display_name("Grand.tar.gz"), "Grand")
        self.assertEqual(library.display_name("Grand.TAR.GZ"), "Grand")
        self.assertEqual(library.display_name("Grand.tgz"), "Grand")
        self.assertEqual(library.display_name("Grand.backup"), "Grand")
        self.assertEqual(library.display_name("A.Grand.tar.xz"), "A.Grand")
        self.assertEqual(library.display_name(""), "Archive")

    def test_url_download_import_and_cleanup(self):
        data = package()
        with patch.object(app, "engine", return_value={"ok": True}):
            response = self.client.post("/downloads", json={"url": "http://example.test/Grand.zip"})
        self.assertEqual(response.status_code, 201)
        token = response.json["id"]
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        with patch.object(worker, "urlopen", return_value=FakeDownload(data)):
            worker.download(job)
            worker.import_library(job)
        self.assertTrue((state.LIBRARIES / token / "media/tone.wav").exists())
        self.assertFalse((state.WORK / f"{token}.part").exists())
        self.assertFalse((state.WORK / f"{token}.extract").exists())
        with state.database() as db:
            imported = db.execute("SELECT name AS library_name FROM libraries WHERE id=?",
                                  (token,)).fetchone()
            job = db.execute("SELECT status FROM jobs WHERE id=?", (token,)).fetchone()
        self.assertEqual(imported["library_name"], "Grand")
        self.assertIsNone(job)

    def test_download_url_validation(self):
        for url in ("javascript:alert(1)", "ftp://example.test/Grand.zip", ""):
            response = self.client.post("/downloads", json={"url": url})
            self.assertEqual(response.status_code, 400, url)
        response = self.client.post("/downloads", json={"url": "http://example.test/download?id=42"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["name"], "download")
        self.assertEqual(library.archive_name("https://example.test/A%20Grand.7z"), "A Grand.7z")
        self.assertEqual(library.archive_name("https://example.test/files/"), "Download")

    def test_download_uses_final_url_name(self):
        data = package()
        response = self.client.post("/downloads", json={"url": "http://example.test/download?id=42"})
        self.assertEqual(response.status_code, 201)
        token = response.json["id"]
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        with patch.object(worker, "urlopen", return_value=FakeDownload(
                data, "https://cdn.example.test/Grand%20Piano.zip")):
            name = worker.download(job)
            self.assertEqual(name, "Grand Piano.zip")
            worker.import_library(dict(job) | {"name": name})
        with state.database() as db:
            imported = db.execute("SELECT name FROM libraries WHERE id=?", (token,)).fetchone()
        self.assertEqual(imported["name"], "Grand Piano")

    def test_download_warns_on_web_page(self):
        response = self.client.post("/downloads", json={"url": "http://example.test/page"})
        self.assertEqual(response.status_code, 201)
        job = jobs.claim()
        self.assertEqual(job["id"], response.json["id"])
        with patch.object(worker, "urlopen", return_value=FakeDownload(
                b"<html></html>", headers={"Content-Type": "text/html; charset=utf-8"})):
            with self.assertRaisesRegex(ValueError, "web page"):
                worker.download(job)

    def test_upload_cannot_resume(self):
        data = package()
        first = self.initialize_upload(data)
        self.assertEqual(self.chunk(first["id"], 0, data[:100]).status_code, 200)
        second = self.initialize_upload(data)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.chunk(first["id"], 100, data[100:]).status_code, 200)
        self.assertEqual(self.client.delete(f"/jobs/{first['id']}").status_code, 200)
        self.assertFalse((state.WORK / f"{first['id']}.part").exists())

    def test_upload_file_sync_does_not_block_other_database_writes(self):
        job = self.initialize_upload(b"test")
        entered, release = Event(), Event()
        original = os.fsync

        def sync(fd):
            if not entered.is_set():
                entered.set()
                release.wait(5)
            return original(fd)

        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(app.os, "fsync", side_effect=sync):
            upload = pool.submit(self.chunk, job["id"], 0, b"test")
            try:
                self.assertTrue(entered.wait(3))
                other = pool.submit(lambda: app.create_app().test_client().patch(
                    "/pitch", json={"transpose": 3}))
                self.assertEqual(other.result(timeout=3).status_code, 200)
            finally:
                release.set()
            self.assertEqual(upload.result(timeout=3).status_code, 200)

    def test_stale_upload_cleanup(self):
        data = package()
        job = self.initialize_upload(data)
        self.assertEqual(self.chunk(job["id"], 0, data[:100]).status_code, 200)
        part = state.WORK / f"{job['id']}.part"
        old = time.time() - jobs.STALE_UPLOAD_SECONDS - 60
        os.utime(part, (old, old))
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET created=? WHERE id=?", (int(old), job["id"]))
        jobs.cleanup_stale_uploads()
        with state.database() as db:
            status = db.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()[0]
        self.assertEqual(status, "canceled")
        self.assertFalse(part.exists())

    def test_multiple_upload_clients_and_low_disk(self):
        job = self.initialize_upload(b"hello")
        token = job["id"]
        self.assertEqual(self.client.put(f"/uploads/{token}", data=b"hello").status_code, 400)
        with patch.object(app, "check_space", side_effect=ValueError("Disk full")):
            self.assertEqual(self.chunk(token, 0, b"hello").status_code, 507)
        self.assertEqual(self.chunk(token, 0, b"he").json["received"], 2)
        self.assertEqual(self.client.delete(f"/jobs/{token}").status_code, 200)
        self.assertFalse((state.WORK / f"{token}.part").exists())

    def test_removed_routes_and_fields(self):
        self.assertEqual(self.client.get("/samples").status_code, 404)
        self.assertEqual(self.client.post("/volume", json={"volume": 50}).status_code, 404)
        self.assertEqual(self.client.post("/levels",
                                          json={"instrument_volume": 50}).status_code, 404)
        self.assertEqual(self.client.post("/bluetooth/level",
                                          json={"level": 50}).status_code, 404)
        self.assertEqual(self.client.post("/recordings/replay/play").status_code, 404)
        self.assertEqual(self.client.get("/practice").status_code, 404)
        self.assertEqual(self.client.post("/practice/start").status_code, 404)
        self.assertEqual(self.client.patch("/practice/journal",
                                           json={"day": None, "content": ""}).status_code, 404)
        self.assertEqual(self.client.get("/statistics").status_code, 404)
        self.assertEqual(self.client.get("/jobs?kind=import").status_code, 400)
        self.assertEqual(self.client.post("/metronome", json={"bpm": 120}).status_code, 405)
        self.assertEqual(self.client.post("/tracks/settings",
                                          json={"loop": True}).status_code, 405)
        self.assertEqual(self.client.patch("/bluetooth/midi",
                                           json={"enabled": True}).status_code, 404)
        status = self.client.get("/status").json
        self.assertNotIn("volume", status)
        self.assertNotIn("track_volume", status)
        self.assertNotIn("devices", status)
        self.assertNotIn("practice", status)
        self.assertEqual(self.client.get("/presets").json.get("levels"), None)
        self.assertEqual(self.client.get("/instruments").json["instruments"], [])

    def test_settings_persist_first_available_outputs(self):
        playback = {
            "available": True, "message": "", "output": "hw:CARD=Test,DEV=0",
            "outputs": [{"id": "hw:CARD=Test,DEV=0", "name": "Test output", "hdmi": False}],
            "midi_input": "Test keyboard", "inputs": ["Test keyboard"],
        }
        with patch.object(app, "engine_status", return_value=playback):
            devices = self.client.get("/settings/devices").json
            index = self.client.get("/settings").json["settings"]
            velocity = self.client.get("/settings/velocity").json
        self.assertEqual(devices["output"], "hw:CARD=Test,DEV=0")
        self.assertEqual(devices["midi_input"], "Test keyboard")
        self.assertEqual(devices["outputs"][0]["id"], "hw:CARD=Test,DEV=0")
        self.assertEqual(devices["inputs"], ["Test keyboard"])
        self.assertEqual(index["output"], devices["output"])
        self.assertEqual(index["velocity"]["mode"], "off")
        self.assertEqual(velocity["mode"], "off")
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["output"], "hw:CARD=Test,DEV=0")
        self.assertEqual(values["midi_input"], "Test keyboard")

    def test_setup_guide_state_and_validation(self):
        self.assertEqual(self.client.get("/setup").json, {"complete": False})
        self.assertFalse(self.client.get("/status").json["setup"]["complete"])
        response = self.client.patch("/setup", json={"complete": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"complete": True})
        self.assertEqual(self.client.get("/setup").json, {"complete": True})
        self.assertTrue(self.client.get("/status").json["setup"]["complete"])
        with state.database() as db:
            self.assertEqual(state.settings(db)["setup"], {"complete": True})
        for payload in ({}, {"complete": "yes"}, {"complete": True, "step": 1}):
            self.assertEqual(self.client.patch("/setup", json=payload).status_code, 400)

    def test_missing_setup_setting_is_incomplete(self):
        with state.database(write=True) as db:
            loaded = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
            loaded.pop("setup", None)
            db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(loaded),))
        with state.database() as db:
            self.assertEqual(state.settings(db)["setup"], {"complete": False})

    def test_bluetooth_status_and_volume(self):
        device = {"id": "AA:BB:CC:DD:EE:FF", "name": "Test phone", "paired": True,
                  "connected": True, "path": "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"}
        status = {"available": True, "powered": True, "discoverable": False,
                  "pairable": False, "pairing": False, "adapter_name": "PianoBox Audio",
                  "devices": [device], "connected": device, "message": ""}
        playback = {"available": True, "message": "", "outputs": [], "inputs": [],
                    "bluetooth": {"available": True, "streaming": True, "bridge": True,
                                  "device": device["id"]}}
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback):
            api = self.client.get("/bluetooth")
        self.assertEqual(api.status_code, 200)
        self.assertTrue(api.json["streaming"])
        self.assertEqual(api.json["connected"], device)
        response = self.client.patch("/volumes", json={"bluetooth_audio": 37})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["volumes"]["bluetooth_audio"], 37)
        with state.database() as db:
            self.assertEqual(state.settings(db)["volumes"]["bluetooth_audio"], 37)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["volumes"]["bluetooth_audio"], 37)
        for level in (-1, 101, 1.5):
            self.assertEqual(
                self.client.patch("/volumes", json={"bluetooth_audio": level}).status_code, 400)

    def test_octave_shift_api_and_active_sound_snapshot(self):
        library = self.import_file(package())
        response = self.client.post("/instruments", json={
            "name": "Tone", "library": library, "path": "tone.sfz", "octave_shift": -3,
        })
        self.assertEqual(response.status_code, 201)
        instrument = response.json["id"]
        payload = {"name": "Layered", "split": 60, "slots": {
            "upper1": {"instrument": instrument, "octave_shift": 3},
            "lower": {"instrument": instrument, "octave_shift": -2},
        }}
        response = self.client.post("/presets", json=payload)
        self.assertEqual(response.status_code, 201)
        preset = response.json["id"]
        selection = {"kind": "preset", "id": preset}
        with state.database(write=True) as db:
            state.save_settings(db, state.settings(db) | {"selection": selection})
        edit = {"name": "Tone", "gain_db": 0}
        with patch.object(app, "engine") as engine:
            self.assertEqual(self.client.patch(f"/instruments/{instrument}",
                                              json=edit | {"octave_shift": 1}).status_code, 200)
            engine.assert_called_once_with("play", **selection, force=True)
        self.assertEqual(self.client.patch(f"/instruments/{instrument}", json=edit).status_code, 200)
        payload["slots"]["upper1"].pop("octave_shift")
        payload["slots"]["lower"]["octave_shift"] = -1
        with patch.object(app, "engine") as engine:
            self.assertEqual(self.client.patch(f"/presets/{preset}", json=payload).status_code, 200)
            engine.assert_called_once_with("play", **selection, force=True)
        self.assertEqual(self.client.get("/instruments").json["instruments"][0]["octave_shift"], 1)
        self.assertEqual(self.client.get("/presets").json["presets"][0]["slots"]["lower"]["octave_shift"], -1)
        self.assertEqual(self.client.patch("/pitch", json={"octave_shift": 3}).status_code, 200)
        self.assertEqual(self.client.patch("/pitch", json={"transpose": -2}).status_code, 200)
        pitch.reset()
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["pitch"], {"transpose": 0, "octave_shift": 3})
        self.assertEqual(snapshot["instruments"][str(instrument)]["octave_shift"], 1)
        shifts = snapshot["presets"][str(preset)]["slots"]
        self.assertEqual((shifts["upper1"]["octave_shift"], shifts["lower"]["octave_shift"]), (3, -1))
        for bad in (-4, 4, True, 1.5, "1", None):
            with self.subTest(value=bad):
                self.assertEqual(self.client.patch("/pitch", json={"octave_shift": bad}).status_code, 400)
                self.assertEqual(self.client.patch(f"/instruments/{instrument}",
                                                  json=edit | {"octave_shift": bad}).status_code, 400)
                payload["slots"]["upper1"]["octave_shift"] = bad
                self.assertEqual(self.client.patch(f"/presets/{preset}", json=payload).status_code, 400)

    def test_pitch_transpose(self):
        self.assertEqual(self.client.get("/pitch").json["pitch"], pitch.defaults())
        response = self.client.patch("/pitch", json={"transpose": -12})
        self.assertEqual(response.status_code, 200)
        expected = {"transpose": -12, "octave_shift": 0}
        self.assertEqual(response.json["pitch"], expected)
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"], expected)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["pitch"], expected)
        self.assertEqual(self.client.get("/pitch").json["pitch"], expected)
        self.assertEqual(self.client.get("/status").json["pitch"], expected)

        response = self.client.patch("/pitch", json={"transpose": 12})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["pitch"], {"transpose": 12, "octave_shift": 0})

        for payload in ({"transpose": 13}, {"transpose": 1.5}, {"frequency": 440}, {}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.patch("/pitch", json=payload).status_code, 400)

        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {
                "pitch": {"transpose": 99, "frequency": "440"}})
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"], pitch.defaults())

    def test_bluetooth_midi_is_always_enabled(self):
        address = "AA:BB:CC:DD:EE:FF"
        peer = {"id": address, "name": "Learning app", "paired": True, "connected": True}
        playback = {"available": True, "bluetooth_midi": {"available": True, "device": address,
                                                         "sending": True}, "bluetooth": {}}
        with (patch.object(app.bluetooth, "status", return_value={
                "available": True, "devices": [peer], "connected": peer}),
              patch.object(app, "engine_status", return_value=playback)):
            data = self.client.get("/bluetooth").json
        self.assertNotIn("enabled", data["midi"])
        self.assertNotIn("mute_local", data["midi"])
        self.assertEqual(data["midi"]["connected"], {"name": "Learning app"})
        self.assertTrue(data["midi"]["sending"])
        with state.database() as db:
            self.assertNotIn("bluetooth_midi", state.settings(db))
        self.assertEqual(
            self.client.patch("/bluetooth/midi", json={"enabled": True}).status_code, 404)

    def test_bluetooth_midi_unavailable_has_no_retry_message(self):
        status = {"available": False, "powered": False, "discoverable": False,
                  "pairable": False, "pairing": False, "adapter_name": "PianoBox Audio",
                  "devices": [], "connected": None,
                  "message": "Bluetooth isn’t set up on this device."}
        playback = {"available": True, "bluetooth": {},
                    "bluetooth_midi": {"available": False, "message": ""}}
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback):
            data = self.client.get("/bluetooth").json
        self.assertFalse(data["midi"]["available"])
        self.assertEqual(data["midi"]["message"], "")

    def test_bluetooth_pairing_and_forget(self):
        status = {"available": True, "powered": True, "discoverable": True,
                  "pairable": True, "pairing": True, "adapter_name": "PianoBox Audio",
                  "devices": [], "connected": None, "message": ""}
        playback = {"available": True, "message": "", "outputs": [], "inputs": [],
                    "bluetooth": {"available": True, "streaming": False, "bridge": False}}
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "start_pairing", return_value=status) as start:
            pairing = self.client.get("/bluetooth").json
            response = self.client.post("/bluetooth/pair", json={})
        self.assertTrue(pairing["pairing"])
        self.assertEqual(pairing["adapter_name"], "PianoBox Audio")
        self.assertEqual(response.status_code, 200)
        start.assert_called_once_with()
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "cancel_pairing", return_value=status) as cancel:
            response = self.client.post("/bluetooth/cancel", json={})
        self.assertEqual(response.status_code, 200)
        cancel.assert_called_once_with()
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "set_powered", return_value=status) as power:
            response = self.client.post("/bluetooth/power", json={"enabled": False})
        self.assertEqual(response.status_code, 200)
        power.assert_called_once_with(False)
        with patch.object(app, "engine_status", return_value=playback):
            response = self.client.post("/bluetooth/power", json={"enabled": "yes"})
        self.assertEqual(response.status_code, 400)
        address = "AA:BB:CC:DD:EE:FF"
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "disconnect", return_value=status) as disconnect:
            response = self.client.post("/bluetooth/disconnect", json={"id": address})
        self.assertEqual(response.status_code, 200)
        disconnect.assert_called_once_with(address)
        with patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "disconnect",
                          side_effect=bluetooth.BluetoothError("Not paired")):
            response = self.client.post("/bluetooth/disconnect", json={"id": address})
        self.assertEqual(response.status_code, 409)
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "forget", return_value=status) as forget:
            response = self.client.post("/bluetooth/forget",
                                        json={"id": "AA:BB:CC:DD:EE:FF"})
        self.assertEqual(response.status_code, 200)
        forget.assert_called_once_with("AA:BB:CC:DD:EE:FF")
        with patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "start_pairing",
                          side_effect=bluetooth.BluetoothError("No adapter")):
            response = self.client.post("/bluetooth/pair", json={})
        self.assertEqual(response.status_code, 503)

    def test_bluetooth_actions_cue(self):
        status = {"available": True, "powered": True, "discoverable": False,
                  "pairable": False, "pairing": False, "adapter_name": "PianoBox Audio",
                  "devices": [], "connected": None, "message": ""}
        playback = {"available": True, "message": "", "outputs": [], "inputs": [],
                    "bluetooth": {"available": True, "streaming": False, "bridge": False}}
        address = "AA:BB:CC:DD:EE:FF"
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "start_pairing", return_value=status), \
             patch.object(app, "play_cue") as cue:
            self.assertEqual(self.client.post("/bluetooth/pair", json={}).status_code, 200)
            cue.assert_called_once_with("info")
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "set_powered", return_value=status), \
             patch.object(app, "play_cue") as cue:
            self.assertEqual(self.client.post(
                "/bluetooth/power", json={"enabled": True}).status_code, 200)
            cue.assert_called_once_with("success")
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "disconnect", return_value=status), \
             patch.object(app, "play_cue") as cue:
            self.assertEqual(self.client.post(
                "/bluetooth/disconnect", json={"id": address}).status_code, 200)
            cue.assert_called_once_with("success")
        with patch.object(app.bluetooth, "status", return_value=status), \
             patch.object(app, "engine_status", return_value=playback), \
             patch.object(app.bluetooth, "forget", return_value=None), \
             patch.object(app, "play_cue") as cue:
            self.assertEqual(self.client.post(
                "/bluetooth/forget", json={"id": address}).status_code, 200)
            cue.assert_called_once_with("success")

    def test_bluetooth_player_endpoint(self):
        status = {"available": True, "powered": True, "discoverable": False,
                  "pairable": False, "pairing": False, "adapter_name": "PianoBox Audio",
                  "devices": [], "connected": None, "message": "",
                  "player": {"status": "playing", "position_ms": 1000, "repeat": "off",
                             "shuffle": "off",
                             "track": {"title": "Song", "artist": "Band", "album": "",
                                       "genre": "", "duration_ms": 200000,
                                       "number_of_tracks": 0, "track_number": 0}}}
        playback = {"available": True, "message": "", "outputs": [], "inputs": [],
                    "bluetooth": {"available": True, "streaming": True, "bridge": True}}
        with patch.object(app.bluetooth, "media_control", return_value=status) as control, \
                patch.object(app, "engine_status", return_value=playback):
            response = self.client.post("/bluetooth/player", json={"action": "next"})
        self.assertEqual(response.status_code, 200)
        control.assert_called_once_with("next")
        self.assertEqual(response.json["player"]["track"]["title"], "Song")
        with patch.object(app.bluetooth, "media_control") as control, \
                patch.object(app, "engine_status", return_value=playback):
            self.assertEqual(self.client.post(
                "/bluetooth/player", json={"action": "skip"}).status_code, 400)
        control.assert_not_called()
        with patch.object(app.bluetooth, "media_control",
                          side_effect=bluetooth.BluetoothError("No media player.")):
            self.assertEqual(self.client.post(
                "/bluetooth/player", json={"action": "play"}).status_code, 409)

    def test_bluetooth_players_parse(self):
        objects = {
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/player0": {
                "org.bluez.MediaPlayer1": {
                    "Device": "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF",
                    "Status": "paused", "Position": 42000, "Repeat": "alltracks",
                    "Shuffle": "off",
                    "Track": {"Title": "Song", "Artist": "Band", "Album": "Record",
                              "Duration": 180000, "TrackNumber": 3, "NumberOfTracks": 9},
                }},
            "/org/bluez/hci0/dev_11_22_33_44_55_66/player0": {
                "org.bluez.MediaPlayer1": {"Status": "playing", "Position": 0, "Track": {}}},
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF": {"org.bluez.Device1": {}},
        }
        players = bluetooth._players(objects)
        self.assertEqual(len(players), 2)
        chosen = bluetooth._player_for(objects, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(chosen["status"], "paused")
        self.assertEqual(chosen["position_ms"], 42000)
        self.assertEqual(chosen["track"]["title"], "Song")
        self.assertEqual(chosen["track"]["duration_ms"], 180000)
        self.assertEqual(chosen["track"]["track_number"], 3)
        self.assertIsNone(bluetooth._player_for({}, "AA:BB:CC:DD:EE:FF"))

    def test_bluetooth_player_not_provided_title_is_empty(self):
        # Android's AVRCP stack sends "Not Provided" for a missing title
        # (nothing playing), which the Hub shows as "Nothing playing".
        def player(title):
            return {"org.bluez.MediaPlayer1": {"Status": "stopped", "Track": {"Title": title}}}

        objects = {
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/player0": player("Not Provided"),
            "/org/bluez/hci0/dev_11_22_33_44_55_66/player0": player("not provided"),
            "/org/bluez/hci0/dev_22_33_44_55_66_77/player0": player("Song"),
        }
        titles = {item["path"]: item["track"]["title"] for item in bluetooth._players(objects)}
        self.assertEqual(titles["/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/player0"], "")
        self.assertEqual(titles["/org/bluez/hci0/dev_11_22_33_44_55_66/player0"], "")
        self.assertEqual(titles["/org/bluez/hci0/dev_22_33_44_55_66_77/player0"], "Song")

    def test_bluetooth_start_pairing_restores_adapter_name(self):
        # A dongle reset can restore the controller's firmware name
        # (RTK_BT_5.0); starting pairing must put PianoBox Audio back.
        fake_dbus = types.SimpleNamespace(
            Boolean=lambda value: value, UInt32=lambda value: value,
            String=lambda value: value)
        for adapter, sets_alias in (
                ({"Powered": True, "Alias": "RTK_BT_5.0"}, True),
                ({"Powered": True, "Alias": "PianoBox Audio"}, False),
                ({"Powered": True, "Name": "PianoBox Audio"}, False)):
            objects = {"/org/bluez/hci0": {bluetooth.ADAPTER_INTERFACE: adapter}}
            changes = []
            with patch.object(bluetooth, "dbus", fake_dbus), \
                    patch.object(bluetooth, "_bus", return_value=object()), \
                    patch.object(bluetooth, "_objects", return_value=objects), \
                    patch.object(bluetooth, "_set", side_effect=lambda bus, path, name,
                                 value: changes.append((name, value))), \
                    patch.object(bluetooth, "status", return_value={}):
                bluetooth.start_pairing()
            self.assertEqual(("Alias", "PianoBox Audio") in changes, sets_alias)
            self.assertIn(("Discoverable", True), changes)
            self.assertIn(("Pairable", True), changes)

    def test_control_service_bluetooth_media_shortcuts(self):
        with patch.object(control_service.bluetooth, "media_control") as control, \
                patch.object(control_service, "_cue") as cue:
            for identifier in ("bluetooth_play_pause", "bluetooth_next", "bluetooth_previous",
                               "bluetooth_rewind", "bluetooth_fast_forward"):
                control_service.execute({"code": controls.ACTION_BY_ID[identifier]["code"]})
        self.assertEqual(control.call_args_list,
                         [call("play-pause"), call("next"), call("previous"),
                          call("rewind"), call("fast-forward")])
        cue.assert_not_called()
        with patch.object(control_service.bluetooth, "media_control",
                          side_effect=bluetooth.BluetoothError("No media player.")), \
                patch.object(control_service, "_cue") as cue:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["bluetooth_next"]["code"]})
        cue.assert_called_once_with("error")

    def test_controls_expose_defaults_and_pedals(self):
        data = self.client.get("/settings/controls").json
        self.assertEqual([item["id"] for item in data["actions"]], [item["id"] for item in controls.ACTIONS])
        self.assertTrue(all("group" not in item for item in data["actions"]))
        self.assertEqual({item["cc"] for item in data["pedals"]}, {64, 66, 67})
        self.assertEqual(dict(data["functions"]), dict(controls.PEDAL_FUNCTIONS))
        self.assertEqual(data["controls"], controls.default_controls())
        codes = [action["code"] for action in controls.ACTIONS]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertLessEqual(len(controls.ACTIONS), 128)
        self.assertEqual(len(controls.ACTIONS), 80)
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["controls"], controls.default_controls())
        self.assertEqual(values["controls"]["hotkey"], [])
        self.assertTrue(all(not inputs for inputs in values["controls"]["actions"].values()))

    def test_control_action_cues(self):
        for effect in ("preset", "preset_next", "preset_previous"):
            self.assertEqual(controls.immediate_cue(effect), "info")
        self.assertEqual(controls.immediate_cue("master_volume"), "none")
        self.assertEqual(controls.immediate_cue("metronome_toggle"), "none")
        self.assertEqual(controls.immediate_cue("metronome_tempo_reset"), "none")
        self.assertEqual(controls.immediate_cue("octave_shift"), "none")
        self.assertEqual(controls.immediate_cue("octave_shift_reset"), "none")
        self.assertEqual(controls.immediate_cue("bluetooth_rewind"), "none")
        self.assertEqual(controls.immediate_cue("recording_toggle"), "info")

    def test_controls_catalog_uses_signed_intervals(self):
        ids = {action["id"] for action in controls.ACTIONS}
        self.assertIn("transpose_plus_1", ids)
        self.assertIn("transpose_minus_1", ids)
        self.assertIn("transpose_reset", ids)
        self.assertNotIn("transpose_plus_2", ids)
        self.assertNotIn("display_keyboard_toggle", ids)

        def labels(prefixes):
            return [action["label"] for action in controls.ACTIONS
                    if action["id"].startswith(prefixes)]

        self.assertEqual(labels(("metronome_tempo_plus_", "metronome_tempo_minus_")), [
            "Metronome tempo +2 BPM", "Metronome tempo -2 BPM",
            "Metronome tempo +5 BPM", "Metronome tempo -5 BPM",
        ])
        self.assertEqual(labels(("track_volume_plus_5", "track_volume_minus_5")), [
            "Track volume +5%", "Track volume -5%",
        ])
        self.assertEqual(labels(("master_volume_plus_5", "master_volume_minus_5")), [
            "Master volume +5%", "Master volume -5%",
        ])
        self.assertTrue(all("group" not in action for action in controls.ACTIONS))
        self.assertEqual(controls.ACTION_BY_ID["metronome_tap"]["label"],
                         "Metronome tap tempo")
        self.assertEqual(controls.ACTION_BY_ID["metronome_sound_plus_1"]["label"],
                         "Metronome next click sound")
        self.assertEqual(controls.ACTION_BY_ID["metronome_sound_minus_1"]["label"],
                         "Metronome previous click sound")
        self.assertEqual(labels(("octave_shift_plus_", "octave_shift_minus_")), [
            "Octave shift +1", "Octave shift -1",
        ])
        self.assertEqual(controls.ACTION_BY_ID["octave_shift_reset"]["label"],
                         "Reset octave shift")
        self.assertEqual(controls.ACTION_BY_ID["metronome_tempo_reset"]["label"],
                         "Reset metronome tempo")
        self.assertEqual(controls.ACTION_BY_ID["metronome_beats_reset"]["label"],
                         "Reset metronome beats")
        self.assertEqual(controls.ACTION_BY_ID["metronome_sound_reset"]["label"],
                         "Reset metronome click sound")
        self.assertEqual(controls.ACTION_BY_ID["recording_jump_to_start"]["label"],
                         "Go to recording start")
        self.assertEqual(controls.ACTION_BY_ID["recording_jump_to_end"]["label"],
                         "Go to recording end")
        self.assertEqual(controls.ACTION_BY_ID["bluetooth_rewind"]["label"],
                         "Rewind Bluetooth playback")
        self.assertEqual(controls.ACTION_BY_ID["bluetooth_fast_forward"]["label"],
                         "Fast forward Bluetooth playback")
        self.assertEqual(controls.ACTION_BY_ID["track_repeat_a"]["label"],
                         "Set track repeat A")
        self.assertEqual(controls.ACTION_BY_ID["recording_play_pause"]["label"],
                         "Play or pause recording")
        self.assertEqual(controls.ACTION_BY_ID["bluetooth_pair"]["label"],
                         "Start or stop Bluetooth pairing")
        self.assertEqual(controls.ACTION_BY_ID["bluetooth_disconnect"]["label"],
                         "Disconnect Bluetooth device")
        self.assertEqual(labels(("track_seek_plus_", "track_seek_minus_")), [
            "Skip in track +2 s", "Skip in track -2 s",
            "Skip in track +5 s", "Skip in track -5 s",
        ])
        self.assertEqual(labels(("track_speed_plus_", "track_speed_minus_")), [
            "Track speed +0.05×", "Track speed -0.05×",
            "Track speed +0.1×", "Track speed -0.1×",
        ])

    def test_controls_persist_multiple_inputs_and_preset_slots(self):
        with state.database(write=True) as db:
            db.execute("INSERT INTO presets (id,name,split,position) VALUES (10,'Second',60,2)")
            db.execute("INSERT INTO presets (id,name,split,position) VALUES (11,'First',60,1)")
        form = self.control_payload(
            hotkey=[{"kind": "key", "value": 108}, {"kind": "pedal", "value": 67}],
            actions={
                "master_volume_plus_5": [
                    {"kind": "key", "value": 107},
                    {"kind": "pedal", "value": 64},
                    {"kind": "key", "value": 60},
                ],
            },
        )
        response = self.client.patch("/settings/controls", json=form)
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["controls"]["hotkey"], [
            {"kind": "key", "value": 108}, {"kind": "pedal", "value": 67}])
        self.assertEqual(values["controls"]["actions"]["master_volume_plus_5"], [
            {"kind": "key", "value": 107}, {"kind": "pedal", "value": 64},
            {"kind": "key", "value": 60}])
        published = json.loads(state.SNAPSHOT.read_text())
        actions = {item["code"]: item for item in published["controls"]["actions"]}
        self.assertEqual(actions[controls.ACTION_BY_ID["master_volume_plus_5"]["code"]]["inputs"],
                         values["controls"]["actions"]["master_volume_plus_5"])
        self.assertEqual(actions[controls.PRESET_BASE + 1]["preset"], 11)
        self.assertEqual(actions[controls.PRESET_BASE + 2]["preset"], 10)
        self.assertEqual(published["controls"]["pedal_functions"],
                         controls.DEFAULT_PEDAL_FUNCTIONS)

    def test_controls_allow_pedal_only_actions_without_hotkey(self):
        actions = {action["id"]: [] for action in controls.ACTIONS}
        actions["master_volume_plus_5"] = [{"kind": "pedal", "value": 64}]
        form = self.control_payload(hotkey=[], actions=actions)
        response = self.client.patch("/settings/controls", json=form)
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["controls"]["hotkey"], [])
        self.assertEqual(values["controls"]["actions"]["master_volume_plus_5"],
                         [{"kind": "pedal", "value": 64}])
        self.assertEqual(values["controls"]["actions"]["preset_8"], [])

    def test_controls_validation_rejects_conflicts_and_invalid_inputs(self):
        conflict = self.control_payload(actions={
            "master_volume_plus_5": [{"kind": "key", "value": 106}],
            "master_volume_minus_5": [{"kind": "key", "value": 106}],
        })
        self.assertEqual(self.client.patch("/settings/controls", json=conflict).status_code, 400)
        no_hotkey = self.control_payload(hotkey=[], actions={
            "master_volume_plus_5": [{"kind": "key", "value": 106}],
        })
        self.assertEqual(self.client.patch("/settings/controls", json=no_hotkey).status_code, 400)
        invalid_key = self.control_payload(actions={
            "master_volume_plus_5": [{"kind": "key", "value": 109}],
        })
        self.assertEqual(self.client.patch("/settings/controls", json=invalid_key).status_code, 400)
        invalid_pedal = self.control_payload(actions={
            "master_volume_plus_5": [{"kind": "pedal", "value": 65}],
        })
        self.assertEqual(self.client.patch("/settings/controls", json=invalid_pedal).status_code, 400)
        duplicate = self.control_payload(actions={
            "master_volume_plus_5": [{"kind": "key", "value": 107}, {"kind": "key", "value": 107}],
        })
        self.assertEqual(self.client.patch("/settings/controls", json=duplicate).status_code, 400)
        invalid_function = self.control_payload(
            pedal_functions={"64": "sustain", "66": "sostenuto", "67": "loud"})
        self.assertEqual(self.client.patch("/settings/controls", json=invalid_function).status_code, 400)

    def test_pedal_functions_can_all_be_sustain(self):
        functions = {"64": "sustain", "66": "sustain", "67": "sustain"}
        response = self.client.patch("/settings/controls",
                                    json=self.control_payload(pedal_functions=functions))
        self.assertEqual(response.status_code, 200)
        published = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(published["controls"]["pedal_functions"], functions)

    def test_pedal_functions_can_be_none(self):
        functions = {"64": "none", "66": "sostenuto", "67": "una_corda"}
        response = self.client.patch("/settings/controls",
                                     json=self.control_payload(pedal_functions=functions))
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["controls"]["pedal_functions"], functions)
        published = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(published["controls"]["pedal_functions"], functions)
        # Normalizing a saved value keeps "none" instead of falling back.
        self.assertEqual(controls.normalize_controls(values["controls"])["pedal_functions"],
                         functions)

    def test_performance_default_follows_board(self):
        self.assertEqual(performance.default_polyphony("Raspberry Pi 4 Model B Rev 1.5"), 32)
        self.assertEqual(performance.default_polyphony("Raspberry Pi 400 Rev 1.0"), 32)
        self.assertEqual(performance.default_polyphony("Raspberry Pi 5 Model B Rev 1.0"), 64)
        self.assertEqual(performance.default_polyphony("Orange Pi 5"), 64)
        self.assertEqual(performance.default_polyphony(""), 64)

    def test_performance_api_and_defaults(self):
        data = self.client.get("/settings/performance").json
        self.assertEqual(data["buffers"], list(performance.BUFFER_SIZES))
        self.assertEqual(data["periods"], list(performance.PERIOD_COUNTS))
        self.assertEqual(data["polyphonies"], list(performance.POLYPHONIES))
        self.assertEqual(data["resolved"]["buffer"], data["recommended"]["buffer"])
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(data["performance"], {
            "buffer": 0, "periods": 0, "polyphony": performance.DEFAULT_POLYPHONY})
        self.assertEqual(values["performance"], {
            "buffer": 0, "periods": 0, "polyphony": performance.DEFAULT_POLYPHONY})

    def test_performance_saves_and_publishes(self):
        with patch.object(app, "reload_engine") as reload:
            response = self.client.patch("/settings/performance", json={
                "buffer": 256, "periods": 2, "polyphony": 96,
            })
        self.assertEqual(response.status_code, 200)
        reload.assert_called_once()
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["performance"], {"buffer": 256, "periods": 2, "polyphony": 96})
        published = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(published["performance"], values["performance"])

        with patch.object(app, "reload_engine") as reload:
            response = self.client.patch("/settings/performance", json={
                "buffer": 512, "periods": 3, "polyphony": 96,
            })
        self.assertEqual(response.status_code, 200)
        reload.assert_not_called()

    def test_performance_change_resets_xruns(self):
        with patch.object(app, "engine_status", return_value={"available": True}), \
             patch.object(app, "reload_engine"), \
             patch.object(app, "engine", return_value={"ok": True}) as engine:
            response = self.client.patch("/settings/performance", json={"buffer": 256})
        self.assertEqual(response.status_code, 200)
        engine.assert_called_once_with("reset-xruns")

        with patch.object(app, "engine_status", return_value={"available": True}), \
             patch.object(app, "reload_engine"), \
             patch.object(app, "engine", return_value={"ok": True}) as engine:
            response = self.client.patch("/settings/performance", json={"buffer": 256})
        self.assertEqual(response.status_code, 200)
        engine.assert_not_called()

    def test_performance_validation(self):
        for form in (
            {"buffer": 100, "periods": 3, "polyphony": 64},
            {"buffer": 512, "periods": 5, "polyphony": 64},
            {"buffer": 512, "periods": 3, "polyphony": 48},
        ):
            self.assertEqual(self.client.patch("/settings/performance", json=form).status_code, 400)
        with patch.object(app, "reload_engine"):
            self.assertEqual(self.client.patch("/settings/performance", json={
                "buffer": 2048, "periods": 4, "polyphony": 256,
            }).status_code, 200)

    def test_performance_partial_update_preserves_other_settings(self):
        target = {"buffer": 256, "periods": 2, "polyphony": 96}
        with patch.object(app, "reload_engine"):
            self.assertEqual(self.client.patch("/settings/performance", json=target).status_code, 200)
            result = self.client.patch("/settings/performance", json={"periods": 3})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["performance"], target | {"periods": 3})

    def test_performance_recommendation_uses_device_ranges(self):
        ranges = performance.parse_hw_params(
            "PERIOD_SIZE: [16 4096]\nPERIODS: [2 8]\nBUFFER_SIZE: [64 65536]\n")
        self.assertEqual(performance.recommend(ranges),
                         {"buffer": 512, "periods": 3,
                          "polyphony": performance.DEFAULT_POLYPHONY})
        self.assertEqual(performance.recommend({
            "PERIOD_SIZE": (1024, 4096), "PERIODS": (4, 8),
            "BUFFER_SIZE": (4096, 65536),
        }), {"buffer": 1024, "periods": 4,
             "polyphony": performance.DEFAULT_POLYPHONY})
        self.assertEqual(performance.recommend({}), {
            "buffer": 512, "periods": 3,
            "polyphony": performance.DEFAULT_POLYPHONY})
        self.assertEqual(performance.resolve(
            {"buffer": 0, "periods": 0, "polyphony": 96},
            {"buffer": 256, "periods": 2}),
            {"buffer": 256, "periods": 2, "polyphony": 96})

    def test_engine_service_queries_output_capabilities_without_playback(self):
        device = "hw:CARD=Test,DEV=0"
        command = [engine_service.RELEASE / "bin/pianobox-engine", "--output-capabilities", device]
        output = "PERIOD_SIZE: [128 1024]\nPERIODS: [2 4]\nBUFFER_SIZE: [256 4096]\n"
        result = subprocess.CompletedProcess(command, 0, stdout=output, stderr="")
        with patch.object(engine_service.subprocess, "run", return_value=result) as run:
            self.assertEqual(engine_service.device_capabilities(device), {
                "PERIOD_SIZE": (128, 1024), "PERIODS": (2, 4), "BUFFER_SIZE": (256, 4096),
            })
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], command)

        result = subprocess.CompletedProcess(command, 1, stdout=output, stderr="Device busy")
        with patch.object(engine_service.subprocess, "run", return_value=result):
            self.assertEqual(engine_service.device_capabilities(device), {})
        with patch.object(engine_service.subprocess, "run",
                          side_effect=subprocess.TimeoutExpired(command, 4)):
            self.assertEqual(engine_service.device_capabilities(device), {})

    def test_engine_service_recommendation_caches_device_ranges(self):
        engine_service.RECOMMENDATIONS.clear()
        self.addCleanup(engine_service.RECOMMENDATIONS.clear)
        ranges = {"PERIOD_SIZE": (1024, 4096), "PERIODS": (4, 8),
                  "BUFFER_SIZE": (4096, 65536)}
        with patch.object(engine_service, "device_capabilities", return_value=ranges):
            self.assertEqual(engine_service.recommendation("hw:test"), {
                "buffer": 1024, "periods": 4,
                "polyphony": performance.DEFAULT_POLYPHONY})
        with patch.object(engine_service, "device_capabilities") as capabilities:
            self.assertEqual(engine_service.recommendation("hw:test"), {
                "buffer": 1024, "periods": 4,
                "polyphony": performance.DEFAULT_POLYPHONY})
            capabilities.assert_not_called()

    def test_engine_service_caches_output_enumeration(self):
        output = "card 0: Test [Test Device], device 0: USB Audio [USB Audio]\n"
        result = subprocess.CompletedProcess(["aplay", "-l"], 0, stdout=output, stderr="")
        with patch.object(engine_service.subprocess, "run", return_value=result) as run:
            first = engine_service.playback_outputs(refresh=True)
            second = engine_service.playback_outputs()
        run.assert_called_once()
        self.assertEqual(first, [{"id": "hw:CARD=Test,DEV=0",
                                  "name": "Test Device · USB Audio [USB Audio]", "hdmi": False}])
        self.assertEqual(second, first)

    def test_engine_service_honours_bluetooth_install_choice(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PIANOBOX_BLUETOOTH", None)
            self.assertTrue(engine_service.bluetooth_enabled())
        with patch.dict(os.environ, {"PIANOBOX_BLUETOOTH": "0"}):
            self.assertFalse(engine_service.bluetooth_enabled())
        with patch.dict(os.environ, {"PIANOBOX_BLUETOOTH": "1"}):
            self.assertTrue(engine_service.bluetooth_enabled())

    def test_jack_server_name_does_not_collide_with_engine_client(self):
        # engine/main.cpp opens its client as "pianobox-engine" and libjack
        # unlinks /dev/shm/jack_<client>_999_0 on open; a matching server name
        # would delete the server socket so the Bluetooth MIDI bridge and
        # Bluetooth audio clients cannot connect.
        self.assertNotEqual(engine_service.JACK, "pianobox-engine")

    def test_power_normalization(self):
        self.assertEqual(power.normalize(None), power.defaults())
        self.assertEqual(power.normalize({"sleep_minutes": 30}), {"sleep_minutes": 30})
        self.assertEqual(power.normalize({"sleep_minutes": 5}), power.defaults())
        self.assertEqual(power.normalize({"sleep_minutes": "30"}), power.defaults())

    def test_power_setting_and_validation(self):
        response = self.client.get("/settings/power")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"power": {"sleep_minutes": 0},
                                         "sleep_minutes": [0, 15, 30, 60, 120]})
        response = self.client.patch("/settings/power", json={"sleep_minutes": 30})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["power"], {"sleep_minutes": 30})
        with state.database() as db:
            self.assertEqual(state.settings(db)["power"], {"sleep_minutes": 30})
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["power"],
                         {"sleep_minutes": 30})
        for payload in ({"sleep_minutes": 5}, {"sleep_minutes": "30"}, {}, {"other": 1}):
            self.assertEqual(self.client.patch("/settings/power", json=payload).status_code, 400)

    def test_status_reports_sleeping_audio(self):
        (state.RUNTIME / "runtime.json").write_text(json.dumps({
            "outputs": [], "output": "", "message": "Audio is sleeping.",
            "sleeping": True}))
        response = self.client.get("/status")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json["available"])
        self.assertTrue(response.json["sleeping"])
        self.assertEqual(response.json["message"], "Audio is sleeping.")

    def test_wake_audio_without_a_waiting_service(self):
        self.assertFalse(state.engine_online())
        self.assertFalse(state.wake_audio())
        (state.RUNTIME / "control.sock").touch()
        self.assertTrue(state.engine_online())
        self.assertTrue(state.wake_audio())

    def test_tracking_poll_reports_engine_availability(self):
        self.assertTrue(tracking.Tracker(read_keys=lambda: [{"key": 60}]).poll())

        def offline():
            raise OSError("offline")

        self.assertFalse(tracking.Tracker(read_keys=offline).poll())

    def test_empty_job_queue_does_not_open_the_database_for_writing(self):
        writes = []
        database = jobs.database

        def record(*, write=False):
            writes.append(write)
            return database(write=write)

        with patch.object(jobs, "database", side_effect=record):
            self.assertIsNone(jobs.claim())
        self.assertEqual(writes, [False])

    def _queue_job(self, job_id, kind, status="queued", attempts=0):
        with state.database(write=True) as db:
            db.execute(
                "INSERT INTO jobs (id,kind,status,name,attempts) VALUES (?,?,?,?,?)",
                (job_id, kind, status, job_id, attempts))

    def _job_status(self, job_id):
        with state.database() as db:
            return db.execute("SELECT status,message,attempts,updated FROM jobs WHERE id=?",
                              (job_id,)).fetchone()

    def test_lane_claim_only_claims_its_kinds(self):
        self._queue_job("lane-library", "library")
        self._queue_job("lane-suggest", "suggest_gain")
        claimed = jobs.claim(("suggest_gain",))
        self.assertEqual(claimed["id"], "lane-suggest")
        row = self._job_status("lane-suggest")
        self.assertEqual((row["status"], row["attempts"]), ("running", 1))
        self.assertIsNotNone(row["updated"])
        self.assertIsNone(jobs.claim(("render",)))
        self.assertEqual(jobs.claim()["id"], "lane-library")

    def test_suggest_lane_runs_while_import_is_blocked(self):
        self._queue_job("blocked-import", "library")
        self._queue_job("quick-suggest", "suggest_gain")
        import_entered, release_import, suggest_done = Event(), Event(), Event()

        def blocked_import(job):
            import_entered.set()
            release_import.wait(10)

        def quick_suggest(job):
            suggest_done.set()

        stop = Event()
        threads = [
            threading.Thread(target=worker._lane_loop, args=("imports", ("library",), stop),
                             daemon=True),
            threading.Thread(target=worker._lane_loop, args=("analysis", ("suggest_gain",), stop),
                             daemon=True),
        ]
        with patch.object(worker, "import_library", side_effect=blocked_import), \
                patch.object(worker, "suggest_gain", side_effect=quick_suggest):
            for thread in threads:
                thread.start()
            try:
                self.assertTrue(import_entered.wait(5))
                self.assertTrue(suggest_done.wait(5))
            finally:
                release_import.set()
                stop.set()
                for thread in threads:
                    thread.join(5)
        self.assertTrue(all(not thread.is_alive() for thread in threads))

    def test_watchdog_expires_only_stale_running_jobs(self):
        self._queue_job("stale-suggest", "suggest_gain", status="running")
        self._queue_job("poison-library", "library", status="running",
                        attempts=jobs.MAX_ATTEMPTS)
        self._queue_job("fresh-render", "render", status="running")
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET updated=unixepoch()-10000 "
                       "WHERE id IN ('stale-suggest','poison-library')")
        worker.watchdog_once()
        stale = self._job_status("stale-suggest")
        self.assertEqual(stale["status"], "canceled")
        self.assertIn("stopped responding", stale["message"])
        self.assertEqual(self._job_status("poison-library")["status"], "failed")
        self.assertEqual(self._job_status("fresh-render")["status"], "running")

    def test_watchdog_kills_registered_process_group(self):
        self._queue_job("stale-render", "render", status="running")
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET updated=unixepoch()-10000 WHERE id='stale-render'")
        process = subprocess.Popen(["sleep", "30"], start_new_session=True)
        worker._register_process("stale-render", process.pid)
        self.addCleanup(worker._unregister_process, "stale-render")
        try:
            worker.watchdog_once()
            self.assertNotEqual(process.wait(timeout=5), 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        self.assertEqual(self._job_status("stale-render")["status"], "canceled")

    def test_watchdog_restarts_worker_when_job_ignores_cancellation(self):
        self._queue_job("stuck-job", "library", status="canceled")
        waited = Event()
        thread = threading.Thread(target=lambda: waited.wait(30), daemon=True)
        thread.start()
        worker._ACTIVE["stuck-job"] = {
            "thread": thread, "deadline": time.monotonic() - 1}
        self.addCleanup(worker._ACTIVE.pop, "stuck-job", None)
        self.addCleanup(waited.set)
        exits = []
        worker.watchdog_once(exit_fn=exits.append)
        self.assertEqual(exits, [1])

    def test_cleanup_startup_fails_jobs_that_exhausted_attempts(self):
        self._queue_job("poison", "library", status="running", attempts=jobs.MAX_ATTEMPTS)
        self._queue_job("retryable", "library", status="running", attempts=1)
        jobs.cleanup_startup()
        self.assertEqual(self._job_status("poison")["status"], "failed")
        self.assertEqual(self._job_status("retryable")["status"], "queued")

    def test_missing_controls_use_defaults(self):
        with state.database(write=True) as db:
            loaded = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
            loaded.pop("controls", None)
            db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(loaded),))
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["controls"], controls.default_controls())

    def test_status_includes_volume(self):
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {
                "volumes": values["volumes"] | {"master": 37}})
        response = self.client.get("/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["volumes"]["master"], 37)

    def test_status_reports_the_age_of_the_engine_sample(self):
        sampled = time.monotonic() - 0.4
        playback = {"available": True, "sampled_at": sampled}
        with patch.object(app, "engine_status", return_value=playback):
            status = self.client.get("/status").json
        self.assertNotIn("sampled_at", status)
        self.assertGreaterEqual(status["engine_age"], 0.39)
        self.assertLess(status["engine_age"], 2.0)

    def test_event_stream_does_not_restream_just_for_a_new_sample_age(self):
        snapshot = {"available": True, "engine_age": 0.2, "volumes": {}, "track": {}}
        with patch.object(events, "INTERVAL", 0), patch.object(events, "KEY_INTERVAL", 0), \
                patch.object(events, "HEARTBEAT", 0), patch.object(events.time, "monotonic", return_value=0), \
                patch.object(events.time, "sleep"), \
                patch.object(app, "status_snapshot",
                             side_effect=lambda *_args: dict(snapshot)):
            with self.client.get("/events?keys=0", buffered=False) as stream:
                frames = iter(stream.response)
                self.assertIn(b'"engine_age":0.2', next(frames))
                # The age always changes. It must not be part of the equality
                # check, or an idle device would stream status every interval.
                for _ in range(3):
                    self.assertNotIn(b"event: status", next(frames))

    def activity_moment(self, year, month, day, hour=0, minute=0, second=0):
        return int(datetime(year, month, day, hour, minute, second).timestamp())

    def test_automatic_activity_session_and_histogram(self):
        base = self.activity_moment(2026, 2, 2, 9)
        tracker = tracking.Tracker(read_keys=lambda: [])
        tracker.observe([{"key": 60, "velocity": 80}], base)
        tracker.observe([{"key": 64, "velocity": 80}], base + 20)
        tracker.observe([{"key": 67, "velocity": 80}], base + 40)
        with state.database() as db:
            self.assertEqual(tracking.summary(db, base + 40)["today_seconds"], 0)
        tracker.observe([{"key": 67, "velocity": 80}], base + 61)
        with state.database() as db:
            summary = tracking.summary(db, base + 61)
        self.assertEqual(summary["today_seconds"], 61)
        self.assertEqual(summary["active"]["started"], base)
        self.assertEqual(summary["active"]["elapsed"], 61)
        tracker.observe([], base + 70)
        tracker.observe([], base + 61 + tracking.IDLE_GAP_SECONDS)
        with state.database() as db:
            summary = tracking.summary(db, base + 61 + tracking.IDLE_GAP_SECONDS)
            day = tracking.day_detail(db, datetime(2026, 2, 2).date(), base + 400)
        self.assertIsNone(summary["active"])
        self.assertEqual(summary["today_seconds"], 61)
        self.assertEqual(day["seconds"], 61)
        self.assertEqual(day["hours"][9], 61)
        self.assertEqual(sum(day["hours"]), day["seconds"])
        self.assertEqual(day["sessions"][0]["start"], "9:00 AM")
        self.assertEqual(day["sessions"][0]["end"], "9:01 AM")

    def test_automatic_activity_counts_repeated_chords(self):
        base = self.activity_moment(2026, 2, 2, 9)
        tracker = tracking.Tracker(read_keys=lambda: [])
        chord = [{"key": 60, "velocity": 80}, {"key": 64, "velocity": 80}]
        tracker.observe(chord, base)
        tracker.observe([], base + 5)
        tracker.observe(chord, base + 10)
        tracker.observe([], base + 15)
        tracker.observe(chord, base + 62)
        with state.database() as db:
            summary = tracking.summary(db, base + 62)
        self.assertEqual(summary["today_seconds"], 62)
        self.assertEqual(summary["active"]["started"], base)

    def test_automatic_activity_ignores_short_bursts(self):
        base = self.activity_moment(2026, 2, 2, 9)
        tracker = tracking.Tracker(read_keys=lambda: [])
        tracker.observe([{"key": 60, "velocity": 80}], base)
        tracker.observe([{"key": 64, "velocity": 80}], base + 10)
        tracker.observe([], base + 20)
        tracker.observe([], base + 10 + tracking.IDLE_GAP_SECONDS)
        with state.database() as db:
            summary = tracking.summary(db, base + 400)
        self.assertEqual(summary["today_seconds"], 0)
        self.assertIsNone(summary["active"])

    def test_automatic_activity_restart_closes_at_last_activity(self):
        base = self.activity_moment(2026, 2, 2, 9)
        with state.database(write=True) as db:
            db.execute("INSERT INTO activity_sessions (started,last_activity) VALUES (?,?)",
                       (base, base + 120))
        tracking.finish_open_sessions()
        with state.database() as db:
            row = db.execute("SELECT * FROM activity_sessions").fetchone()
            summary = tracking.summary(db, base + 3600)
        self.assertEqual(row["ended"], base + 120)
        self.assertIsNone(summary["active"])
        self.assertEqual(summary["today_seconds"], 120)

    def test_tracking_split_sessions_at_midnight_and_hours(self):
        first_start = self.activity_moment(2026, 2, 1, 23, 50)
        first_end = self.activity_moment(2026, 2, 2, 0, 20)
        second_start = self.activity_moment(2026, 2, 2, 9)
        second_end = self.activity_moment(2026, 2, 2, 10, 15)
        with state.database(write=True) as db:
            db.executemany(
                "INSERT INTO activity_sessions (started,last_activity,ended) VALUES (?,?,?)",
                [(first_start, first_end, first_end),
                 (second_start, second_end, second_end)])
        moment = self.activity_moment(2026, 2, 2, 12)
        with state.database() as db:
            first = tracking.day_detail(db, datetime(2026, 2, 1).date(), moment)
            second = tracking.day_detail(db, datetime(2026, 2, 2).date(), moment)
            month = tracking.month_detail(db, "2026-02", moment)
        self.assertEqual(first["seconds"], 600)
        self.assertEqual(first["hours"][23], 600)
        self.assertEqual(first["sessions"][0]["start"], "11:50 PM")
        self.assertEqual(first["sessions"][0]["end"], "12:00 AM")
        self.assertEqual(second["seconds"], 5700)
        self.assertEqual(second["hours"][0], 1200)
        self.assertEqual(second["hours"][9], 3600)
        self.assertEqual(second["hours"][10], 900)
        self.assertEqual(sum(second["hours"]), second["seconds"])
        days = {day["day"]: day for day in month["days"]}
        self.assertEqual(days["2026-02-01"]["seconds"], 600)
        self.assertEqual(days["2026-02-02"]["seconds"], 5700)
        self.assertEqual(days["2026-02-02"]["sessions"], 2)

    def test_tracking_api_and_validation(self):
        response = self.client.get("/tracking")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertIn("day", response.json)
        self.assertEqual(response.json["today_seconds"], 0)
        self.assertIsNone(response.json["active"])
        month = self.client.get("/tracking/months/2026-02")
        self.assertEqual(month.status_code, 200, month.get_data(as_text=True))
        self.assertEqual(month.json["label"], "February 2026")
        self.assertEqual(len(month.json["days"]), 28)
        day = self.client.get("/tracking/days/2026-02-02")
        self.assertEqual(day.status_code, 200, day.get_data(as_text=True))
        self.assertEqual(day.json["hours"], [0] * 24)
        self.assertEqual(self.client.get("/tracking/days/not-a-day").status_code, 400)
        self.assertEqual(self.client.get("/tracking/months/2026-13").status_code, 400)

    def test_metronome_defaults_and_limits(self):
        with state.database() as db:
            self.assertEqual(state.settings(db)["metronome"], metronome.defaults())
        data = self.client.get("/metronome").json
        self.assertEqual(data["metronome"], metronome.defaults())
        self.assertEqual(data["sounds"], metronome.sound_options())
        self.assertEqual(len(data["sounds"]), 60)
        self.assertEqual(data["sounds"][0],
                         {"value": 1, "label": "Metronome Quartz"})
        self.assertEqual(data["limits"]["bpm"], [30, 500])
        self.assertEqual(data["limits"]["beats"], [0, 12])

    def test_metronome_catalog_matches_engine_samples(self):
        project = Path(__file__).resolve().parents[1]
        source = (project / "engine/metronome.c").read_text()
        expected = [f"{stem}_{variant}.wav"
                    for _, _, stem in metronome.METRONOME_SOUNDS
                    for variant in ("hi", "lo")]
        self.assertEqual(re.findall(r'"([^"]+\.wav)"', source), expected)
        with zipfile.ZipFile(project / "assets/Metronomes.zip") as bundle:
            self.assertEqual(sorted(name for name in bundle.namelist()
                                    if name.endswith(".wav")), sorted(expected))

    def test_metronome_sound_cycles_through_catalog(self):
        for current, delta, expected in ((1, 1, 2), (60, 1, 1), (2, -1, 1), (1, -1, 60)):
            with state.database(write=True) as db:
                values = state.settings(db)
                values["metronome"] = values["metronome"] | {"sound": current}
                state.save_settings(db, values)
            self.assertEqual(metronome.change_sound(delta), expected)

    def test_metronome_settings_publish(self):
        response = self.client.patch("/metronome", json={
            "bpm": 500, "beats": 3, "sound": 2,
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        expected = {"bpm": 500, "beats": 3, "sound": 2}
        self.assertEqual(response.json["metronome"], expected)
        with state.database() as db:
            self.assertEqual(state.settings(db)["metronome"], expected)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["metronome"], expected)

    def test_metronome_validation_and_status(self):
        for payload in ({"bpm": 29}, {"bpm": 501}, {"beats": 13}, {"sound": 61},
                        {"sound": 0}, {"sound": True}, {"other": 1}, {"bpm": True}, {}):
            response = self.client.patch("/metronome", json=payload)
            self.assertEqual(response.status_code, 400, payload)
        status = self.client.get("/metronome")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json["metronome"], metronome.defaults())
        self.assertFalse(status.json["enabled"])
        self.assertFalse(status.json["available"])

    def test_metronome_tap_uses_audio_clock(self):
        metronome.reset_taps()
        first = metronome.tap(now=10.0)
        self.assertEqual(first, {"bpm": 120, "taps": 1})
        second = metronome.tap(now=10.4)
        self.assertEqual(second, {"bpm": 150, "taps": 2})
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["metronome"]["bpm"], 150)
        self.assertNotIn("metronome_taps_midi", values)
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertNotIn("metronome_taps_midi", snapshot)
        self.assertEqual(snapshot["metronome"]["bpm"], 150)
        reset = metronome.tap(now=20.0)
        self.assertEqual(reset["taps"], 1)

    def test_metronome_play_uses_engine_control(self):
        with patch.object(app, "engine", return_value={"ok": True, "enabled": True}) as control:
            response = self.client.post("/metronome/play", json={"enabled": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"enabled": True})
        control.assert_called_once_with("metronome", enabled=True)
        with patch.object(app, "engine", side_effect=OSError("offline")):
            self.assertEqual(self.client.post("/metronome/play",
                                              json={"enabled": False}).status_code, 503)
        with patch.object(app, "engine", return_value={"ok": False, "error": "No"}):
            self.assertEqual(self.client.post("/metronome/play",
                                              json={"enabled": True}).status_code, 409)
        self.assertEqual(self.client.post("/metronome/play", json={}).status_code, 400)

    def test_missing_metronome_uses_defaults(self):
        with state.database(write=True) as db:
            loaded = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
            loaded.pop("metronome", None)
            db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(loaded),))
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["metronome"], metronome.defaults())

    def test_control_service_dispatches_metronome_actions(self):
        with patch.object(control_service.metronome, "tap") as tap, \
                patch.object(control_service.metronome, "adjust_beats",
                             return_value=(4, True)) as beats:
            control_service.execute({"code": controls.ACTION_BY_ID["metronome_tap"]["code"], "preset": 0, "time": 12.5})
            control_service.execute({"code": controls.ACTION_BY_ID["metronome_beats_plus_1"]["code"], "preset": 0})
            control_service.execute({"code": controls.ACTION_BY_ID["metronome_beats_minus_1"]["code"], "preset": 0})
        tap.assert_called_once_with(now=12.5)
        self.assertEqual(beats.call_args_list, [call(1), call(-1)])

    def test_control_service_toggles_metronome(self):
        with patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.execute({"code": controls.ACTION_BY_ID["metronome_toggle"]["code"], "preset": 0})
        engine.assert_called_once_with("metronome", toggle=True)
        with patch.object(state, "engine", side_effect=OSError("offline")) as engine:
            control_service.execute({"code": controls.ACTION_BY_ID["metronome_toggle"]["code"], "preset": 0})
        engine.assert_called_once_with("metronome", toggle=True)

    def test_control_service_tap_tempo_and_beats_persist(self):
        control_service.execute({"code": controls.ACTION_BY_ID["metronome_tap"]["code"], "preset": 0, "time": 5.0})
        control_service.execute({"code": controls.ACTION_BY_ID["metronome_tap"]["code"], "preset": 0, "time": 5.4})
        control_service.execute({"code": controls.ACTION_BY_ID["metronome_beats_plus_1"]["code"], "preset": 0})
        with state.database() as db:
            values = state.settings(db)["metronome"]
        self.assertEqual(values["bpm"], 150)
        self.assertEqual(values["beats"], 5)
        control_service.execute({"code": controls.ACTION_BY_ID["metronome_beats_minus_1"]["code"], "preset": 0})
        control_service.execute({"code": controls.ACTION_BY_ID["metronome_beats_minus_1"]["code"], "preset": 0})
        with state.database() as db:
            self.assertEqual(state.settings(db)["metronome"]["beats"], 3)

    def set_master_volume(self, volume):
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {
                "volumes": values["volumes"] | {"master": volume}})

    def test_control_service_steps_volume(self):
        self.set_master_volume(50)
        with patch.object(state, "engine", return_value={"ok": True}) as engine:
            self.assertEqual(control_service.adjust_master_volume(control_service.VOLUME_STEP), 55)
            engine.assert_not_called()
        with state.database() as db:
            self.assertEqual(state.settings(db)["volumes"]["master"], 55)
        self.set_master_volume(95)
        with patch.object(state, "engine", return_value={"ok": True}):
            self.assertEqual(control_service.adjust_master_volume(control_service.VOLUME_STEP), 100)
        self.set_master_volume(5)
        with patch.object(state, "engine", return_value={"ok": True}):
            self.assertEqual(control_service.adjust_master_volume(-control_service.VOLUME_STEP), 0)

    def test_control_service_selects_presets(self):
        with state.database(write=True) as db:
            db.execute("INSERT INTO presets (id,name,split,position) VALUES (7,'Seven',60,1)")
        with patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.select_preset(7)
        engine.assert_called_once_with("play", kind="preset", id=7, cue=False)
        with state.database() as db:
            self.assertEqual(state.settings(db)["selection"], {"kind": "preset", "id": 7})
        with state.database(write=True) as db:
            state.save_settings(db, state.settings(db) | {"selection": {"kind": "", "id": 0}})
        with patch.object(state, "engine", return_value={"ok": False}) as engine, \
                patch.object(control_service, "_cue") as cue:
            control_service.select_preset(7)
        engine.assert_called_once_with("play", kind="preset", id=7, cue=False)
        cue.assert_called_once_with("error")
        with state.database() as db:
            self.assertEqual(state.settings(db)["selection"], {"kind": "", "id": 0})
        with patch.object(state, "engine") as engine, \
                patch.object(control_service, "_cue") as cue:
            control_service.select_preset(0)
        engine.assert_not_called()
        cue.assert_called_once_with("error")

    def test_control_service_selects_relative_presets(self):
        with state.database(write=True) as db:
            db.execute("INSERT INTO presets (id,name,split,position) VALUES (7,'Seven',60,1)")
            db.execute("INSERT INTO presets (id,name,split,position) VALUES (8,'Eight',60,2)")
        with patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.execute({"code": controls.ACTION_BY_ID["preset_next"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["preset_next"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["preset_previous"]["code"]})
        self.assertEqual(engine.call_args_list, [
            call("play", kind="preset", id=7, cue=False),
            call("play", kind="preset", id=8, cue=False),
            call("play", kind="preset", id=7, cue=False),
        ])

    def test_control_service_cues_error_when_track_fails(self):
        with patch.object(state, "engine", return_value={"ok": False}) as engine, \
                patch.object(control_service, "_cue") as cue:
            control_service.track_control("track-stop")
        engine.assert_called_once_with("track-stop")
        cue.assert_called_once_with("error")

    def test_control_service_cues_error_at_limits(self):
        self.set_master_volume(100)
        with patch.object(control_service, "_cue") as cue:
            self.assertEqual(control_service.adjust_master_volume(control_service.VOLUME_STEP), 100)
        cue.assert_called_once_with("error")
        self.set_master_volume(0)
        with patch.object(control_service, "_cue") as cue:
            self.assertEqual(control_service.adjust_master_volume(-control_service.VOLUME_STEP), 0)
        cue.assert_called_once_with("error")

        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {"pitch": values["pitch"] | {"transpose": 12},
                                              "metronome": values["metronome"] | {"bpm": 500,
                                                                                  "beats": 12}})
        with patch.object(control_service, "_cue") as cue:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["transpose_plus_1"]["code"]})
            control_service.execute(
                {"code": controls.ACTION_BY_ID["metronome_tempo_plus_5"]["code"]})
            control_service.execute(
                {"code": controls.ACTION_BY_ID["metronome_beats_plus_1"]["code"]})
        self.assertEqual(cue.call_args_list, [call("error"), call("error"), call("error")])

    def test_control_service_cues_error_when_recording_is_missing(self):
        with patch.object(control_service, "_cue") as cue:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["recording_play_pause"]["code"]})
        cue.assert_called_once_with("error")

    def test_bluetooth_action_cues_error(self):
        cue = MagicMock()

        def fail():
            raise bluetooth.BluetoothError("Bluetooth isn’t available.")

        with self.assertRaises(bluetooth.BluetoothError):
            actions.bluetooth_action(cue, fail)
        cue.assert_called_once_with("error")

    def test_control_service_adjusts_tempo_and_sound(self):
        def run(identifier):
            control_service.execute({"code": controls.ACTION_BY_ID[identifier]["code"]})

        run("metronome_tempo_plus_5")
        run("metronome_tempo_minus_2")
        with state.database() as db:
            metronome_values = state.settings(db)["metronome"]
        self.assertEqual(metronome_values["bpm"], 123)
        run("metronome_sound_plus_1")
        with state.database() as db:
            self.assertEqual(state.settings(db)["metronome"]["sound"], 2)
        run("metronome_sound_minus_1")
        with state.database() as db:
            self.assertEqual(state.settings(db)["metronome"]["sound"], 1)
        run("metronome_beats_plus_1")
        run("metronome_beats_plus_1")
        run("metronome_sound_plus_1")
        run("metronome_tempo_reset")
        run("metronome_beats_reset")
        run("metronome_sound_reset")
        with state.database() as db:
            self.assertEqual(state.settings(db)["metronome"],
                             {"bpm": 120, "beats": 4, "sound": 1})

    def test_control_service_seeks_and_speeds_track(self):
        playback = state.empty_track_status() | {
            "id": "track", "position": 30.0, "duration": 100.0, "speed": 1.0}
        with patch.object(state, "engine_status", return_value={"track": playback}), \
                patch.object(control_service, "track_control") as track:
            for identifier in ("track_seek_plus_5", "track_seek_minus_2",
                               "track_speed_plus_01", "track_speed_reset"):
                control_service.execute({"code": controls.ACTION_BY_ID[identifier]["code"]})
        self.assertEqual(track.call_args_list, [
            call("track-seek", position=35.0),
            call("track-seek", position=28.0),
            call("track-speed", speed=1.1),
            call("track-speed", speed=1.0),
        ])

    def test_control_service_toggles_track_loop_and_marks(self):
        playback = state.empty_track_status() | {"id": "track", "position": 12.5}
        with patch.object(state, "engine_status", return_value={"track": playback}), \
                patch.object(control_service, "track_control") as track:
            for identifier in ("track_loop", "track_repeat_a",
                               "track_repeat_b", "track_repeat_clear", "track_shuffle"):
                control_service.execute({"code": controls.ACTION_BY_ID[identifier]["code"]})
        self.assertEqual(track.call_args_list, [
            call("track-marks", a=12.5, b=None),
            call("track-marks", a=None, b=12.5),
            call("track-marks", a=None, b=None),
        ])
        with state.database() as db:
            self.assertEqual(state.settings(db)["tracks"], {"loop": "one", "shuffle": True})
        control_service.execute({"code": controls.ACTION_BY_ID["track_loop"]["code"]})
        control_service.execute({"code": controls.ACTION_BY_ID["track_loop"]["code"]})
        with state.database() as db:
            self.assertEqual(state.settings(db)["tracks"]["loop"], "off")

    def test_control_service_adjusts_transpose(self):
        def run(identifier):
            control_service.execute({"code": controls.ACTION_BY_ID[identifier]["code"]})

        run("transpose_plus_1")
        run("transpose_plus_1")
        run("transpose_minus_1")
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"]["transpose"], 1)
        run("transpose_reset")
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"]["transpose"], 0)

    def test_control_service_adjusts_octave_shift(self):
        def run(identifier):
            control_service.execute({"code": controls.ACTION_BY_ID[identifier]["code"]})

        run("octave_shift_plus_1")
        run("octave_shift_plus_1")
        run("octave_shift_minus_1")
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"], {"transpose": 0, "octave_shift": 1})
        run("octave_shift_reset")
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"]["octave_shift"], 0)
        for _ in range(4):
            run("octave_shift_plus_1")
        with patch.object(control_service, "_cue") as cue:
            run("octave_shift_plus_1")
        cue.assert_called_once_with("error")
        with state.database() as db:
            self.assertEqual(state.settings(db)["pitch"]["octave_shift"], 3)

    def test_control_service_jumps_recording(self):
        playback = {"id": "take", "position": 30.0, "duration": 100.0}
        with patch.object(state, "engine_status", return_value={"recording_playback": playback}), \
                patch.object(control_service, "_engine", return_value={"ok": True}) as engine:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["recording_jump_to_start"]["code"]})
            control_service.execute(
                {"code": controls.ACTION_BY_ID["recording_jump_to_end"]["code"]})
        self.assertEqual(engine.call_args_list, [
            call("recording-seek", position=0),
            call("recording-seek", position=100.0),
        ])
        with patch.object(state, "engine_status", return_value={"recording_playback": {}}), \
                patch.object(control_service, "_cue") as cue:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["recording_jump_to_start"]["code"]})
        cue.assert_called_once_with("error")

    def test_control_service_toggles_recording(self):
        with patch.object(state, "engine_status", return_value={"recorder": {"state": "idle"}}), \
                patch.object(control_service, "_engine", return_value={"ok": True}) as engine, \
                patch.object(control_service.secrets, "token_hex", return_value="token"):
            control_service.execute({"code": controls.ACTION_BY_ID["recording_toggle"]["code"]})
        engine.assert_called_once_with("record-start", id="token")

        with patch.object(state, "engine_status",
                          return_value={"recorder": {"state": "recording"}}), \
                patch.object(control_service, "_engine", return_value={"ok": True}) as engine:
            control_service.execute({"code": controls.ACTION_BY_ID["recording_toggle"]["code"]})
        engine.assert_called_once_with("record-stop")

    def test_control_service_plays_latest_recording(self):
        with state.database(write=True) as db:
            db.execute("INSERT INTO presets (id,name,split,position) VALUES (7,'Seven',60,1)")
            db.execute(
                "INSERT INTO recordings (id,name,file,duration,events,size,created,"
                "selection_kind,selection_id,selection_name) "
                "VALUES ('take','Take','take.json',10,5,100,0,'preset',7,'Seven')")
            db.execute(
                "INSERT INTO recordings (id,name,file,duration,events,size,created,"
                "selection_kind,selection_id,selection_name) "
                "VALUES ('missing','Missing','missing.json',10,5,100,1,'preset',8,'Eight')")
        with patch.object(state, "engine_status", return_value={"recording_playback": {}}), \
                patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["recording_play_pause"]["code"]})
        engine.assert_called_once_with(
            "record-play", id="take", selection={"kind": "preset", "id": 7})

    def test_control_service_saves_auto_record(self):
        with patch.object(state, "engine", return_value={"ok": True}) as engine, \
                patch.object(control_service.secrets, "token_hex", return_value="token"):
            control_service.execute(
                {"code": controls.ACTION_BY_ID["auto_record_save"]["code"]})
        engine.assert_called_once_with("auto-record-save", id="token")

    def test_control_service_toggles_bluetooth(self):
        current = {"available": True, "powered": False, "pairing": False,
                   "connected": {"id": "AA:BB:CC:DD:EE:FF"}}
        with patch.object(control_service.bluetooth, "status", return_value=current), \
                patch.object(control_service.bluetooth, "set_powered") as power, \
                patch.object(control_service, "_cue") as cue:
            control_service.execute({"code": controls.ACTION_BY_ID["bluetooth_power"]["code"]})
        power.assert_called_once_with(True)
        cue.assert_called_once_with("success")
        with patch.object(control_service.bluetooth, "status", return_value=current), \
                patch.object(control_service.bluetooth, "start_pairing") as pair, \
                patch.object(control_service, "_cue"):
            control_service.execute({"code": controls.ACTION_BY_ID["bluetooth_pair"]["code"]})
        pair.assert_called_once_with()
        with patch.object(control_service.bluetooth, "status", return_value=current), \
                patch.object(control_service.bluetooth, "disconnect") as disconnect, \
                patch.object(control_service, "_cue"):
            control_service.execute({"code": controls.ACTION_BY_ID["bluetooth_disconnect"]["code"]})
        disconnect.assert_called_once_with("AA:BB:CC:DD:EE:FF")

    def test_control_service_cues_error_when_bluetooth_fails(self):
        current = {"available": True, "powered": False, "pairing": False, "connected": None}
        with patch.object(control_service.bluetooth, "status", return_value=current), \
                patch.object(control_service.bluetooth, "set_powered",
                             side_effect=bluetooth.BluetoothError("Bluetooth isn’t responding.")), \
                patch.object(control_service, "_cue") as cue:
            control_service.execute(
                {"code": controls.ACTION_BY_ID["bluetooth_power"]["code"]})
        cue.assert_called_once_with("error")

    def test_control_service_dispatches_action_codes(self):
        with patch.object(control_service, "adjust_master_volume") as adjust, \
                patch.object(control_service, "select_preset") as select:
            control_service.execute({"code": controls.ACTION_BY_ID["master_volume_plus_5"]["code"], "preset": 0})
            control_service.execute({"code": controls.ACTION_BY_ID["master_volume_minus_5"]["code"], "preset": 0})
            control_service.execute({"code": controls.PRESET_BASE + 2, "preset": 9})
            control_service.execute({"code": 99, "preset": 3})
        self.assertEqual(adjust.call_args_list,
                         [call(control_service.VOLUME_STEP), call(-control_service.VOLUME_STEP)])
        select.assert_called_once_with(9)

    def test_control_service_dispatches_volume_and_track_actions(self):
        with patch.object(control_service, "adjust_volume") as adjust, \
                patch.object(control_service, "toggle_track") as toggle, \
                patch.object(control_service, "track_control") as track, \
                patch.object(control_service, "panic") as panic:
            control_service.execute({"code": controls.ACTION_BY_ID["live_instrument_volume_plus_5"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["track_volume_minus_5"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["bluetooth_audio_volume_plus_5"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["track_play_pause"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["track_next"]["code"]})
            control_service.execute({"code": controls.ACTION_BY_ID["panic"]["code"]})
        self.assertEqual(adjust.call_args_list, [
            call("live_instrument", control_service.VOLUME_STEP),
            call("track", -control_service.VOLUME_STEP),
            call("bluetooth_audio", control_service.VOLUME_STEP),
        ])
        toggle.assert_called_once_with()
        track.assert_called_once_with("track-next")
        panic.assert_called_once_with()

    def test_control_service_adjusts_individual_volume(self):
        with patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.adjust_volume("track", -10)
        with state.database() as db:
            self.assertEqual(state.settings(db)["volumes"]["track"], 90)
        published = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(published["volumes"]["track"], 90)
        engine.assert_not_called()

    def test_control_service_toggles_track_playback(self):
        track = self.import_track()
        stopped = {"track": state.empty_track_status()}
        playing = {"track": state.empty_track_status() | {"id": track["id"], "playing": True}}
        paused = {"track": state.empty_track_status() | {"id": track["id"], "paused": True}}
        with patch.object(state, "engine_status", return_value=stopped), \
                patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.toggle_track()
        engine.assert_called_once_with("track-play", id=track["id"])
        with patch.object(state, "engine_status", return_value=playing), \
                patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.toggle_track()
        engine.assert_called_once_with("track-pause", paused=True)
        with patch.object(state, "engine_status", return_value=paused), \
                patch.object(state, "engine", return_value={"ok": True}) as engine:
            control_service.toggle_track()
        engine.assert_called_once_with("track-pause", paused=False)

    def test_control_service_polls_engine_events(self):
        event = {"code": controls.ACTION_BY_ID["master_volume_plus_5"]["code"], "preset": 0}
        with patch.object(state, "engine", return_value={"controls": [event]}) as engine, \
                patch.object(control_service, "execute") as execute:
            self.assertEqual(control_service.poll_once(reset=True), 1)
        engine.assert_called_once_with("controls", reset=True)
        execute.assert_called_once_with(event)

    def test_midi_panic_uses_engine_control(self):
        with patch.object(app, "engine", return_value={"ok": True}) as control:
            response = self.client.post("/panic")
        self.assertEqual(response.status_code, 200)
        control.assert_called_once_with("panic")
        with patch.object(app, "engine", side_effect=OSError("offline")):
            self.assertEqual(self.client.post("/panic").status_code, 503)

    def test_velocity_calibration_publishes_white_and_black_curves(self):
        response = self.client.post("/velocity-calibration", json={
            "samples": {
                "soft": {"white": [36, 38, 40, 42, 44], "black": [28, 30, 32, 34, 36]},
                "medium": {"white": [75, 77, 79, 81, 83], "black": [50, 52, 54, 56, 58]},
                "firm": {"white": [100, 102, 104, 106, 108], "black": [80, 82, 84, 86, 88]},
            },
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        calibrated = response.json
        self.assertEqual(calibrated["mode"], "split")
        self.assertEqual(calibrated["white"],
                         [[40, 40], [79, 79], [104, 104]])
        self.assertEqual(calibrated["black"],
                         [[40, 54], [79, 101], [104, 116]])
        published = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(published["velocity"]["white"][40], 40)
        self.assertEqual(published["velocity"]["black"][40], 54)
        self.assertEqual(published["velocity"]["black"][79], 101)
        self.assertEqual(published["velocity"]["black"][104], 116)
        self.assertEqual(published["velocity"]["white"][1], 1)
        self.assertEqual(published["velocity"]["white"][127], 127)
        self.assertEqual(published["velocity"]["white"][50], 50)
        self.assertEqual(published["velocity"]["black"][50], 67)
        self.assertLess(published["velocity"]["black"][32], 54)
        self.assertGreater(published["velocity"]["black"][32], 32)
        self.assertEqual(len(published["velocity"]["white"]), 128)
        self.assertTrue(all(first <= second for first, second in
                            zip(published["velocity"]["black"],
                                published["velocity"]["black"][1:])))
        self.assertNotIn("ceiling", published)
        self.assertNotIn("release", published)
        self.assertNotIn("truepeak", published)

    def test_velocity_calibration_preview_does_not_save(self):
        samples = {
            "soft": {"white": [28, 30, 32, 34, 36], "black": [22, 24, 26, 28, 30]},
            "medium": {"white": [52, 54, 56, 58, 60], "black": [44, 46, 48, 50, 52]},
            "firm": {"white": [82, 84, 86, 88, 90], "black": [72, 74, 76, 78, 80]},
        }
        before = json.loads(state.SNAPSHOT.read_text())["velocity"]
        response = self.client.post("/velocity-calibration",
                                    json={"samples": samples, "save": False})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.json["white"], velocity.calibration(samples)["white"])
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["velocity"], before)

    def test_velocity_calibration_validates_captured_passages(self):
        samples = {
            "soft": {"white": [28, 30, 32, 34, 36], "black": [22, 24, 26, 28, 30]},
            "medium": {"white": [52, 54, 56, 58, 60], "black": [44, 46, 48, 50, 52]},
            "firm": {"white": [82, 84, 86, 88, 90], "black": [72, 74, 76, 78, 80]},
        }
        missing = json.loads(json.dumps(samples))
        del missing["firm"]["black"]
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"samples": missing}).status_code, 400)
        short = json.loads(json.dumps(samples))
        short["medium"]["white"] = [52, 54, 56, 58]
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"samples": short}).status_code, 400)
        unordered = json.loads(json.dumps(samples))
        unordered["firm"]["white"] = [36, 38, 40, 42, 44]
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"samples": unordered}).status_code, 400)
        invalid = json.loads(json.dumps(samples))
        invalid["soft"]["black"] = [0, 22, 24, 26, 28]
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"samples": invalid}).status_code, 400)
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"mode": "shared"}).status_code, 400)
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"samples": samples, "save": "yes"}).status_code, 400)
        self.assertEqual(self.client.post("/velocity-calibration",
                                          json={"samples": samples,
                                                "color": "red"}).status_code, 400)
        as_list = self.client.post("/velocity-calibration", json={
            "samples": [samples["soft"], samples["medium"], samples["firm"]]})
        self.assertEqual(as_list.status_code, 400)
        self.assertIn("calibration notes", as_list.json["error"])

    def test_velocity_calibration_per_color_updates_only_selected(self):
        samples = {
            "soft": {"white": [36, 38, 40, 42, 44], "black": [28, 30, 32, 34, 36]},
            "medium": {"white": [75, 77, 79, 81, 83], "black": [50, 52, 54, 56, 58]},
            "firm": {"white": [100, 102, 104, 106, 108], "black": [80, 82, 84, 86, 88]},
        }
        before = self.client.get("/settings/velocity").json
        response = self.client.post("/velocity-calibration", json={
            "samples": samples, "color": "black", "save": True})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.json["color"], "black")
        self.assertNotIn("white", response.json)
        after = self.client.get("/settings/velocity").json
        self.assertEqual(after["mode"], "split")
        self.assertEqual(after["white"], before["white"])
        self.assertEqual(after["black"], [[40, 54], [79, 101], [104, 116]])

        only_white = {
            name: {"white": values["white"]} for name, values in samples.items()}
        preview = self.client.post("/velocity-calibration", json={
            "samples": only_white, "color": "white", "save": False})
        self.assertEqual(preview.status_code, 200, preview.get_data(as_text=True))
        self.assertEqual(preview.json["white"], [[40, 40], [79, 79], [104, 104]])
        self.assertNotIn("black", preview.json)

    def test_velocity_manual_curves_and_toggle_preserve_points(self):
        white = [[40, 30], [79, 60], [104, 90]]
        black = [[40, 20], [79, 50], [104, 80]]
        response = self.client.patch("/settings/velocity", json={
            "mode": "split", "white": white, "black": black})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.json["white"], white)
        self.assertEqual(response.json["black"], black)
        published = json.loads(state.SNAPSHOT.read_text())["velocity"]
        self.assertEqual(published["white"][40], 30)
        self.assertEqual(published["white"][79], 60)
        self.assertEqual(published["black"][40], 20)

        response = self.client.patch("/settings/velocity", json={"mode": "off"})
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            stored = state.settings(db)["velocity"]
        self.assertEqual(stored["white"], white)
        self.assertEqual(stored["black"], black)
        published = json.loads(state.SNAPSHOT.read_text())["velocity"]
        self.assertEqual(published["white"][40], 40)
        self.assertEqual(published["black"][79], 79)

        response = self.client.patch("/settings/velocity", json={"mode": "split"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["white"], white)
        published = json.loads(state.SNAPSHOT.read_text())["velocity"]
        self.assertEqual(published["white"][40], 30)
        self.assertEqual(published["black"][104], 80)

    def test_velocity_manual_curve_validation(self):
        invalid = [
            {},
            {"mode": "shared"},
            {"white": [[40, 40], [79, 79]]},
            {"white": [[41, 41], [79, 79], [104, 104]]},
            {"white": [[40, 60], [79, 50], [104, 104]]},
            {"black": [[40, 0], [79, 79], [104, 104]]},
            {"white": [[40, 40], [64, 64], [96, 96]]},
            {"white": [[40, 40], [79, 79], [104, 104]], "extra": True},
        ]
        for payload in invalid:
            self.assertEqual(self.client.patch("/settings/velocity", json=payload).status_code,
                             400, payload)
        response = self.client.patch("/settings/velocity", json={
            "white": [[40, 40], [79, 79], [104, 104]]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["white"], [[40, 40], [79, 79], [104, 104]])

    def test_bass_treble_response_is_saved_and_only_published_when_enabled(self):
        self.assertEqual(self.client.get("/settings/velocity").json["bass_treble"], 0)
        self.assertEqual(velocity.normalize({"mode": "split"})["bass_treble"], 0)
        response = self.client.patch("/settings/velocity", json={"bass_treble": 75})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["bass_treble"], 75)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["velocity"]["bass_treble"], 0)

        for mode, amount in (("split", 75), ("off", 0), ("split", 75)):
            response = self.client.patch("/settings/velocity", json={"mode": mode})
            self.assertEqual(response.json["bass_treble"], 75)
            published = json.loads(state.SNAPSHOT.read_text())["velocity"]
            self.assertEqual(published["bass_treble"], amount)
            self.assertEqual(published["white"][64], 64)

        for invalid in (-1, 101, True, "50", 50.5, None):
            response = self.client.patch("/settings/velocity", json={"bass_treble": invalid})
            self.assertEqual(response.status_code, 400, invalid)
        self.assertEqual(self.client.get("/settings/velocity").json["bass_treble"], 75)

    def test_velocity_off_mode_and_current_curves(self):
        fixed = velocity.normalize({
            "mode": "split",
            "white": [[40, 60], [79, 70], [104, 90]],
            "black": [[40, 20], [79, 55], [104, 100]]})
        self.assertEqual(fixed["white"], [[40, 60], [79, 70], [104, 90]])
        self.assertEqual(fixed["black"], [[40, 20], [79, 55], [104, 100]])
        old_shape = velocity.normalize({
            "mode": "split",
            "white": [[40, 40], [64, 64], [96, 96]],
            "black": [[1, 1], [127, 127]]})
        self.assertEqual(old_shape["white"], velocity.defaults()["white"])
        self.assertEqual(old_shape["black"], velocity.defaults()["black"])
        response = self.client.post("/velocity-calibration", json={"mode": "off"})
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            self.assertEqual(state.settings(db)["velocity"]["mode"], "off")
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["velocity"]["white"][64], 64)

    def test_track_upload_lifecycle_and_reorder(self):
        first = self.import_track(b"first audio", "Practice Song.mp3")
        self.assertEqual(first["name"], "Practice Song")
        self.assertEqual(first["duration"], 12.5)
        self.assertEqual(first["size"], len(b"first audio"))
        self.assertTrue((state.TRACKS / first["file"]).exists())
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM jobs WHERE id=?", (first["id"],)).fetchone())
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["track_order"], [first["id"]])
        self.assertEqual(snapshot["track_items"][first["id"]]["file"], first["file"])
        self.assertEqual(snapshot["tracks"], tracks.defaults())

        data = self.client.get("/tracks").json
        self.assertEqual(data["tracks"][0]["id"], first["id"])
        self.assertEqual(data["tracks"][0]["name"], "Practice Song")
        self.assertEqual(data["settings"], tracks.defaults())

        response = self.client.patch(f'/tracks/{first["id"]}', json={"name": "Renamed Song"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/tracks").json["tracks"][0]["name"], "Renamed Song")

        second = self.import_track(b"second", "Second.flac", info={
            "duration": 60, "extension": "flac"})
        response = self.client.post("/order", json={
            "kind": "tracks", "ids": [second["id"], first["id"]]})
        self.assertEqual(response.status_code, 200)
        with state.database() as db:
            order = [row["id"] for row in state.track_rows(db)]
        self.assertEqual(order, [second["id"], first["id"]])
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["track_order"], order)
        self.assertEqual(self.client.post("/order", json={
            "kind": "tracks", "ids": [first["id"]]}).status_code, 409)

        response = self.client.delete(f'/tracks/{first["id"]}')
        self.assertEqual(response.status_code, 200)
        self.assertFalse((state.TRACKS / first["file"]).exists())
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM tracks WHERE id=?",
                                         (first["id"],)).fetchone())

    def test_track_waveform_peaks_and_speed(self):
        track = self.import_track(info={
            "duration": 12.5, "extension": "wav",
            "peaks": "AQID/w==", "peaks_per_second": 20,
        })
        response = self.client.get(f'/tracks/{track["id"]}/peaks')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"peaks": "AQID/w==", "per_second": 20})
        self.assertEqual(self.client.get("/tracks/missing/peaks").status_code, 404)

        with patch.object(app, "engine",
                          return_value={"ok": True, "track": {"speed": 1.25}}) as control:
            response = self.client.post("/tracks/speed", json={"speed": 1.25})
            self.assertEqual(response.status_code, 200)
            control.assert_called_once_with("track-speed", speed=1.25)
            self.assertEqual(self.client.post("/tracks/speed", json={"speed": 2}).status_code, 200)
        for payload in ({"speed": 0.4}, {"speed": 2.1}, {"speed": True},
                        {"speed": "fast"}, {}):
            self.assertEqual(self.client.post("/tracks/speed", json=payload).status_code, 400)

    def test_track_peaks_are_backfilled_and_cascade(self):
        track = self.import_track()
        response = self.client.get(f'/tracks/{track["id"]}/peaks')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"peaks": "", "per_second": 20})
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM track_peaks WHERE track=?",
                                         (track["id"],)).fetchone())
        release = Path(self.temporary.name) / "release"
        (release / "bin").mkdir(parents=True)
        (release / "bin" / "pianobox-engine").touch()
        with patch.object(worker, "RELEASE", release), \
                patch.object(worker, "track_peaks", return_value=("AQID", 20)):
            worker.backfill_peaks()
        with state.database() as db:
            peaks = db.execute("SELECT peaks, per_second FROM track_peaks WHERE track=?",
                               (track["id"],)).fetchone()
        self.assertEqual(dict(peaks), {"peaks": "AQID", "per_second": 20})
        self.assertEqual(self.client.delete(f'/tracks/{track["id"]}').status_code, 200)
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM track_peaks WHERE track=?",
                                         (track["id"],)).fetchone())

    def test_track_upload_limits_and_validation(self):
        too_large = tracks.MAX_TRACK_BYTES + 1
        response = self.client.post("/uploads", json={
            "name": "Huge.mp3", "size": too_large, "kind": "track"})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.client.post("/uploads", json={
            "name": "Song.mp3", "size": 10, "kind": "wrong"}).status_code, 400)
        response = self.client.post("/uploads", json={
            "name": "Song.mp3", "size": 10, "kind": "track"})
        token = response.json["id"]
        self.chunk(token, 0, b"audio")
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        with patch.object(worker, "track_info", return_value={
                "duration": tracks.MAX_TRACK_SECONDS + 1, "extension": "mp3"}):
            with self.assertRaisesRegex(ValueError, "shorter"):
                worker.import_track(job)
        self.assertFalse((state.TRACKS / f"{token}.mp3").exists())

        response = self.client.post("/uploads", json={
            "name": "Broken.mp3", "size": 5, "kind": "track"})
        broken = response.json["id"]
        self.chunk(broken, 0, b"audio")
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (broken,))
            broken_job = db.execute("SELECT * FROM jobs WHERE id=?", (broken,)).fetchone()
        with patch.object(worker, "track_info", side_effect=ValueError("not audio")):
            with self.assertRaisesRegex(ValueError, "not audio"):
                worker.import_track(broken_job)
        self.assertFalse((state.TRACKS / f"{broken}.mp3").exists())

    def test_track_info_converts_with_ffmpeg(self):
        source = state.WORK / "track.part"
        source.write_bytes(b"compressed audio")
        converted = state.WORK / "track.transcode.flac"

        def run(args, **_):
            if args[0].endswith("pianobox-engine"):
                if Path(args[-1]) == source:
                    return subprocess.CompletedProcess(args, 1, "", "unsupported")
                if Path(args[-1]) == converted:
                    return subprocess.CompletedProcess(args, 0, json.dumps({
                        "ok": True, "duration": 12.5, "extension": "flac",
                        "peaks": "AQID", "peaks_per_second": 20}) + "\n", "")
            if args[0] == "/opt/ffmpeg":
                Path(args[-1]).write_bytes(b"converted audio")
                return subprocess.CompletedProcess(args, 0, "", "")
            self.fail(f"unexpected command: {args}")

        with patch.object(worker, "FFMPEG", "/opt/ffmpeg"), \
                patch.object(worker.subprocess, "run", side_effect=run) as execute:
            info = worker.track_info(source)
        self.assertEqual(info["source"], converted)
        self.assertEqual(info["duration"], 12.5)
        self.assertEqual(info["extension"], "flac")
        self.assertEqual(execute.call_count, 3)
        command = execute.call_args_list[1].args[0]
        self.assertIn("-protocol_whitelist", command)
        self.assertEqual(command[command.index("-ac") + 1], "2")
        self.assertEqual(command[command.index("-sample_fmt") + 1], "s16")
        self.assertIn("-fs", command)
        self.assertIn("-t", command)
        self.assertTrue(converted.exists())

    def test_track_info_rejects_unsupported_without_ffmpeg(self):
        source = state.WORK / "track.part"
        source.write_bytes(b"compressed audio")
        with patch.object(worker, "FFMPEG", None), \
                patch.object(worker.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 1, "", "unsupported")):
            with self.assertRaisesRegex(ValueError, "Convert it to MP3"):
                worker.track_info(source)

    def test_track_import_moves_converted_file(self):
        data = b"compressed audio"
        response = self.client.post("/uploads", json={
            "name": "Song.m4a", "size": len(data), "kind": "track",
        })
        self.assertEqual(response.status_code, 201)
        token = response.json["id"]
        self.assertEqual(self.chunk(token, 0, data).status_code, 200)
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        converted = state.WORK / f"{token}.transcode.flac"
        converted.write_bytes(b"converted audio")
        with patch.object(worker, "track_info", return_value={
                "duration": 12.5, "extension": "flac", "source": converted}):
            worker.import_track(job)
        with state.database() as db:
            row = db.execute("SELECT * FROM tracks WHERE id=?", (token,)).fetchone()
        self.assertEqual(row["file"], f"{token}.flac")
        self.assertEqual((state.TRACKS / row["file"]).read_bytes(), b"converted audio")
        self.assertEqual(row["size"], len(b"converted audio"))
        self.assertFalse(converted.exists())
        self.assertFalse((state.WORK / f"{token}.part").exists())

    def test_track_url_import(self):
        response = self.client.post("/downloads", json={
            "url": "http://example.test/files/Song.mp3", "kind": "track"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["name"], "Song.mp3")
        token = response.json["id"]
        with state.database(write=True) as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (token,))
            job = db.execute("SELECT * FROM jobs WHERE id=?", (token,)).fetchone()
        with patch.object(worker, "urlopen", return_value=FakeDownload(
                b"downloaded audio", "http://cdn.example.test/files/Song.mp3")):
            name = worker.download(job)
        with patch.object(worker, "track_info", return_value={
                "duration": 30, "extension": "mp3"}):
            worker.import_track(dict(job) | {"name": name})
        with state.database() as db:
            row = db.execute("SELECT * FROM tracks WHERE id=?", (token,)).fetchone()
        self.assertEqual(row["name"], "Song")
        self.assertTrue((state.TRACKS / row["file"]).exists())
        self.assertEqual(self.client.post("/downloads", json={
            "url": "javascript:alert(1)", "kind": "track"}).status_code, 400)

    def test_track_jobs_are_filtered(self):
        sample_job = self.initialize_upload(b"archive")
        track_job = self.client.post("/uploads", json={
            "name": "Song.mp3", "size": 5, "kind": "track"}).json
        imported = self.client.get("/jobs").json["jobs"]
        self.assertEqual([job["id"] for job in imported], [sample_job["id"]])
        self.assertEqual([job["id"] for job in self.client.get("/jobs?kind=library").json["jobs"]],
                         [sample_job["id"]])
        track_jobs = self.client.get("/jobs?kind=track").json["jobs"]
        self.assertEqual([job["id"] for job in track_jobs], [track_job["id"]])
        self.assertEqual(self.client.delete(f'/jobs/{track_job["id"]}').status_code, 200)

    def test_track_settings_and_playback_api(self):
        response = self.client.patch("/tracks/settings", json={"loop": "all", "shuffle": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["tracks"], {"loop": "all", "shuffle": True})
        with state.database() as db:
            self.assertEqual(state.settings(db)["tracks"], response.json["tracks"])
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["tracks"], response.json["tracks"])
        for payload in ({"loop": True}, {"loop": 1}, {"loop": "sometimes"},
                        {"shuffle": "yes"}, {}):
            self.assertEqual(self.client.patch("/tracks/settings",
                                              json=payload).status_code, 400)

        track = self.import_track()
        status = self.client.get("/tracks")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json["tracks"][0]["id"], track["id"])
        self.assertEqual(set(status.json), {"tracks", "settings"})
        live = self.client.get("/status").json
        self.assertFalse(live["available"])
        self.assertEqual(live["track"], state.empty_track_status())

        with patch.object(app, "engine", return_value={"ok": True, "track": {}}) as control:
            response = self.client.post("/tracks/play", json={"id": track["id"]})
            self.assertEqual(response.status_code, 200)
            control.assert_called_once_with("track-play", id=track["id"])
            self.assertEqual(self.client.post("/tracks/play",
                                              json={"id": "missing"}).status_code, 404)
            self.assertEqual(self.client.post("/tracks/pause",
                                              json={"paused": False}).status_code, 200)
            control.assert_called_with("track-pause", paused=False)
            self.assertEqual(self.client.post("/tracks/seek",
                                              json={"position": 4.5}).status_code, 200)
            control.assert_called_with("track-seek", position=4.5)
            self.assertEqual(self.client.post("/tracks/marks",
                                              json={"a": 1, "b": None}).status_code, 200)
            control.assert_called_with("track-marks", a=1.0, b=None)
            self.assertEqual(self.client.post("/tracks/pause", json={}).status_code, 400)
            self.assertEqual(self.client.post("/tracks/seek",
                                              json={"position": -1}).status_code, 400)
        with patch.object(app, "engine", side_effect=OSError("offline")):
            self.assertEqual(self.client.post("/tracks/next").status_code, 503)

    def test_deleting_playing_track_stops_playback(self):
        track = self.import_track()
        playback = {"available": True, "message": "",
                    "track": state.empty_track_status() | {"id": track["id"]}}
        with patch.object(app, "engine_status", return_value=playback), \
                patch.object(app, "engine", return_value={"ok": True}) as control:
            response = self.client.delete(f'/tracks/{track["id"]}')
        self.assertEqual(response.status_code, 200)
        control.assert_called_once_with("track-stop")

    def test_velocity_events_use_the_engine_monitor(self):
        with patch.object(app, "engine", return_value={"notes": [{"key": 60, "velocity": 64}]}) as monitor:
            self.assertEqual(self.client.get("/velocity").json,
                             {"notes": [{"key": 60, "velocity": 64}]})
            monitor.assert_called_once_with("notes")
            self.assertEqual(self.client.post("/velocity").status_code, 200)
            monitor.assert_called_with("notes", reset=True)

    def test_recording_library_and_midi_export(self):
        token = self.write_recording()
        recordings.sync_recordings()
        self.assertEqual(self.client.get("/recordings").status_code, 200)

        with state.database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (token,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["events"], 2)
        self.assertAlmostEqual(row["duration"], 0.5, places=3)
        self.assertEqual((state.RECORDINGS / row["file"]).stat().st_mode & 0o777, 0o640)

        api = self.client.get("/recordings").json
        self.assertEqual(api["recordings"][0]["id"], token)
        self.assertEqual(api["recordings"][0]["name"], row["name"])

        events = self.client.get(f"/recordings/{token}/events")
        self.assertEqual(events.status_code, 200)
        self.assertEqual(events.json["events"], [[0.0, 0x90, 60, 100], [0.5, 0x80, 60, 0]])
        self.assertEqual(events.json["duration"], 0.5)
        self.assertEqual((events.json["bpm"], events.json["beats"]), (120, 4))

        midi = self.client.get(f"/recordings/{token}/midi")
        self.assertEqual(midi.status_code, 200)
        self.assertEqual(midi.mimetype, "audio/midi")
        self.assertTrue(midi.data.startswith(b"MThd"))
        self.assertIn(b"MTrk", midi.data)

    def test_recording_rename_and_delete(self):
        token = self.write_recording(events=[[1.0, 0x90, 60, 100], [2.0, 0x80, 60, 0]])
        recordings.sync_recordings()
        response = self.client.patch(f'/recordings/{token}', json={"name": "Morning take"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/recordings").json["recordings"][0]["name"], "Morning take")

        with state.database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (token,)).fetchone()
        with patch.object(app, "engine_status", return_value={}):
            response = self.client.delete(f'/recordings/{token}')
        self.assertEqual(response.status_code, 200)
        self.assertFalse((state.RECORDINGS / row["file"]).exists())
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM recordings WHERE id=?",
                                         (token,)).fetchone())

    def test_recording_trim_creates_a_playable_copy(self):
        token = self.write_recording(events=[
            [0.0, 0x90, 60, 100], [0.2, 0xB0, 64, 127],
            [0.5, 0xE0, 0, 65], [1.0, 0x90, 64, 90],
            [1.5, 0x80, 64, 0], [2.0, 0x80, 60, 0],
            [2.2, 0xB0, 64, 0],
        ])
        recordings.sync_recordings()
        with state.database() as db:
            source = db.execute("SELECT * FROM recordings WHERE id=?", (token,)).fetchone()
        source_path = state.RECORDINGS / source["file"]
        original = source_path.read_bytes()

        response = self.client.post(f'/recordings/{token}/trim',
                                    json={"start": 0.25, "end": 1.2})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        copy_id = response.json["id"]
        self.assertRegex(copy_id, r"^[0-9a-f]{32}$")
        self.assertNotEqual(copy_id, token)
        self.assertEqual(response.json["name"], source["name"] + " (trimmed)")
        self.assertEqual(len(response.json["name"]), len(source["name"]) + len(" (trimmed)"))
        self.assertEqual(source_path.read_bytes(), original)

        with state.database() as db:
            copy = db.execute("SELECT * FROM recordings WHERE id=?", (copy_id,)).fetchone()
        self.assertEqual((copy["selection_kind"], copy["selection_id"]),
                         (source["selection_kind"], source["selection_id"]))
        self.assertGreaterEqual(copy["created"], source["created"])
        meta, events = recordings.load(state.RECORDINGS / copy["file"])
        self.assertFalse(meta["auto_record"])
        self.assertAlmostEqual(recordings.duration(events), 0.95, places=3)
        rows = [event[:4] for event in events]
        self.assertIn([0.0, 0x90, 60, 100], rows)
        self.assertIn([0.0, 0xB0, 64, 127], rows)
        self.assertIn([0.25, 0xE0, 0, 65], rows)
        self.assertIn([0.75, 0x90, 64, 90], rows)
        self.assertIn([0.95, 0x80, 60, 0], rows)
        self.assertIn([0.95, 0x80, 64, 0], rows)
        self.assertIn([0.95, 0xB0, 64, 0], rows)
        self.assertIn([0.95, 0xE0, 0, 64], rows)
        self.assertEqual(events[-4:], [
            [0.95, 0x80, 60, 0], [0.95, 0x80, 64, 0],
            [0.95, 0xB0, 64, 0], [0.95, 0xE0, 0, 64],
        ])

        duplicate = self.client.post(f'/recordings/{token}/trim',
                                     json={"start": 0.25, "end": 1.2})
        self.assertEqual(duplicate.status_code, 201)
        self.assertEqual(duplicate.json["name"], source["name"] + " (trimmed) (1)")
        third = self.client.post(f'/recordings/{token}/trim',
                                 json={"start": 0.25, "end": 1.2})
        self.assertEqual(third.json["name"], source["name"] + " (trimmed) (2)")

        invalid = self.client.post(f'/recordings/{token}/trim',
                                   json={"start": 1.0, "end": 1.0})
        self.assertEqual(invalid.status_code, 400)
        silent_token = self.write_recording(token="b" * 32, events=[
            [0.0, 0x90, 60, 100], [0.1, 0x80, 60, 0],
            [1.0, 0x90, 62, 100], [1.1, 0x80, 62, 0],
        ])
        recordings.sync_recordings()
        silent = self.client.post(f'/recordings/{silent_token}/trim',
                                  json={"start": 0.3, "end": 0.6})
        self.assertEqual(silent.status_code, 400)
        self.assertIn("no notes", silent.json["error"])

    def test_recording_trim_preserves_already_active_notes(self):
        token = self.write_recording(events=[[0.0, 0x90, 60, 100], [2.0, 0x80, 60, 0]])
        recordings.sync_recordings()
        response = self.client.post(f'/recordings/{token}/trim',
                                    json={"start": 1.0, "end": 2.0})
        self.assertEqual(response.status_code, 201)
        with state.database() as db:
            copy = db.execute("SELECT * FROM recordings WHERE id=?",
                              (response.json["id"],)).fetchone()
        _, events = recordings.load(state.RECORDINGS / copy["file"])
        self.assertEqual([event[:4] for event in events], [
            [0.0, 0x90, 60, 100], [1.0, 0x80, 60, 0],
        ])

    def test_recording_trim_copy_is_not_auto_record(self):
        token = self.write_recording(auto_record=True)
        recordings.sync_recordings()
        response = self.client.post(f'/recordings/{token}/trim',
                                    json={"start": 0.0, "end": 0.4})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json["name"].startswith("Auto-record "))
        self.assertTrue(response.json["name"].endswith(" (trimmed)"))
        with state.database() as db:
            copy = db.execute("SELECT * FROM recordings WHERE id=?",
                              (response.json["id"],)).fetchone()
        meta, _ = recordings.load(state.RECORDINGS / copy["file"])
        self.assertFalse(meta["auto_record"])

    def test_recording_preview_marks(self):
        with patch.object(app, "engine", return_value={"ok": True}) as control:
            response = self.client.post("/recordings/marks", json={"a": 0.5, "b": 1.5})
            self.assertEqual(response.status_code, 200)
            control.assert_called_with("recording-marks", a=0.5, b=1.5)
            response = self.client.post("/recordings/marks", json={"a": None, "b": None})
            self.assertEqual(response.status_code, 200)
            control.assert_called_with("recording-marks", a=None, b=None)
            self.assertEqual(self.client.post(
                "/recordings/marks", json={"a": -1, "b": 1}).status_code, 400)
            self.assertEqual(self.client.post(
                "/recordings/marks", json={"a": 0, "b": "end"}).status_code, 400)

    def test_recording_engine_commands_and_auto_record(self):
        with patch.object(app, "engine", return_value={
                "ok": True, "recorder": {"state": "recording"}}) as control:
            response = self.client.post("/recordings/start")
            self.assertEqual(response.status_code, 200)
            token = response.json["id"]
            self.assertRegex(token, r"^[0-9a-f]{32}$")
            control.assert_called_with("record-start", id=token)
        with patch.object(app, "engine", return_value={
                "ok": True, "recorder": {"state": "saving"}}) as control:
            self.assertEqual(self.client.post("/recordings/stop").status_code, 200)
            control.assert_called_with("record-stop")
            self.assertEqual(self.client.post("/recordings/auto-record/play").status_code, 200)
            control.assert_called_with("auto-record-play")

        def fake_engine(command, **arguments):
            if command == "auto-record-save":
                self.write_recording(token=arguments["id"], auto_record=True)
            return {"ok": True, "id": arguments.get("id", "")}

        with patch.object(app, "engine", side_effect=fake_engine):
            self.assertEqual(self.client.post("/recordings/auto-record/save").status_code, 200)
        recordings.sync_recordings()
        saved = next(item for item in self.client.get("/recordings").json["recordings"]
                     if item["name"].startswith("Auto-record "))
        self.assertGreater(saved["duration"], 0)
        with patch.object(app, "engine", return_value={
                "ok": True, "events": [[0, 0x90, 60, 100]], "duration": 0.5}) as control:
            response = self.client.get("/recordings/auto-record/events")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["events"], [[0, 0x90, 60, 100]])
            control.assert_called_with("auto-record-events")

    def test_recording_download_jobs(self):
        package_token = self.import_file(package())
        instrument = self.add_instrument(package_token, "tone.sfz", "Tone")
        recording = self.write_recording()
        recordings.sync_recordings()
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {
                "selection": {"kind": "instrument", "id": instrument["id"]}})
        invalid = self.client.post(f"/recordings/{recording}/downloads", json={"format": "flac"})
        self.assertEqual(invalid.status_code, 400)
        response = self.client.post(f"/recordings/{recording}/downloads", json={"format": "wav"})
        self.assertEqual(response.status_code, 202, response.get_data(as_text=True))
        job = response.json["id"]
        with state.database() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        self.assertEqual((row["kind"], row["recording"], row["format"]),
                         ("render", recording, "wav"))
        status = self.client.get(f"/recordings/downloads/{job}")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json["status"], "queued")
        self.assertFalse(status.json["ready"])
        duplicate = self.client.post(f"/recordings/{recording}/downloads", json={"format": "mp3"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.client.delete(f"/jobs/{job}").status_code, 200)

    def test_recording_on_demand_download_lifecycle(self):
        package_token = self.import_file(package())
        instrument = self.add_instrument(package_token, "tone.sfz", "Tone")
        recording = self.write_recording()
        recordings.sync_recordings()
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {
                "selection": {"kind": "instrument", "id": instrument["id"]}})
        for fmt, payload, mimetype in (
                ("wav", b"RIFF-download", "audio/wav"),
                ("mp3", b"ID3-download", "audio/mpeg")):
            response = self.client.post(f"/recordings/{recording}/downloads",
                                        json={"format": fmt})
            self.assertEqual(response.status_code, 202, response.get_data(as_text=True))
            job = response.json["id"]
            path = state.WORK / f"{job}.{fmt}"
            path.write_bytes(payload)
            with state.database(write=True) as db:
                db.execute("UPDATE jobs SET status='running', created=unixepoch()-601 WHERE id=?", (job,))
            jobs.update(job, status="done", received=100, size=len(payload))
            jobs.cleanup_finished_jobs()
            jobs.cleanup_startup()
            download_path = f"/recordings/downloads/{job}/file"
            with self.client.head(download_path) as headers:
                self.assertEqual(headers.status_code, 200)
                self.assertEqual(int(headers.headers["Content-Length"]), len(payload))
            with self.client.get(download_path, headers={"Range": "bytes=0-2"}) as partial:
                self.assertEqual(partial.status_code, 206)
                self.assertEqual(partial.data, payload[:3])
            download = self.client.get(download_path)
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.mimetype, mimetype)
            self.assertEqual(download.data, payload)
            download.close()
            self.assertTrue(path.exists())
            with state.database(write=True) as db:
                db.execute("UPDATE jobs SET finished=unixepoch()-601 WHERE id=?", (job,))
            jobs.cleanup_finished_jobs()
            self.assertFalse(path.exists())
            self.assertEqual(self.client.get(download_path).status_code, 404)

    def test_render_duration_is_checked_before_queuing(self):
        archive = self.import_file(package())
        self.add_instrument(archive, "tone.sfz", "Tone")
        token = self.write_recording()
        recordings.sync_recordings()
        with state.database(write=True) as db:
            db.execute("UPDATE recordings SET duration=? WHERE id=?",
                       (recordings.MAX_RENDER_SECONDS + 1, token))
        response = self.client.post(f"/recordings/{token}/downloads", json={"format": "mp3"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("two hours", response.json["error"])
        with state.database() as db:
            self.assertIsNone(db.execute("SELECT id FROM jobs WHERE kind='render'").fetchone())

    def test_trim_staging_is_invisible_to_the_indexer(self):
        token = self.write_recording()
        recordings.sync_recordings()
        write = recordings.write_file

        def write_then_index(path, meta, events):
            write(path, meta, events)
            recordings.sync_recordings()

        with patch.object(recordings, "write_file", side_effect=write_then_index):
            response = self.client.post(f"/recordings/{token}/trim", json={"start": .1, "end": .5})
        self.assertEqual(response.status_code, 201)
        copy = response.json["id"]
        recordings.sync_recordings()
        with state.database() as db:
            row = db.execute("SELECT name,file FROM recordings WHERE id=?", (copy,)).fetchone()
        self.assertTrue(row["name"].endswith(" (trimmed)"))
        self.assertTrue((state.RECORDINGS / row["file"]).is_file())

    def test_indexer_removes_an_uncommitted_trim_publication(self):
        target = state.RECORDINGS / f"{'a' * 32}.json"
        marker = target.with_suffix(".json.trimming")
        recordings.write_file(marker, {}, [[0.0, 0x90, 60, 80], [.1, 0x80, 60, 0]])
        os.link(marker, target)
        recordings.sync_recordings()
        self.assertFalse(target.exists())
        self.assertFalse(marker.exists())
        self.assertEqual(self.client.get("/recordings").json["recordings"], [])

    def test_waveform_is_compact_and_cached(self):
        token = self.write_recording(events=[
            [0, 0x90, 60, 127], [.01, 0x80, 60, 0],
            [.2, 0x90, 64, 100], [.3, 0xB0, 123, 0], [.5, 0x80, 64, 0],
        ])
        recordings.sync_recordings()
        path = f"/recordings/{token}/peaks"
        with patch.object(recordings, "load", side_effect=AssertionError("indexer did not cache peaks")):
            indexed = self.client.get(path)
        self.assertEqual(indexed.status_code, 200)
        with state.database(write=True) as db:
            db.execute("DELETE FROM recording_peaks WHERE recording=?", (token,))
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, indexed.json)
        peaks = base64.b64decode(response.json["peaks"])
        self.assertEqual(response.json["per_second"], 20)
        self.assertEqual(max(peaks), 255)
        self.assertEqual(len(peaks), math.ceil(response.json["duration"] * 20) + 1)
        after_panic, _ = recordings.waveform([[0, 0x90, 60, 127], [.05, 0xB0, 123, 0],
                                             [.1, 0x80, 60, 0]])
        self.assertEqual(base64.b64decode(after_panic)[-1], 0)
        with patch.object(recordings, "load", side_effect=AssertionError("cache was skipped")):
            self.assertEqual(self.client.get(path).json, response.json)

    def test_auto_record_large_engine_reply_and_bad_framing(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        reply = {"ok": True, "events": [[i / 100, 144, 60, 100] for i in range(4000)], "duration": 39.99}
        data = json.dumps(reply).encode()
        self.assertGreater(len(data), 65536)
        with patch.object(state.socket, "socket", return_value=connection):
            connection.makefile.return_value = io.BytesIO(data + b"\n")
            self.assertEqual(len(self.client.get("/recordings/auto-record/events").json["events"]), 4000)
            connection.makefile.return_value = io.BytesIO(data)
            self.assertEqual(self.client.get("/recordings/auto-record/events").status_code, 502)

    def test_auto_record_waveform_carries_playback_session(self):
        reply = {"ok": True, "peaks": [0, 255], "per_second": 20, "duration": .05}
        with patch.object(app, "engine", return_value=reply) as send:
            response = self.client.get("/recordings/auto-record/peaks?session=314")
        send.assert_called_once_with("auto-record-peaks", session="314")
        self.assertEqual(response.json, {"peaks": "AP8=", "per_second": 20, "duration": .05})

    def test_stale_playback_session_is_forwarded_and_rejected(self):
        for path, command, body in (
                ("/tracks/pause", "track-pause", {"paused": True}),
                ("/tracks/seek", "track-seek", {"position": 3}),
                ("/recordings/pause", "recording-pause", {"paused": False}),
                ("/recordings/seek", "recording-seek", {"position": 4})):
            with self.subTest(path=path), patch.object(
                    app, "engine", return_value={"ok": False, "error": "Playback changed."}) as send:
                self.assertEqual(self.client.post(path, json=body | {"session": "42"}).status_code, 409)
                send.assert_called_once_with(command, session="42", **body)
                self.assertEqual(self.client.post(path, json=body | {"session": False}).status_code, 400)

    def test_archive_summary_and_scoped_status_revisions(self):
        before = self.client.get("/status?poll=1").json["revisions"]
        token = self.import_file(package())
        summary = self.client.get("/libraries?summary=1").json["libraries"][0]
        self.assertEqual(summary["playable"], 1)
        self.assertEqual(summary["invalid"], 0)
        self.assertNotIn("entries", summary)
        entries = self.client.get(f"/libraries/{token}/entries").json["entries"]
        self.assertEqual(entries, self.client.get("/libraries").json["libraries"][0]["entries"])
        after = self.client.get("/status?poll=1").json["revisions"]
        self.assertGreater(after["libraries"], before["libraries"])
        self.assertGreater(after["imports"], before["imports"])
        self.assertEqual(after["recordings"], before["recordings"])
        self.assertEqual(after["tracking"], before["tracking"])

    def test_live_samples_are_shared_between_streams(self):
        held = [{"key": 60, "velocity": 90}]
        with patch.object(events.time, "monotonic", return_value=100), \
             patch.object(events.time, "sleep"), \
             patch.object(app, "engine_status", return_value={"available": True}) as status, \
             patch.object(app, "engine", return_value={"keys": held}) as send:
            with self.client.get("/events", buffered=False) as first, \
                 self.client.get("/events", buffered=False) as second:
                a, b = iter(first.response), iter(second.response)
                self.assertIn(b"event: status", next(a))
                self.assertIn(b"event: status", next(b))
                self.assertIn(b"event: keys", next(a))
                self.assertIn(b"event: keys", next(b))
                status.assert_called_once_with()
                send.assert_called_once_with("keys")

    def test_recording_play_pause_and_seek(self):
        package_token = self.import_file(package())
        instrument = self.add_instrument(package_token, "tone.sfz", "Tone")
        token = self.write_recording()
        recordings.sync_recordings()
        selection = {"kind": "instrument", "id": instrument["id"]}
        with patch.object(app, "engine", return_value={"ok": True}) as control:
            self.assertEqual(self.client.post(
                f"/recordings/{token}/play").status_code, 200)
            control.assert_called_with("record-play", id=token, selection=selection)
            self.assertEqual(self.client.post(
                f"/recordings/{token}/play", json={"selection": selection}).status_code, 200)
            control.assert_called_with("record-play", id=token, selection=selection)
            self.assertEqual(self.client.post("/recordings/pause",
                                              json={"paused": True}).status_code, 200)
            control.assert_called_with("recording-pause", paused=True)
            self.assertEqual(self.client.post("/recordings/seek",
                                              json={"position": 1.25}).status_code, 200)
            control.assert_called_with("recording-seek", position=1.25)
            self.assertEqual(self.client.post("/recordings/seek",
                                              json={"position": 10800}).status_code, 200)
            control.assert_called_with("recording-seek", position=10800)
            self.assertEqual(self.client.post("/recordings/seek",
                                              json={"position": 10800.001}).status_code, 400)
            self.assertEqual(self.client.post("/recordings/next").status_code, 200)
            control.assert_called_with("recording-next")
            self.assertEqual(self.client.post("/recordings/previous").status_code, 200)
            control.assert_called_with("recording-previous")
            self.assertEqual(self.client.post("/recordings/stop-play").status_code, 200)

    def test_recording_loop_settings(self):
        response = self.client.patch("/recordings/settings", json={"loop": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["settings"], {"loop": True})
        with state.database() as db:
            self.assertEqual(state.settings(db)["recordings"], {"loop": True})
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["recordings"], {"loop": True})
        for payload in ({"loop": "one"}, {"loop": "all"}, {"loop": 1},
                        {"loop": "sometimes"}, {"shuffle": True}, {}):
            self.assertEqual(self.client.patch("/recordings/settings",
                                               json=payload).status_code, 400)

        token = self.write_recording()
        recordings.sync_recordings()
        listing = self.client.get("/recordings")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json["settings"], {"loop": True})
        self.assertEqual([item["id"] for item in listing.json["recordings"]], [token])
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["recording_order"], [token])
        self.assertEqual(snapshot["recording_items"],
                         {token: {"selection_kind": "instrument", "selection_id": 1}})

        with patch.object(app, "engine", side_effect=OSError("offline")):
            self.assertEqual(self.client.post("/recordings/next").status_code, 503)

    def test_recording_at_three_hour_limit_can_be_indexed_and_exported(self):
        token = self.write_recording()
        path = state.RECORDINGS / f"{token}.json"
        meta, _ = recordings.load(path)
        recordings.write_file(path, meta, [
            [0, 0x90, 60, 100], [1, 0xE0, 0, 65], [10800, 0x80, 60, 0],
        ])
        recordings.sync_recordings()
        _, saved = recordings.load(path)
        self.assertEqual(saved[-1], [10800, 0xE0, 0, 64])
        with state.database() as db:
            self.assertEqual(state.recording_rows(db)[0]["duration"], 10800)
        self.assertEqual(self.client.get(f"/recordings/{token}/midi").status_code, 200)
        self.assertEqual(recordings.wav_size(10800), 10800 * 48000 * 2 * 3)
        with self.assertRaisesRegex(ValueError, "damaged"):
            recordings.parse_events([[10800.001, 0x90, 60, 100]])

    def test_recording_missing_sound_blocks_play_and_download(self):
        token = self.write_recording()
        recordings.sync_recordings()
        play = self.client.post(f"/recordings/{token}/play")
        self.assertEqual(play.status_code, 409)
        self.assertIn("Edit", play.json["error"])
        download = self.client.post(f"/recordings/{token}/downloads", json={"format": "wav"})
        self.assertEqual(download.status_code, 409)
        self.assertIn("Edit", download.json["error"])
        item = next(item for item in self.client.get("/recordings").json["recordings"]
                    if item["id"] == token)
        self.assertFalse(item["selection_available"])

    def test_recording_sound_can_be_changed(self):
        package_token = self.import_file(two_instrument_package())
        first = self.add_instrument(package_token, "a.sfz", "First")
        second = self.add_instrument(package_token, "b.sfz", "Second")
        token = self.write_recording()
        recordings.sync_recordings()
        with state.database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (token,)).fetchone()
        self.assertEqual(row["selection_id"], first["id"])
        response = self.client.patch(f"/recordings/{token}", json={
            "name": "Accompaniment",
            "selection": {"kind": "instrument", "id": second["id"]},
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        with state.database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (token,)).fetchone()
        self.assertEqual((row["selection_kind"], row["selection_id"]),
                         ("instrument", second["id"]))
        meta, _events = recordings.load(state.RECORDINGS / row["file"])
        self.assertEqual(meta["selection"], {"kind": "instrument", "id": second["id"]})
        item = next(item for item in self.client.get("/recordings").json["recordings"]
                    if item["id"] == token)
        self.assertTrue(item["selection_available"])
        self.assertEqual(item["sound"], "Second")

    def test_busy_engine_does_not_replace_saved_selection(self):
        library = self.import_file(two_instrument_package())
        first = self.add_instrument(library, "a.sfz", "First")
        second = self.add_instrument(library, "b.sfz", "Second")
        with patch.object(app, "engine", return_value={"ok": False, "error": "Wait for the switch."}):
            response = self.client.post("/play", json={"kind": "instrument", "id": second["id"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["selection"]["id"], first["id"])

    def test_initialize_recreates_revision_tables(self):
        library = self.import_file(package())
        instrument = self.add_instrument(library, "tone.sfz", "Grand")
        with closing(state.connect()) as db, db:
            names = [row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")]
            for name in names:
                db.execute(f'DROP TRIGGER "{name}"')
            db.execute("DROP TABLE engine_revision")
            db.execute("DROP TABLE resource_revisions")
        state.initialize()
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["selection"]["id"], instrument["id"])
        self.assertEqual(self.client.patch("/pitch", json={"transpose": 3}).status_code, 200)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["pitch"], {"transpose": 3, "octave_shift": 0})

    def test_initialize_replaces_stale_revision_triggers(self):
        with state.database() as db:
            expected = {name: sql for name, sql in db.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
                if name.startswith(("library_counts_", "revision_"))}
        self.assertIn("revision_settings_update_engine", expected)
        with closing(state.connect()) as db, db:
            for name, sql in expected.items():
                event, table = re.search(
                    r"AFTER\s+(\w+)(?:\s+OF\s+\w+)?\s+ON\s+(\w+)", sql).groups()
                db.execute(f'DROP TRIGGER "{name}"')
                db.execute(f'CREATE TRIGGER "{name}" AFTER {event} ON {table} '
                           "WHEN 0 BEGIN SELECT 1; END")
            db.execute('CREATE TRIGGER "revision_obsolete" AFTER UPDATE ON settings '
                       "WHEN 0 BEGIN SELECT 1; END")
            state.save_settings(db, state.settings(db) | {"power": {"sleep_minutes": 30}})
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["power"],
                         {"sleep_minutes": 0})
        state.initialize()
        with state.database() as db:
            restored = {name: sql for name, sql in db.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
                if name.startswith(("library_counts_", "revision_"))}
            resources = db.execute(
                "SELECT revision FROM resource_revisions WHERE scope='resources'").fetchone()[0]
        self.assertEqual(restored, expected)
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["power"],
                         {"sleep_minutes": 30})
        response = self.client.patch("/settings/power", json={"sleep_minutes": 15})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["power"],
                         {"sleep_minutes": 15})
        with state.database() as db:
            self.assertGreater(db.execute(
                "SELECT revision FROM resource_revisions WHERE scope='resources'"
            ).fetchone()[0], resources)

    def test_worker_recovers_an_interrupted_recording_removal(self):
        token = self.write_recording()
        recordings.sync_recordings()
        original = state.RECORDINGS / f"{token}.json"
        staged = original.with_suffix(".json.deleting")
        original.rename(staged)
        recordings.sync_recordings()
        self.assertTrue(original.is_file())
        self.assertFalse(staged.exists())
        self.assertEqual(len(self.client.get("/recordings").json["recordings"]), 1)

    def test_snapshot_revisions_ignore_import_progress_and_general(self):
        before = state.SNAPSHOT.stat().st_ino
        self.client.patch("/settings/general", json={"chords": False})
        job = self.initialize_upload(b"data")
        self.chunk(job["id"], 0, b"da")
        self.assertEqual(state.SNAPSHOT.stat().st_ino, before)
        self.assertNotIn("general", json.loads(state.SNAPSHOT.read_text()))

    def test_renaming_preset_keeps_engine_snapshot(self):
        library = self.import_file(package())
        instrument = self.add_instrument(library, "tone.sfz", "Grand")
        payload = {"name": "Original", "split": 60, "slots": {"upper1": {"instrument": instrument["id"]}}}
        created = self.client.post("/presets", json=payload)
        self.assertEqual(created.status_code, 201)
        before = state.SNAPSHOT.stat().st_ino
        result = self.client.patch(f'/presets/{created.json["id"]}', json=payload | {"name": "Renamed"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(state.SNAPSHOT.stat().st_ino, before)

    def test_snapshot_rollback_and_retry_after_failed_publication(self):
        before = state.SNAPSHOT.read_bytes()
        with self.assertRaises(RuntimeError), state.database(write=True) as db:
            state.save_settings(db, state.settings(db) | {"pitch": {"transpose": 4}})
            raise RuntimeError("rollback")
        self.assertEqual(state.SNAPSHOT.read_bytes(), before)

        with patch.object(state, "atomic_json", side_effect=OSError("disk unavailable")), \
                self.assertLogs(state.LOG, "ERROR"):
            self.assertEqual(self.client.patch("/pitch", json={"transpose": 7}).status_code, 200)
        self.assertEqual(state.SNAPSHOT.read_bytes(), before)
        self.assertTrue(state.sync_engine_state())
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["pitch"], {"transpose": 7, "octave_shift": 0})

    def test_snapshot_keeps_latest_committed_concurrent_settings(self):
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(control_service.adjust_master_volume, 5) for _ in range(4)]
            self.assertEqual(sorted(future.result() for future in futures), [55, 60, 65, 70])
        self.assertEqual(json.loads(state.SNAPSHOT.read_text())["volumes"]["master"], 70)

    def test_import_progress_has_its_own_stream_scope_and_keys_can_be_disabled(self):
        with patch.object(events, "INTERVAL", 0), patch.object(events, "HEARTBEAT", 0), \
                patch.object(app, "live_keys_snapshot") as keys:
            with self.client.get("/events?keys=0", buffered=False) as stream:
                frames = iter(stream.response)
                self.assertIn(b"event: status", next(frames))
                job = self.initialize_upload(b"large")
                self.chunk(job["id"], 0, b"la")
                self.assertIn(b'"scopes":["imports"]', next(frames))
            keys.assert_not_called()

    def test_recording_rejects_legacy_file_format(self):
        path = state.RECORDINGS / f"{'b' * 32}.json"
        path.write_text(json.dumps({"events": [[0.0, 0x90, 60, 100]]}))
        with self.assertRaisesRegex(ValueError, "version"):
            recordings.load(path)

    def test_recording_catalogue_is_read_only_and_indexing_is_idempotent(self):
        token = self.write_recording(auto_record=True)
        self.assertEqual(self.client.get("/recordings").json,
                         {"recordings": [], "settings": {"loop": False}})
        recordings.sync_recordings()
        recordings.sync_recordings()
        indexed = self.client.get("/recordings").json["recordings"]
        self.assertEqual(len(indexed), 1)
        self.assertEqual(indexed[0]["id"], token)
        self.assertTrue(indexed[0]["name"].startswith("Auto-record "))

    def test_recording_deleted_during_indexing_is_not_recreated(self):
        token = self.write_recording()
        path = state.RECORDINGS / f"{token}.json"
        load = recordings.load

        def removed(filename):
            result = load(filename)
            path.unlink()
            return result

        with patch.object(recordings, "load", side_effect=removed):
            recordings.sync_recordings()
        self.assertFalse(path.exists())
        self.assertEqual(self.client.get("/recordings").json,
                         {"recordings": [], "settings": {"loop": False}})

    def test_canceled_render_cannot_complete_or_lose_running_files(self):
        with state.database(write=True) as db:
            db.execute("INSERT INTO jobs (id,kind,status,name,format) "
                       "VALUES ('render','render','running','Take','wav')")
        output = state.WORK / "render.wav"
        output.write_bytes(b"partial")
        self.assertEqual(self.client.delete("/jobs/render").status_code, 200)
        self.assertTrue(output.is_file())
        with self.assertRaises(jobs.Canceled):
            jobs.update("render", status="done")
        jobs.fail("render", "failed")
        self.assertEqual(self.client.get("/recordings/downloads/render").json["status"], "canceled")

    def test_mixer_volumes_default_publish_and_validate(self):
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["volumes"], volumes.defaults())
        response = self.client.patch("/volumes", json={
            "live_instrument": 40, "recording_playback": 25})
        self.assertEqual(response.status_code, 200)
        expected = volumes.defaults() | {"live_instrument": 40, "recording_playback": 25}
        self.assertEqual(response.json["volumes"], expected)
        with state.database() as db:
            values = state.settings(db)
        self.assertEqual(values["volumes"], expected)
        snapshot = json.loads(state.SNAPSHOT.read_text())
        self.assertEqual(snapshot["volumes"], expected)
        status = self.client.get("/status").json
        self.assertEqual(status["volumes"], expected)
        for payload in ({}, {"live_instrument": 101}, {"recording_playback": -1},
                        {"other": 50}, {"master": True}):
            self.assertEqual(self.client.patch("/volumes", json=payload).status_code, 400)
        self.assertEqual(self.client.get("/volumes").json["volumes"], expected)
        self.assertEqual(self.client.post("/cue").status_code, 404)




if __name__ == "__main__":
    unittest.main()


class TrackHelperTest(unittest.TestCase):
    def test_settings_normalize(self):
        self.assertEqual(tracks.normalize({"loop": True, "shuffle": True}),
                         {"loop": "all", "shuffle": True})
        self.assertEqual(tracks.normalize({"loop": False}),
                         {"loop": "off", "shuffle": False})
        self.assertEqual(tracks.normalize({"loop": "one", "shuffle": False}),
                         {"loop": "one", "shuffle": False})
        self.assertEqual(tracks.normalize({"loop": 1, "shuffle": "yes"}),
                         tracks.defaults())
        self.assertEqual(tracks.normalize(None), tracks.defaults())

    def test_track_titles(self):
        self.assertEqual(tracks.display_name("Practice Song.mp3"), "Practice Song")
        self.assertEqual(tracks.display_name("song.FLAC"), "song")
        self.assertEqual(tracks.display_name("song.aifc"), "song")
        self.assertEqual(tracks.display_name("song.rf64"), "song")
        self.assertEqual(tracks.display_name("song.m4a"), "song")
        self.assertEqual(tracks.display_name("song.MP4"), "song")
        self.assertEqual(tracks.display_name("no-extension"), "no-extension")
        self.assertEqual(tracks.display_name(""), "Track")


class RecordingSettingsHelperTest(unittest.TestCase):
    def test_settings_normalize(self):
        self.assertEqual(recordings_settings.normalize({"loop": True}), {"loop": True})
        self.assertEqual(recordings_settings.normalize({"loop": False}), {"loop": False})
        # Legacy string modes: "one" was loop-on, "all" (whole list) is gone.
        self.assertEqual(recordings_settings.normalize({"loop": "one"}), {"loop": True})
        self.assertEqual(recordings_settings.normalize({"loop": "all"}), {"loop": False})
        self.assertEqual(recordings_settings.normalize({"loop": "off"}), {"loop": False})
        self.assertEqual(recordings_settings.normalize({"loop": "sometimes"}),
                         recordings_settings.defaults())
        self.assertEqual(recordings_settings.normalize(None), recordings_settings.defaults())


class AudioSleepHelperTest(unittest.TestCase):
    def test_amidi_listing_parses_input_ports(self):
        text = ("Dir Device    Name\n"
                "IO  hw:2,0,0  KORG microKEY2 MIDI 1\n"
                "I   hw:3,0,0  Control surface\n")
        self.assertEqual(audio_sleep.parse_devices(text), ["hw:2,0,0", "hw:3,0,0"])
        self.assertEqual(audio_sleep.parse_devices("Dir Device Name\n"), [])

    def test_status_activity_counts_notes_and_playback(self):
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 4, "pedal_count": 1}, None, None), (False, 4, 1))
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 5, "pedal_count": 1}, 4, 1)[0], True)
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 5, "pedal_count": 1, "held": 1}, 5, 1)[0], True)
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 5, "pedal_count": 1}, 5, 1)[0], False)
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 5, "pedal_count": 1,
             "track": {"playing": True}}, 5, 1)[0], True)
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 5, "pedal_count": 1,
             "recorder": {"state": "saving"}}, 5, 1)[0], True)
        self.assertEqual(audio_sleep.status_active(
            {"note_count": 5, "pedal_count": 1,
             "metronome": True}, 5, 1)[0], True)
        self.assertEqual(audio_sleep.status_active(None, 5, 1)[0], True)

    def test_wake_socket_accepts_a_hub_connection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wake.sock"
            listener = audio_sleep.open_wake(path)
            self.addCleanup(audio_sleep.close_wake, listener, path)

            def connect():
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.connect(str(path))

            thread = threading.Thread(target=connect, daemon=True)
            thread.start()
            self.assertEqual(audio_sleep.wait_for_wake(
                listener, [], lambda: True, lambda: False, 1.0), "hub")
            thread.join(timeout=1)

    def test_dead_midi_listener_is_respawned_until_it_wakes(self):
        # The first amidi exits at once, as when the device is still busy
        # while the sequencer subscription is released; the respawn must
        # still deliver the wake instead of waiting forever.
        spawns = []

        def fake_spawn(device):
            spawns.append(device)
            if len(spawns) == 1:
                script = "import sys; sys.exit(1)"
            else:
                script = ("import sys, time; time.sleep(0.2);"
                          "sys.stdout.write('\\n90 3C 64'); sys.stdout.flush(); time.sleep(5)")
            process = subprocess.Popen([sys.executable, "-c", script],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       bufsize=0)
            process.pianobox_device = device
            return process

        listeners = [fake_spawn("hw:9,0,0")]
        self.addCleanup(audio_sleep.stop, listeners)
        with patch.object(audio_sleep, "list_devices", return_value=["hw:9,0,0"]), \
             patch.object(audio_sleep, "_spawn", fake_spawn):
            result = audio_sleep.wait_for_wake(
                None, listeners, lambda: True, lambda: False, 0.2, retry_delay=0.3)
        self.assertEqual(result, "midi")
        self.assertEqual(spawns, ["hw:9,0,0", "hw:9,0,0"])


class EngineServiceHelperTest(unittest.TestCase):
    def test_mixer_card_and_index(self):
        self.assertEqual(engine_service.mixer_card("hw:CARD=CODEC,DEV=0"), "CODEC")
        self.assertIsNone(engine_service.mixer_card("dummy"))
        self.assertIsNone(engine_service.mixer_card(""))
        cards = " 0 [PCH ]: HDA-Intel - HDA Intel PCH\n 1 [CODEC ]: USB - USB Audio\n"
        self.assertEqual(engine_service.card_index("CODEC", cards), "1")
        self.assertEqual(engine_service.card_index("Missing", cards), "Missing")

    def test_playback_control_parsing(self):
        text = ("Simple mixer control 'Mic',0\n"
                "Simple mixer control 'PCM',0\n"
                "Simple mixer control 'Master',1\n")
        self.assertEqual(engine_service.playback_controls(text), ["Master", "PCM"])
        self.assertTrue(engine_service.has_playback("Caps: pvolume pswitch\n"))
        self.assertTrue(engine_service.has_playback("Playback channels: Front Left\n"))
        self.assertFalse(engine_service.has_playback("Caps: cvolume cswitch\n"))

    def test_set_output_muted_switches_the_playback_control(self):
        calls = []

        def fake_run(args, **_kwargs):
            calls.append(args)
            if "scontrols" in args:
                stdout = ("Simple mixer control 'Master',0\n"
                          "Simple mixer control 'Mic',0\n")
            elif "get" in args:
                stdout = "Caps: pvolume pswitch\nPlayback channels: Front Left, Front Right\n"
            else:
                stdout = ""
            return subprocess.CompletedProcess(args, 0, stdout)

        with patch.object(engine_service.shutil, "which", return_value="/usr/bin/amixer"), \
             patch.object(engine_service.subprocess, "run", fake_run):
            self.assertTrue(engine_service.set_output_muted("hw:CARD=CODEC,DEV=0", True))
            self.assertTrue(engine_service.set_output_muted("hw:CARD=CODEC,DEV=0", False))
        switched = [args for args in calls if "sset" in args]
        self.assertEqual([args[-2:] for args in switched],
                         [["Master", "mute"], ["Master", "unmute"]])

    def test_should_unmute_once_outputs_connect(self):
        # A fresh audio run unmutes as soon as the engine's outputs are
        # routed, even though the pre-stream mute may have failed (or ALSA
        # state restored a muted output before the supervisor started), with
        # a fallback deadline if the outputs never connect.
        self.assertFalse(engine_service.should_unmute(False, False, True, 10.0, 5.0))
        self.assertTrue(engine_service.should_unmute(True, False, True, 5.5, 5.0))
        self.assertFalse(engine_service.should_unmute(True, False, False, 9.0, 5.0))
        self.assertTrue(engine_service.should_unmute(
            True, False, False, 5.0 + engine_service.UNMUTE_FALLBACK_SECONDS, 5.0))
        self.assertFalse(engine_service.should_unmute(True, True, True, 10.0, 5.0))

    def test_startup_cue_replay_after_muted_first_load(self):
        # A first load that finished while the hardware output was still
        # muted spent its one-shot switch cue inaudibly, so the supervisor
        # replays it on unmute; a sound still switching cues on its own.
        self.assertTrue(engine_service.startup_cue_replay({"active": 1, "busy": False}))
        self.assertFalse(engine_service.startup_cue_replay({"active": 1, "busy": True}))
        self.assertFalse(engine_service.startup_cue_replay({"active": 0, "busy": False}))
        self.assertFalse(engine_service.startup_cue_replay({"busy": False}))
        self.assertFalse(engine_service.startup_cue_replay(None))

    def test_set_output_muted_logs_a_failed_listing(self):
        def fake_run(args, **_kwargs):
            return subprocess.CompletedProcess(args, 1, "", "cannot find card '0'")

        output = io.StringIO()
        with patch.object(engine_service.shutil, "which", return_value="/usr/bin/amixer"), \
             patch.object(engine_service.subprocess, "run", fake_run), \
             patch("sys.stdout", output):
            self.assertFalse(engine_service.set_output_muted("hw:CARD=CODEC,DEV=0", False))
        self.assertIn("Could not list mixer controls on card CODEC", output.getvalue())
        self.assertIn("cannot find card '0'", output.getvalue())

    def test_set_output_muted_without_a_playback_control(self):
        def fake_run(args, **_kwargs):
            return subprocess.CompletedProcess(
                args, 0, "Simple mixer control 'Mic',0\n")

        with patch.object(engine_service.shutil, "which", return_value="/usr/bin/amixer"), \
             patch.object(engine_service.subprocess, "run", fake_run):
            self.assertFalse(engine_service.set_output_muted("hw:CARD=CODEC,DEV=0", True))
            self.assertFalse(engine_service.set_output_muted("dummy", True))


class BluetoothHelperTest(unittest.TestCase):
    def test_adapter_availability(self):
        with patch.object(bluetooth, "dbus", None):
            self.assertFalse(bluetooth.adapter_available())
        with patch.object(bluetooth, "dbus", object()), \
             patch.object(bluetooth, "_bus"), \
             patch.object(bluetooth, "_objects", return_value={}), \
             patch.object(bluetooth, "_adapter",
                          side_effect=bluetooth.BluetoothError("No Bluetooth adapter was found.")):
            self.assertFalse(bluetooth.adapter_available())
        with patch.object(bluetooth, "dbus", object()), \
             patch.object(bluetooth, "_bus"), \
             patch.object(bluetooth, "_objects", return_value={"/org/bluez/hci0": {}}), \
             patch.object(bluetooth, "_adapter",
                          return_value=("/org/bluez/hci0", {"Powered": False})):
            self.assertTrue(bluetooth.adapter_available())

    def test_volume_normalize(self):
        self.assertEqual(volumes.normalize({"bluetooth_audio": 42})["bluetooth_audio"], 42)
        self.assertEqual(volumes.normalize({"bluetooth_audio": 0})["bluetooth_audio"], 0)
        self.assertEqual(volumes.normalize({"bluetooth_audio": 101})["bluetooth_audio"], 100)
        self.assertEqual(volumes.normalize({"bluetooth_audio": "42"})["bluetooth_audio"], 100)
        self.assertEqual(volumes.normalize(None), volumes.defaults())

    def test_rejects_invalid_forget_address_before_dbus(self):
        with self.assertRaises(bluetooth.BluetoothError):
            bluetooth.forget("not-an-address")
        with self.assertRaises(bluetooth.BluetoothError):
            bluetooth.disconnect("not-an-address")
        with self.assertRaises(bluetooth.BluetoothError):
            bluetooth.set_powered("yes")

    def test_parse_bluealsa_pcms(self):
        text = """\
/org/bluealsa/hci0/dev_58_00_E3_8A_67_F2/a2dpsnk/source
Device: /org/bluez/hci0/dev_58_00_E3_8A_67_F2
Transport: A2DP-sink
Mode: source
Running: true
Sampling: 48000 Hz
Channels: 2
/org/bluealsa/hci0/dev_58_00_E3_8A_67_F2/a2dpsrc/sink
Device: /org/bluez/hci0/dev_58_00_E3_8A_67_F2
Transport: A2DP-source
Mode: sink
Running: false
"""
        pcms = engine_service.parse_bluealsa_pcms(text)
        self.assertEqual(len(pcms), 2)
        self.assertEqual(pcms[0]["address"], "58:00:E3:8A:67:F2")
        self.assertEqual(pcms[0]["alsa_device"], "bluealsa:DEV=58:00:E3:8A:67:F2")
        self.assertTrue(pcms[0]["running"])
        self.assertEqual(pcms[0]["transport"], "A2DP-sink")
        self.assertEqual(pcms[0]["sampling"], 48000)
        self.assertFalse(pcms[1]["running"])

    def test_bluealsa_objects(self):
        objects = {
            "/org/bluealsa/hci0/dev_58_00_E3_8A_67_F2/a2dpsnk/source": {
                "org.bluealsa.PCM1": {
                    "Device": "/org/bluez/hci0/dev_58_00_E3_8A_67_F2",
                    "Transport": "A2DP-sink",
                    "Running": True,
                    "Sampling": 44100,
                },
            },
            "/org/bluealsa/hci0/dev_58_00_E3_8A_67_F2/a2dpsrc/sink": {
                "org.bluealsa.PCM1": {
                    "Device": "/org/bluez/hci0/dev_58_00_E3_8A_67_F2",
                    "Transport": "A2DP-source",
                    "Running": False,
                },
            },
        }
        pcms = engine_service.bluealsa_objects(objects)
        self.assertEqual(len(pcms), 2)
        sink = next(pcm for pcm in pcms if pcm["transport"] == "A2DP-sink")
        self.assertEqual(sink["address"], "58:00:E3:8A:67:F2")
        self.assertEqual(sink["alsa_device"], "bluealsa:DEV=58:00:E3:8A:67:F2")
        self.assertEqual(sink["sampling"], 44100)
        self.assertTrue(sink["running"])

    def test_bridge_command_uses_the_stream_sample_rate(self):
        command = engine_service.bridge_command({
            "address": "AA:BB:CC:DD:EE:FF",
            "alsa_device": "bluealsa:DEV=AA:BB:CC:DD:EE:FF",
            "sampling": 44100,
        })
        self.assertEqual(command[0], "bluealsa-aplay")
        self.assertEqual(command[command.index("-D") + 1], "pianobox_bt")
        self.assertIn("--volume=software", command)
        self.assertEqual(command[-1], "AA:BB:CC:DD:EE:FF")


class RecordingHelperTest(unittest.TestCase):
    def test_trim_repairs_active_notes(self):
        events = [[0.0, 0x90, 60, 100], [1.0, 0x80, 60, 0],
                  [1.2, 0x90, 62, 90], [2.0, 0x80, 62, 0]]
        trimmed = recordings.slice_events(events, 0.5, 1.5)
        self.assertEqual(trimmed[0], [0.0, 0x90, 60, 100])
        self.assertIn([1.0, 0x80, 62, 0], trimmed)
        self.assertTrue(any(event[1] == 0x80 and event[2] == 60 for event in trimmed))
        self.assertLessEqual(max(event[0] for event in trimmed), 1.0)

    def test_trim_and_midi_export_preserve_recorded_pitches(self):
        events = recordings.parse_events([
            [0.0, 0x90, 60, 100, 36], [0.1, 0x90, 60, 90, 60],
            [0.75, 0xA0, 60, 40, 36], [1.0, 0x80, 60, 0, 36],
            [2.0, 0x80, 60, 0, 60],
        ])
        trimmed = recordings.slice_events(events, 0.5, 1.5)
        expected = [
            [0.0, 0x90, 60, 100, 36], [0.0, 0x90, 60, 90, 60],
            [0.25, 0xA0, 60, 40, 36], [0.5, 0x80, 60, 0, 36],
            [1.0, 0x80, 60, 0, 60],
        ]
        self.assertEqual(trimmed, expected)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "split.json"
            recordings.write_file(path, {}, trimmed)
            self.assertEqual(recordings.load(path)[1], expected)
        self.assertEqual(recordings.midi_bytes({}, trimmed),
                         recordings.midi_bytes({}, [event[:4] for event in trimmed]))
        with self.assertRaisesRegex(ValueError, "damaged"):
            recordings.parse_events([[0, 0x90, 60, 100, 128]])

    def test_silence_trim_removes_lead_and_tail(self):
        events = [[1.0, 0x90, 60, 100], [1.5, 0x80, 60, 0]]
        trimmed = recordings.trim_silence(events)
        self.assertAlmostEqual(trimmed[0][0], 0.1, places=3)
        self.assertLessEqual(max(event[0] for event in trimmed), 0.61)

    def test_midi_export_header_and_events(self):
        data = recordings.midi_bytes({"bpm": 120, "beats": 4},
                                     [[0.0, 0x90, 60, 100], [0.5, 0x80, 60, 0]],
                                     "Morning take")
        self.assertTrue(data.startswith(b"MThd"))
        self.assertEqual(data[8:10], b"\x00\x00")
        self.assertEqual(data[10:12], b"\x00\x01")
        self.assertEqual(data[12:14], (960).to_bytes(2, "big"))
        self.assertIn(b"MTrk", data)
        self.assertIn(bytes((0x90, 60, 100)), data)
        self.assertIn(bytes((0x80, 60, 0)), data)

    def test_midi_export_keeps_fast_tempo(self):
        data = recordings.midi_bytes({"bpm": 500, "beats": 4},
                                     [[0.0, 0x90, 60, 100]], "Fast take")
        # 500 BPM is 120000 microseconds per quarter note.
        self.assertIn(b"\xff\x51\x03\x01\xd4\xc0", data)

    def test_names_and_size_estimate(self):
        self.assertEqual(recordings.download_name("My / take", "mid"), "My _ take.mid")
        afternoon = int(datetime(2026, 12, 8, 15, 45).timestamp())
        self.assertEqual(recordings.default_name(afternoon), "Recording - Dec 8, 2026 - 3:45 PM")
        self.assertEqual(recordings.auto_record_name(afternoon),
                         "Auto-record - Dec 8, 2026 - 3:45 PM")
        self.assertEqual(recordings.date_label(afternoon), "Dec 8, 2026 - 3:45 PM")
        midnight = int(datetime(2026, 12, 8, 0, 5).timestamp())
        self.assertEqual(recordings.date_label(midnight), "Dec 8, 2026 - 12:05 AM")
        self.assertEqual(recordings.wav_size(60), int(63 * 48000 * 2 * 3))
