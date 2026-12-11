"""Apply keyboard and pedal shortcut actions from the engine."""

import logging
import secrets
import threading
import time

from . import actions, bluetooth, metronome, pitch, state, tracks, volumes
from .controls import ACTION_BY_CODE

VOLUME_STEP = 5
POLL_SECONDS = 0.1
OFFLINE_SECONDS = 1.0
LOG = logging.getLogger(__name__)


def _engine(command, **arguments):
    try:
        result = state.engine(command, **arguments)
    except (OSError, ValueError):
        return {}
    if command != "cue" and result.get("ok") is False:
        _cue("error")
    return result


def _cue(sound="info"):
    _engine("cue", sound=sound)


def adjust_volume(source, delta):
    if source not in volumes.VOLUME_SOURCES:
        return
    value, changed = actions.adjust_volume(source, delta)
    if not changed:
        _cue("error")
    return value


def adjust_master_volume(delta):
    return adjust_volume("master", delta)


def track_control(command, **arguments):
    try:
        return actions.track_command(_engine, command, **arguments)
    except actions.ActionError:
        return {}


def toggle_track():
    playback = state.engine_status().get("track") or {}
    if playback.get("playing") or playback.get("paused"):
        track_control("track-pause", paused=not playback.get("paused"))
        return
    with state.database() as db:
        rows = state.track_rows(db)
    if rows:
        track_control("track-play", id=rows[0]["id"])
    else:
        _cue("error")


def restart_track():
    playback = state.engine_status().get("track") or {}
    identifier = playback.get("id")
    if not identifier:
        with state.database() as db:
            rows = state.track_rows(db)
        identifier = rows[0]["id"] if rows else ""
    if identifier:
        track_control("track-play", id=identifier)
    else:
        _cue("error")


def seek_track(delta):
    playback = state.engine_status().get("track") or {}
    if not playback.get("id"):
        _cue("error")
        return
    position = playback.get("position") or 0
    duration = playback.get("duration") or 0
    target = max(0.0, position + delta)
    if duration > 0:
        target = min(target, duration)
    track_control("track-seek", position=target)


def change_track_speed(delta):
    playback = state.engine_status().get("track") or {}
    if not playback.get("id"):
        _cue("error")
        return
    current = playback.get("speed") or 1.0
    speed = round(max(tracks.MIN_SPEED, min(tracks.MAX_SPEED, current + delta)), 2)
    track_control("track-speed", speed=speed)


def reset_track_speed():
    track_control("track-speed", speed=1.0)


def toggle_track_loop():
    return actions.set_track_loop()["loop"]


def toggle_track_shuffle():
    return actions.set_track_shuffle()["shuffle"]


def bluetooth_media(action):
    try:
        bluetooth.media_control(action)
    except bluetooth.BluetoothError:
        _cue("error")


def set_track_mark(mark):
    playback = state.engine_status().get("track") or {}
    if not playback.get("id"):
        _cue("error")
        return
    position = playback.get("position") or 0
    a = playback.get("a")
    b = playback.get("b")
    if mark == "a":
        a = position
    else:
        b = position
    track_control("track-marks", a=a, b=b)


def clear_track_marks():
    track_control("track-marks", a=None, b=None)


def panic():
    _engine("panic")


def select_preset(preset):
    if not preset:
        _cue("error")
        return
    try:
        actions.select_sound(state.engine, {"kind": "preset", "id": preset}, cue=False)
    except actions.ActionError:
        _cue("error")


def select_relative_preset(step):
    with state.database() as db:
        rows = state.preset_rows(db)
        selection = state.settings(db)["selection"]
    if not rows:
        _cue("error")
        return
    identifiers = [row["id"] for row in rows]
    if selection.get("kind") == "preset" and selection.get("id") in identifiers:
        index = (identifiers.index(selection["id"]) + step) % len(identifiers)
    else:
        index = 0 if step > 0 else len(identifiers) - 1
    select_preset(identifiers[index])


def toggle_recording():
    recorder = state.engine_status().get("recorder") or {}
    if recorder.get("state") == "saving":
        _cue("error")
        return
    if recorder.get("state") == "recording":
        _engine("record-stop")
    else:
        _engine("record-start", id=secrets.token_hex(16))


def _play_recording(identifier):
    with state.database() as db:
        row = db.execute("SELECT * FROM recordings WHERE id=?", (identifier,)).fetchone()
        sound = actions.recording_sound(db, row) if row is not None else None
        if not sound or not sound["available"]:
            return False
        try:
            actions.play_recording(state.engine, db, row, sound)
        except actions.ActionError:
            pass
    return True


def toggle_recording_playback():
    playback = state.engine_status().get("recording_playback") or {}
    if playback.get("playing"):
        _engine("recording-pause", paused=True)
    elif playback.get("paused"):
        _engine("recording-pause", paused=False)
    elif playback.get("id") == "auto_record":
        _engine("auto-record-play")
    elif playback.get("id"):
        if not _play_recording(playback["id"]):
            _cue("error")
    else:
        with state.database() as db:
            rows = state.recording_rows(db)
        if not any(_play_recording(row["id"]) for row in rows):
            _cue("error")


def stop_recording_playback():
    _engine("record-stop-play")


def seek_recording(delta):
    playback = state.engine_status().get("recording_playback") or {}
    if not playback.get("id"):
        _cue("error")
        return
    position = playback.get("position") or 0
    duration = playback.get("duration") or 0
    target = max(0.0, position + delta)
    if duration > 0:
        target = min(target, duration)
    _engine("recording-seek", position=target)


def jump_recording(end=False):
    playback = state.engine_status().get("recording_playback") or {}
    if not playback.get("id"):
        _cue("error")
        return
    _engine("recording-seek", position=playback.get("duration") or 0 if end else 0)


def save_auto_record():
    try:
        actions.save_auto_record(state.engine)
    except actions.ActionError:
        _cue("error")


def _bluetooth_status():
    try:
        current = bluetooth.status()
    except bluetooth.BluetoothError:
        _cue("error")
        return None
    if not current.get("available"):
        _cue("error")
        return None
    return current


def toggle_bluetooth_power():
    current = _bluetooth_status()
    if current is None:
        return
    enabled = not current.get("powered")
    try:
        actions.bluetooth_action(_cue, bluetooth.set_powered, enabled)
    except bluetooth.BluetoothError:
        pass


def toggle_bluetooth_pairing():
    current = _bluetooth_status()
    if current is None:
        return
    try:
        if current.get("pairing"):
            actions.bluetooth_action(_cue, bluetooth.cancel_pairing)
        else:
            actions.bluetooth_action(_cue, bluetooth.start_pairing)
    except bluetooth.BluetoothError:
        pass


def disconnect_bluetooth():
    current = _bluetooth_status()
    if current is None:
        return
    connected = current.get("connected")
    if not connected:
        _cue("error")
        return
    try:
        actions.bluetooth_action(_cue, bluetooth.disconnect, connected["id"])
    except bluetooth.BluetoothError:
        pass


def execute(event):
    action = ACTION_BY_CODE.get(event.get("code"))
    if action is None:
        return
    effect = action.get("effect")
    amount = action.get("amount", 0)
    if effect == "master_volume":
        adjust_master_volume(amount)
    elif effect == "volume":
        adjust_volume(action["source"], amount)
    elif effect == "metronome_toggle":
        _engine("metronome", toggle=True)
    elif effect == "metronome_tap":
        stamp = event.get("time")
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            metronome.tap(now=stamp)
    elif effect == "metronome_tempo":
        _, changed = metronome.adjust_tempo(amount)
        if not changed:
            _cue("error")
    elif effect == "metronome_beats":
        _, changed = metronome.adjust_beats(amount)
        if not changed:
            _cue("error")
    elif effect == "metronome_tempo_reset":
        metronome.reset_tempo()
    elif effect == "metronome_beats_reset":
        metronome.reset_beats()
    elif effect == "metronome_sound":
        metronome.change_sound(amount)
    elif effect == "metronome_sound_reset":
        metronome.reset_sound()
    elif effect == "preset":
        select_preset(event.get("preset"))
    elif effect == "preset_next":
        select_relative_preset(1)
    elif effect == "preset_previous":
        select_relative_preset(-1)
    elif effect == "transpose":
        _, changed = pitch.adjust(amount)
        if not changed:
            _cue("error")
    elif effect == "transpose_reset":
        pitch.reset()
    elif effect == "octave_shift":
        _, changed = pitch.adjust_octave(amount)
        if not changed:
            _cue("error")
    elif effect == "octave_shift_reset":
        pitch.reset_octave()
    elif effect == "track_play_pause":
        toggle_track()
    elif effect == "track_stop":
        track_control("track-stop")
    elif effect == "track_restart":
        restart_track()
    elif effect == "track_next":
        track_control("track-next")
    elif effect == "track_previous":
        track_control("track-previous")
    elif effect == "track_seek":
        seek_track(amount)
    elif effect == "track_speed":
        change_track_speed(amount)
    elif effect == "track_speed_reset":
        reset_track_speed()
    elif effect == "track_loop":
        toggle_track_loop()
    elif effect == "track_shuffle":
        toggle_track_shuffle()
    elif effect == "track_repeat_a":
        set_track_mark("a")
    elif effect == "track_repeat_b":
        set_track_mark("b")
    elif effect == "track_repeat_clear":
        clear_track_marks()
    elif effect == "recording_toggle":
        toggle_recording()
    elif effect == "recording_play_pause":
        toggle_recording_playback()
    elif effect == "recording_stop":
        stop_recording_playback()
    elif effect == "recording_seek":
        seek_recording(amount)
    elif effect == "recording_jump_to_start":
        jump_recording()
    elif effect == "recording_jump_to_end":
        jump_recording(end=True)
    elif effect == "auto_record_play":
        _engine("auto-record-play")
    elif effect == "auto_record_save":
        save_auto_record()
    elif effect == "bluetooth_power":
        toggle_bluetooth_power()
    elif effect == "bluetooth_pair":
        toggle_bluetooth_pairing()
    elif effect == "bluetooth_disconnect":
        disconnect_bluetooth()
    elif effect == "bluetooth_play_pause":
        bluetooth_media("play-pause")
    elif effect == "bluetooth_next":
        bluetooth_media("next")
    elif effect == "bluetooth_previous":
        bluetooth_media("previous")
    elif effect == "bluetooth_rewind":
        bluetooth_media("rewind")
    elif effect == "bluetooth_fast_forward":
        bluetooth_media("fast-forward")
    elif effect == "panic":
        panic()


def poll_once(reset=False):
    events = state.engine("controls", reset=reset).get("controls") or []
    for event in events:
        if isinstance(event, dict):
            execute(event)
    return len(events)


def run():
    reset = True
    while True:
        try:
            poll_once(reset=reset)
            reset = False
        except (OSError, ValueError):
            reset = True
            time.sleep(OFFLINE_SECONDS)
            continue
        except Exception:
            LOG.exception("A control shortcut could not be applied.")
            time.sleep(OFFLINE_SECONDS)
        time.sleep(POLL_SECONDS)


def start():
    thread = threading.Thread(target=run, name="pianobox-shortcuts", daemon=True)
    thread.start()
    return thread
