"""Laned, lower-priority worker for downloads, imports, renders, and gain suggestions.

Each lane reserves its slots for its job kinds, so a long download
cannot starve a gain suggestion (or vice versa). A watchdog thread
expires jobs whose heartbeat goes stale; see jobs.stale_running.
"""

import json
import logging
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .library import (check_space, discover, display_name as archive_display_name,
                      extract, response_name, validate)
from .state import (RECORDINGS, RELEASE, LIBRARIES, STATE, TRACKS, WORK,
                    database)
from . import control_service, jobs, state, tracking
from . import recordings as recording_library
from . import tracks as track_library

LIMITER_CEILING = -1.0
DOWNLOAD_CHUNK = 1024 * 1024
MAINTENANCE_SECONDS = 1.0
FFMPEG = shutil.which("ffmpeg")
LOG = logging.getLogger(__name__)

# (lane name, job kinds served, reserved slots). Analysis gets its own
# slot so interactive gain suggestions never queue behind transfers or
# renders; renders are CPU-saturated, so extra slots would only share
# the same cores more thinly.
LANES = (
    ("analysis", ("suggest_gain",), 1),
    ("imports", ("library", "track"), 2),
    ("renders", ("render",), 1),
)
WATCHDOG_POLL_SECONDS = 10
# After the watchdog cancels a hung job cooperatively (and kills its
# subprocess group), the lane thread gets this long to leave. A thread
# still alive after that is stuck in an uninterruptible call, so the
# watchdog restarts the whole worker process instead.
WATCHDOG_GRACE_SECONDS = 120
_REGISTRY_LOCK = threading.Lock()
_ACTIVE = {}
_PROCESSES = {}


def _register_active(job):
    with _REGISTRY_LOCK:
        _ACTIVE[job] = {"thread": threading.current_thread(), "deadline": None}


def _unregister_active(job):
    with _REGISTRY_LOCK:
        _ACTIVE.pop(job, None)


def _register_process(job, pgid):
    with _REGISTRY_LOCK:
        _PROCESSES[job] = pgid


def _unregister_process(job, pgid=None):
    with _REGISTRY_LOCK:
        if pgid is None or _PROCESSES.get(job) == pgid:
            _PROCESSES.pop(job, None)


def _kill_process_group(job):
    with _REGISTRY_LOCK:
        pgid = _PROCESSES.get(job)
    if pgid is None:
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass


def human_size(count):
    return f"{count / (1000 * 1000):.1f} MB"


def probe_track(path):
    """Read audio metadata with the native libsndfile decoder."""
    binary = RELEASE / "bin" / "pianobox-engine"
    try:
        result = subprocess.run([str(binary), "--track-info", str(path)],
                                capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        LOG.warning("Could not check audio file %s: %s", path, error)
        raise ValueError("This audio file couldn’t be checked. Try another file.") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        LOG.warning("Audio validation failed for %s: %s", path, " / ".join(detail[-3:]))
        raise ValueError("This audio file isn’t supported.")
    try:
        info = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as error:
        raise ValueError("This audio file couldn’t be read.") from error
    if not isinstance(info, dict) or not info.get("ok"):
        raise ValueError("This audio file isn’t supported.")
    duration = info.get("duration")
    if type(duration) not in (int, float) or duration <= 0:
        raise ValueError("This audio file has no playable sound.")
    extension = str(info.get("extension") or "audio").lower()
    if not re.fullmatch(r"[a-z0-9]{1,10}", extension):
        extension = "audio"
    peaks, per_second = peak_data(info.get("peaks"), info.get("peaks_per_second"))
    return {"duration": float(duration), "extension": extension,
            "peaks": peaks, "peaks_per_second": per_second}


def transcode_track(path):
    """Convert a format the native decoder rejects to FLAC, or return None."""
    if not FFMPEG:
        return None
    output = WORK / f"{path.stem}.transcode.flac"
    output.unlink(missing_ok=True)
    limit = track_library.MAX_TRACK_BYTES + 1024 * 1024
    check_space(WORK, limit)
    try:
        result = subprocess.run(
            [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error",
             "-protocol_whitelist", "file", "-i", str(path),
             "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000",
             "-c:a", "flac", "-sample_fmt", "s16",
             "-t", str(track_library.MAX_TRACK_SECONDS + 1),
             "-fs", str(limit),
             "-f", "flac", str(output)],
            capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        LOG.warning("Could not convert audio file %s: %s", path, error)
        output.unlink(missing_ok=True)
        return None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        LOG.warning("Audio conversion failed for %s: %s", path, " / ".join(detail[-3:]))
        output.unlink(missing_ok=True)
        return None
    try:
        size = output.stat().st_size
    except OSError:
        size = 0
    if not size:
        output.unlink(missing_ok=True)
        return None
    if size > track_library.MAX_TRACK_BYTES:
        output.unlink(missing_ok=True)
        raise ValueError("The converted audio file is too large. Try a shorter track.")
    return output


def track_info(path):
    """Validate an audio file, converting other formats with ffmpeg when needed."""
    converted = None
    try:
        info = probe_track(path)
    except ValueError as error:
        converted = transcode_track(path)
        if converted is None:
            raise ValueError(
                "This audio file isn’t supported. Convert it to MP3, WAV, FLAC, "
                "OGG/Opus, AIFF, AU, CAF, or W64.") from error
        try:
            info = probe_track(converted)
        except Exception:
            converted.unlink(missing_ok=True)
            raise
        info["source"] = converted
    if info["duration"] > track_library.MAX_TRACK_SECONDS:
        if converted is not None:
            converted.unlink(missing_ok=True)
        minutes = track_library.MAX_TRACK_SECONDS // 60
        raise ValueError(f"Tracks must be shorter than {minutes} minutes.")
    return info


def peak_data(value, per_second):
    """Validate the waveform payload returned by the engine."""
    if not isinstance(value, str) or not value or len(value) > 2_000_000:
        return "", track_library.PEAKS_PER_SECOND
    if not re.fullmatch(r"[A-Za-z0-9+/]*={0,2}", value):
        return "", track_library.PEAKS_PER_SECOND
    if type(per_second) is not int or not 1 <= per_second <= 100:
        per_second = track_library.PEAKS_PER_SECOND
    return value, per_second


def track_peaks(path):
    """Extract the waveform envelope for an existing track."""
    binary = RELEASE / "bin" / "pianobox-engine"
    try:
        result = subprocess.run([str(binary), "--track-peaks", str(path)],
                                capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        LOG.warning("Could not analyse waveform for %s: %s", path, error)
        raise ValueError("This track’s waveform couldn’t be read.") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        LOG.warning("Waveform analysis failed for %s: %s", path, " / ".join(detail[-3:]))
        raise ValueError("This track’s waveform couldn’t be read.")
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as error:
        raise ValueError("This track’s waveform couldn’t be read.") from error
    peaks, per_second = peak_data(data.get("peaks"), data.get("per_second"))
    if not peaks:
        raise ValueError("This track’s waveform couldn’t be read.")
    return peaks, per_second


def download(job):
    token = job["id"]
    url = job["url"]
    if not url:
        raise ValueError("Enter a link to the file.")
    limit = track_library.MAX_TRACK_BYTES if job["kind"] == "track" else 0
    source = WORK / f"{token}.part"
    source.unlink(missing_ok=True)
    jobs.update(token, f"Connecting to {job['name']}…", status="downloading", received=0, size=0)
    request = Request(url, headers={"User-Agent": "PianoBox/1.0"})
    try:
        with urlopen(request, timeout=30) as response:
            name = response_name(response, job["name"])
            content_type = response.headers.get("Content-Type", "")
            if content_type.split(";", 1)[0].strip().lower() in (
                    "text/html", "application/xhtml+xml"):
                expected = "audio file" if job["kind"] == "track" else "archive"
                raise ValueError("That link opens a web page, not a downloadable "
                                 f"{expected}. Use a direct link.")
            if name != job["name"]:
                jobs.update(token, f"Downloading {name}…", name=name)
            length = response.headers.get("Content-Length")
            try:
                size = max(0, int(length)) if length is not None else 0
            except ValueError:
                size = 0
            if limit and size > limit:
                raise ValueError("This audio file is too large.")
            if size:
                check_space(WORK, size)
            jobs.update(token, f"Downloading {name}…", size=size)
            received = 0
            progress_received = 0
            progress_at = time.monotonic()
            last_update = 0.0
            # read1 returns after a single recv, so a trickle server cannot
            # hide inside one long blocking read; progress is a MiB of
            # growth within 120 seconds, not merely any byte.
            read_block = response.read1 if hasattr(response, "read1") else response.read
            with source.open("xb") as stream:
                while True:
                    block = read_block(DOWNLOAD_CHUNK)
                    if not block:
                        break
                    received += len(block)
                    if limit and received > limit:
                        raise ValueError("This audio file is too large.")
                    check_space(WORK, len(block))
                    stream.write(block)
                    now = time.monotonic()
                    if received - progress_received >= DOWNLOAD_CHUNK:
                        progress_received, progress_at = received, now
                    elif now - progress_at > 120:
                        raise ValueError("The download stalled. Check the link and try again.")
                    if now - last_update >= 1.0:
                        jobs.update(token, received=received, size=size or None)
                        last_update = now
                stream.flush()
                os.fsync(stream.fileno())
            jobs.update(token, f"Downloaded {human_size(received)}.", received=received,
                   size=size or received)
    except (HTTPError, URLError, OSError) as error:
        LOG.warning("Download failed for %s: %s", job["name"], error)
        raise ValueError("The download failed. Check the link and try again.") from error
    return name


def import_library(job):
    token = job["id"]
    source = WORK / f"{token}.part"
    stage = WORK / f"{token}.extract"
    target = LIBRARIES / token
    shutil.rmtree(stage, ignore_errors=True)
    # A crash after rename but before the database commit leaves a recoverable orphan.
    if target.exists():
        shutil.rmtree(target)
    last_update = 0

    def progress(count=0, length=0):
        nonlocal last_update
        now = time.monotonic()
        if now - last_update > 1.0:
            jobs.update(token, f"Extracted {count} files · {length // (1000 * 1000)} MB" if count else None)
            last_update = now

    try:
        extract(source, stage, progress)
        jobs.update(token, "Checking the sample files…")
        entries = discover(stage, progress)
        # The shared sample directory is setgid. Move files from private staging
        # into it with the group the engine service can read.
        group = LIBRARIES.stat().st_gid
        for path in [stage, *stage.rglob("*")]:
            os.chown(path, -1, group)
        with database(write=True) as db:
            jobs.require_running(db, token)
            os.rename(stage, target)
            db.execute("INSERT INTO libraries (id,name,entries,position) VALUES "
                       "(?,?,?,(SELECT coalesce(max(position),0)+1 FROM libraries))",
                       (token, archive_display_name(job["name"]), json.dumps(entries)))
            jobs.finish_import(db, token)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    source.unlink(missing_ok=True)


def import_track(job):
    token = job["id"]
    source = WORK / f"{token}.part"
    if not source.exists():
        raise ValueError("The upload didn’t include an audio file. Try again.")
    size = source.stat().st_size
    if size > track_library.MAX_TRACK_BYTES:
        raise ValueError("This audio file is too large.")
    jobs.update(token, "Checking the audio file…")
    prepared = source
    moved = False
    try:
        info = dict(track_info(source))
        prepared = info.pop("source", source)
        if info["duration"] > track_library.MAX_TRACK_SECONDS:
            minutes = track_library.MAX_TRACK_SECONDS // 60
            raise ValueError(f"Tracks must be shorter than {minutes} minutes.")
        extension = info["extension"]
        filename = f"{token}.{extension}"
        target = TRACKS / filename
        TRACKS.mkdir(mode=0o750, parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        os.replace(prepared, target)
        moved = True
        os.chown(target, -1, TRACKS.stat().st_gid)
        target.chmod(0o640)
        if not info.get("peaks") and (RELEASE / "bin" / "pianobox-engine").is_file():
            jobs.update(token)
            try:
                info["peaks"], info["peaks_per_second"] = track_peaks(target)
            except ValueError:
                pass
        with database(write=True) as db:
            jobs.require_running(db, token)
            db.execute(
                "INSERT INTO tracks (id,name,file,position,duration,size) VALUES "
                "(?,?,?,(SELECT coalesce(max(position),0)+1 FROM tracks),?,?)",
                (token, track_library.display_name(job["name"]), filename,
                 info["duration"], target.stat().st_size))
            if info.get("peaks"):
                db.execute("INSERT OR REPLACE INTO track_peaks (track,peaks,per_second) "
                           "VALUES (?,?,?)",
                           (token, info["peaks"],
                            info.get("peaks_per_second") or track_library.PEAKS_PER_SECOND))
            jobs.finish_import(db, token)
    except Exception:
        if moved:
            target.unlink(missing_ok=True)
        raise
    finally:
        source.unlink(missing_ok=True)
        if prepared != source:
            prepared.unlink(missing_ok=True)


def backfill_peaks(limit=None):
    """Analyse tracks imported before waveform envelopes were stored."""
    if not (RELEASE / "bin" / "pianobox-engine").is_file():
        return
    query = ("SELECT t.id, t.file FROM tracks t "
             "LEFT JOIN track_peaks p ON p.track=t.id "
             "WHERE p.track IS NULL ORDER BY t.position, t.created, t.id")
    arguments = ()
    if limit is not None:
        query += " LIMIT ?"
        arguments = (limit,)
    with database() as db:
        rows = db.execute(query, arguments).fetchall()
    for row in rows:
        filename = row["file"]
        if Path(filename).name != filename:
            continue
        path = TRACKS / filename
        if not path.is_file():
            continue
        try:
            peaks, per_second = track_peaks(path)
        except OSError:
            # The engine binary is unavailable; retry after the next start.
            return
        except ValueError:
            continue
        with database(write=True) as db:
            retained = db.execute("SELECT 1 FROM tracks WHERE id=?",
                                  (row["id"],)).fetchone()
            if retained is not None:
                db.execute("INSERT OR REPLACE INTO track_peaks (track,peaks,per_second) "
                           "VALUES (?,?,?)", (row["id"], peaks, per_second))
        time.sleep(0.2)


def start_peaks_backfill():
    thread = threading.Thread(target=backfill_peaks, name="pianobox-waveforms",
                              daemon=True)
    thread.start()
    return thread


def suggested_gain(base, current, previous):
    """Shift a measurement by the offset given to the last suggestion for the sample."""
    if current is None or previous is None:
        return base, 0.0
    if previous["library"] != current["library"] or previous["path"] != current["path"]:
        return base, 0.0
    try:
        details = json.loads(previous["result"]) if previous["result"] else {}
    except (TypeError, ValueError):
        details = {}
    if not isinstance(details, dict):
        return base, 0.0
    try:
        measured = float(details.get("base_gain_db", details["gain_db"]))
    except (KeyError, TypeError, ValueError):
        return base, 0.0
    trim = current["gain_db"] - measured
    return max(-20.0, min(20.0, base + trim)), trim


def suggest_gain(job):
    library = job["library"]
    sample = job["path"]
    if job["instrument"] is not None:
        with database() as db:
            instrument = db.execute("SELECT * FROM instruments WHERE id=?", (job["instrument"],)).fetchone()
        if instrument is None:
            raise ValueError("This instrument no longer exists.")
        library = instrument["library"]
        sample = instrument["path"]
    if not library or not sample:
        raise ValueError("Choose a playable sample.")
    root = LIBRARIES / library
    path = root / sample
    validate(root, path)
    check_space(WORK, 32 * 1024 * 1024)
    log = WORK / f'{job["id"]}.log'
    try:
        with log.open("w") as output:
            args = [sys.executable, "-m", "runtime.suggest_gain", str(path), "--sfizz-render",
                    str(RELEASE / "bin/sfizz_render"), "--limiter-threshold", str(LIMITER_CEILING)]
            env = os.environ | {"PIANOBOX_LIBRARIES": str(LIBRARIES),
                                "TMPDIR": str(WORK)}
            with subprocess.Popen(args, env=env,
                                  stdout=output, stderr=subprocess.STDOUT, start_new_session=True) as process:
                _register_process(job["id"], process.pid)
                try:
                    deadline = time.monotonic() + 900
                    while process.poll() is None:
                        jobs.update(job["id"])
                        if time.monotonic() >= deadline:
                            raise ValueError("The loudness check took too long. Try again.")
                        time.sleep(1.0)
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                    _unregister_process(job["id"], process.pid)
        output = log.read_text(errors="replace")
        fields = dict(re.findall(r"^([a-z0-9_]+)=(.*)$", output, re.M))
        if process.returncode != 0 or not re.fullmatch(r"-?\d+(?:\.\d+)?", fields.get("gain_db", "")):
            LOG.warning("Loudness check failed for %s:\n%s", sample, output[-2000:])
            raise ValueError("This sound couldn’t be measured. Try again.")
        gain, trim = float(fields["gain_db"]), 0.0
        if job["instrument"] is not None:
            with database() as db:
                current = db.execute("SELECT gain_db,library,path FROM instruments WHERE id=?",
                                     (job["instrument"],)).fetchone()
                previous = db.execute(
                    "SELECT library,path,result FROM jobs WHERE kind='suggest_gain' AND instrument=? "
                    "AND status='done' AND id<>? ORDER BY created DESC, rowid DESC LIMIT 1",
                    (job["instrument"], job["id"])).fetchone()
            gain, trim = suggested_gain(gain, current, previous)
        fields["base_gain_db"] = fields["gain_db"]
        fields["trim_db"] = round(trim, 1)
        fields["gain_db"] = f"{round(gain, 1):g}"
        jobs.update(job["id"], "Loudness check ready.", status="done",
                    result=json.dumps(fields, separators=(",", ":")))
    finally:
        log.unlink(missing_ok=True)


def render_download(job):
    token = job["id"]
    fmt = jobs.render_format(job)
    with database() as db:
        recording = db.execute("SELECT * FROM recordings WHERE id=?",
                               (job["recording"],)).fetchone()
    if recording is None:
        raise ValueError("This recording no longer exists.")
    if Path(recording["file"]).name != recording["file"]:
        raise ValueError("This recording’s file is damaged.")
    source = RECORDINGS / recording["file"]
    if not source.is_file():
        raise ValueError("This recording’s file is missing.")
    estimate = recording_library.wav_size(recording["duration"])
    if fmt == "mp3":
        estimate += max(8 * 1024 * 1024, estimate // 8)
    check_space(WORK, estimate)
    output, rendered = jobs.render_paths(job)
    for path in (output, rendered):
        path.unlink(missing_ok=True)
    log = WORK / f"{token}.render.log"
    if not state.sync_engine_state():
        raise ValueError("The audio couldn’t be prepared. Try again.")
    process = None
    complete = False
    try:
        with log.open("w") as errors:
            process = subprocess.Popen(
                [str(RELEASE / "bin/pianobox-engine"), "--render", str(STATE),
                 str(source), str(output if fmt == "wav" else rendered)],
                stdout=subprocess.PIPE, stderr=errors, text=True,
                start_new_session=True)
            _register_process(token, process.pid)
            selector = selectors.DefaultSelector()
            selector.register(process.stdout, selectors.EVENT_READ)
            progress = 0
            deadline = time.monotonic() + 6 * 3600
            last_heartbeat = 0.0
            try:
                while process.poll() is None:
                    now = time.monotonic()
                    if now - last_heartbeat >= 2.0:
                        jobs.update(token)
                        last_heartbeat = now
                    if now >= deadline:
                        raise ValueError(f"Preparing the {fmt.upper()} took too long. Try again.")
                    for _ in selector.select(0.5):
                        line = process.stdout.readline()
                        if not line:
                            break
                        try:
                            payload = json.loads(line)
                        except ValueError:
                            continue
                        if "progress" in payload:
                            ratio = max(0.0, min(1.0, float(payload["progress"])))
                            value = int(round(ratio * (90 if fmt == "mp3" else 100)))
                            if value != progress:
                                progress = value
                                jobs.update(token, f"Preparing {fmt.upper()}…", received=progress)
                process.wait()
            finally:
                selector.close()
        report = log.read_text(errors="replace")
        if process.returncode != 0:
            LOG.warning("Render failed for %s:\n%s", output, report[-2000:])
            raise ValueError(f"The {fmt.upper()} couldn’t be prepared. Try again.")
        if fmt == "mp3":
            encoder = shutil.which("lame")
            if not encoder:
                raise ValueError("This device can’t create MP3 files.")
            jobs.update(token, "Encoding MP3…", received=95)
            encoded = subprocess.run(
                [encoder, "--silent", "--preset", "standard", str(rendered), str(output)],
                capture_output=True, text=True)
            if encoded.returncode != 0:
                detail = (encoded.stderr or encoded.stdout).strip().splitlines()
                LOG.warning("MP3 encode failed:\n%s", " / ".join(detail[-3:]))
                raise ValueError("The MP3 couldn’t be created. Try WAV instead.")
            rendered.unlink(missing_ok=True)
        jobs.update(token, f"{fmt.upper()} ready.", status="done", received=100,
               size=output.stat().st_size, result=output.name)
        complete = True
    finally:
        if process is not None:
            _unregister_process(token, process.pid)
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        rendered.unlink(missing_ok=True)
        if not complete:
            output.unlink(missing_ok=True)
        log.unlink(missing_ok=True)


def maintain_recordings_and_snapshot():
    failures = 0
    next_recordings = 0.0
    next_cleanup = time.monotonic() + 60
    while True:
        try:
            state.sync_engine_state()
        except Exception:
            LOG.exception("Could not publish the engine snapshot.")
        if time.monotonic() >= next_cleanup:
            try:
                jobs.cleanup_stale_uploads()
                jobs.cleanup_finished_jobs()
            except Exception:
                LOG.exception("Could not clean up jobs.")
            next_cleanup = time.monotonic() + 60
        if time.monotonic() >= next_recordings:
            try:
                recording_library.sync_recordings()
                failures = 0
                next_recordings = time.monotonic()
            except Exception:
                failures += 1
                LOG.exception("Could not reconcile PianoBox state.")
                next_recordings = time.monotonic() + min(30, 2 ** (failures - 1))
        time.sleep(MAINTENANCE_SECONDS)


def _run_job(job):
    _register_active(job["id"])
    try:
        if job["kind"] == "library":
            if job["url"]:
                name = download(job)
                job = dict(job) | {"name": name}
                jobs.update(job["id"], "Extracting the archive…", status="running")
            import_library(job)
        elif job["kind"] == "track":
            if job["url"]:
                name = download(job)
                job = dict(job) | {"name": name}
                jobs.update(job["id"], "Checking the audio file…", status="running")
            import_track(job)
        elif job["kind"] == "render":
            jobs.update(job["id"], f"Preparing {('MP3' if job['format'] == 'mp3' else 'WAV')}…",
                   status="running")
            render_download(job)
        else:
            suggest_gain(job)
    except jobs.Canceled:
        pass
    except Exception as error:
        jobs.fail(job["id"], str(error))
    finally:
        _unregister_active(job["id"])
        if job["kind"] in jobs.IMPORT_KINDS:
            (WORK / f'{job["id"]}.part').unlink(missing_ok=True)


def _lane_loop(name, kinds, stop=None):
    while stop is None or not stop.is_set():
        try:
            job = jobs.claim(kinds)
        except Exception:
            LOG.exception("Could not claim %s work.", name)
            time.sleep(1.0)
            continue
        if not job:
            time.sleep(0.5)
            continue
        _run_job(job)


def watchdog_once(exit_fn=None):
    """Expire hung jobs; restart the worker if one ignores cancellation."""
    for row in jobs.stale_running():
        _kill_process_group(row["id"])
        status = jobs.expire(row["id"])
        if status:
            LOG.warning("Stopped hung %s job %s (%s).", row["kind"], row["id"], status)
            with _REGISTRY_LOCK:
                active = _ACTIVE.get(row["id"])
                if active is not None:
                    active["deadline"] = time.monotonic() + WATCHDOG_GRACE_SECONDS
    now = time.monotonic()
    with _REGISTRY_LOCK:
        active = list(_ACTIVE.items())
    for job_id, info in active:
        if (info["deadline"] is not None and now >= info["deadline"]
                and info["thread"].is_alive()):
            LOG.error("Job %s ignored cancellation; restarting the worker.", job_id)
            (exit_fn or os._exit)(1)
            return


def _watchdog_loop():
    while True:
        try:
            watchdog_once()
        except Exception:
            LOG.exception("Watchdog check failed.")
        time.sleep(WATCHDOG_POLL_SECONDS)


def main():
    jobs.cleanup_startup()
    control_service.start()
    tracking.start()
    start_peaks_backfill()
    threading.Thread(target=maintain_recordings_and_snapshot,
                     name="pianobox-state", daemon=True).start()
    threads = []
    for name, kinds, slots in LANES:
        for index in range(slots):
            thread = threading.Thread(
                target=_lane_loop, args=(name, kinds),
                name=f"pianobox-{name}-{index + 1}", daemon=True)
            thread.start()
            threads.append(thread)
    threading.Thread(target=_watchdog_loop, name="pianobox-watchdog", daemon=True).start()
    while all(thread.is_alive() for thread in threads):
        time.sleep(1.0)
    LOG.error("A worker lane stopped; restarting the worker.")
    os._exit(1)


if __name__ == "__main__":
    main()
