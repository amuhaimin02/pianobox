"""PianoBox HTTP API."""

import base64
import json
import math
import os
import re
import secrets
import shutil
import threading
import time
import zlib
from io import BytesIO
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from . import auth, events as live_events

from runtime import (actions, bluetooth, general, jobs as job_store, metronome, pitch,
                     power as power_settings, setup, state, tracking)
from runtime import recordings as recording_library
from runtime import system as system_state
from runtime import tracks as track_library
from runtime import velocity as velocity_curve, volumes
from runtime.controls import ACTIONS, PEDALS, PEDAL_FUNCTIONS, controls_from_payload
from runtime.library import archive_name, check_space, url_name
from runtime.performance import (BUFFER_SIZES, PERIOD_COUNTS, POLYPHONIES,
                                 normalize_recommendation, parse_settings as parse_performance,
                                 resolve as resolve_performance)
from runtime.state import (RECORDINGS, LIBRARIES, TRACKS, WORK, connect, database,
                           engine, engine_status, instruments, preset_rows,
                           recording_rows, resource_revisions, save_settings, settings,
                           settings_subset, sync_engine_state, track_rows)

CHUNK = 4 * 1024 * 1024
GAIN_MIN_DB = -20
GAIN_MAX_DB = 20
SLOTS = (("upper1", "Upper 1"), ("upper2", "Upper 2"), ("lower", "Lower"))
PUBLIC_PATHS = frozenset(("/health", "/auth/status", "/auth/login", "/auth/logout"))


def play_cue(sound="info"):
    """Play a best-effort confirmation cue without blocking the change."""
    try:
        engine("cue", sound=sound)
    except (OSError, ValueError):
        pass


ERROR_MESSAGES = {
    "library-in-use": "This sample archive is in use. Remove its instruments first.",
    "instrument-busy": "Stop playback and finish the loudness check before removing this instrument.",
    "instrument-in-use": "This instrument is used by a preset. Remove it from those presets first.",
    "preset-busy": "This sound is in use. Switch to a different sound, then remove it.",
    "duplicate-instrument": "That sample already has an instrument.",
    "invalid-sfz": "Choose a playable sample.",
    "unknown-library": "That sample no longer exists.",
    "instrument-name": "Use an instrument name of 1–120 characters.",
    "track-name": "Use a track name of 1–120 characters.",
    "recording-name": "Use a recording name of 1–120 characters.",
}

INVALID_REQUEST = "That request couldn’t be understood. Refresh the page and try again."


def suggest_gain_view(row):
    """Return a gain job with the slider value in `result` and the report in `details`."""
    item = dict(row)
    details = {}
    try:
        parsed = json.loads(item["result"]) if item["result"] else None
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, dict):
        details = parsed
        gain = details.pop("gain_db", None)
        item["result"] = None if gain is None else str(gain)
    item["details"] = details
    return item


def create_app():
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=CHUNK)
    sync_engine_state()
    status_sample = live_events.Sample()
    key_sample = live_events.Sample()

    def shared_status():
        return status_sample.get(engine_status, live_events.INTERVAL)

    def shared_keys():
        def read():
            try:
                return live_keys_snapshot()
            except (OSError, ValueError):
                return []
        return key_sample.get(read, live_events.KEY_INTERVAL)

    @app.after_request
    def response_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.errorhandler(actions.ActionError)
    def action_error(error):
        return jsonify(error=str(error)), error.status

    @app.errorhandler(HTTPException)
    def http_error(error):
        if error.code == 413:
            return jsonify(error="The upload is too large. Choose a smaller file."), 413
        response = error.get_response()
        response.set_data(app.json.dumps({"error": error.description}))
        response.content_type = "application/json"
        return response

    @app.errorhandler(500)
    def server_error(error):
        app.logger.error("Unhandled Hub error", exc_info=error.original_exception)
        return jsonify(error="That request couldn’t be completed. Try again."), 500

    @app.before_request
    def require_session():
        if request.path in PUBLIC_PATHS or not auth.required():
            return None
        if auth.session_valid(request.cookies.get(auth.COOKIE, "")):
            return None
        abort(401, "Enter the Hub PIN to continue.")

    @app.before_request
    def wake_sleeping_audio():
        # A user action that changes anything should bring audio back first.
        # Worker and SSE traffic use state.engine directly and do not wake it.
        if (request.method not in ("GET", "HEAD", "OPTIONS")
                and request.path not in ("/audio/wake", "/auth/login", "/auth/logout")
                and not request.path.startswith("/system/")):
            state.wake_audio()

    @app.get("/health")
    def health():
        return jsonify(ok=True)

    @app.get("/auth/status")
    def auth_status():
        required = auth.required()
        return jsonify(
            required=required,
            authenticated=not required or auth.session_valid(request.cookies.get(auth.COOKIE, "")))

    @app.post("/auth/login")
    def auth_login():
        if not auth.required():
            abort(400, "The Hub does not require a PIN.")
        wait = auth.retry_after()
        if wait:
            abort(429, f"Too many PIN attempts. Try again in {wait} seconds.")
        payload = object_payload()
        pin = payload.get("pin")
        if not isinstance(pin, str) or not pin:
            abort(400, "Enter the Hub PIN.")
        if not auth.verify(pin):
            auth.record_failure()
            abort(403, "That PIN is not correct.")
        auth.reset_attempts()
        token = auth.create_session(pin)
        response = jsonify(ok=True)
        response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_SECONDS,
                            path=auth.COOKIE_PATH, httponly=True, samesite="Strict")
        return response

    @app.post("/auth/logout")
    def auth_logout():
        auth.destroy_session(request.cookies.get(auth.COOKIE, ""))
        response = jsonify(ok=True)
        response.delete_cookie(auth.COOKIE, path=auth.COOKIE_PATH,
                               httponly=True, samesite="Strict")
        return response

    @app.get("/live/summary")
    def library_summary():
        with database() as db:
            return jsonify(
                libraries=db.execute("SELECT count(*) FROM libraries").fetchone()[0],
                instruments=db.execute("SELECT count(*) FROM instruments").fetchone()[0],
                presets=db.execute("SELECT count(*) FROM presets").fetchone()[0],
                tracks=db.execute("SELECT count(*) FROM tracks").fetchone()[0],
                recordings=db.execute("SELECT count(*) FROM recordings").fetchone()[0],
                selection=settings(db)["selection"],
            )

    @app.get("/libraries")
    def libraries():
        with database() as db:
            rows = library_rows(db, include_entries=request.args.get("summary") != "1")
            counts = {row["library"]: row["count"] for row in db.execute(
                "SELECT library, count(*) AS count FROM instruments GROUP BY library")}
            for row in rows:
                row["instruments"] = counts.get(row["id"], 0)
            return jsonify(libraries=rows)

    @app.get("/libraries/<library>/entries")
    def library_entries(library):
        with database() as db:
            row = db.execute("SELECT entries FROM libraries WHERE id=?", (library,)).fetchone()
        if row is None:
            abort(404, "This sample archive no longer exists.")
        return jsonify(entries=json.loads(row["entries"]))

    @app.get("/instruments")
    def instrument_list():
        with database() as db:
            suggestions = db.execute(
                "SELECT id,instrument,status,message,result FROM ("
                "SELECT id,instrument,status,message,result,"
                " ROW_NUMBER() OVER (PARTITION BY instrument ORDER BY created DESC, rowid DESC) AS rn "
                "FROM jobs WHERE kind='suggest_gain' AND instrument IS NOT NULL) WHERE rn=1").fetchall()
            usage = {}
            for row in db.execute(
                "SELECT ps.instrument,p.name FROM preset_slots ps "
                "JOIN presets p ON p.id=ps.preset ORDER BY p.position,p.id"
            ):
                names = usage.setdefault(row["instrument"], [])
                if row["name"] not in names:
                    names.append(row["name"])
            return jsonify(instruments=[dict(row) for row in instruments(db)],
                           suggest_gains={row["instrument"]: suggest_gain_view(row) for row in suggestions},
                           usage=usage)

    @app.get("/presets")
    def presets():
        with database() as db:
            return jsonify(presets=preset_rows(db))

    @app.get("/tracks")
    def tracks_state():
        with database() as db:
            rows = track_rows(db)
            values = settings(db)
        return jsonify(tracks=[dict(row) for row in rows], settings=values["tracks"])

    @app.patch("/tracks/settings")
    def tracks_settings():
        payload = object_payload()
        changes = {}
        if "loop" in payload:
            if payload["loop"] not in track_library.LOOP_MODES:
                abort(400, INVALID_REQUEST)
            changes["loop"] = payload["loop"]
        if "shuffle" in payload:
            if type(payload["shuffle"]) is not bool:
                abort(400, INVALID_REQUEST)
            changes["shuffle"] = payload["shuffle"]
        if not changes:
            abort(400, INVALID_REQUEST)
        return jsonify(tracks=actions.update_track_settings(changes))

    @app.post("/tracks/play")
    def track_play():
        identifier = str(object_payload().get("id", "")).strip()
        with database() as db:
            if db.execute("SELECT 1 FROM tracks WHERE id=?", (identifier,)).fetchone() is None:
                abort(404, "This track no longer exists.")
        return track_command("track-play", id=identifier)

    @app.post("/tracks/pause")
    def track_pause():
        payload = object_payload()
        paused = payload.get("paused")
        if type(paused) is not bool:
            abort(400, INVALID_REQUEST)
        return track_command("track-pause", paused=paused, **playback_session(payload))

    @app.post("/tracks/stop")
    def track_stop():
        return track_command("track-stop")

    @app.post("/tracks/next")
    def track_next():
        return track_command("track-next")

    @app.post("/tracks/previous")
    def track_previous():
        return track_command("track-previous")

    @app.post("/tracks/seek")
    def track_seek():
        payload = object_payload()
        position = number(payload.get("position"), 0, 24 * 3600, "Track position")
        return track_command("track-seek", position=position, **playback_session(payload))

    @app.post("/tracks/speed")
    def track_speed():
        payload = object_payload()
        if type(payload.get("speed")) is bool:
            abort(400, "Track speed must be between 0.5 and 2.")
        speed = number(payload.get("speed"), track_library.MIN_SPEED,
                       track_library.MAX_SPEED, "Track speed")
        return track_command("track-speed", speed=speed)

    @app.get("/tracks/<track>/peaks")
    def track_peaks(track):
        with database() as db:
            retained = db.execute("SELECT 1 FROM tracks WHERE id=?", (track,)).fetchone()
            peaks = db.execute("SELECT peaks, per_second FROM track_peaks WHERE track=?",
                               (track,)).fetchone()
        if retained is None:
            abort(404, "This track no longer exists.")
        if peaks is None:
            return jsonify(peaks="", per_second=track_library.PEAKS_PER_SECOND)
        return jsonify(peaks=peaks["peaks"], per_second=peaks["per_second"])

    @app.post("/tracks/marks")
    def track_marks():
        payload = object_payload()
        marks = {}
        for name in ("a", "b"):
            value = payload.get(name)
            if value is None:
                marks[name] = None
            elif type(value) not in (int, float) or isinstance(value, bool):
                abort(400, INVALID_REQUEST)
            else:
                marks[name] = number(value, 0, 24 * 3600, "Repeat point")
        return track_command("track-marks", **marks)

    @app.route("/tracks/<track>", methods=("PATCH", "DELETE"))
    def track_action(track):
        moved_from = None
        moved_to = None
        if request.method == "DELETE":
            with database() as db:
                row = db.execute("SELECT * FROM tracks WHERE id=?", (track,)).fetchone()
            if row is None:
                abort(404, "This track no longer exists.")
            playback = engine_status().get("track") or {}
            if playback.get("id") == track or playback.get("pending") == track:
                try:
                    engine("track-stop")
                except (OSError, ValueError):
                    pass
        with database(write=True) as db:
            row = db.execute("SELECT * FROM tracks WHERE id=?", (track,)).fetchone()
            if row is None:
                abort(404, "This track no longer exists.")
            if request.method == "PATCH":
                name = text_field(object_payload(), "name")
                if not 1 <= len(name) <= 120:
                    abort(400, ERROR_MESSAGES["track-name"])
                db.execute("UPDATE tracks SET name=? WHERE id=?", (name, track))
            else:
                source = TRACKS / row["file"]
                if source.name != row["file"]:
                    abort(404, "This track no longer exists.")
                staged = WORK / f"{track}.track-deleted"
                if source.exists():
                    os.rename(source, staged)
                    moved_from, moved_to = source, staged
                db.execute("DELETE FROM tracks WHERE id=?", (track,))
                try:
                    db.commit()
                except Exception:
                    if moved_from and moved_to.exists():
                        os.rename(moved_to, moved_from)
                    raise
        if moved_to:
            moved_to.unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.post("/audio/wake")
    def audio_wake():
        return jsonify(awake=state.wake_audio())

    @app.get("/status")
    def status():
        with database() as db:
            read = shared_status if request.args.get("poll") == "1" else engine_status
            revisions = resource_revisions(db)
            return jsonify(status_snapshot(db, read) | {"revisions": revisions})

    @app.get("/events")
    def events():
        keys = None if request.args.get("keys") == "0" else shared_keys
        token = request.cookies.get(auth.COOKIE, "")
        authorized = lambda: not auth.required() or auth.session_valid(token)
        return live_events.event_stream(connect, lambda db: status_snapshot(db, shared_status),
                                        resource_revisions, keys, keys_visible=general_keys_visible,
                                        authorized=authorized)

    @app.get("/recordings")
    def recordings_state():
        with database() as db:
            values = settings(db)
        return jsonify(recordings=recording_items(), settings=values["recordings"])

    @app.patch("/recordings/settings")
    def recordings_settings():
        payload = object_payload()
        changes = {}
        if "loop" in payload:
            if type(payload["loop"]) is not bool:
                abort(400, INVALID_REQUEST)
            changes["loop"] = payload["loop"]
        if not changes:
            abort(400, INVALID_REQUEST)
        return jsonify(settings=actions.update_recording_settings(changes))

    @app.post("/recordings/start")
    def recordings_start():
        token = secrets.token_hex(16)
        result = recording_command("record-start", id=token)
        result["id"] = token
        return jsonify(result)

    @app.post("/recordings/stop")
    def recordings_stop():
        return jsonify(recording_command("record-stop"))

    @app.post("/recordings/discard")
    def recordings_discard():
        return jsonify(recording_command("record-discard"))

    @app.post("/recordings/stop-play")
    def recordings_stop_play():
        payload = object_payload() if request.is_json else {}
        return jsonify(recording_command("record-stop-play", **playback_session(payload)))

    @app.post("/recordings/pause")
    def recordings_pause():
        payload = object_payload()
        paused = payload.get("paused")
        if type(paused) is not bool:
            abort(400, INVALID_REQUEST)
        return jsonify(recording_command("recording-pause", paused=paused, **playback_session(payload)))

    @app.post("/recordings/seek")
    def recordings_seek():
        payload = object_payload()
        position = number(payload.get("position"), 0,
                          recording_library.MAX_RECORDING_SECONDS, "Recording position")
        return jsonify(recording_command("recording-seek", position=position, **playback_session(payload)))

    @app.post("/recordings/next")
    def recording_next():
        return jsonify(recording_command("recording-next"))

    @app.post("/recordings/previous")
    def recording_previous():
        return jsonify(recording_command("recording-previous"))

    @app.post("/recordings/auto-record/play")
    def recordings_auto_record_play():
        return jsonify(recording_command("auto-record-play"))

    @app.post("/recordings/auto-record/save")
    def recordings_auto_record_save():
        return jsonify(actions.save_auto_record(engine))

    @app.get("/recordings/auto-record/events")
    def recordings_auto_record_events():
        result = recording_command("auto-record-events")
        return jsonify(events=result.get("events", []), duration=result.get("duration", 0))

    @app.post("/recordings/marks")
    def recordings_marks():
        payload = object_payload()
        marks = {}
        for key in ("a", "b"):
            value = payload.get(key)
            marks[key] = (None if value is None
                          else number(value, 0, recording_library.MAX_RECORDING_SECONDS,
                                      f"Preview {key}"))
        return jsonify(recording_command("recording-marks", **marks, **playback_session(payload)))

    @app.post("/recordings/<recording>/trim")
    def recording_trim(recording):
        payload = object_payload()
        start = number(payload.get("start"), 0, recording_library.MAX_RECORDING_SECONDS,
                       "Trim start")
        end = number(payload.get("end"), 0, recording_library.MAX_RECORDING_SECONDS,
                     "Trim end")
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
        if row is None:
            abort(404, "This recording no longer exists.")
        path = RECORDINGS / row["file"]
        if Path(row["file"]).name != row["file"] or not path.is_file():
            abort(404, "This recording’s file is missing.")
        try:
            meta, events = recording_library.load(path)
        except (OSError, ValueError):
            abort(404, "This recording couldn’t be read.")
        source_duration = recording_library.duration(events)
        if start >= source_duration:
            abort(400, "The trim start must come before the end of the recording.")
        end = min(end, source_duration)
        if end - start < recording_library.MIN_TRIM_SECONDS - 1e-6:
            abort(400, "The trim range must be at least 0.1 seconds.")
        try:
            trimmed = recording_library.slice_events(events, start, end)
        except ValueError as error:
            abort(400, str(error))
        if len(trimmed) > recording_library.MAX_EVENTS:
            abort(400, "The trimmed copy would be too large.")
        token = secrets.token_hex(16)
        target = RECORDINGS / f"{token}.json"
        meta = meta | {
            "auto_record": False,
            "created": int(time.time()),
            "selection": {"kind": row["selection_kind"] or "",
                          "id": row["selection_id"] or 0},
        }
        try:
            check_space(RECORDINGS, row["size"])
            name, duration = recording_library.save_trimmed(target, row, meta, trimmed)
        except ValueError as error:
            abort(507, "The trimmed copy couldn’t be saved. Check free space and try again.")
        except OSError:
            abort(507, "The trimmed copy couldn’t be saved. Check free space and try again.")
        return jsonify(id=token, name=name, duration=duration, events=len(trimmed)), 201

    @app.post("/recordings/<recording>/play")
    def recording_play(recording):
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            payload = {}
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
            selection = (parse_recording_selection(db, payload["selection"])
                         if isinstance(payload.get("selection"), dict) else None)
            result = actions.play_recording(engine, db, row, selection)
        return jsonify(result)

    @app.post("/recordings/<recording>/downloads")
    def recording_download_start(recording):
        payload = object_payload()
        fmt = str(payload.get("format", "")).lower()
        if fmt not in ("wav", "mp3"):
            abort(400, "Choose WAV or MP3.")
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
            sound = actions.recording_sound(db, row) if row is not None else None
        if row is None:
            abort(404, "This recording no longer exists.")
        if not sound["available"]:
            abort(409, actions.missing_sound_message(sound))
        if Path(row["file"]).name != row["file"] or not (RECORDINGS / row["file"]).is_file():
            abort(404, "This recording’s file is missing.")
        if row["duration"] > recording_library.MAX_RENDER_SECONDS:
            abort(400, "WAV and MP3 downloads support recordings up to two hours.")
        try:
            estimate = recording_library.wav_size(row["duration"])
            if fmt == "mp3":
                estimate += max(8 * 1024 * 1024, estimate // 8)
            check_space(WORK, estimate)
        except ValueError as error:
            abort(507, "The download couldn’t be prepared. Check free space and try again.")
        job = secrets.token_hex(16)
        with database(write=True) as db:
            active = db.execute(
                "SELECT 1 FROM jobs WHERE kind='render' AND recording=? "
                "AND status IN ('queued','running')", (recording,)).fetchone()
            if active:
                abort(409, "This recording is already being prepared.")
            db.execute(
                "INSERT INTO jobs (id,kind,status,name,recording,format,message) "
                "VALUES (?,?,'queued',?,?,?,?)",
                (job, "render", row["name"], recording, fmt, f"Waiting to render {fmt.upper()}."))
        return jsonify(id=job, status="queued", format=fmt), 202

    @app.get("/recordings/downloads/<job>")
    def recording_download_status(job):
        with database() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=? AND kind='render'",
                             (job,)).fetchone()
        if row is None:
            abort(404, "This download no longer exists.")
        return jsonify(id=row["id"], name=row["name"], format=row["format"] or "wav",
                       status=row["status"], message=row["message"] or "",
                       progress=int(row["received"] or 0), size=row["size"] or 0,
                       ready=row["status"] == "done")

    @app.get("/recordings/downloads/<job>/file")
    def recording_download_file(job):
        with database() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=? AND kind='render'",
                             (job,)).fetchone()
        if row is None:
            abort(404, "This download no longer exists.")
        if row["status"] != "done":
            abort(409, "The download isn’t ready yet.")
        fmt = job_store.render_format(row)
        path, _temporary = job_store.render_paths(row)
        if not path.is_file():
            abort(404, "The download is no longer available.")

        try:
            return send_file(path, mimetype="audio/mpeg" if fmt == "mp3" else "audio/wav",
                             as_attachment=True,
                             download_name=recording_library.download_name(row["name"], fmt))
        except FileNotFoundError:
            abort(404, "The download is no longer available.")

    @app.get("/recordings/auto-record/peaks")
    def auto_record_peaks():
        session = request.args.get("session")
        result = recording_command("auto-record-peaks", **playback_session(
            {"session": session} if session else {}))
        return jsonify(peaks=base64.b64encode(bytes(result["peaks"])).decode("ascii"),
                       per_second=result["per_second"], duration=result["duration"])

    @app.get("/recordings/<recording>/peaks")
    def recording_peaks(recording):
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
            cached = db.execute("SELECT peaks,per_second FROM recording_peaks WHERE recording=?",
                                (recording,)).fetchone()
        if row is None:
            abort(404, "This recording no longer exists.")
        path = RECORDINGS / row["file"]
        if Path(row["file"]).name != row["file"] or not path.is_file():
            abort(404, "This recording’s file is missing.")
        if cached:
            return jsonify(dict(cached) | {"duration": row["duration"]})
        try:
            _, events = recording_library.load(path)
        except (OSError, ValueError):
            abort(404, "This recording couldn’t be read.")
        peaks, rate = recording_library.waveform(events)
        with database(write=True) as db:
            db.execute("INSERT OR IGNORE INTO recording_peaks "
                       "SELECT id,?,? FROM recordings WHERE id=?", (peaks, rate, recording))
        return jsonify(peaks=peaks, per_second=rate, duration=row["duration"])

    @app.get("/recordings/<recording>/events")
    def recording_events(recording):
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
        if row is None:
            abort(404, "This recording no longer exists.")
        path = RECORDINGS / row["file"]
        if Path(row["file"]).name != row["file"] or not path.is_file():
            abort(404, "This recording’s file is missing.")
        try:
            meta, events = recording_library.load(path)
        except (OSError, ValueError):
            abort(404, "This recording couldn’t be read.")
        return jsonify(events=[event[:4] for event in events], duration=recording_library.duration(events),
                       bpm=meta["bpm"], beats=meta["beats"])

    @app.get("/recordings/<recording>/midi")
    def recording_midi(recording):
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
        if row is None:
            abort(404, "This recording no longer exists.")
        path = RECORDINGS / row["file"]
        if Path(row["file"]).name != row["file"] or not path.is_file():
            abort(404, "This recording’s file is missing.")
        try:
            meta, events = recording_library.load(path)
        except (OSError, ValueError):
            abort(404, "This recording couldn’t be read.")
        data = recording_library.midi_bytes(meta, events, row["name"])
        return send_file(BytesIO(data), mimetype="audio/midi", as_attachment=True,
                         download_name=recording_library.download_name(row["name"], "mid"))

    @app.route("/recordings/<recording>", methods=("PATCH", "DELETE"))
    def recording_action(recording):
        action = "delete" if request.method == "DELETE" else "save"
        payload = {} if action == "delete" else object_payload()
        with database() as db:
            row = db.execute("SELECT * FROM recordings WHERE id=?", (recording,)).fetchone()
        if row is None:
            abort(404, "This recording no longer exists.")
        path = RECORDINGS / row["file"]
        if Path(row["file"]).name != row["file"] or not path.is_file():
            abort(404, "This recording’s file is missing.")
        if action == "save":
            name = text_field(payload, "name")
            if not 1 <= len(name) <= 120:
                abort(400, ERROR_MESSAGES["recording-name"])
            selection = None
            changed = False
            if "selection" in payload:
                with database() as db:
                    selection = parse_recording_selection(db, payload["selection"])
                changed = (selection["kind"] != row["selection_kind"]
                           or selection["id"] != row["selection_id"])
                if changed:
                    stop_recording_if_playing(recording)
                    try:
                        meta, events = recording_library.load(path)
                        meta["selection"] = {"kind": selection["kind"],
                                             "id": selection["id"]}
                        recording_library.write_file(path, meta, events)
                    except (OSError, ValueError) as error:
                        abort(400, str(error))
            with database(write=True) as db:
                if selection is not None:
                    db.execute(
                        "UPDATE recordings SET name=?, selection_kind=?, selection_id=?, "
                        "selection_name=? WHERE id=?",
                        (name, selection["kind"], selection["id"], selection["name"],
                         recording))
                    if changed:
                        job_store.cancel_recording_renders(db, recording, "The recording sound was changed.")
                else:
                    db.execute("UPDATE recordings SET name=? WHERE id=?", (name, recording))
        else:
            stop_recording_if_playing(recording)
            recording_library.remove_recording(recording, path)
        return jsonify(ok=True)

    @app.get("/metronome")
    def metronome_state():
        playback = shared_status()
        with database() as db:
            config = settings(db)["metronome"]
        return jsonify(metronome=config, enabled=bool(playback.get("metronome")),
                       limits={"bpm": [metronome.METRONOME_BPM_MIN, metronome.METRONOME_BPM_MAX],
                               "beats": [metronome.METRONOME_BEATS_MIN, metronome.METRONOME_BEATS_MAX]},
                       sounds=metronome.sound_options(),
                       available=bool(playback.get("available")),
                       message=playback.get("message", ""))

    @app.patch("/metronome")
    def metronome_update():
        payload = object_payload()
        if not payload:
            abort(400, "Change the tempo, beats, or click sound.")
        try:
            updated = metronome.update(payload)
        except ValueError as error:
            abort(400, str(error))
        return jsonify(metronome=updated)

    @app.post("/metronome/play")
    def metronome_play():
        enabled = object_payload().get("enabled")
        if type(enabled) is not bool:
            abort(400, INVALID_REQUEST)
        try:
            result = engine("metronome", enabled=enabled)
        except (OSError, ValueError):
            abort(503, "Audio is offline. Check the output in Settings.")
        if not result.get("ok"):
            abort(409, result.get("error", "The metronome couldn’t be changed. Try again."))
        return jsonify(enabled=bool(result.get("enabled", enabled)))

    @app.get("/tracking")
    def tracking_summary():
        with database() as db:
            return jsonify(tracking.summary(db))

    @app.get("/tracking/days/<day>")
    def tracking_day(day):
        try:
            target = tracking.parse_day(day)
        except ValueError as error:
            abort(400, str(error))
        with database() as db:
            return jsonify(tracking.day_detail(db, target))

    @app.get("/tracking/months/<month>")
    def tracking_month(month):
        try:
            tracking.parse_month(month)
        except ValueError as error:
            abort(400, str(error))
        with database() as db:
            return jsonify(tracking.month_detail(db, month))

    @app.get("/bluetooth")
    def bluetooth_state():
        return jsonify(bluetooth_payload(shared_status()))

    @app.post("/bluetooth/pair")
    def bluetooth_pair():
        try:
            bt_status = actions.bluetooth_action(play_cue, bluetooth.start_pairing)
        except bluetooth.BluetoothError as error:
            abort(503, str(error))
        return jsonify(bluetooth_payload(shared_status(), bt_status))

    @app.post("/bluetooth/cancel")
    def bluetooth_cancel():
        try:
            bt_status = actions.bluetooth_action(play_cue, bluetooth.cancel_pairing)
        except bluetooth.BluetoothError as error:
            abort(503, str(error))
        return jsonify(bluetooth_payload(shared_status(), bt_status))

    @app.post("/bluetooth/power")
    def bluetooth_power():
        payload = object_payload()
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            abort(400, INVALID_REQUEST)
        try:
            bt_status = actions.bluetooth_action(play_cue, bluetooth.set_powered, enabled)
        except bluetooth.BluetoothError as error:
            abort(503, str(error))
        return jsonify(bluetooth_payload(shared_status(), bt_status))

    @app.post("/bluetooth/disconnect")
    def bluetooth_disconnect():
        payload = object_payload()
        try:
            bt_status = actions.bluetooth_action(play_cue, bluetooth.disconnect, payload.get("id"))
        except bluetooth.BluetoothError as error:
            abort(409, str(error))
        return jsonify(bluetooth_payload(shared_status(), bt_status))

    @app.post("/bluetooth/forget")
    def bluetooth_forget():
        payload = object_payload()
        try:
            bt_status = actions.bluetooth_action(play_cue, bluetooth.forget, payload.get("id"))
        except bluetooth.BluetoothError as error:
            abort(409, str(error))
        return jsonify(bluetooth_payload(shared_status(), bt_status))

    @app.post("/bluetooth/player")
    def bluetooth_player():
        action = object_payload().get("action")
        if action not in bluetooth.MEDIA_ACTIONS:
            abort(400, INVALID_REQUEST)
        try:
            bt_status = bluetooth.media_control(action)
        except bluetooth.BluetoothError as error:
            abort(409, str(error))
        return jsonify(bluetooth_payload(shared_status(), bt_status))

    @app.route("/velocity", methods=("GET", "POST"))
    def velocity():
        try:
            if request.method == "POST":
                return jsonify(engine("notes", reset=True))
            return jsonify(engine("notes"))
        except (OSError, ValueError):
            abort(503, "Audio is offline. Check the output in Settings.")

    @app.post("/velocity-calibration")
    def velocity_calibration():
        payload = object_payload()
        mode = payload.get("mode", "split")
        if mode == "off":
            with database(write=True) as db:
                values = settings(db)
                save_settings(db, values | {"velocity": values["velocity"] | {"mode": "off"}})
            return jsonify(ok=True, mode=mode)
        if mode != "split":
            abort(400, "Those calibration settings couldn’t be used. Refresh and try again.")
        color = payload.get("color")
        if color not in (None, "white", "black"):
            abort(400, "Choose white or black keys.")
        save = payload.get("save", True)
        if type(save) is not bool:
            abort(400, INVALID_REQUEST)
        try:
            curves = velocity_curve.calibration(payload.get("samples"), color)
        except ValueError as error:
            abort(400, str(error))
        if save:
            with database(write=True) as db:
                values = settings(db)
                save_settings(db, values | {
                    "velocity": values["velocity"] | curves | {"mode": "split"}})
        response = {"ok": True, "mode": "split", "saved": save, **curves}
        if color:
            response["color"] = color
        return jsonify(response)

    @app.post("/play")
    def select_selection():
        payload = object_payload()
        kind = payload.get("kind", "instrument")
        if kind not in ("", "instrument", "preset"):
            abort(400, "Choose an instrument or preset.")
        identifier = integer(payload.get("id", 0), 0, 2**31 - 1, "Selection")
        if not identifier:
            kind = ""
        selection = {"kind": kind, "id": identifier}
        online = actions.select_sound(engine, selection, save_offline=True)
        response = {"ok": True, "selection": selection, "engine_online": online}
        if not online:
            response["message"] = "Selection saved. Audio is offline."
        return jsonify(response)

    @app.post("/sound-preview")
    def preview_sound():
        payload = object_payload()
        has_selection = "selection" in payload
        if has_selection == ("sample" in payload):
            abort(400, "Choose a sound to preview.")
        if has_selection:
            raw = payload.get("selection")
            if not isinstance(raw, dict):
                abort(400, "Choose an instrument or preset.")
            kind = raw.get("kind")
            identifier = raw.get("id")
            if kind not in ("instrument", "preset") or type(identifier) is not int or identifier <= 0:
                abort(400, "Choose an instrument or preset.")
            with database() as db:
                actions.require_selection(db, {"kind": kind, "id": identifier})
            arguments = {"selection": {"kind": kind, "id": identifier}}
        else:
            raw = payload.get("sample")
            if not isinstance(raw, dict):
                abort(400, "Choose a playable sample.")
            library = text_field(raw, "library")
            path = text_field(raw, "path", strip=False)
            gain_db = number(raw.get("gain_db", 0), GAIN_MIN_DB, GAIN_MAX_DB, "Pre-gain")
            shift = octave_shift(raw.get("octave_shift", 0))
            with database() as db:
                if not db.execute("SELECT id FROM libraries WHERE id=?", (library,)).fetchone():
                    abort(404, ERROR_MESSAGES["unknown-library"])
                if not library_entry_is_playable(db, library, path):
                    abort(400, ERROR_MESSAGES["invalid-sfz"])
            arguments = {"sample": {"library": library, "path": path,
                                    "gain_db": gain_db, "octave_shift": shift}}
        result = actions.sound_preview(engine, **arguments)
        return jsonify(ok=True, session=result.get("session", ""))

    @app.post("/sound-preview/stop")
    def stop_sound_preview():
        payload = object_payload()
        return jsonify(actions.sound_preview_stop(engine, **playback_session(payload)))

    @app.post("/panic")
    def midi_panic():
        try:
            result = engine("panic")
        except (OSError, ValueError):
            abort(503, "Audio is offline. Check the output in Settings.")
        if not result.get("ok"):
            abort(409, result.get("error", "The notes couldn’t be cleared. Try again."))
        return jsonify(result)

    @app.route("/pitch", methods=("GET", "PATCH"))
    def pitch_state():
        if request.method == "PATCH":
            try:
                changes = pitch.parse(object_payload())
            except ValueError as error:
                abort(400, str(error))
            with database(write=True) as db:
                values = settings(db)
                updated = values["pitch"] | changes
                if updated != values["pitch"]:
                    save_settings(db, values | {"pitch": updated})
        else:
            with database() as db:
                updated = settings(db)["pitch"]
        return jsonify(pitch=updated)

    @app.route("/volumes", methods=("GET", "PATCH"))
    def volumes_state():
        if request.method == "PATCH":
            payload = object_payload()
            if not payload or any(key not in volumes.VOLUME_SOURCES for key in payload):
                abort(400, "Choose a mixer volume.")
            changes = {key: integer(value, 0, 100, volumes.VOLUME_LABELS[key])
                       for key, value in payload.items()}
            updated = actions.setting_volumes(changes)
        else:
            with database() as db:
                updated = settings(db)["volumes"]
        return jsonify(volumes=updated)

    @app.get("/jobs")
    def jobs():
        kind = request.args.get("kind", "library")
        if kind not in ("library", "track"):
            abort(400, INVALID_REQUEST)
        with database() as db:
            rows = db.execute(
                "SELECT id,kind,status,name,size,received,message,instrument,result, "
                "url IS NOT NULL AS download FROM jobs WHERE kind=? AND "
                "(status IN ('uploading','downloading','queued','running') OR status='failed') "
                "ORDER BY CASE WHEN status IN ('uploading','downloading','queued','running') "
                "THEN 0 ELSE 1 END, created DESC, rowid DESC LIMIT 30", (kind,))
            return jsonify(jobs=[dict(row) for row in rows])

    @app.post("/uploads")
    def start_upload():
        payload = object_payload()
        kind = upload_kind(payload)
        name = str(payload.get("name", ""))
        if not re.fullmatch(r"[^/\\\x00-\x1f]{1,240}", name):
            abort(400, "Choose a file to upload.")
        size = integer(payload.get("size"), 1, 2**53 - 1, "File size")
        if kind == "track" and size > track_library.MAX_TRACK_BYTES:
            return jsonify(error="This audio file is too large."), 413
        try:
            check_space(WORK, size)
            job = secrets.token_hex(16)
            with database(write=True) as db:
                db.execute("INSERT INTO jobs (id,kind,status,name,size) VALUES "
                           "(?,?,'uploading',?,?)", (job, kind, name, size))
        except ValueError as error:
            return jsonify(error=str(error)), 507
        return jsonify(id=job, received=0), 201

    @app.put("/uploads/<job>")
    def upload_chunk(job):
        offset = integer(request.headers.get("Upload-Offset"), 0, 2**53 - 1, "Upload offset")
        chunk = request.get_data()
        if not chunk:
            abort(400, INVALID_REQUEST)
        try:
            received = offset + len(chunk)
            stripe = zlib.crc32(job.encode()) % 64
            with state.exclusive_file(WORK / f".upload-{stripe}.lock"):
                with database() as db:
                    row = read_upload(db, job)
                if row["status"] != "uploading" or offset != row["received"]:
                    return jsonify(received=row["received"]), 409
                if received > row["size"]:
                    abort(400, "The upload is too large. Choose a smaller file.")
                path = WORK / f"{job}.part"
                check_space(WORK, len(chunk))
                try:
                    mode = "r+b" if offset or path.exists() else "xb"
                    with path.open(mode) as stream:
                        if stream.seek(0, os.SEEK_END) < offset:
                            abort(409, "The upload was interrupted. Start it again.")
                        stream.seek(offset)
                        stream.truncate()
                        stream.write(chunk)
                        stream.flush()
                        os.fsync(stream.fileno())
                except FileNotFoundError:
                    abort(409, "The upload was interrupted. Start it again.")
                with database(write=True) as db:
                    updated = read_upload(db, job, required=False)
                    if updated is None:
                        path.unlink(missing_ok=True)
                        abort(404, "This upload is no longer available.")
                    if updated["status"] != "uploading" or offset != updated["received"]:
                        if updated["status"] == "canceled":
                            path.unlink(missing_ok=True)
                        return jsonify(received=updated["received"]), 409
                    job_store.advance_upload(db, updated, received)
        except ValueError as error:
            return jsonify(error=str(error)), 507
        return jsonify(received=received)

    @app.post("/downloads")
    def start_download():
        payload = object_payload()
        kind = upload_kind(payload)
        url = str(payload.get("url", "")).strip()
        if not url or len(url) > 2048:
            abort(400, "Enter a link to the file.")
        try:
            name = archive_name(url)
            if kind == "track":
                name = url_name(url) or "Track"
        except ValueError as error:
            abort(400, str(error))
        job = secrets.token_hex(16)
        with database(write=True) as db:
            db.execute("INSERT INTO jobs (id,kind,status,name,size,url,message) VALUES "
                       "(?,?,'queued',?,0,?,'Waiting to download.')", (job, kind, name, url))
        return jsonify(id=job, name=name, status="queued"), 201

    @app.delete("/jobs/<job>")
    def cancel_job(job):
        error = job_store.cancel(job)
        if error:
            abort(409, error)
        return jsonify(ok=True)

    @app.post("/order")
    def reorder():
        payload = object_payload()
        kind = payload.get("kind")
        identifiers = payload.get("ids")
        if (kind not in ("libraries", "instruments", "presets", "tracks")
                or not isinstance(identifiers, list)):
            abort(400, INVALID_REQUEST)
        with database(write=True) as db:
            if kind in ("libraries", "tracks"):
                table = "libraries" if kind == "libraries" else "tracks"
                existing = [row["id"] for row in db.execute(
                    f"SELECT id FROM {table} ORDER BY position, id")]
                if (not all(isinstance(item, str) for item in identifiers)
                        or len(identifiers) != len(existing) or set(identifiers) != set(existing)):
                    abort(409, "The list changed. Refresh and try again.")
                db.executemany(f"UPDATE {table} SET position=? WHERE id=?",
                               [(position, identifier)
                                for position, identifier in enumerate(identifiers, 1)])
            else:
                table = "instruments" if kind == "instruments" else "presets"
                existing = [row["id"] for row in db.execute(f"SELECT id FROM {table} ORDER BY position, id")]
                if (not all(type(item) is int for item in identifiers)
                        or len(identifiers) != len(existing) or set(identifiers) != set(existing)):
                    abort(409, "The list changed. Refresh and try again.")
                db.executemany(f"UPDATE {table} SET position=? WHERE id=?",
                               [(position, identifier)
                                for position, identifier in enumerate(identifiers, 1)])
        return jsonify(ok=True)

    @app.delete("/libraries/<library>")
    def remove_library(library):
        target = LIBRARIES / library
        retired = WORK / f"{library}.deleted"
        with database(write=True) as db:
            if not db.execute("SELECT id FROM libraries WHERE id=?", (library,)).fetchone():
                abort(404, "This sample no longer exists.")
            if db.execute("SELECT id FROM instruments WHERE library=?", (library,)).fetchone():
                abort(409, ERROR_MESSAGES["library-in-use"])
            db.execute("DELETE FROM libraries WHERE id=?", (library,))
            moved = target.exists()
            if moved:
                os.rename(target, retired)
            try:
                db.commit()
            except Exception:
                if moved:
                    os.rename(retired, target)
                raise
        threading.Thread(target=shutil.rmtree, args=(retired,),
                         kwargs={"ignore_errors": True}, daemon=True).start()
        return jsonify(ok=True)

    @app.post("/instruments")
    def add_instrument():
        payload = object_payload()
        library = text_field(payload, "library")
        path = text_field(payload, "path", strip=False)
        created = False
        with database(write=True) as db:
            if not db.execute("SELECT id FROM libraries WHERE id=?", (library,)).fetchone():
                abort(404, ERROR_MESSAGES["unknown-library"])
            if not library_entry_is_playable(db, library, path):
                abort(400, ERROR_MESSAGES["invalid-sfz"])
            if db.execute("SELECT id FROM instruments WHERE library=? AND path=?",
                          (library, path)).fetchone():
                abort(409, ERROR_MESSAGES["duplicate-instrument"])
            name = text_field(payload, "name") or Path(path).stem[:120]
            if not 1 <= len(name) <= 120:
                abort(400, ERROR_MESSAGES["instrument-name"])
            shift = octave_shift(payload.get("octave_shift", 0))
            gain_db = number(payload.get("gain_db", 0), GAIN_MIN_DB, GAIN_MAX_DB, "Pre-gain")
            cursor = db.execute("INSERT INTO instruments (library,path,name,gain_db,octave_shift,position) "
                                "VALUES (?,?,?,?,?,(SELECT coalesce(max(position),0)+1 FROM instruments))",
                                (library, path, name, gain_db, shift))
            instrument = cursor.lastrowid
            values = settings(db)
            if not values["selection"]["id"]:
                save_settings(db, values | {"selection": {"kind": "instrument", "id": instrument}})
                created = True
        if created and sync_engine_state():
            try:
                engine("play", kind="instrument", id=instrument)
            except (OSError, ValueError):
                pass
        return jsonify(id=instrument), 201

    @app.get("/suggest_gains/<job>")
    def suggest_gain_status(job):
        with database() as db:
            row = db.execute("SELECT status,message,result FROM jobs WHERE id=? AND kind='suggest_gain'",
                             (job,)).fetchone()
        if not row:
            abort(404, "This loudness check is no longer available.")
        return jsonify(suggest_gain_view(row))

    @app.post("/instruments/<int:instrument>/suggest_gain")
    def start_suggest_gain(instrument):
        with database(write=True) as db:
            row = db.execute("SELECT * FROM instruments WHERE id=?", (instrument,)).fetchone()
            if row is None:
                abort(404, "This instrument no longer exists.")
            active = db.execute("SELECT * FROM jobs WHERE kind='suggest_gain' AND instrument=? "
                                "AND status IN ('running','queued') ORDER BY created DESC, rowid DESC LIMIT 1",
                                (instrument,)).fetchone()
            if active is None:
                job = secrets.token_hex(16)
                db.execute("INSERT INTO jobs (id,kind,status,name,instrument,library,path) "
                           "VALUES (?,'suggest_gain','queued',?,?,?,?)",
                           (job, row["name"], instrument, row["library"], row["path"]))
                active = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        return jsonify(dict(active))

    @app.post("/suggest_gains")
    def start_sample_suggest_gain():
        payload = object_payload()
        library = text_field(payload, "library")
        path = text_field(payload, "path", strip=False)
        with database(write=True) as db:
            if not db.execute("SELECT id FROM libraries WHERE id=?", (library,)).fetchone():
                abort(404, ERROR_MESSAGES["unknown-library"])
            if not library_entry_is_playable(db, library, path):
                abort(400, ERROR_MESSAGES["invalid-sfz"])
            active = db.execute(
                "SELECT * FROM jobs WHERE kind='suggest_gain' AND library=? AND path=? "
                "AND status IN ('running','queued') ORDER BY created DESC, rowid DESC LIMIT 1",
                (library, path)).fetchone()
            if active is None:
                job = secrets.token_hex(16)
                name = Path(path).stem[:120] or "Sample"
                db.execute("INSERT INTO jobs (id,kind,status,name,library,path) "
                           "VALUES (?,'suggest_gain','queued',?,?,?)",
                           (job, name, library, path))
                active = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        return jsonify(dict(active))

    @app.route("/instruments/<int:instrument>", methods=("PATCH", "DELETE"))
    def instrument_action(instrument):
        force_reload = False
        with database(write=True) as db:
            row = db.execute("SELECT * FROM instruments WHERE id=?", (instrument,)).fetchone()
            if row is None:
                abort(404, "This instrument no longer exists.")
            values = settings(db)
            selection = values["selection"]
            if request.method == "PATCH":
                payload = object_payload()
                name = text_field(payload, "name")
                if not 1 <= len(name) <= 120:
                    abort(400, ERROR_MESSAGES["instrument-name"])
                gain_db = number(payload.get("gain_db"), GAIN_MIN_DB, GAIN_MAX_DB, "Pre-gain")
                library = text_field(payload, "library") if "library" in payload else row["library"]
                path = text_field(payload, "path", strip=False) if "path" in payload else row["path"]
                if library != row["library"] or path != row["path"]:
                    if not db.execute("SELECT id FROM libraries WHERE id=?", (library,)).fetchone():
                        abort(404, ERROR_MESSAGES["unknown-library"])
                    if not library_entry_is_playable(db, library, path):
                        abort(400, ERROR_MESSAGES["invalid-sfz"])
                    if db.execute("SELECT id FROM instruments WHERE library=? AND path=? AND id<>?",
                                  (library, path, instrument)).fetchone():
                        abort(409, ERROR_MESSAGES["duplicate-instrument"])
                shift = octave_shift(payload.get("octave_shift", row["octave_shift"]))
                changed_gain = not math.isclose(gain_db, row["gain_db"], abs_tol=1e-9)
                changed_sample = library != row["library"] or path != row["path"]
                db.execute("UPDATE instruments SET name=?, gain_db=?, octave_shift=?, library=?, path=? WHERE id=?",
                           (name, gain_db, shift, library, path, instrument))
                force_reload = ((changed_gain or changed_sample or shift != row["octave_shift"])
                                and selection_uses_instrument(db, selection, instrument))
            else:
                suggesting = db.execute("SELECT 1 FROM jobs WHERE instrument=? AND kind='suggest_gain' "
                                        "AND status IN ('running','queued')", (instrument,)).fetchone()
                if ((selection["kind"] == "instrument" and selection["id"] == instrument) or suggesting):
                    abort(409, ERROR_MESSAGES["instrument-busy"])
                usage = db.execute("SELECT p.name FROM preset_slots ps JOIN presets p ON p.id=ps.preset "
                                   "WHERE ps.instrument=? ORDER BY p.position, p.id", (instrument,)).fetchall()
                if usage:
                    abort(409, ERROR_MESSAGES["instrument-in-use"])
                db.execute("DELETE FROM instruments WHERE id=?", (instrument,))
        if force_reload:
            reload_engine(selection)
        return jsonify(ok=True)

    @app.post("/presets")
    def add_preset():
        activated = False
        with database(write=True) as db:
            name, split, slots = preset_form(db)
            cursor = db.execute("INSERT INTO presets (name,split,position) VALUES (?,?,"
                                "(SELECT coalesce(max(position),0)+1 FROM presets))", (name, split))
            preset = cursor.lastrowid
            insert_preset_slots(db, preset, slots)
            values = settings(db)
            if not values["selection"]["id"]:
                save_settings(db, values | {"selection": {"kind": "preset", "id": preset}})
                activated = True
        if activated and sync_engine_state():
            try:
                engine("play", kind="preset", id=preset)
            except (OSError, ValueError):
                pass
        return jsonify(id=preset), 201

    @app.route("/presets/<int:preset>", methods=("PATCH", "DELETE"))
    def preset_action(preset):
        force_reload = False
        with database(write=True) as db:
            row = db.execute("SELECT * FROM presets WHERE id=?", (preset,)).fetchone()
            if row is None:
                abort(404, "This preset no longer exists.")
            values = settings(db)
            selection = values["selection"]
            if request.method == "PATCH":
                existing = {item["slot"]: {key: item[key] for key in ("instrument", "gain_db", "octave_shift")}
                            for item in db.execute("SELECT * FROM preset_slots WHERE preset=?", (preset,))}
                name, split, slots = preset_form(db, existing)
                db.execute("UPDATE presets SET name=?, split=? WHERE id=?", (name, split, preset))
                if slots != existing:
                    db.execute("DELETE FROM preset_slots WHERE preset=?", (preset,))
                    insert_preset_slots(db, preset, slots)
                force_reload = (selection == {"kind": "preset", "id": preset}
                                and (slots != existing or split != row["split"]))
            else:
                if selection["kind"] == "preset" and selection["id"] == preset:
                    abort(409, ERROR_MESSAGES["preset-busy"])
                db.execute("DELETE FROM presets WHERE id=?", (preset,))
        if force_reload:
            reload_engine(selection)
        return jsonify(ok=True)

    @app.get("/system")
    def system_information():
        return jsonify(system_state.info())

    def perform_system_action(action):
        payload = object_payload()
        if payload.get("confirm") != action:
            abort(400, "Confirm this action first.")
        try:
            getattr(system_state, action)()
        except system_state.SystemControlError as error:
            abort(503, str(error))
        return jsonify(ok=True), 202

    @app.post("/system/restart")
    def system_restart():
        return perform_system_action("restart")

    @app.post("/system/reboot")
    def system_reboot():
        return perform_system_action("reboot")

    @app.post("/system/shutdown")
    def system_shutdown():
        return perform_system_action("shutdown")

    @app.get("/settings")
    def settings_state():
        playback = shared_status()
        values = settings_with_defaults(playback)
        return jsonify(settings={key: values[key] for key in
                                 ("output", "midi_input", "performance", "controls", "velocity",
                                  "general")})

    @app.route("/setup", methods=("GET", "PATCH"))
    def setup_guide():
        if request.method == "PATCH":
            try:
                changes = setup.parse(object_payload())
            except ValueError as error:
                abort(400, str(error))
            with database(write=True) as db:
                values = settings(db)
                updated = values["setup"] | changes
                if updated != values["setup"]:
                    save_settings(db, values | {"setup": updated})
        with database() as db:
            return jsonify(settings(db)["setup"])

    @app.route("/settings/devices", methods=("GET", "PATCH"))
    def settings_devices():
        playback = shared_status()
        if request.method == "PATCH":
            payload = object_payload()
            with database(write=True) as db:
                values = settings(db)
                output = text_field(payload, "output", values["output"], strip=False)
                midi_input = text_field(payload, "midi_input", values["midi_input"], strip=False)
                outputs = {item["id"] for item in playback["outputs"]}
                if output not in outputs | {values["output"]}:
                    abort(400, "Select an available audio output.")
                if midi_input not in set(playback["inputs"]) | {values["midi_input"]}:
                    abort(400, "Select an available MIDI input.")
                save_settings(db, values | {"output": output, "midi_input": midi_input})
        values = settings_with_defaults(playback)
        return jsonify(output=values["output"], midi_input=values["midi_input"],
                       outputs=playback["outputs"], inputs=playback["inputs"])

    @app.route("/settings/power", methods=("GET", "PATCH"))
    def settings_power():
        if request.method == "PATCH":
            try:
                changes = power_settings.parse(object_payload())
            except ValueError as error:
                abort(400, str(error))
            with database(write=True) as db:
                values = settings(db)
                save_settings(db, values | {"power": values["power"] | changes})
        with database() as db:
            values = settings(db)
        return jsonify(power=values["power"], sleep_minutes=power_settings.SLEEP_MINUTES)

    @app.route("/settings/performance", methods=("GET", "PATCH"))
    def settings_performance():
        playback = shared_status()
        if request.method == "PATCH":
            payload = object_payload()
            try:
                changes = parse_performance(payload)
            except ValueError as error:
                abort(400, str(error))
            with database(write=True) as db:
                values = settings(db)
                performance = values["performance"] | changes
                changed = performance != values["performance"]
                reload = values["performance"]["polyphony"] != performance["polyphony"]
                save_settings(db, values | {"performance": performance})
                selection = values["selection"]
            if reload:
                reload_engine(selection)
            if changed and playback.get("available"):
                try:
                    engine("reset-xruns")
                except (OSError, ValueError):
                    pass
        with database() as db:
            values = settings(db)
        recommended = normalize_recommendation(playback.get("recommended"))
        return jsonify(performance=values["performance"], recommended=recommended,
                       buffers=BUFFER_SIZES, periods=PERIOD_COUNTS,
                       polyphonies=POLYPHONIES,
                       resolved=resolve_performance(values["performance"], recommended))

    @app.route("/settings/controls", methods=("GET", "PATCH"))
    def settings_controls():
        if request.method == "PATCH":
            try:
                controls = controls_from_payload(object_payload())
            except ValueError as error:
                abort(400, str(error))
            with database(write=True) as db:
                values = settings(db)
                save_settings(db, values | {"controls": controls})
        with database() as db:
            return jsonify(controls=settings(db)["controls"], presets=preset_rows(db, limit=8),
                           actions=ACTIONS, pedals=PEDALS, functions=PEDAL_FUNCTIONS)

    @app.route("/settings/general", methods=("GET", "PATCH"))
    def settings_general():
        if request.method == "PATCH":
            try:
                changes = general.parse(object_payload())
            except ValueError as error:
                abort(400, str(error))
            with database(write=True) as db:
                values = settings(db)
                updated = values["general"] | changes
                if updated != values["general"]:
                    save_settings(db, values | {"general": updated})
        with database() as db:
            return jsonify(settings(db)["general"])

    @app.route("/settings/velocity", methods=("GET", "PATCH"))
    def settings_velocity():
        if request.method == "PATCH":
            payload = object_payload()
            if not payload or any(key not in ("mode", "white", "black", "bass_treble")
                                  for key in payload):
                abort(400, INVALID_REQUEST)
            changes = {}
            if "mode" in payload:
                if payload["mode"] not in velocity_curve.VELOCITY_MODES:
                    abort(400, INVALID_REQUEST)
                changes["mode"] = payload["mode"]
            if "bass_treble" in payload:
                amount = payload["bass_treble"]
                if type(amount) is not int or not 0 <= amount <= 100:
                    abort(400, "Bass–treble response must be a whole number between 0 and 100.")
                changes["bass_treble"] = amount
            for color in ("white", "black"):
                if color not in payload:
                    continue
                points = velocity_curve.valid_controls(payload[color])
                if points is None:
                    abort(400, "That key curve isn’t valid. Reset it and try again.")
                changes[color] = points
            with database(write=True) as db:
                values = settings(db)
                updated = values["velocity"] | changes
                if updated != values["velocity"]:
                    save_settings(db, values | {"velocity": updated})
        with database() as db:
            values = settings(db)["velocity"]
        return jsonify(values)

    return app


def status_snapshot(db, read_engine):
    values = settings_subset(db, ("volumes", "pitch", "general", "setup"))
    snapshot = read_engine() | {"volumes": values["volumes"], "pitch": values["pitch"],
                                "general": values["general"], "setup": values["setup"]}
    sampled_at = snapshot.pop("sampled_at", None)
    if isinstance(sampled_at, (int, float)):
        snapshot["engine_age"] = max(0.0, time.monotonic() - sampled_at)
    return snapshot


def general_keys_visible(snapshot):
    value = snapshot.get("general")
    if not isinstance(value, dict):
        return True
    return value.get("keyboard") is not False or value.get("chords") is not False


def live_keys_snapshot():
    result = engine("keys")
    keys = result.get("keys") if isinstance(result, dict) else None
    return keys if isinstance(keys, list) else []


def playback_session(payload):
    if "session" not in payload:
        return {}
    session = text_field(payload, "session")
    if not re.fullmatch(r"[0-9]{1,20}", session):
        abort(400, "That playback session has ended. Refresh and try again.")
    return {"session": session}


def track_command(command, **arguments):
    return jsonify(actions.track_command(engine, command, **arguments))


def recording_command(command, **arguments):
    return actions.recording_command(engine, command, **arguments)


def recording_items():
    with database() as db:
        rows = recording_rows(db)
        instrument_names = {row["id"]: row["name"] for row in db.execute(
            "SELECT id,name FROM instruments WHERE id IN "
            "(SELECT selection_id FROM recordings WHERE selection_kind='instrument')")}
        preset_names = {row["id"]: row["name"] for row in db.execute(
            "SELECT id,name FROM presets WHERE id IN "
            "(SELECT selection_id FROM recordings WHERE selection_kind='preset')")}
    items = []
    for row in rows:
        item = dict(row)
        item["date"] = recording_library.date_label(row["created"])
        kind = row["selection_kind"] or ""
        identifier = row["selection_id"] or 0
        if not identifier:
            name = None
        elif kind == "instrument":
            name = instrument_names.get(identifier)
        elif kind == "preset":
            name = preset_names.get(identifier)
        else:
            name = None
        item["sound"] = name or row["selection_name"] or ""
        item["selection_available"] = name is not None
        items.append(item)
    return items


def stop_recording_if_playing(recording):
    playback = engine_status().get("recording_playback")
    if isinstance(playback, dict) and playback.get("id") == recording:
        try:
            engine("record-stop-play")
        except (OSError, ValueError):
            pass


def parse_recording_selection(db, value):
    if not isinstance(value, dict):
        abort(400, "Choose an instrument or preset for this recording.")
    kind = value.get("kind")
    identifier = value.get("id")
    if kind not in ("instrument", "preset") or type(identifier) is not int or identifier <= 0:
        abort(400, "Choose an instrument or preset for this recording.")
    if kind == "instrument":
        item = db.execute("SELECT name FROM instruments WHERE id=?", (identifier,)).fetchone()
        if item is None:
            abort(404, "The selected instrument no longer exists.")
    else:
        item = db.execute("SELECT name FROM presets WHERE id=?", (identifier,)).fetchone()
        if item is None:
            abort(404, "The selected preset no longer exists.")
    return {"kind": kind, "id": identifier, "name": item["name"]}


def upload_kind(payload):
    kind = payload.get("kind", "library")
    if kind not in ("library", "track"):
        abort(400, INVALID_REQUEST)
    return kind


def bluetooth_payload(playback=None, bt_status=None):
    if playback is None:
        playback = engine_status()
    result = (bt_status if bt_status is not None else bluetooth.status()) \
        | {"pairing_seconds": bluetooth.PAIRING_SECONDS}
    result["engine"] = {"available": bool(playback.get("available")),
                        "message": playback.get("message", "")}
    stream = playback.get("bluetooth")
    result["stream"] = stream if isinstance(stream, dict) else {}
    result["streaming"] = bool(result["stream"].get("streaming"))
    audio_address = str(result["stream"].get("device") or "").casefold()
    result["connected"] = next(
        (device for device in result["devices"] if device["id"].casefold() == audio_address), None)
    bridge = playback.get("bluetooth_midi")
    bridge = bridge if isinstance(bridge, dict) else {}
    midi_address = str(bridge.get("device") or "").casefold()
    midi_device = next((device for device in result["devices"]
                        if device["id"].casefold() == midi_address), None)
    result["midi"] = {
        "available": bool(bridge.get("available")),
        "pairing": bool(bridge.get("pairing")),
        "connected": ({"name": midi_device["name"] if midi_device else "MIDI app"}
                      if midi_address else None),
        "sending": bool(bridge.get("sending")),
        "message": bridge.get("message") or (
            "Starting Bluetooth MIDI." if result["engine"]["available"] and not bridge else ""),
    }
    if not result.get("message"):
        result["message"] = result["stream"].get("message", "")
    return result


def read_upload(db, job, *, required=True):
    row = db.execute("SELECT * FROM jobs WHERE id=? AND kind IN ('library','track')", (job,)).fetchone()
    if row is None and required:
        abort(404, "This upload is no longer available.")
    return row


def library_entry_is_playable(db, library, path):
    return db.execute(
        "SELECT 1 FROM libraries, json_each(entries) WHERE libraries.id=? "
        "AND json_extract(value,'$.path')=? "
        "AND coalesce(json_extract(value,'$.error'),'')=''", (library, path)).fetchone() is not None


def library_rows(db, *, include_entries=True):
    if not include_entries:
        return [dict(row) for row in db.execute(
            "SELECT id,name,position,playable,invalid FROM libraries ORDER BY position,name,id")]
    rows = db.execute("SELECT * FROM libraries ORDER BY position, name, id").fetchall()
    libraries = []
    for row in rows:
        entries = json.loads(row["entries"])
        playable = row["playable"]
        invalid = row["invalid"]
        if playable is None or invalid is None:
            playable = sum(1 for entry in entries if not entry["error"])
            invalid = len(entries) - playable
        libraries.append(dict(row) | {"entries": entries, "playable": playable,
                                      "invalid": invalid})
    return libraries


def selection_uses_instrument(db, selection, instrument):
    if selection["kind"] == "instrument":
        return selection["id"] == instrument
    if selection["kind"] == "preset":
        return db.execute("SELECT 1 FROM preset_slots WHERE preset=? AND instrument=?",
                          (selection["id"], instrument)).fetchone() is not None
    return False


def reload_engine(selection):
    if not selection["id"] or not sync_engine_state():
        return
    try:
        engine("play", kind=selection["kind"], id=selection["id"], force=True)
    except (OSError, ValueError):
        pass


def insert_preset_slots(db, preset, slots):
    db.executemany("INSERT INTO preset_slots (preset,slot,instrument,gain_db,octave_shift) "
                   "VALUES (?,?,?,?,?)",
                   [(preset, slot, data["instrument"], data["gain_db"], data["octave_shift"])
                    for slot, data in slots.items()])


def octave_shift(value):
    try:
        return pitch.octave_shift(value)
    except ValueError as error:
        abort(400, str(error))


def preset_form(db, existing=None):
    payload = object_payload()
    name = text_field(payload, "name")
    if not 1 <= len(name) <= 120:
        abort(400, "Use a preset name of 1–120 characters.")
    split = integer(payload.get("split"), 1, 127, "Split point")
    raw_slots = payload.get("slots")
    if not isinstance(raw_slots, dict) or any(slot not in dict(SLOTS) for slot in raw_slots):
        abort(400, "That preset has invalid layers. Refresh and try again.")
    slots = {}
    for slot, label in SLOTS:
        entry = raw_slots.get(slot)
        if entry is None:
            if slot == "upper1":
                abort(400, "Choose an instrument for Upper 1.")
            continue
        if not isinstance(entry, dict):
            abort(400, "That preset layer isn’t valid. Refresh and try again.")
        instrument = integer(entry.get("instrument"), 1, 2**31 - 1, f"{label} instrument")
        if db.execute("SELECT id FROM instruments WHERE id=?", (instrument,)).fetchone() is None:
            abort(404, "That instrument no longer exists.")
        gain_db = number(entry.get("gain_db", 0), GAIN_MIN_DB, GAIN_MAX_DB, "Relative volume")
        previous = existing.get(slot, {}) if existing else {}
        shift = octave_shift(entry.get("octave_shift", previous.get("octave_shift", 0)))
        slots[slot] = {"instrument": instrument, "gain_db": gain_db, "octave_shift": shift}
    return name, split, slots


def selection_defaults(values, playback):
    changes = {}
    if not values["output"]:
        outputs = playback["outputs"]
        active = playback.get("output")
        if active and any(item["id"] == active for item in outputs):
            changes["output"] = active
        else:
            preferred = next((item["id"] for item in outputs if not item["hdmi"]), None)
            if preferred:
                changes["output"] = preferred
    if not values["midi_input"]:
        inputs = playback["inputs"]
        active = playback.get("midi_input")
        if active in inputs:
            changes["midi_input"] = active
        elif inputs:
            changes["midi_input"] = inputs[0]
    return changes


def settings_with_defaults(playback):
    with database() as db:
        values = settings(db)
    changes = selection_defaults(values, playback)
    if changes:
        with database(write=True) as db:
            values = settings(db)
            changes = {key: value for key, value in changes.items() if not values[key]}
            if changes:
                values |= changes
                save_settings(db, values)
    return values


def object_payload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, INVALID_REQUEST)
    return payload


def text_field(payload, key, default="", *, strip=True):
    value = payload.get(key, default)
    if not isinstance(value, str):
        abort(400, INVALID_REQUEST)
    return value.strip() if strip else value


def integer(value, minimum, maximum, name):
    try:
        if type(value) not in (int, str) or not re.fullmatch(r"[0-9]+", str(value)):
            raise ValueError
        result = int(value)
        if not minimum <= result <= maximum:
            raise ValueError
    except ValueError:
        abort(400, f"{name} must be between {minimum} and {maximum}.")
    return result


def number(value, minimum, maximum, name):
    try:
        result = float(value)
        if not math.isfinite(result) or not minimum <= result <= maximum:
            raise ValueError
    except (TypeError, ValueError):
        abort(400, f"{name} must be between {minimum} and {maximum}.")
    return result


