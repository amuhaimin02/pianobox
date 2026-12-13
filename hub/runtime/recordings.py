"""Recording event files, silence trimming, and Standard MIDI export."""

import base64
import json
import logging
import math
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from . import jobs, state

LOG = logging.getLogger(__name__)

# Files that failed registration, keyed by file name to the stat captured
# before the failed attempt. An unchanged stat skips the re-parse; a changed
# file (or a deleted one, pruned each cycle) is retried.
_UNREGISTERED: dict[str, tuple] = {}

MAX_RECORDING_SECONDS = 3 * 60 * 60
MAX_RENDER_SECONDS = 2 * 60 * 60
MAX_EVENTS = 1_000_000
MIN_TRIM_SECONDS = 0.10
TRIM_HEAD_SECONDS = 0.10
TRIM_TAIL_SECONDS = 0.20
WAV_RATE = 48000
WAV_CHANNELS = 2
WAV_BYTES_PER_SAMPLE = 3
WAV_TAIL_SECONDS = 3.0
MIDI_PPQ = 960
RECORDING_VERSION = 1
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def display_name(value, fallback="Recording"):
    name = " ".join(str(value or "").split())
    return name[:120] or fallback


def trimmed_name(db, name):
    """Return a unique copy name ending in ``(trimmed)``, then ``(trimmed) (N)``."""
    base = display_name(name)
    index = 0
    while True:
        suffix = " (trimmed)" if index == 0 else f" (trimmed) ({index})"
        candidate = base[:120 - len(suffix)].rstrip() + suffix
        if db.execute("SELECT 1 FROM recordings WHERE name=?", (candidate,)).fetchone() is None:
            return candidate
        index += 1


def clock_label(moment):
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def date_time_label(moment):
    return f"{MONTHS[moment.month - 1]} {moment.day}, {moment.year} - {clock_label(moment)}"


def default_name(created, sound=""):
    try:
        moment = datetime.fromtimestamp(int(created))
    except (OSError, OverflowError, TypeError, ValueError):
        moment = datetime.now()
    label = f"Recording - {date_time_label(moment)}"
    return label


def auto_record_name(created):
    try:
        moment = datetime.fromtimestamp(int(created))
    except (OSError, OverflowError, TypeError, ValueError):
        moment = datetime.now()
    return f"Auto-record - {date_time_label(moment)}"


def date_label(created):
    try:
        moment = datetime.fromtimestamp(int(created))
    except (OSError, OverflowError, TypeError, ValueError):
        return ""
    return date_time_label(moment)


def _valid_status(value):
    return type(value) is int and 0x80 <= value <= 0xEF


def parse_events(raw):
    if not isinstance(raw, list) or not raw:
        raise ValueError("This recording is empty.")
    if len(raw) > MAX_EVENTS:
        raise ValueError("This recording is too large.")
    events = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) < 4:
            raise ValueError("This recording’s file is damaged.")
        moment, status, first, second = item[:4]
        if (type(moment) not in (int, float) or isinstance(moment, bool)
                or not math.isfinite(moment) or moment < 0
                or moment > MAX_RECORDING_SECONDS):
            raise ValueError("This recording’s file is damaged.")
        if not _valid_status(status) or type(first) is not int or type(second) is not int:
            raise ValueError("This recording’s file is damaged.")
        if not 0 <= first <= 127 or not 0 <= second <= 127:
            raise ValueError("This recording’s file is damaged.")
        extra = item[4:5]
        if extra and ((status & 0xF0) not in (0x80, 0x90, 0xA0)
                      or type(extra[0]) is not int or not 0 <= extra[0] <= 127):
            raise ValueError("This recording’s file is damaged.")
        events.append([float(moment), status, first, second, *extra])
    events.sort(key=lambda event: event[0])
    return events


def load(path):
    document = json.loads(Path(path).read_text())
    if not isinstance(document, dict):
        raise ValueError("This recording’s file is damaged.")
    if document.get("version") != RECORDING_VERSION:
        raise ValueError("This recording’s file was made by a newer version.")
    for key in ("auto_record", "rate", "bpm", "beats", "created", "selection", "events"):
        if key not in document:
            raise ValueError("This recording’s file is incomplete.")
    if type(document["auto_record"]) is not bool:
        raise ValueError("This recording’s file is damaged.")
    rate = document["rate"]
    if type(rate) is not int or rate <= 0:
        raise ValueError("This recording’s file is damaged.")
    bpm = document["bpm"]
    if type(bpm) is not int or not 30 <= bpm <= 500:
        raise ValueError("This recording’s file is damaged.")
    beats = document["beats"]
    if type(beats) is not int or not 0 <= beats <= 16:
        raise ValueError("This recording’s file is damaged.")
    created = document["created"]
    if type(created) is not int or created < 0:
        raise ValueError("This recording’s file is damaged.")
    selection = document["selection"]
    if not isinstance(selection, dict):
        raise ValueError("This recording’s file is damaged.")
    kind = selection.get("kind")
    identifier = selection.get("id")
    if kind not in ("", "instrument", "preset"):
        raise ValueError("This recording’s file is damaged.")
    if type(identifier) is not int or identifier < 0:
        raise ValueError("This recording’s file is damaged.")
    events = parse_events(document["events"])
    meta = {
        "version": RECORDING_VERSION,
        "auto_record": document["auto_record"],
        "rate": rate,
        "bpm": bpm,
        "beats": beats,
        "created": created,
        "selection": {"kind": kind, "id": identifier},
    }
    return meta, events


def _track_event(event, notes, controls, bends):
    _, status, first, second, *original_key = event
    kind = status & 0xF0
    channel = status & 0x0F
    if kind in (0x80, 0x90):
        identity = (channel, original_key[0] if original_key else first)
        if kind == 0x90 and second:
            notes[identity] = (first, second, original_key)
        elif notes.pop(identity, None) is None:
            return False
    elif kind == 0xB0:
        if first in (120, 123):
            for key in [key for key in notes if key[0] == channel]:
                notes.pop(key)
        elif first == 121:
            for key in [key for key in controls if key[0] == channel]:
                controls.pop(key)
        else:
            controls[(channel, first)] = second
    elif kind == 0xE0:
        bends[channel] = (first, second)
    return True


def _active_state(events, until):
    notes = {}
    controls = {}
    bends = {}
    for event in events:
        if event[0] >= until:
            break
        _track_event(event, notes, controls, bends)
    return notes, controls, bends


def slice_events(events, start=0.0, end=None):
    """Cut a range and repair note/pedal state so the result plays cleanly."""
    if not events:
        raise ValueError("This recording is empty.")
    start = max(0.0, float(start))
    end = max(start + 0.01, float(end if end is not None else events[-1][0]))
    if start >= events[-1][0] and not _active_state(events, start)[0]:
        raise ValueError("The selected range has no notes.")
    duration = min(end - start, MAX_RECORDING_SECONDS)
    notes, controls, bends = _active_state(events, start)

    result = []
    for (channel, _), (pitch, velocity, original_key) in sorted(notes.items()):
        result.append([0.0, 0x90 | channel, pitch, velocity, *original_key])
    for (channel, number), value in sorted(controls.items()):
        result.append([0.0, 0xB0 | channel, number, value])
    for channel, (low, high) in sorted(bends.items()):
        result.append([0.0, 0xE0 | channel, low, high])

    for event in events:
        moment = event[0]
        if moment < start:
            continue
        if moment >= end:
            break
        if _track_event(event, notes, controls, bends):
            result.append([moment - start, *event[1:]])

    for (channel, _), (pitch, _, original_key) in sorted(notes.items()):
        result.append([duration, 0x80 | channel, pitch, 0, *original_key])
    for (channel, number), value in sorted(controls.items()):
        if number in (64, 66, 67) and value >= 64:
            result.append([duration, 0xB0 | channel, number, 0])
    for channel, (low, high) in sorted(bends.items()):
        if (low, high) != (0, 64):
            result.append([duration, 0xE0 | channel, 0, 64])
    if not result:
        raise ValueError("The selected range has no notes.")
    result.sort(key=lambda event: event[0])
    return result


def trim_silence(events):
    first = min(event[0] for event in events)
    last = max(event[0] for event in events)
    return slice_events(events, max(0.0, first - TRIM_HEAD_SECONDS),
                        last + TRIM_TAIL_SECONDS)


def duration(events):
    return max((event[0] for event in events), default=0.0)


def write_file(path, meta, events):
    path = Path(path)
    document = {
        "version": RECORDING_VERSION,
        "auto_record": meta.get("auto_record") is True,
        "rate": meta.get("rate", WAV_RATE),
        "bpm": meta.get("bpm", 120),
        "beats": meta.get("beats", 4),
        "created": meta.get("created", 0),
        "selection": meta.get("selection", {"kind": "", "id": 0}),
        "events": [[round(float(event[0]), 6), *event[1:]] for event in events],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".recording-",
                                     delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(json.dumps(document, ensure_ascii=True, separators=(",", ":")).encode())
            out.flush()
            os.fchmod(out.fileno(), 0o640)
            os.fsync(out.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def waveform(events):
    """Build a per-bin envelope from sorted events, retaining short note attacks."""
    rate = 20
    peaks = bytearray(math.ceil(events[-1][0] * rate) + 1) if events else bytearray()
    velocities = [0] * (16 * 128)
    energy = 0
    cursor = 0
    for index in range(len(peaks)):
        maximum = energy
        while cursor < len(events) and events[cursor][0] <= index / rate + 1e-9:
            _, status, note, velocity = events[cursor][:4]
            cursor += 1
            kind, channel = status & 0xF0, status & 15
            key = channel * 128 + note
            if kind in (0x80, 0x90):
                value = velocity if kind == 0x90 else 0
                energy += value * value - velocities[key] ** 2
                velocities[key] = value
                maximum = max(maximum, energy)
            elif kind == 0xB0 and note in (120, 123):
                start = channel * 128
                for key in range(start, start + 128):
                    energy -= velocities[key] ** 2
                    velocities[key] = 0
        peaks[index] = min(255, round(math.sqrt(maximum) * 255 / 127))
    return base64.b64encode(peaks).decode("ascii"), rate


def save_trimmed(target, source, meta, events):
    marker = target.with_suffix(".json.trimming")
    length = duration(events)
    peaks, rate = waveform(events)
    with tempfile.NamedTemporaryFile(prefix=".trim-", suffix=".part", dir=target.parent,
                                     delete=False) as staging:
        staged = Path(staging.name)
    try:
        write_file(staged, meta, events)
        with state.database(write=True) as db:
            name = trimmed_name(db, source["name"])
            # Keep the marker until commit so the indexer can tell an interrupted
            # trim apart from a new engine recording.
            os.link(staged, marker)
            os.replace(staged, target)
            db.execute(
                "INSERT INTO recordings "
                "(id,name,file,duration,events,size,bpm,beats,selection_kind,"
                "selection_id,selection_name,created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (target.stem, name, target.name, length, len(events), target.stat().st_size,
                 meta["bpm"], meta["beats"], meta["selection"]["kind"],
                 meta["selection"]["id"], source["selection_name"], meta["created"]))
            db.execute("INSERT INTO recording_peaks VALUES (?,?,?)", (target.stem, peaks, rate))
        marker.unlink(missing_ok=True)
    finally:
        staged.unlink(missing_ok=True)
    return name, length


def recover_trim(staged):
    target = staged.with_suffix("")
    with state.database(write=True) as db:
        if not staged.is_file():
            return
        retained = db.execute("SELECT 1 FROM recordings WHERE file=?", (target.name,)).fetchone()
        if retained:
            if not target.exists():
                staged.rename(target)
        else:
            target.unlink(missing_ok=True)
        staged.unlink(missing_ok=True)


def selection_name(db, kind, identifier):
    if not identifier:
        return None
    if kind == "instrument":
        row = db.execute("SELECT name FROM instruments WHERE id=?", (identifier,)).fetchone()
    elif kind == "preset":
        row = db.execute("SELECT name FROM presets WHERE id=?", (identifier,)).fetchone()
    else:
        return None
    return row["name"] if row else None


def remove_recording(identifier, path):
    staged = path.with_suffix(".json.deleting")
    with state.database(write=True) as db:
        jobs.cancel_recording_renders(db, identifier, "The recording was removed.")
        moved = path.is_file()
        if moved:
            path.rename(staged)
        try:
            db.execute("DELETE FROM recordings WHERE id=?", (identifier,))
            db.commit()
        except Exception:
            if moved:
                staged.rename(path)
            raise
    if moved:
        staged.unlink(missing_ok=True)


def recover_recording_removal(staged):
    path = staged.with_suffix("")
    with state.database(write=True) as db:
        retained = db.execute("SELECT 1 FROM recordings WHERE file=?", (path.name,)).fetchone()
        if retained and not path.exists() and staged.is_file():
            staged.rename(path)
        else:
            staged.unlink(missing_ok=True)


def sync_recordings():
    """Register event files written by the engine service and prune missing rows."""
    root = state.RECORDINGS
    root.mkdir(parents=True, exist_ok=True)
    now = datetime.now().timestamp()
    files = {}
    for staged in root.glob("*.json.trimming"):
        recover_trim(staged)
    for staged in root.glob("*.json.deleting"):
        recover_recording_removal(staged)
    for path in root.iterdir():
        if path.name.startswith("preview-") or path.name.endswith(".part"):
            try:
                if now - path.stat().st_mtime > 3600:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        if path.suffix == ".json" and re.fullmatch(r"[0-9a-f]{32}", path.stem) and path.is_file():
            files[path.name] = path

    with state.database() as db:
        known = {row["file"]: row["id"] for row in db.execute("SELECT id,file FROM recordings")}
    for filename in list(_UNREGISTERED):
        if filename not in files or filename in known:
            del _UNREGISTERED[filename]
    for filename in files.keys() - known.keys():
        path = files[filename]
        try:
            stat = path.stat()
        except OSError:
            continue
        key = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if _UNREGISTERED.get(filename) == key:
            continue
        if register_recording(path):
            _UNREGISTERED.pop(filename, None)
        elif not path.with_suffix(".json.trimming").exists():
            # A stat-keyed failure: the file settling after a mid-load change
            # yields a different key, so the next cycle retries it.
            if _UNREGISTERED.get(filename) != key:
                LOG.warning("Could not register recording %s; will retry when the file changes.",
                            filename)
            _UNREGISTERED[filename] = key
    missing = known.keys() - files.keys()
    if missing:
        with state.database(write=True) as db:
            for filename in missing:
                if (root / filename).is_file():
                    continue
                identifier = known[filename]
                jobs.cancel_recording_renders(db, identifier, "The recording was removed.")
                db.execute("DELETE FROM recordings WHERE id=? AND file=?", (identifier, filename))


def register_recording(path):
    """Register one engine recording file.

    Return True when the file is registered or deliberately skipped (a row
    already exists, or a ``.json.trimming`` marker guards a trim in
    progress), and False when registration failed or the file changed
    mid-load. Database errors propagate to the caller.
    """
    try:
        original = path.stat()
        meta, events = load(path)
        trimmed = trim_silence(events)
        peaks, rate = waveform(trimmed)
        meta["created"] = meta["created"] or int(original.st_mtime)
        expected = original
        if trimmed != events:
            if path.with_suffix(".json.trimming").exists():
                return True
            write_file(path, meta, trimmed)
            expected = path.stat()
        with state.database(write=True) as db:
            if db.execute("SELECT 1 FROM recordings WHERE id=?", (path.stem,)).fetchone():
                return True
            if path.with_suffix(".json.trimming").exists():
                return True
            current = path.stat()
            if (expected.st_ino, expected.st_mtime_ns) != (current.st_ino, current.st_mtime_ns):
                return False
            name = (auto_record_name(meta["created"]) if meta["auto_record"]
                    else default_name(meta["created"]))
            selection = meta["selection"]
            db.execute(
                "INSERT INTO recordings "
                "(id,name,file,duration,events,size,bpm,beats,selection_kind,"
                "selection_id,selection_name,created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (path.stem, name, path.name, duration(trimmed), len(trimmed), current.st_size,
                 meta["bpm"], meta["beats"], selection["kind"], selection["id"],
                 selection_name(db, selection["kind"], selection["id"]) or "", meta["created"]))
            db.execute("INSERT INTO recording_peaks VALUES (?,?,?)", (path.stem, peaks, rate))
            return True
    except (OSError, ValueError):
        # A file may disappear during reconciliation or be unreadable.
        return False


def wav_size(duration_seconds):
    seconds = min(MAX_RECORDING_SECONDS, max(0.0, float(duration_seconds)) + WAV_TAIL_SECONDS)
    return int(seconds * WAV_RATE * WAV_CHANNELS * WAV_BYTES_PER_SAMPLE)


def download_name(value, extension):
    name = display_name(value)
    keep = "".join(character if character.isalnum() or character in " .-_()" else "_"
                   for character in name).strip(" .")
    return f"{keep or 'Recording'}.{extension}"


def _variable_length(value):
    value = max(0, int(value))
    buffer = bytearray([value & 0x7F])
    value >>= 7
    while value:
        buffer.insert(0, 0x80 | (value & 0x7F))
        value >>= 7
    return bytes(buffer)


def midi_bytes(meta, events, name="Recording"):
    bpm = min(500, max(30, int(meta.get("bpm", 120))))
    beats = min(16, max(0, int(meta.get("beats", 4)))) or 4
    track = bytearray()

    def meta_event(kind, payload):
        track.extend(_variable_length(0))
        track.extend((0xFF, kind))
        track.extend(_variable_length(len(payload)))
        track.extend(payload)

    def ticks(moment):
        return int(round(float(moment) * MIDI_PPQ * bpm / 60.0))

    meta_event(0x51, int(round(60_000_000 / bpm)).to_bytes(3, "big"))
    meta_event(0x58, bytes([beats, 2, 24, 8]))
    encoded = display_name(name).encode("utf-8")[:120]
    meta_event(0x03, encoded)

    rows = []
    for event in events:
        moment, status, first, second = event[:4]
        kind = status & 0xF0
        if kind in (0x80, 0x90):
            priority = 0 if kind == 0x80 or not second else 2
        else:
            priority = 1
        rows.append((ticks(moment), priority, status, first, second))
    rows.sort(key=lambda row: (row[0], row[1]))

    previous = 0
    for tick, _, status, first, second in rows:
        delta = max(0, tick - previous)
        previous = tick
        track.extend(_variable_length(delta))
        kind = status & 0xF0
        if kind == 0xD0:
            track.extend((status, first))
        else:
            track.extend((status, first, second))
    track.extend(_variable_length(1))
    track.extend((0xFF, 0x2F, 0x00))

    header = b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big") + \
        (1).to_bytes(2, "big") + MIDI_PPQ.to_bytes(2, "big")
    return header + b"MTrk" + len(track).to_bytes(4, "big") + bytes(track)
