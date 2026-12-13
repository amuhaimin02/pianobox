"""Metronome settings, tap tempo, and beat changes."""

import threading

METRONOME_BPM_MIN = 30
METRONOME_BPM_MAX = 500
METRONOME_BEATS_MIN = 0
METRONOME_BEATS_MAX = 16
# The value is the stable sound ID and the last field is the sample file stem;
# engine/metronome.c mirrors this order. Keep the default first.
METRONOME_SOUNDS = (
    (1, "Metronome Quartz", "Perc_MetronomeQuartz"),
    (2, "Can", "Perc_Can"),
    (3, "Castanet", "Perc_Castanet"),
    (4, "Chair", "Perc_Chair"),
    (5, "Clackhead", "Perc_Clackhead"),
    (6, "Clap", "Perc_Clap"),
    (7, "Click Toy", "Perc_ClickToy"),
    (8, "Glass", "Perc_Glass"),
    (9, "Head Knock", "Perc_HeadKnock"),
    (10, "Keyboard", "Perc_Keyboard"),
    (11, "Metal", "Perc_Metal"),
    (12, "Mouth Pop", "Perc_MouthPop"),
    (13, "Music Stand", "Perc_MusicStand"),
    (14, "Practice Pad", "Perc_PracticePad"),
    (15, "Snap", "Perc_Snap"),
    (16, "Squeak", "Perc_Squeak"),
    (17, "Stick", "Perc_Stick"),
    (18, "Tamb A", "Perc_Tamb_A"),
    (19, "Tamb B", "Perc_Tamb_B"),
    (20, "Tamb C", "Perc_Tamb_C"),
    (21, "Tamb D", "Perc_Tamb_D"),
    (22, "Teeth", "Perc_Teeth"),
    (23, "Tongue", "Perc_Tongue"),
    (24, "Trash Can", "Perc_TrashCan"),
    (25, "Party Whistle", "Perc_WhistleParty"),
    (26, "Referee Whistle", "Perc_WhistleRef"),
    (27, "Bell A", "Synth_Bell_A"),
    (28, "Bell B", "Synth_Bell_B"),
    (29, "Block A", "Synth_Block_A"),
    (30, "Block B", "Synth_Block_B"),
    (31, "Block C", "Synth_Block_C"),
    (32, "Block D", "Synth_Block_D"),
    (33, "Block E", "Synth_Block_E"),
    (34, "Block F", "Synth_Block_F"),
    (35, "Block G", "Synth_Block_G"),
    (36, "Block H", "Synth_Block_H"),
    (37, "Sine A", "Synth_Sine_A"),
    (38, "Sine B", "Synth_Sine_B"),
    (39, "Sine C", "Synth_Sine_C"),
    (40, "Sine D", "Synth_Sine_D"),
    (41, "Sine E", "Synth_Sine_E"),
    (42, "Sine F", "Synth_Sine_F"),
    (43, "Square A", "Synth_Square_A"),
    (44, "Square B", "Synth_Square_B"),
    (45, "Square C", "Synth_Square_C"),
    (46, "Square D", "Synth_Square_D"),
    (47, "Square E", "Synth_Square_E"),
    (48, "Tick A", "Synth_Tick_A"),
    (49, "Tick B", "Synth_Tick_B"),
    (50, "Tick C", "Synth_Tick_C"),
    (51, "Tick D", "Synth_Tick_D"),
    (52, "Tick E", "Synth_Tick_E"),
    (53, "Tick F", "Synth_Tick_F"),
    (54, "Tick G", "Synth_Tick_G"),
    (55, "Tick H", "Synth_Tick_H"),
    (56, "Weird A", "Synth_Weird_A"),
    (57, "Weird B", "Synth_Weird_B"),
    (58, "Weird C", "Synth_Weird_C"),
    (59, "Weird D", "Synth_Weird_D"),
    (60, "Weird E", "Synth_Weird_E"),
)
METRONOME_SOUND_VALUES = tuple(sound[0] for sound in METRONOME_SOUNDS)
METRONOME_DEFAULT = {"bpm": 120, "beats": 4, "sound": 1}
METRONOME_TAP_TIMEOUT = 3.0
METRONOME_TAP_LIMIT = 8
_TAPS = []
_TAPS_LOCK = threading.Lock()


def sound_options():
    return [{"value": value, "label": label}
            for value, label, _ in METRONOME_SOUNDS]


def reset_taps():
    with _TAPS_LOCK:
        _TAPS.clear()


def defaults():
    return dict(METRONOME_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}

    bpm = loaded.get("bpm")
    if type(bpm) is not int or not METRONOME_BPM_MIN <= bpm <= METRONOME_BPM_MAX:
        bpm = METRONOME_DEFAULT["bpm"]
    beats = loaded.get("beats")
    if type(beats) is not int or not METRONOME_BEATS_MIN <= beats <= METRONOME_BEATS_MAX:
        beats = METRONOME_DEFAULT["beats"]
    sound = loaded.get("sound")
    if type(sound) is not int or sound not in METRONOME_SOUND_VALUES:
        sound = METRONOME_DEFAULT["sound"]
    return {"bpm": bpm, "beats": beats, "sound": sound}


def _integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return value


def update(changes):
    if not isinstance(changes, dict):
        raise ValueError("Those metronome settings aren’t valid. Refresh and try again.")
    parsed = {}
    if "bpm" in changes:
        parsed["bpm"] = _integer(changes["bpm"], METRONOME_BPM_MIN, METRONOME_BPM_MAX, "Tempo")
    if "beats" in changes:
        parsed["beats"] = _integer(changes["beats"], METRONOME_BEATS_MIN, METRONOME_BEATS_MAX, "Beats")
    if "sound" in changes:
        if type(changes["sound"]) is not int or changes["sound"] not in METRONOME_SOUND_VALUES:
            raise ValueError("That click sound isn’t available.")
        parsed["sound"] = changes["sound"]
    if not parsed:
        raise ValueError("Change the tempo, beats, or click sound.")

    from . import state

    with state.database(write=True) as db:
        values = state.settings(db)
        current = values["metronome"]
        updated = current | parsed
        if updated == current:
            return updated
        values["metronome"] = updated
        if updated["bpm"] != current["bpm"]:
            reset_taps()
        state.save_settings(db, values)
    return updated


def _median_interval(taps):
    intervals = [later - earlier for earlier, later in zip(taps, taps[1:]) if later > earlier]
    if not intervals:
        return None
    recent = sorted(intervals[-4:])
    middle = len(recent) // 2
    if len(recent) % 2:
        return recent[middle]
    return (recent[middle - 1] + recent[middle]) / 2


def tap(now):
    """Record an audio-clock tap and return the resulting saved BPM and tap count."""
    from . import state

    now = float(now)
    with _TAPS_LOCK:
        taps = [item for item in _TAPS if 0 <= now - item <= METRONOME_TAP_TIMEOUT]
        taps.append(now)
        taps = taps[-METRONOME_TAP_LIMIT:]
        _TAPS[:] = taps
    with state.database(write=True) as db:
        values = state.settings(db)
        config = values["metronome"]
        bpm = config["bpm"]
        interval = _median_interval(taps)
        if interval is not None and interval > 0:
            bpm = max(METRONOME_BPM_MIN, min(METRONOME_BPM_MAX, round(60.0 / interval)))
        if bpm != config["bpm"]:
            values["metronome"] = config | {"bpm": bpm}
            state.save_settings(db, values)
        return {"bpm": bpm, "taps": len(taps)}


def adjust_beats(delta):
    from . import state

    with state.database(write=True) as db:
        values = state.settings(db)
        config = values["metronome"]
        beats = max(METRONOME_BEATS_MIN, min(METRONOME_BEATS_MAX, config["beats"] + delta))
        if beats != config["beats"]:
            values["metronome"] = config | {"beats": beats}
            state.save_settings(db, values)
        return beats, beats != config["beats"]


def adjust_tempo(delta):
    from . import state

    with state.database(write=True) as db:
        values = state.settings(db)
        config = values["metronome"]
        bpm = max(METRONOME_BPM_MIN, min(METRONOME_BPM_MAX, config["bpm"] + delta))
        if bpm != config["bpm"]:
            values["metronome"] = config | {"bpm": bpm}
            reset_taps()
            state.save_settings(db, values)
        return bpm, bpm != config["bpm"]


def change_sound(delta):
    from . import state

    with state.database(write=True) as db:
        values = state.settings(db)
        config = values["metronome"]
        position = METRONOME_SOUND_VALUES.index(config["sound"])
        sound = METRONOME_SOUND_VALUES[(position + delta) % len(METRONOME_SOUND_VALUES)]
        values["metronome"] = config | {"sound": sound}
        state.save_settings(db, values)
        return sound


def reset_tempo():
    return update({"bpm": METRONOME_DEFAULT["bpm"]})["bpm"]


def reset_beats():
    return update({"beats": METRONOME_DEFAULT["beats"]})["beats"]


def reset_sound():
    return update({"sound": METRONOME_DEFAULT["sound"]})["sound"]
