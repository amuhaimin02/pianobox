"""Operations shared by Hub requests and keyboard shortcuts."""

import secrets

from . import bluetooth, recordings, state, tracks


class ActionError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def engine_action(send, command, fallback, **arguments):
    try:
        result = send(command, **arguments)
    except state.EngineReplyError as error:
        raise ActionError(502, str(error)) from error
    except (OSError, ValueError) as error:
        raise ActionError(503, "Audio is offline. Check the output in Settings.") from error
    if not result.get("ok"):
        raise ActionError(409, result.get("error") or fallback)
    return result


def select_sound(send, selection, *, save_offline=False, cue=True):
    with state.exclusive_file(state.WORK / ".selection.lock"):
        published = state.sync_engine_state()
        with state.database() as db:
            require_selection(db, selection)
        arguments = selection if cue else selection | {"cue": False}
        try:
            if not published:
                raise ActionError(503, "The audio couldn’t be prepared. Try again.")
            engine_action(send, "play", "The sound couldn’t be switched. Try again.", **arguments)
            online = True
        except ActionError as error:
            if error.status != 503 or not save_offline:
                raise
            online = False
        with state.database(write=True) as db:
            require_selection(db, selection)
            state.save_settings(db, state.settings(db) | {"selection": selection})
        return online


def require_selection(db, selection):
    if not state.selection_exists(db, selection):
        raise ActionError(404, "This instrument no longer exists." if selection["kind"] == "instrument"
                          else "This preset no longer exists.")


def update_setting(key, update):
    with state.database(write=True) as db:
        values = state.settings(db)
        updated = update(values[key])
        if updated != values[key]:
            state.save_settings(db, values | {key: updated})
    return updated


def setting_volumes(changes):
    return update_setting("volumes", lambda current: current | changes)


def adjust_volume(source, delta):
    changed = False

    def adjust(current):
        nonlocal changed
        value = max(0, min(100, current[source] + delta))
        changed = value != current[source]
        return current | {source: value}

    return update_setting("volumes", adjust)[source], changed


def update_track_settings(changes):
    return update_setting("tracks", lambda current: current | changes)


def update_recording_settings(changes):
    return update_setting("recordings", lambda current: current | changes)


def set_track_loop(loop=None):
    if loop is None:
        modes = tracks.LOOP_MODES
        return update_setting(
            "tracks",
            lambda current: current | {"loop": modes[(modes.index(current["loop"]) + 1) % len(modes)]})
    return update_track_settings({"loop": loop})


def set_track_shuffle(shuffle=None):
    if shuffle is None:
        return update_setting("tracks", lambda current: current | {"shuffle": not current["shuffle"]})
    return update_track_settings({"shuffle": shuffle})


def track_command(send, command, **arguments):
    if command in ("track-play", "track-next", "track-previous") and not state.sync_engine_state():
        raise ActionError(503, "The audio couldn’t be prepared. Try again.")
    return engine_action(send, command, "The track couldn’t be controlled. Try again.", **arguments)


def recording_command(send, command, **arguments):
    if command in ("record-start", "record-play", "auto-record-save",
                   "recording-next", "recording-previous") and not state.sync_engine_state():
        raise ActionError(503, "The audio couldn’t be prepared. Try again.")
    return engine_action(send, command, "The recording couldn’t be controlled. Try again.", **arguments)


def sound_preview(send, **arguments):
    if not state.sync_engine_state():
        raise ActionError(503, "The audio couldn’t be prepared. Try again.")
    return engine_action(send, "sound-preview", "The sound couldn’t be previewed. Try again.", **arguments)


def sound_preview_stop(send, **arguments):
    return engine_action(send, "sound-preview-stop", "The preview couldn’t be stopped. Try again.", **arguments)


def save_auto_record(send):
    return recording_command(send, "auto-record-save", id=secrets.token_hex(16))


def recording_sound(db, row):
    selection = {"kind": row["selection_kind"] or "", "id": row["selection_id"] or 0}
    name = recordings.selection_name(db, selection["kind"], selection["id"])
    return selection | {"name": name or row["selection_name"] or "", "available": name is not None}


def play_recording(send, db, row, selection=None):
    if row is None:
        raise ActionError(404, "This recording no longer exists.")
    if selection is None:
        sound = recording_sound(db, row)
        if not sound["available"]:
            raise ActionError(409, missing_sound_message(sound))
        selection = sound
    return recording_command(send, "record-play", id=row["id"],
                             selection={"kind": selection["kind"], "id": selection["id"]})


def missing_sound_message(sound):
    if not sound["kind"] or not sound["id"]:
        return "This recording has no saved instrument. Choose a sound in Edit."
    return ("This take’s instrument or preset is no longer available. "
            "Choose a sound in Edit.")


def bluetooth_action(cue, action, *arguments):
    try:
        result = action(*arguments)
    except bluetooth.BluetoothError:
        cue("error")
        raise
    cue("info" if action in (bluetooth.start_pairing, bluetooth.cancel_pairing)
        or (action == bluetooth.set_powered and not arguments[0]) else "success")
    return result
