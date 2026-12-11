"""Live-play pitch settings."""

TRANSPOSE_MIN = -12
TRANSPOSE_MAX = 12
OCTAVE_SHIFT_MIN = -3
OCTAVE_SHIFT_MAX = 3
PITCH_DEFAULT = {"transpose": 0, "octave_shift": 0}


def defaults():
    return dict(PITCH_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}

    transpose = loaded.get("transpose")
    if type(transpose) is not int or not TRANSPOSE_MIN <= transpose <= TRANSPOSE_MAX:
        transpose = PITCH_DEFAULT["transpose"]
    try:
        shift = octave_shift(loaded.get("octave_shift", 0))
    except ValueError:
        shift = 0
    return {"transpose": transpose, "octave_shift": shift}


def octave_shift(value):
    if type(value) is not int or not OCTAVE_SHIFT_MIN <= value <= OCTAVE_SHIFT_MAX:
        raise ValueError("Octave shift must be a whole number between -3 and 3.")
    return value


def parse(payload):
    if not isinstance(payload, dict):
        raise ValueError("Choose a transpose or octave shift.")
    changes = {}
    if "transpose" in payload:
        transpose = payload["transpose"]
        if type(transpose) is not int or not TRANSPOSE_MIN <= transpose <= TRANSPOSE_MAX:
            raise ValueError(
                f"Transpose must be between {TRANSPOSE_MIN} and {TRANSPOSE_MAX} semitones.")
        changes["transpose"] = transpose
    if "octave_shift" in payload:
        changes["octave_shift"] = octave_shift(payload["octave_shift"])
    if not changes:
        raise ValueError("Choose a transpose or octave shift.")
    return changes


def _adjust(key, delta, minimum, maximum):
    from . import state

    with state.database(write=True) as db:
        values = state.settings(db)
        current = values["pitch"][key]
        value = max(minimum, min(maximum, current + delta))
        if value != current:
            values["pitch"] = values["pitch"] | {key: value}
            state.save_settings(db, values)
        return value, value != current


def adjust(delta):
    return _adjust("transpose", delta, TRANSPOSE_MIN, TRANSPOSE_MAX)


def adjust_octave(delta):
    return _adjust("octave_shift", delta, OCTAVE_SHIFT_MIN, OCTAVE_SHIFT_MAX)


def _reset(key):
    from . import state

    with state.database(write=True) as db:
        values = state.settings(db)
        if values["pitch"][key] != 0:
            values["pitch"] = values["pitch"] | {key: 0}
            state.save_settings(db, values)
        return 0


def reset():
    return _reset("transpose")


def reset_octave():
    return _reset("octave_shift")
