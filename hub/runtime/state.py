"""Persistent Hub state and the engine service's configuration snapshot."""

import contextlib
import fcntl
import json
import logging
import os
import socket
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from . import general as general_settings
from . import pitch
from . import power as power_settings
from . import recordings_settings
from . import setup as setup_settings
from . import tracks as track_settings
from . import velocity
from . import volumes
from .controls import default_controls, normalize_controls, snapshot_controls
from .metronome import defaults as default_metronome, normalize as normalize_metronome
from .performance import defaults as default_performance, normalize as normalize_performance

LOG = logging.getLogger(__name__)

ENGINE_SETTINGS = ("output", "midi_input", "selection", "volumes", "pitch",
                   "controls", "performance", "velocity", "metronome", "tracks",
                   "recordings", "power")

STATE = Path(os.environ.get("PIANOBOX_STATE", "/var/lib/pianobox"))
RUNTIME = Path(os.environ.get("PIANOBOX_RUNTIME", "/run/pianobox-engine"))
RELEASE = Path(os.environ.get("PIANOBOX_RELEASE", "/opt/pianobox/current"))
DB = STATE / "private/hub.db"
WORK = STATE / "private/jobs"
LIBRARIES = STATE / "libraries"
TRACKS = STATE / "tracks"
RECORDINGS = STATE / "recordings"
EXPORTS = STATE / "private/exports"
SNAPSHOT = STATE / "shared/engine.json"
DEFAULTS = {
    "output": "", "midi_input": "",
    "selection": {"kind": "", "id": 0},
    "volumes": volumes.defaults(),
    "pitch": pitch.defaults(),
    "controls": default_controls(),
    "performance": default_performance(),
    "velocity": velocity.defaults(),
    "metronome": default_metronome(),
    "tracks": track_settings.defaults(),
    "recordings": recordings_settings.defaults(),
    "power": power_settings.defaults(),
    "general": general_settings.defaults(),
    "setup": setup_settings.defaults(),
}
OCTAVE_SHIFT_COLUMN = "octave_shift INTEGER NOT NULL DEFAULT 0 CHECK (octave_shift BETWEEN -3 AND 3)"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS settings (
  id INTEGER PRIMARY KEY CHECK (id = 1), value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS libraries (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, entries TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0, playable INTEGER, invalid INTEGER
);
CREATE TABLE IF NOT EXISTS instruments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  library TEXT NOT NULL REFERENCES libraries(id), path TEXT NOT NULL,
  name TEXT NOT NULL, gain_db REAL NOT NULL DEFAULT 0, position INTEGER NOT NULL,
  {OCTAVE_SHIFT_COLUMN},
  UNIQUE (library, path)
);
CREATE TABLE IF NOT EXISTS presets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, split INTEGER NOT NULL DEFAULT 60,
  position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS preset_slots (
  preset INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
  slot TEXT NOT NULL CHECK (slot IN ('upper1','upper2','lower')),
  instrument INTEGER NOT NULL REFERENCES instruments(id) ON DELETE RESTRICT,
  gain_db REAL NOT NULL DEFAULT 0,
  {OCTAVE_SHIFT_COLUMN},
  PRIMARY KEY (preset, slot)
);
CREATE INDEX IF NOT EXISTS preset_slots_by_instrument ON preset_slots(instrument);
CREATE TABLE IF NOT EXISTS tracks (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, file TEXT NOT NULL UNIQUE,
  position INTEGER NOT NULL, duration REAL NOT NULL DEFAULT 0,
  size INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS track_peaks (
  track TEXT PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
  peaks TEXT NOT NULL, per_second INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS recordings (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, file TEXT NOT NULL UNIQUE,
  duration REAL NOT NULL DEFAULT 0, events INTEGER NOT NULL DEFAULT 0,
  size INTEGER NOT NULL DEFAULT 0, bpm INTEGER NOT NULL DEFAULT 120,
  beats INTEGER NOT NULL DEFAULT 4, selection_kind TEXT NOT NULL DEFAULT '',
  selection_id INTEGER NOT NULL DEFAULT 0, selection_name TEXT NOT NULL DEFAULT '',
  created INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE TABLE IF NOT EXISTS recording_peaks (
  recording TEXT PRIMARY KEY REFERENCES recordings(id) ON DELETE CASCADE,
  peaks TEXT NOT NULL, per_second INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started INTEGER NOT NULL,
  last_activity INTEGER NOT NULL,
  ended INTEGER,
  CHECK (ended IS NULL OR ended >= started)
);
CREATE INDEX IF NOT EXISTS activity_sessions_by_activity
  ON activity_sessions(started, ended);
CREATE TABLE IF NOT EXISTS auth_sessions (
  token TEXT PRIMARY KEY,
  pin_digest TEXT NOT NULL,
  expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_sessions_by_expiry ON auth_sessions(expires);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, name TEXT NOT NULL,
  created INTEGER NOT NULL DEFAULT (unixepoch()), size INTEGER NOT NULL DEFAULT 0,
  received INTEGER NOT NULL DEFAULT 0, checksum INTEGER NOT NULL DEFAULT 0,
  fingerprint TEXT, instrument INTEGER, result TEXT, message TEXT, url TEXT,
  recording TEXT, library TEXT, path TEXT, format TEXT, finished INTEGER,
  updated INTEGER, attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS jobs_by_status ON jobs(status, created);
"""


def connect():
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextlib.contextmanager
def database(*, write=False):
    with contextlib.closing(connect()) as db, db:
        if write:
            db.execute("BEGIN IMMEDIATE")
            before = db.execute("SELECT revision FROM engine_revision").fetchone()[0]
        yield db
        changed = write and db.execute("SELECT revision FROM engine_revision").fetchone()[0] != before
    if changed:
        sync_engine_state()


def initialize_revisions(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS engine_revision (
            revision INTEGER NOT NULL, published INTEGER NOT NULL
        );
        INSERT INTO engine_revision SELECT 0, -1
            WHERE NOT EXISTS (SELECT 1 FROM engine_revision);
        CREATE TABLE IF NOT EXISTS resource_revisions (
            scope TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO resource_revisions(scope) VALUES ('resources'), ('imports');
    """)
    # Drop triggers from older releases before recreating them below: with
    # IF NOT EXISTS, upgraded databases would keep stale definitions forever.
    stale = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
             if row[0].startswith(("library_counts_", "revision_"))]
    for name in stale:
        quoted = name.replace('"', '""')
        db.execute(f'DROP TRIGGER IF EXISTS "{quoted}"')
    archive_counts = (
        "(SELECT count(*) FROM json_each(entries) WHERE coalesce(json_extract(value,'$.error'),'')='')"
    )
    archive_count_update = f"SET playable={archive_counts}, invalid=json_array_length(entries)-{archive_counts}"
    db.execute(f"CREATE TRIGGER library_counts_insert AFTER INSERT ON libraries "
               f"BEGIN UPDATE libraries {archive_count_update} WHERE id=new.id; END")
    db.execute(f"CREATE TRIGGER library_counts_update AFTER UPDATE OF entries ON libraries "
               f"BEGIN UPDATE libraries {archive_count_update} WHERE id=new.id; END")

    engine_update = "UPDATE engine_revision SET revision=revision+1;"
    resource_update = "UPDATE resource_revisions SET revision=revision+1 WHERE scope='resources';"
    import_update = "UPDATE resource_revisions SET revision=revision+1 WHERE scope='imports';"

    def trigger(table, event, scope, body, condition=""):
        db.execute(f"CREATE TRIGGER revision_{table}_{event}_{scope} "
                   f"AFTER {event} ON {table} {condition} BEGIN {body} END")

    def changed(columns):
        return "WHEN " + " OR ".join(f"old.{column} IS NOT new.{column}" for column in columns)

    for table, columns in {
        "instruments": ("library", "path", "gain_db", "octave_shift"),
        "presets": ("split", "position"),
        "preset_slots": ("preset", "slot", "instrument", "gain_db", "octave_shift"),
        "tracks": ("file", "position", "created"),
        "recordings": ("file", "selection_kind", "selection_id", "created"),
    }.items():
        for event in ("insert", "delete"):
            trigger(table, event, "engine", engine_update)
        trigger(table, "update", "engine", engine_update, changed(columns))

    def changed_settings(keys):
        return "WHEN " + " OR ".join(
            f"json_extract(old.value, '$.{key}') IS NOT json_extract(new.value, '$.{key}')"
            for key in keys)

    trigger("settings", "update", "engine", engine_update,
            changed_settings((*ENGINE_SETTINGS, "general.cues")))
    trigger("settings", "update", "resources", resource_update,
            changed_settings((*ENGINE_SETTINGS, "general")))
    for table in ("libraries", "instruments", "presets", "preset_slots", "tracks",
                  "track_peaks", "recordings", "activity_sessions"):
        for event in ("insert", "update", "delete"):
            trigger(table, event, "resources", resource_update)
    for event, row in (("insert", "new"), ("update", "new"), ("delete", "old")):
        trigger("jobs", event, "imports", import_update, f"WHEN {row}.kind IN ('library','track')")
        trigger("jobs", event, "resources", resource_update,
                f"WHEN {row}.kind='suggest_gain' AND {row}.instrument IS NOT NULL"
                + (" AND old.status IS NOT new.status" if event == "update" else ""))

    table_scopes = {
        "libraries": ("libraries", "summary"),
        "instruments": ("libraries", "instruments", "presets", "recordings", "summary", "controls"),
        "presets": ("presets", "instruments", "recordings", "summary", "controls"),
        "preset_slots": ("presets", "instruments", "controls"),
        "tracks": ("tracks", "summary"),
        "track_peaks": ("tracks",),
        "recordings": ("recordings", "summary"),
        "activity_sessions": ("tracking",),
    }
    setting_scopes = {
        "summary": ("selection",), "tracks": ("tracks",), "recordings": ("recordings",),
        "metronome": ("metronome",),
        "devices": ("output", "midi_input", "performance"), "controls": ("controls",),
        "velocity": ("velocity",), "general": ("general",),
    }

    def advance(*scopes):
        names = ",".join(f"'{scope}'" for scope in scopes)
        return f"UPDATE resource_revisions SET revision=revision+1 WHERE scope IN ({names});"

    scopes = set(setting_scopes).union(*table_scopes.values())
    db.executemany("INSERT OR IGNORE INTO resource_revisions(scope) VALUES (?)",
                   [(scope,) for scope in sorted(scopes)])
    for table, domains in table_scopes.items():
        for event in ("insert", "update", "delete"):
            trigger(table, event, "domains", advance(*domains))
    for scope, keys in setting_scopes.items():
        trigger("settings", "update", scope, advance(scope), changed_settings(keys))
    for event, row in (("insert", "new"), ("update", "new"), ("delete", "old")):
        trigger("jobs", event, "instruments", advance("instruments"),
                f"WHEN {row}.kind='suggest_gain' AND {row}.instrument IS NOT NULL"
                + (" AND old.status IS NOT new.status" if event == "update" else ""))


def resource_revisions(db):
    return dict(db.execute("SELECT scope, revision FROM resource_revisions").fetchall())


def initialize():
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    TRACKS.mkdir(mode=0o750, parents=True, exist_ok=True)
    RECORDINGS.mkdir(mode=0o770, parents=True, exist_ok=True)
    EXPORTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        RECORDINGS.chmod(0o2770)
    except OSError:
        pass
    with database() as db:
        db.executescript(SCHEMA)
        # CREATE TABLE IF NOT EXISTS leaves older databases without new
        # columns; add the job watchdog columns idempotently.
        columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
        if "updated" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN updated INTEGER")
        if "attempts" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        initialize_revisions(db)
        db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (json.dumps(DEFAULTS),))
    sync_engine_state(force=True)
    DB.chmod(0o600)


def normalize_selection(value):
    if not isinstance(value, dict):
        return {"kind": "", "id": 0}
    kind = value.get("kind")
    identifier = value.get("id")
    if kind not in ("instrument", "preset") or type(identifier) is not int or identifier <= 0:
        return {"kind": "", "id": 0}
    return {"kind": kind, "id": identifier}


def _normalize_setting(key, value):
    if key in ("output", "midi_input"):
        return value if isinstance(value, str) else ""
    if key == "selection":
        return normalize_selection(value)
    if key == "volumes":
        return volumes.normalize(value)
    if key == "pitch":
        return pitch.normalize(value)
    if key == "controls":
        return normalize_controls(value)
    if key == "performance":
        return normalize_performance(value)
    if key == "velocity":
        return velocity.normalize(value)
    if key == "metronome":
        return normalize_metronome(value)
    if key == "tracks":
        return track_settings.normalize(value)
    if key == "recordings":
        return recordings_settings.normalize(value)
    if key == "power":
        return power_settings.normalize(value)
    if key == "general":
        return general_settings.normalize(value)
    if key == "setup":
        return setup_settings.normalize(value)
    return value


def _normalize_settings(loaded):
    values = {key: loaded.get(key, default) for key, default in DEFAULTS.items()}
    return {key: _normalize_setting(key, value) for key, value in values.items()}


def settings(db):
    loaded = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
    return _normalize_settings(loaded)


def settings_subset(db, keys):
    """Normalize only the requested settings, falling back to defaults."""
    loaded = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
    return {key: _normalize_setting(key, loaded.get(key, DEFAULTS.get(key))) for key in keys}


def save_settings(db, values):
    db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(values),))


def instruments(db):
    return db.execute("SELECT * FROM instruments ORDER BY position, id").fetchall()


def track_rows(db):
    return db.execute("SELECT * FROM tracks ORDER BY position, created, id").fetchall()


def recording_rows(db):
    return db.execute("SELECT * FROM recordings ORDER BY created DESC, id DESC").fetchall()


def preset_rows(db, limit=None):
    query = "SELECT * FROM presets ORDER BY position, id"
    if limit is not None:
        rows = db.execute(query + " LIMIT ?", (limit,)).fetchall()
    else:
        rows = db.execute(query).fetchall()
    presets = {row["id"]: dict(row) | {"slots": {}} for row in rows}
    slots = db.execute(
        "SELECT ps.preset, ps.slot, ps.gain_db, ps.octave_shift, i.id AS instrument, i.name AS instrument_name, "
        "i.library, i.path FROM preset_slots ps JOIN instruments i ON i.id=ps.instrument "
        "ORDER BY i.position, i.id").fetchall()
    for slot in slots:
        if slot["preset"] in presets:
            presets[slot["preset"]]["slots"][slot["slot"]] = dict(slot)
    return list(presets.values())


def selection_exists(db, selection):
    if not selection["id"]:
        return True
    if selection["kind"] == "instrument":
        return db.execute("SELECT 1 FROM instruments WHERE id=?", (selection["id"],)).fetchone() is not None
    if selection["kind"] == "preset":
        return db.execute("SELECT 1 FROM presets WHERE id=?", (selection["id"],)).fetchone() is not None
    return False


def atomic_json(path, value, mode=0o640):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pianobox-", delete=False) as out:
        temporary = Path(out.name)
        try:
            os.fchmod(out.fileno(), mode)
            out.write(json.dumps(value, ensure_ascii=True, allow_nan=False).encode())
            out.flush()
            os.fsync(out.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def engine_snapshot(db):
    saved = settings(db)
    values = {key: saved[key] for key in ENGINE_SETTINGS}
    if not selection_exists(db, values["selection"]):
        values["selection"] = {"kind": "", "id": 0}
    mode = values["velocity"]["mode"]
    if mode == "split":
        white = values["velocity"]["white"]
        black = values["velocity"]["black"]
    else:
        white = black = velocity.VELOCITY_DEFAULT_POINTS
    values["velocity"] = {"mode": mode,
                          "bass_treble": values["velocity"]["bass_treble"] if mode == "split" else 0,
                          "white": velocity.curve_table(white),
                          "black": velocity.curve_table(black)}
    presets = preset_rows(db)
    values["controls"] = snapshot_controls(values["controls"], presets, normalized=True)
    values["cues"] = saved["general"]["cues"]
    values["instruments"] = {
        str(row["id"]): {
            "path": f'{row["library"]}/{row["path"]}', "gain_db": row["gain_db"],
            "octave_shift": row["octave_shift"],
        }
        for row in instruments(db)
    }
    values["presets"] = {
        str(preset["id"]): {
            "split": preset["split"],
            "slots": {
                name: {
                    "instrument": slot["instrument"], "gain_db": slot["gain_db"],
                    "octave_shift": slot["octave_shift"],
                }
                for name, slot in preset["slots"].items()
            },
        }
        for preset in presets
    }
    tracks = track_rows(db)
    values["track_items"] = {
        row["id"]: {"file": row["file"]} for row in tracks
    }
    values["track_order"] = [row["id"] for row in tracks]
    saved_recordings = recording_rows(db)
    values["recording_items"] = {
        row["id"]: {"selection_kind": row["selection_kind"] or "",
                    "selection_id": row["selection_id"] or 0}
        for row in saved_recordings
    }
    values["recording_order"] = [row["id"] for row in saved_recordings]
    return values


@contextlib.contextmanager
def exclusive_file(path):
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def sync_engine_state(*, force=False):
    """Serialize publishers independently of the database writer lock."""
    try:
        with database() as db:
            revision, published = db.execute("SELECT revision, published FROM engine_revision").fetchone()
            if not force and revision == published and SNAPSHOT.is_file():
                return True
        # Both services that publish use the same private directory.
        with exclusive_file(WORK / ".snapshot.lock"):
            with database() as db:
                db.execute("BEGIN")
                revision, published = db.execute("SELECT revision, published FROM engine_revision").fetchone()
                if not force and revision == published and SNAPSHOT.is_file():
                    return True
                snapshot = engine_snapshot(db)
            atomic_json(SNAPSHOT, snapshot)
            # Use a plain connection here so updating the publication marker cannot
            # recursively call a publisher when a newer revision is already pending.
            with database() as db:
                db.execute("UPDATE engine_revision SET published=?", (revision,))
        return True
    except (OSError, sqlite3.OperationalError):
        if force:
            raise
        LOG.exception("Could not publish the PianoBox engine snapshot.")
        return False


class EngineReplyError(ValueError):
    """A connected engine returned a malformed or oversized reply."""


def engine_online():
    """True while the engine process is listening on its control socket."""
    return (RUNTIME / "control.sock").exists()


_WAKE_LOCK = threading.Lock()
_wake_failed_at = None


def wake_audio():
    """Leave idle sleep, if the engine service is waiting for a wake request."""
    global _wake_failed_at
    path = RUNTIME / "wake.sock"
    if not path.exists():
        return engine_online()
    with _WAKE_LOCK:
        if engine_online():
            _wake_failed_at = None
            return True
        if _wake_failed_at is not None and time.monotonic() - _wake_failed_at < 2.0:
            return engine_online()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(1)
                connection.connect(str(path))
                connection.sendall(b"wake\n")
        except OSError:
            pass
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if engine_online():
                _wake_failed_at = None
                return True
            time.sleep(0.05)
        _wake_failed_at = time.monotonic()
        return False


def engine(command, **arguments):
    limit = 32 * 1024 * 1024 if command == "auto-record-events" else 65536
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.75)
        connection.connect(str(RUNTIME / "control.sock"))
        connection.sendall((json.dumps({"command": command, **arguments}) + "\n").encode())
        with connection.makefile("rb") as stream:
            reply = stream.readline(limit + 1)
    if not reply:
        raise OSError("Audio is offline. Check the output in Settings.")
    if len(reply) > limit or not reply.endswith(b"\n"):
        raise EngineReplyError("Lost contact with the audio. Try again.")
    try:
        result = json.loads(reply)
    except ValueError as error:
        raise EngineReplyError("Lost contact with the audio. Try again.") from error
    if not isinstance(result, dict):
        raise EngineReplyError("Lost contact with the audio. Try again.")
    return result


def empty_track_status():
    return {"id": "", "pending": "", "playing": False, "paused": False,
            "loaded": False, "position": 0.0, "duration": 0.0, "loading": False,
            "speed": track_settings.DEFAULT_SPEED, "a": None, "b": None, "error": ""}


def offline_engine_status(runtime_state):
    return runtime_state | {"available": False, "active": 0, "active_kind": "",
                            "pending": 0, "pending_kind": "", "metronome": False,
                            "midi_input": runtime_state.get("midi_input", ""),
                            "inputs": runtime_state.get("inputs", []),
                            "track": empty_track_status(),
                            "sound_preview": {"session": "", "loading": False,
                                              "playing": False, "error": ""}}


def engine_status():
    started = time.monotonic()
    try:
        with (RUNTIME / "runtime.json").open() as stream:
            runtime_state = json.load(stream)
    except (OSError, ValueError):
        runtime_state = {"outputs": [], "output": "",
                         "message": "Audio is starting…"}
    runtime_state = runtime_state | {"outputs": runtime_state.get("outputs", [])}
    if runtime_state.get("sleeping") and not engine_online():
        return offline_engine_status(runtime_state)
    try:
        result = runtime_state | engine("status")
        if not isinstance(result.get("track"), dict):
            result["track"] = empty_track_status()
        # The engine reads its position and metronome phase while handling the
        # request. Publish when that observation happened so clients can age
        # the value instead of anchoring it at HTTP/SSE delivery time.
        return result | {"available": True, "sleeping": False,
                         "sampled_at": (started + time.monotonic()) / 2}
    except (OSError, ValueError):
        return offline_engine_status(runtime_state)


if __name__ == "__main__":
    initialize()
