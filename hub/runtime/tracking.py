"""Automatic activity tracking derived from physical MIDI note activity."""

import logging
import re
import threading
import time
from datetime import date, datetime, time as time_of_day, timedelta

from . import state

LOG = logging.getLogger(__name__)

MIN_SESSION_SECONDS = 60
IDLE_GAP_SECONDS = 5 * 60
MAX_SESSION_SECONDS = 4 * 60 * 60
MAX_HELD_SECONDS = 5 * 60
MIN_ACTIVITY_CHANGES = 3
POLL_SECONDS = 0.2
WRITE_SECONDS = 30
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DAY_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
MONTH_PATTERN = re.compile(r"\d{4}-\d{2}")


def now():
    return int(time.time())


def clock(moment):
    try:
        value = datetime.fromtimestamp(int(moment))
    except (OSError, OverflowError, TypeError, ValueError):
        return ""
    hour = value.hour % 12 or 12
    return f"{hour}:{value.minute:02d} {'AM' if value.hour < 12 else 'PM'}"


def day_label(day):
    moment = datetime.combine(day, time_of_day(hour=12))
    return f"{WEEKDAYS[moment.weekday()]} {moment.day} {MONTHS[moment.month - 1]} {moment.year}"


def parse_day(value):
    if not isinstance(value, str) or not DAY_PATTERN.fullmatch(value):
        raise ValueError("That practice day isn’t valid.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("That practice day isn’t valid.") from error
    if parsed.isoformat() != value:
        raise ValueError("That practice day isn’t valid.")
    return parsed


def parse_month(value):
    if not isinstance(value, str) or not MONTH_PATTERN.fullmatch(value):
        raise ValueError("That practice month isn’t valid.")
    try:
        return date(int(value[:4]), int(value[5:]), 1)
    except ValueError as error:
        raise ValueError("That practice month isn’t valid.") from error


def day_bounds(day):
    start = datetime.combine(day, time_of_day.min).astimezone()
    end = datetime.combine(day + timedelta(days=1), time_of_day.min).astimezone()
    return int(start.timestamp()), int(end.timestamp())


def day_from_timestamp(moment):
    return datetime.fromtimestamp(int(moment)).date()


def session_end(row):
    value = row["ended"] if row["ended"] is not None else row["last_activity"]
    return max(int(row["started"]), int(value))


def overlapping_sessions(db, start, end):
    return db.execute(
        "SELECT * FROM activity_sessions WHERE started < ? "
        "AND coalesce(ended, last_activity) > ? ORDER BY started, id",
        (end, start)).fetchall()


def overlap(row, start, end):
    return max(int(row["started"]), start), min(session_end(row), end)


def session_payload(row, start, end):
    return {
        "started": start,
        "ended": end,
        "seconds": max(0, end - start),
        "start": clock(start),
        "end": clock(end),
        "running": row["ended"] is None,
    }


def summary(db, moment=None):
    moment = now() if moment is None else int(moment)
    today = day_from_timestamp(moment)
    start, end = day_bounds(today)
    total = 0
    active = None
    for row in overlapping_sessions(db, start, end):
        first, last = overlap(row, start, end)
        total += max(0, last - first)
        if row["ended"] is None:
            active = {
                "started": int(row["started"]),
                "elapsed": max(0, session_end(row) - int(row["started"])),
                "start": clock(row["started"]),
            }
    return {
        "now": moment,
        "day": today.isoformat(),
        "today_seconds": int(total),
        "active": active,
    }


def hours_for(day, start, end, rows):
    hours = [0] * 24
    for row in rows:
        first, last = overlap(row, start, end)
        if last <= first:
            continue
        for hour in range(24):
            hour_start = int(datetime.combine(day, time_of_day(hour)).astimezone().timestamp())
            hour_end = hour_start + 3600
            seconds = min(last, hour_end) - max(first, hour_start)
            if seconds > 0:
                hours[hour] += seconds
    return hours


def day_detail(db, day, moment=None):
    moment = now() if moment is None else int(moment)
    start, end = day_bounds(day)
    rows = overlapping_sessions(db, start, end)
    sessions = []
    for row in rows:
        first, last = overlap(row, start, end)
        if last <= first:
            continue
        sessions.append(session_payload(row, first, last))
    hours = hours_for(day, start, end, rows)
    return {
        "day": day.isoformat(),
        "label": day_label(day),
        "is_today": day == day_from_timestamp(moment),
        "seconds": int(sum(session["seconds"] for session in sessions)),
        "sessions": sessions,
        "hours": hours,
    }


def month_detail(db, value, moment=None):
    first = parse_month(value)
    moment = now() if moment is None else int(moment)
    following = (first + timedelta(days=32)).replace(day=1)
    month_start = day_bounds(first)[0]
    month_end = day_bounds(following)[0]
    totals = {}
    sessions = {}
    for row in overlapping_sessions(db, month_start, month_end):
        start, end = overlap(row, month_start, month_end)
        if end <= start:
            continue
        cursor = day_from_timestamp(start)
        last_day = day_from_timestamp(end - 1)
        while cursor <= last_day:
            day_start, day_end = day_bounds(cursor)
            seconds = min(end, day_end) - max(start, day_start)
            if seconds > 0:
                key = cursor.isoformat()
                totals[key] = totals.get(key, 0) + seconds
                sessions.setdefault(key, set()).add(row["id"])
            cursor += timedelta(days=1)
    today = day_from_timestamp(moment)
    days = []
    for offset in range((following - first).days):
        current = first + timedelta(days=offset)
        key = current.isoformat()
        days.append({
            "day": key,
            "dom": current.day,
            "weekday": current.weekday(),
            "seconds": int(totals.get(key, 0)),
            "sessions": len(sessions.get(key, ())),
            "is_today": current == today,
        })
    return {
        "month": value,
        "label": f"{MONTHS[first.month - 1]} {first.year}",
        "first_weekday": first.weekday(),
        "today": today.isoformat(),
        "days": days,
    }


def normalise_keys(keys):
    values = set()
    for item in keys or ():
        key = item.get("key") if isinstance(item, dict) else item
        if type(key) is int and 0 <= key <= 127:
            values.add(key)
    return tuple(sorted(values))


def finish_open_sessions():
    """Close sessions left open by a worker restart at their last activity."""
    with state.database(write=True) as db:
        db.execute("UPDATE activity_sessions SET ended = last_activity WHERE ended IS NULL")


class Tracker:
    """Turn held MIDI keys into persisted activity sessions."""

    def __init__(self, read_keys=None):
        self.read_keys = read_keys or read_engine_keys
        self.started = 0
        self.last_activity = 0
        self.activity_changes = 0
        self.session_id = None
        self.last_write = 0
        self.last_keys = None
        self.keys_since = 0

    def reset(self):
        self.started = 0
        self.last_activity = 0
        self.activity_changes = 0
        self.session_id = None
        self.last_write = 0
        self.last_keys = None
        self.keys_since = 0

    def observe(self, keys, moment=None):
        moment = now() if moment is None else int(moment)
        if self.started and moment - self.last_activity >= IDLE_GAP_SECONDS:
            self.close()
        signature = normalise_keys(keys)
        if not signature:
            self.last_keys = ()
            return
        if not self.started:
            self.started = moment
            self.last_activity = moment
            self.activity_changes = 1
            self.last_keys = signature
            self.keys_since = moment
        elif signature != self.last_keys:
            self.activity_changes += 1
            self.last_activity = moment
            self.last_keys = signature
            self.keys_since = moment
        elif moment - self.keys_since <= MAX_HELD_SECONDS:
            self.last_activity = moment
        if not self.session_id and self.last_activity - self.started >= MIN_SESSION_SECONDS \
                and self.activity_changes >= MIN_ACTIVITY_CHANGES:
            self.create()
        if self.session_id and self.last_activity - self.last_write >= WRITE_SECONDS:
            self.touch()
        if self.started and moment - self.started >= MAX_SESSION_SECONDS:
            self.cap()

    def create(self):
        with state.database(write=True) as db:
            cursor = db.execute(
                "INSERT INTO activity_sessions (started, last_activity) VALUES (?,?)",
                (self.started, self.last_activity))
            self.session_id = cursor.lastrowid
        self.last_write = self.last_activity

    def touch(self):
        if not self.session_id:
            return
        with state.database(write=True) as db:
            db.execute("UPDATE activity_sessions SET last_activity=? "
                       "WHERE id=? AND ended IS NULL",
                       (self.last_activity, self.session_id))
        self.last_write = self.last_activity

    def close(self):
        if self.session_id:
            with state.database(write=True) as db:
                db.execute("UPDATE activity_sessions SET last_activity=?, ended=? "
                           "WHERE id=? AND ended IS NULL",
                           (self.last_activity, self.last_activity, self.session_id))
        self.reset()

    def cap(self):
        if self.session_id:
            finish = self.started + MAX_SESSION_SECONDS
            with state.database(write=True) as db:
                db.execute("UPDATE activity_sessions SET last_activity=?, ended=? "
                           "WHERE id=? AND ended IS NULL",
                           (finish, finish, self.session_id))
        self.reset()

    def poll(self):
        try:
            keys = self.read_keys()
        except (OSError, ValueError):
            return False
        self.observe(keys)
        return True

    def run(self):
        while True:
            try:
                online = self.poll()
            except Exception:
                LOG.exception("Activity tracking could not be updated.")
                online = False
            # Do not keep opening the control socket while audio sleeps.
            time.sleep(POLL_SECONDS if online else 1.0)


def read_engine_keys():
    result = state.engine("keys")
    keys = result.get("keys") if isinstance(result, dict) else []
    return keys if isinstance(keys, list) else []


def start():
    finish_open_sessions()
    tracker = Tracker()
    thread = threading.Thread(target=tracker.run, name="pianobox-tracking", daemon=True)
    thread.start()
    return thread
