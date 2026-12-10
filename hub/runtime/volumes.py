"""Canonical mixer volumes shared by the Hub and the engine snapshot."""

VOLUME_SOURCES = (
    "master",
    "live_instrument",
    "recording_playback",
    "track",
    "metronome",
    "bluetooth_audio",
)

VOLUME_DEFAULT = {
    "master": 50,
    "live_instrument": 100,
    "recording_playback": 100,
    "track": 100,
    "metronome": 100,
    "bluetooth_audio": 100,
}

VOLUME_LABELS = {
    "master": "Master volume",
    "live_instrument": "Live play volume",
    "recording_playback": "Recording playback volume",
    "track": "Track volume",
    "metronome": "Metronome volume",
    "bluetooth_audio": "Bluetooth audio volume",
}


def defaults():
    return dict(VOLUME_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}
    normalized = {}
    for source in VOLUME_SOURCES:
        volume = loaded.get(source)
        if type(volume) is not int or not 0 <= volume <= 100:
            volume = VOLUME_DEFAULT[source]
        normalized[source] = volume
    return normalized
