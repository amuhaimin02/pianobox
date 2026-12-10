"""Own persistent job transitions and retention for the Hub and worker."""

import shutil
import time

from . import state
from .state import database

IMPORT_KINDS = ("library", "track")
STALE_UPLOAD_SECONDS = 30 * 60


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
    with database(write=bool(fields)) as db:
        require_running(db, job)
        if fields:
            db.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id=?", (*values, job))


def claim():
    # The worker polls for work twice a second. Start with a read-only probe so
    # an idle queue does not hold the database's write lock or open a writer.
    with database() as db:
        if db.execute("SELECT 1 FROM jobs WHERE status='queued' LIMIT 1").fetchone() is None:
            return None
    with database(write=True) as db:
        job = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created, rowid LIMIT 1").fetchone()
        if job:
            message = ("Preparing sample archive…" if job["kind"] == "library"
                       else "Preparing track…" if job["kind"] == "track"
                       else f"Preparing {('MP3' if job['format'] == 'mp3' else 'WAV')} download…"
                       if job["kind"] == "render"
                       else "Measuring loudness…")
            claimed = db.execute(
                "UPDATE jobs SET status='running', message=? WHERE id=? AND status='queued'",
                (message, job["id"])).rowcount
            if not claimed:
                job = None
    return job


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


def cleanup_finished_jobs():
    """Remove expired jobs and their files."""
    canceled_before = int(time.time()) - 10 * 60
    failed_before = int(time.time()) - 7 * 24 * 60 * 60
    with database(write=True) as db:
        rows = db.execute(
            "SELECT id FROM jobs WHERE kind IN ('library','track') AND "
            "((status IN ('done','canceled') AND created < ?) "
            "OR (status='failed' AND created < ?))", (canceled_before, failed_before)).fetchall()
        for row in rows:
            (state.WORK / f'{row["id"]}.part').unlink(missing_ok=True)
        db.execute(
            "DELETE FROM jobs WHERE kind IN ('library','track') AND "
            "((status IN ('done','canceled') AND created < ?) "
            "OR (status='failed' AND created < ?))", (canceled_before, failed_before))
        renders = db.execute(
            "SELECT id,format FROM jobs WHERE kind='render' AND "
            "((status IN ('done','canceled') AND coalesce(finished, created) < ?) "
            "OR (status='failed' AND coalesce(finished, created) < ?))", (canceled_before, failed_before)).fetchall()
        for row in renders:
            for path in render_paths(row):
                path.unlink(missing_ok=True)
        db.execute(
            "DELETE FROM jobs WHERE kind='render' AND "
            "((status IN ('done','canceled') AND coalesce(finished, created) < ?) "
            "OR (status='failed' AND coalesce(finished, created) < ?))", (canceled_before, failed_before))


def cleanup_startup():
    with database(write=True) as db:
        db.execute("UPDATE jobs SET status='queued' WHERE status='running'")
        db.execute("UPDATE jobs SET status='queued', received=0, message='Waiting to download.' "
                   "WHERE kind IN ('library','track') AND status='downloading'")
        db.execute("UPDATE jobs SET status='canceled', message=? "
                   "WHERE kind IN ('library','track') AND status='uploading' AND url IS NULL",
                   ("The box restarted before the upload finished. Upload it again.",))
        finished = db.execute("SELECT id FROM jobs WHERE kind IN ('library','track') AND "
                              "status IN ('done','failed','canceled')").fetchall()
        active = {row["id"] for row in db.execute(
            "SELECT id FROM jobs WHERE kind IN ('library','track') AND "
            "status IN ('queued','running','downloading')")}
        for job in finished:
            (state.WORK / f'{job["id"]}.part').unlink(missing_ok=True)
        db.execute("DELETE FROM jobs WHERE kind IN ('library','track') AND status IN ('done','canceled')")
        for staged in state.WORK.glob("*.deleted"):
            retained = db.execute("SELECT 1 FROM libraries WHERE id=?", (staged.stem,)).fetchone()
            if retained and not (state.LIBRARIES / staged.stem).exists():
                staged.rename(state.LIBRARIES / staged.stem)
            elif not retained:
                shutil.rmtree(staged)
        for staged in state.WORK.glob("*.track-deleted"):
            token = staged.name.removesuffix(".track-deleted")
            retained = db.execute("SELECT file FROM tracks WHERE id=?", (token,)).fetchone()
            if retained and not (state.TRACKS / retained["file"]).exists():
                staged.rename(state.TRACKS / retained["file"])
            else:
                staged.unlink(missing_ok=True)
        for row in db.execute("SELECT id,format,status FROM jobs WHERE kind='render'"):
            output, temporary = render_paths(row)
            temporary.unlink(missing_ok=True)
            if row["status"] != "done":
                output.unlink(missing_ok=True)
        for path in state.WORK.glob("*.render.wav"):
            path.unlink(missing_ok=True)
        for path in state.WORK.glob("*.transcode.flac"):
            path.unlink(missing_ok=True)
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


