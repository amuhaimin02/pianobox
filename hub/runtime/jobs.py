"""Own persistent job transitions and retention for the Hub and worker."""

import shutil
import time

from . import state
from .state import database

IMPORT_KINDS = ("library", "track")
STALE_UPLOAD_SECONDS = 30 * 60
# A running job is considered hung when its heartbeat (the `updated`
# column, touched by every update() call from the job loops) is older
# than this. Thresholds stay generous where a single phase can block
# without heartbeating: track probing/transcoding/peaks are bounded
# subprocess waits of up to 300 s each, and MP3 encoding is likewise a
# long silent subprocess run. Suggest-gain and WAV rendering heartbeat
# every 1-2 s from their poll loops, so they can be detected sooner.
STALE_SECONDS = {"library": 300, "track": 900, "render": 900, "suggest_gain": 180}
STALE_DEFAULT_SECONDS = 300
MAX_ATTEMPTS = 3
HUNG_MESSAGE = "The operation stopped responding and was stopped. Try again."


class Canceled(Exception):
    pass


def advance_upload(db, job, received):
    status = "queued" if received == job["size"] else "uploading"
    db.execute("UPDATE jobs SET received=?, status=? WHERE id=?", (received, status, job["id"]))


def require_running(db, job):
    row = db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()
    if row is None or row["status"] not in ("running", "downloading"):
        raise Canceled()


def finish_import(db, job):
    require_running(db, job)
    db.execute("DELETE FROM jobs WHERE id=?", (job,))


def fail(job, message):
    with database(write=True) as db:
        db.execute("UPDATE jobs SET status='failed', message=? WHERE id=? "
                   "AND status IN ('running','downloading')", (message[:2000], job))


def render_format(job):
    return job["format"] if job["format"] in ("wav", "mp3") else "wav"


def render_paths(job):
    token = job["id"]
    return state.WORK / f"{token}.{render_format(job)}", state.WORK / f"{token}.render.wav"


def cancel_recording_renders(db, recording, reason):
    db.execute("UPDATE jobs SET status='canceled', message=? WHERE kind='render' "
               "AND recording=? AND status IN ('queued','running')", (reason, recording))


def cancel(job):
    with database(write=True) as db:
        row = db.execute("SELECT id,status,kind,format FROM jobs WHERE id=?", (job,)).fetchone()
        if row is None:
            return "This import or download is no longer available."
        status = row["status"]
        kind = row["kind"]
        if status in ("uploading", "queued", "running", "downloading"):
            db.execute("UPDATE jobs SET status='canceled', message='Canceled.' WHERE id=?", (job,))
            if kind in IMPORT_KINDS and status in ("uploading", "queued"):
                (state.WORK / f"{job}.part").unlink(missing_ok=True)
        elif kind in (*IMPORT_KINDS, "render"):
            db.execute("DELETE FROM jobs WHERE id=?", (job,))
            # The worker owns cleanup for a job that was already canceled.
            if status != "canceled":
                if kind in IMPORT_KINDS:
                    (state.WORK / f"{job}.part").unlink(missing_ok=True)
                else:
                    for path in render_paths(row):
                        path.unlink(missing_ok=True)
        else:
            return "This import or download is no longer running."
    return None


def update(job, message=None, *, status=None, received=None, size=None, name=None,
           result=None):
    fields = []
    values = []
    for column, value in (("message", message), ("status", status),
                          ("received", received), ("size", size), ("name", name),
                          ("result", result)):
        if value is not None:
            fields.append(f"{column}=?")
            values.append(value)
    if status in ("done", "failed", "canceled"):
        fields.append("finished=unixepoch()")
    # Every update is also a heartbeat: the watchdog expires running
    # jobs whose `updated` goes stale (see stale_running).
    fields.append("updated=unixepoch()")
    with database(write=True) as db:
        require_running(db, job)
        db.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id=?", (*values, job))


def claim(kinds=None):
    # Lanes pass the kinds they serve so a reserved slot never has to
    # wait behind another lane's work. The worker polls twice a second;
    # start with a read-only probe so an idle queue does not hold the
    # database's write lock or open a writer.
    if isinstance(kinds, str):
        kinds = (kinds,)
    elif kinds is not None:
        kinds = tuple(kinds)
    if kinds is not None and not kinds:
        return None
    probe = "SELECT 1 FROM jobs WHERE status='queued'"
    order = "SELECT * FROM jobs WHERE status='queued'"
    arguments = ()
    if kinds:
        marks = ",".join("?" * len(kinds))
        probe += f" AND kind IN ({marks})"
        order += f" AND kind IN ({marks})"
        arguments = kinds
    order += " ORDER BY created, rowid LIMIT 1"
    with database() as db:
        if db.execute(probe + " LIMIT 1", arguments).fetchone() is None:
            return None
    with database(write=True) as db:
        job = db.execute(order, arguments).fetchone()
        if job:
            message = ("Preparing sample archive…" if job["kind"] == "library"
                       else "Preparing track…" if job["kind"] == "track"
                       else f"Preparing {('MP3' if job['format'] == 'mp3' else 'WAV')} download…"
                       if job["kind"] == "render"
                       else "Measuring loudness…")
            claimed = db.execute(
                "UPDATE jobs SET status='running', message=?, updated=unixepoch(), "
                "attempts=attempts+1 WHERE id=? AND status='queued'",
                (message, job["id"])).rowcount
            if not claimed:
                job = None
    return job


def stale_running(now=None):
    """Running jobs whose heartbeat is older than their kind's threshold."""
    if now is None:
        now = int(time.time())
    with database() as db:
        rows = db.execute(
            "SELECT id, kind, attempts, created, updated FROM jobs "
            "WHERE status IN ('running','downloading')").fetchall()
    stale = []
    for row in rows:
        threshold = STALE_SECONDS.get(row["kind"], STALE_DEFAULT_SECONDS)
        if now - (row["updated"] or row["created"] or now) > threshold:
            stale.append(dict(row))
    return stale


def expire(job, message=HUNG_MESSAGE):
    """Stop a hung job: cancel it, or fail it once it exhausts its attempts.

    Cancellation is cooperative — the job loop raises Canceled at its
    next require_running() checkpoint. Returns the new status, or None
    when the job was no longer running.
    """
    with database(write=True) as db:
        row = db.execute(
            "SELECT attempts FROM jobs WHERE id=? AND status IN ('running','downloading')",
            (job,)).fetchone()
        if row is None:
            return None
        status = "failed" if row["attempts"] >= MAX_ATTEMPTS else "canceled"
        db.execute(
            "UPDATE jobs SET status=?, message=?, finished=unixepoch(), updated=unixepoch() "
            "WHERE id=? AND status IN ('running','downloading')",
            (status, message[:2000], job))
    return status


def cleanup_stale_uploads():
    """Cancel abandoned manual uploads so their partial archives do not linger."""
    now = time.time()
    with database() as db:
        rows = db.execute("SELECT id, created FROM jobs WHERE kind IN ('library','track') "
                          "AND status='uploading' AND url IS NULL "
                          "AND created <= ?", (now - STALE_UPLOAD_SECONDS,)).fetchall()
    if rows:
        with database(write=True) as db:
            for row in rows:
                part = state.WORK / f'{row["id"]}.part'
                try:
                    touched = part.stat().st_mtime
                except FileNotFoundError:
                    touched = row["created"]
                if now - touched >= STALE_UPLOAD_SECONDS:
                    changed = db.execute(
                        "UPDATE jobs SET status='canceled', message=? WHERE id=? AND status='uploading'",
                        ("The upload timed out. Try again or add the file from a link.", row["id"])).rowcount
                    if changed:
                        part.unlink(missing_ok=True)


SUGGEST_GAIN_BEFORE_SECONDS = 7 * 24 * 60 * 60


def _suggest_gain_expiry(db, before):
    # A row is expired only when a newer row exists for the same instrument,
    # so the latest row per instrument is always kept; sample-level rows
    # (instrument NULL) expire on age alone.
    return db.execute(
        "DELETE FROM jobs WHERE kind='suggest_gain' AND status IN ('done','failed','canceled') "
        "AND created < ? AND (instrument IS NULL OR EXISTS ("
        "SELECT 1 FROM jobs newer WHERE newer.kind='suggest_gain' "
        "AND newer.instrument = jobs.instrument "
        "AND (newer.created > jobs.created "
        "OR (newer.created = jobs.created AND newer.rowid > jobs.rowid))))",
        (before,)).rowcount


def cleanup_finished_jobs():
    """Remove expired jobs and their files."""
    now = int(time.time())
    canceled_before = now - 10 * 60
    failed_before = now - 7 * 24 * 60 * 60
    suggest_before = now - SUGGEST_GAIN_BEFORE_SECONDS
    # Probe read-only so an idle cleanup never takes the write lock. The
    # EXISTS-newer guard deletes only non-latest suggest_gain rows per
    # instrument; sample-level rows (instrument NULL) expire after 7 days.
    with database() as db:
        probe = db.execute(
            "SELECT 1 FROM jobs WHERE "
            "(kind IN ('library','track') AND ((status IN ('done','canceled') AND created < ?) "
            "OR (status='failed' AND created < ?))) "
            "OR (kind='render' AND ((status IN ('done','canceled') AND coalesce(finished, created) < ?) "
            "OR (status='failed' AND coalesce(finished, created) < ?))) "
            "OR (kind='suggest_gain' AND status IN ('done','failed','canceled') AND created < ? "
            "AND (instrument IS NULL OR EXISTS (SELECT 1 FROM jobs newer "
            "WHERE newer.kind='suggest_gain' AND newer.instrument = jobs.instrument "
            "AND (newer.created > jobs.created "
            "OR (newer.created = jobs.created AND newer.rowid > jobs.rowid))))) LIMIT 1",
            (canceled_before, failed_before, canceled_before, failed_before,
             suggest_before)).fetchone()
        if probe is None:
            return
        import_ids = [row["id"] for row in db.execute(
            "SELECT id FROM jobs WHERE kind IN ('library','track') AND "
            "((status IN ('done','canceled') AND created < ?) "
            "OR (status='failed' AND created < ?))", (canceled_before, failed_before))]
        renders = [dict(row) for row in db.execute(
            "SELECT id,format FROM jobs WHERE kind='render' AND "
            "((status IN ('done','canceled') AND coalesce(finished, created) < ?) "
            "OR (status='failed' AND coalesce(finished, created) < ?))",
            (canceled_before, failed_before))]
    for job_id in import_ids:
        (state.WORK / f"{job_id}.part").unlink(missing_ok=True)
    for row in renders:
        for path in render_paths(row):
            path.unlink(missing_ok=True)
    with database(write=True) as db:
        if import_ids:
            db.execute(
                f"DELETE FROM jobs WHERE id IN ({','.join('?' * len(import_ids))})", import_ids)
        if renders:
            render_ids = [row["id"] for row in renders]
            db.execute(
                f"DELETE FROM jobs WHERE id IN ({','.join('?' * len(render_ids))})", render_ids)
        _suggest_gain_expiry(db, suggest_before)


def cleanup_startup():
    with database(write=True) as db:
        # Requeue interrupted work, but fail jobs that already used up
        # their attempts so a poison job cannot crash-loop the worker.
        exhausted = [row["id"] for row in db.execute(
            "SELECT id FROM jobs WHERE status IN ('running','downloading') AND attempts>=?",
            (MAX_ATTEMPTS,))]
        for job in exhausted:
            db.execute(
                "UPDATE jobs SET status='failed', message=?, finished=unixepoch(), "
                "updated=unixepoch() WHERE id=?", (HUNG_MESSAGE, job))
        db.execute("UPDATE jobs SET status='queued' WHERE status='running'")
        db.execute("UPDATE jobs SET status='queued', received=0, message='Waiting to download.' "
                   "WHERE kind IN ('library','track') AND status='downloading'")
        db.execute("UPDATE jobs SET status='canceled', message=? "
                   "WHERE kind IN ('library','track') AND status='uploading' AND url IS NULL",
                   ("The box restarted before the upload finished. Upload it again.",))
    # Collect the recovery state read-only, do the filesystem work outside
    # any transaction, then delete the finished import rows in a short
    # write transaction. Every step is idempotent if startup is interrupted.
    with database() as db:
        finished = [row["id"] for row in db.execute(
            "SELECT id FROM jobs WHERE kind IN ('library','track') AND "
            "status IN ('done','failed','canceled')")]
        active = {row["id"] for row in db.execute(
            "SELECT id FROM jobs WHERE kind IN ('library','track') AND "
            "status IN ('queued','running','downloading')")}
        library_ids = {row["id"] for row in db.execute("SELECT id FROM libraries")}
        track_files = {row["id"]: row["file"] for row in db.execute("SELECT id,file FROM tracks")}
        renders = [dict(row) for row in db.execute("SELECT id,format,status FROM jobs WHERE kind='render'")]
    for job_id in finished:
        (state.WORK / f"{job_id}.part").unlink(missing_ok=True)
    for staged in state.WORK.glob("*.deleted"):
        retained = staged.stem in library_ids
        if retained and not (state.LIBRARIES / staged.stem).exists():
            staged.rename(state.LIBRARIES / staged.stem)
        elif not retained:
            shutil.rmtree(staged)
    for staged in state.WORK.glob("*.track-deleted"):
        token = staged.name.removesuffix(".track-deleted")
        filename = track_files.get(token)
        if filename is not None and not (state.TRACKS / filename).exists():
            staged.rename(state.TRACKS / filename)
        else:
            staged.unlink(missing_ok=True)
    for row in renders:
        output, temporary = render_paths(row)
        temporary.unlink(missing_ok=True)
        if row["status"] != "done":
            output.unlink(missing_ok=True)
    for path in state.WORK.glob("*.render.wav"):
        path.unlink(missing_ok=True)
    for path in state.WORK.glob("*.transcode.flac"):
        path.unlink(missing_ok=True)
    with database(write=True) as db:
        db.execute("DELETE FROM jobs WHERE kind IN ('library','track') AND status IN ('done','canceled')")
    for part in state.WORK.glob("*.part"):
        if part.stem not in active:
            part.unlink(missing_ok=True)
    for log in state.WORK.glob("*.render.log"):
        log.unlink(missing_ok=True)
    for stage in state.WORK.glob("*.extract"):
        shutil.rmtree(stage, ignore_errors=True)
    for log in state.WORK.glob("*.log"):
        log.unlink(missing_ok=True)
    with database() as db:
        referenced = {row["file"] for row in db.execute("SELECT file FROM tracks")}
    track_root = state.TRACKS if state.TRACKS.exists() else None
    if track_root:
        for path in track_root.iterdir():
            if path.is_file() and path.name not in referenced:
                path.unlink(missing_ok=True)


