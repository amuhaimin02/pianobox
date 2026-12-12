"""Control shortcuts, pedal assignment, and their audio snapshot."""

KEY_MIN = 21
KEY_MAX = 108
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

PRESET_BASE = 10
PRESET_COUNT = 8

PEDALS = (
    {"cc": 67, "name": "Soft pedal"},
    {"cc": 66, "name": "Sostenuto pedal"},
    {"cc": 64, "name": "Sustain pedal"},
)
PEDAL_BY_CC = {pedal["cc"]: pedal for pedal in PEDALS}
PEDAL_FUNCTIONS = (
    ("una_corda", "Una corda"),
    ("sostenuto", "Sostenuto"),
    ("sustain", "Sustain"),
    ("none", "None"),
)
PEDAL_FUNCTION_VALUES = {value for value, _ in PEDAL_FUNCTIONS}
DEFAULT_PEDAL_FUNCTIONS = {"67": "una_corda", "66": "sostenuto", "64": "sustain"}


def key(value):
    return {"kind": "key", "value": value}


def pedal(value):
    return {"kind": "pedal", "value": value}


def key_name(value):
    return f"{NOTE_NAMES[value % 12]}{value // 12 - 1}"


def trigger_label(trigger):
    if not isinstance(trigger, dict):
        return "None"
    if trigger.get("kind") == "key" and type(trigger.get("value")) is int:
        return key_name(trigger["value"])
    if trigger.get("kind") == "pedal" and trigger.get("value") in PEDAL_BY_CC:
        return PEDAL_BY_CC[trigger["value"]]["name"]
    return "None"


def _action(identifier, label, code, effect, **values):
    return {"id": identifier, "label": label, "code": code,
            "effect": effect, **values}


def _signed(prefix, label, code, effect, amounts, unit="", **values):
    """Build a plus/minus entry for each amount, allocating one code each."""
    actions = []
    for amount in amounts:
        magnitude = f"{amount:g}".replace(".", "")
        for sign in (1, -1):
            marker = "plus" if sign > 0 else "minus"
            symbol = "+" if sign > 0 else "-"
            actions.append(_action(
                f"{prefix}_{marker}_{magnitude}",
                f"{label} {symbol}{amount:g}{unit}",
                code, effect, amount=sign * amount, **values))
            code += 1
    return actions


def _volume(prefix, label, code, effect="volume", **values):
    """Build the fixed +5% and -5% volume entries for one prefix."""
    return [
        _action(f"{prefix}_plus_5", f"{label} +5%", code, effect, amount=5, **values),
        _action(f"{prefix}_minus_5", f"{label} -5%", code + 1, effect, amount=-5, **values),
    ]


def _build_actions():
    # Singleton ids match their effect; signed and volume ids encode the amount.
    actions = _volume("master_volume", "Master volume", 1, "master_volume")
    buses = (
        ("live_instrument", "Live play volume", 20),
        ("track", "Track volume", 24),
        ("recording_playback", "Recording playback volume", 28),
        ("metronome", "Metronome volume", 32),
        ("bluetooth_audio", "Bluetooth audio volume", 36),
    )
    for source, label, code in buses:
        actions.extend(_volume(f"{source}_volume", label, code, source=source))
    for slot in range(1, PRESET_COUNT + 1):
        actions.append(_action(f"preset_{slot}", f"Preset {slot}",
                               PRESET_BASE + slot, "preset", preset=slot))
    actions.extend((
        _action("preset_next", "Next preset", 8, "preset_next"),
        _action("preset_previous", "Previous preset", 9, "preset_previous"),
    ))
    actions.extend((
        _action("metronome_toggle", "Metronome on/off", 40, "metronome_toggle"),
        _action("metronome_tap", "Metronome tap tempo", 41, "metronome_tap"),
    ))
    actions.extend(_signed("metronome_tempo", "Metronome tempo", 42,
                           "metronome_tempo", (2, 5), " BPM"))
    actions.append(_action("metronome_tempo_reset", "Reset metronome tempo", 46,
                           "metronome_tempo_reset"))
    actions.extend((
        _action("metronome_beats_plus_1", "Metronome beats +1", 48,
                "metronome_beats", amount=1),
        _action("metronome_beats_minus_1", "Metronome beats -1", 49,
                "metronome_beats", amount=-1),
        _action("metronome_beats_reset", "Reset metronome beats", 47,
                "metronome_beats_reset"),
        _action("metronome_sound_plus_1", "Metronome next click sound", 50,
                "metronome_sound", amount=1),
        _action("metronome_sound_minus_1", "Metronome previous click sound", 51,
                "metronome_sound", amount=-1),
        _action("metronome_sound_reset", "Reset metronome click sound", 52,
                "metronome_sound_reset"),
    ))
    actions.extend((
        _action("track_play_pause", "Play or pause track", 60, "track_play_pause"),
        _action("track_stop", "Stop track", 61, "track_stop"),
        _action("track_restart", "Restart track", 62, "track_restart"),
        _action("track_next", "Next track", 63, "track_next"),
        _action("track_previous", "Previous track", 64, "track_previous"),
    ))
    actions.extend(_signed("track_seek", "Skip in track", 65, "track_seek",
                           (2, 5), " s"))
    actions.extend(_signed("track_speed", "Track speed", 69, "track_speed",
                           (0.05, 0.1), "×"))
    actions.extend((
        _action("track_speed_reset", "Reset track speed", 73, "track_speed_reset"),
        _action("track_loop", "Cycle track loop", 74, "track_loop"),
        _action("track_repeat_a", "Set track repeat A", 75, "track_repeat_a"),
        _action("track_repeat_b", "Set track repeat B", 76, "track_repeat_b"),
        _action("track_repeat_clear", "Clear track repeat A–B", 77, "track_repeat_clear"),
        _action("track_shuffle", "Track shuffle on/off", 78, "track_shuffle"),
    ))
    actions.extend((
        _action("recording_toggle", "Start or stop recording", 80, "recording_toggle"),
        _action("recording_play_pause", "Play or pause recording", 81,
                "recording_play_pause"),
        _action("recording_stop", "Stop recording playback", 82, "recording_stop"),
    ))
    actions.extend(_signed("recording_seek", "Skip in recording", 83,
                           "recording_seek", (2, 5), " s"))
    actions.extend((
        _action("recording_jump_to_start", "Go to recording start", 89,
                "recording_jump_to_start"),
        _action("recording_jump_to_end", "Go to recording end", 90,
                "recording_jump_to_end"),
        _action("auto_record_play", "Preview auto-record", 87, "auto_record_play"),
        _action("auto_record_save", "Save auto-record", 88, "auto_record_save"),
    ))
    actions.extend((
        _action("transpose_plus_1", "Transpose +1", 100, "transpose", amount=1),
        _action("transpose_minus_1", "Transpose -1", 101, "transpose", amount=-1),
        _action("transpose_reset", "Reset transpose", 102, "transpose_reset"),
    ))
    actions.extend(_signed("octave_shift", "Octave shift", 103, "octave_shift", (1,)))
    actions.append(_action("octave_shift_reset", "Reset octave shift", 105,
                           "octave_shift_reset"))
    actions.extend((
        _action("bluetooth_power", "Bluetooth on/off", 110, "bluetooth_power"),
        _action("bluetooth_pair", "Start or stop Bluetooth pairing", 111,
                "bluetooth_pair"),
        _action("bluetooth_disconnect", "Disconnect Bluetooth device", 112,
                "bluetooth_disconnect"),
        _action("bluetooth_play_pause", "Play or pause Bluetooth device", 113,
                "bluetooth_play_pause"),
        _action("bluetooth_next", "Next track on Bluetooth device", 114,
                "bluetooth_next"),
        _action("bluetooth_previous", "Previous track on Bluetooth device", 115,
                "bluetooth_previous"),
        _action("bluetooth_rewind", "Rewind Bluetooth playback", 116, "bluetooth_rewind"),
        _action("bluetooth_fast_forward", "Fast forward Bluetooth playback", 117,
                "bluetooth_fast_forward"),
    ))
    actions.append(_action("panic", "Clear stuck notes", 5, "panic"))
    return actions


ACTIONS = tuple(_build_actions())
# The engine mirrors these codes in engine/engine.hpp for cue handling.
ACTION_BY_ID = {action["id"]: action for action in ACTIONS}
ACTION_BY_CODE = {action["code"]: action for action in ACTIONS}

def default_controls():
    return {
        "hotkey": [],
        "actions": {action["id"]: [] for action in ACTIONS},
        "pedal_functions": dict(DEFAULT_PEDAL_FUNCTIONS),
    }


def normalize_trigger(value):
    if not isinstance(value, dict) or type(value.get("value")) is not int:
        return None
    number = value["value"]
    if value.get("kind") == "key" and KEY_MIN <= number <= KEY_MAX:
        return key(number)
    if value.get("kind") == "pedal" and number in PEDAL_BY_CC:
        return pedal(number)
    return None


def normalize_trigger_list(value):
    if not isinstance(value, list):
        return []
    triggers = []
    seen = set()
    for item in value:
        trigger = normalize_trigger(item)
        if trigger is None:
            continue
        identity = (trigger["kind"], trigger["value"])
        if identity in seen:
            continue
        seen.add(identity)
        triggers.append(trigger)
    return triggers


def normalize_controls(value):
    loaded = value if isinstance(value, dict) else {}
    hotkey = normalize_trigger_list(loaded.get("hotkey"))
    raw_actions = loaded.get("actions")
    if not isinstance(raw_actions, dict):
        raw_actions = {}
    actions = {
        action["id"]: normalize_trigger_list(raw_actions.get(action["id"]))
        for action in ACTIONS
    }
    raw_functions = loaded.get("pedal_functions")
    if not isinstance(raw_functions, dict):
        raw_functions = {}
    pedal_functions = {
        cc: raw_functions.get(cc) if raw_functions.get(cc) in PEDAL_FUNCTION_VALUES else default
        for cc, default in DEFAULT_PEDAL_FUNCTIONS.items()
    }
    return {"hotkey": hotkey, "actions": actions, "pedal_functions": pedal_functions}


def validate_controls(controls):
    owner = {}
    for trigger in controls["hotkey"]:
        identity = (trigger["kind"], trigger["value"])
        if identity in owner:
            raise ValueError(f"{trigger_label(trigger)} is listed more than once for Hold keys.")
        owner[identity] = "Hold keys"
    for action in ACTIONS:
        for trigger in controls["actions"][action["id"]]:
            identity = (trigger["kind"], trigger["value"])
            if identity in owner:
                previous = owner[identity]
                if previous == action["label"]:
                    raise ValueError(f"{trigger_label(trigger)} is listed more than once for "
                                     f"{action['label']}.")
                raise ValueError(f"{trigger_label(trigger)} is already used by {previous}.")
            owner[identity] = action["label"]
    if not controls["hotkey"] and any(
            any(trigger["kind"] == "key" for trigger in controls["actions"][action["id"]])
            for action in ACTIONS):
        raise ValueError("Add at least one key or pedal for Hold keys.")
    if set(controls["pedal_functions"]) != set(DEFAULT_PEDAL_FUNCTIONS):
        raise ValueError("Choose a function for each pedal.")
    if any(value not in PEDAL_FUNCTION_VALUES for value in controls["pedal_functions"].values()):
        raise ValueError("Choose una corda, sostenuto, sustain, or none for each pedal.")


def parse_trigger_list(data, name):
    if not isinstance(data, list):
        raise ValueError(f"One of the keys or pedals for {name} isn’t valid.")
    triggers = []
    for item in data:
        trigger = normalize_trigger(item)
        if trigger is None:
            raise ValueError(f"One of the keys or pedals for {name} isn’t valid.")
        triggers.append(trigger)
    return triggers


def controls_from_payload(payload):
    actions = payload.get("actions")
    functions = payload.get("pedal_functions")
    if not isinstance(actions, dict) or not isinstance(functions, dict):
        raise ValueError("Those shortcut settings aren’t valid. Refresh and try again.")
    if any(not isinstance(value, str) for value in functions.values()):
        raise ValueError("Choose a function for each pedal.")
    controls = {
        "hotkey": parse_trigger_list(payload.get("hotkey"), "Hold keys"),
        "actions": {
            action["id"]: parse_trigger_list(actions.get(action["id"], []), action["label"])
            for action in ACTIONS
        },
        "pedal_functions": functions,
    }
    validate_controls(controls)
    return controls


def immediate_cue(effect):
    if effect in ("master_volume", "volume", "panic", "track_loop", "track_shuffle", "transpose",
                  "transpose_reset", "octave_shift", "octave_shift_reset") \
            or effect.startswith(("metronome_", "bluetooth_")):
        return "none"
    return "info"


def snapshot_controls(value, presets, normalized=False):
    controls = value if normalized else normalize_controls(value)
    actions = []
    for action in ACTIONS:
        entry = {"code": action["code"], "preset": 0,
                 "inputs": controls["actions"][action["id"]],
                 "cue": immediate_cue(action["effect"])}
        slot = action.get("preset")
        if slot and len(presets) >= slot:
            entry["preset"] = presets[slot - 1]["id"]
        actions.append(entry)
    return {
        "hotkey": controls["hotkey"],
        "actions": actions,
        "pedal_functions": controls["pedal_functions"],
    }
