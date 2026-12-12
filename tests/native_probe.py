"""Run JACK dummy, MIDI input, and native playback against a built release."""

import io
import json
import math
import os
import select
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import ble_midi_probe

# A dedicated server name keeps the probe's clients from resolving to the
# live service's server (or a stale registry entry for it) on a deployed box.
PROBE_JACK_SERVER = "pianobox-probe"


def long_sample(seconds=7):
    output = io.BytesIO()
    with wave.open(output, "wb") as file:
        file.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        file.writeframes(b"".join(
            struct.pack("<h", round(10000 * math.sin(2 * math.pi * 220 * frame / 48000)))
            for frame in range(int(seconds * 48000))))
    return output.getvalue()


def rendered_peak(path):
    """Largest absolute sample in a 24-bit WAV render."""
    with wave.open(str(path), "rb") as audio:
        assert audio.getsampwidth() == 3, audio.getsampwidth()
        frames = audio.readframes(audio.getnframes())
    peak = 0
    for index in range(0, len(frames) - 2, 3):
        value = int.from_bytes(frames[index:index + 3], "little")
        if value >= 1 << 23:
            value -= 1 << 24
        peak = max(peak, abs(value))
    return peak


def exercise_render_reference(state, root, recordings):
    """Downloads apply the sound gain and ignore the monitor volumes."""
    instrument_take = root / "reference-instrument.json"
    recordings.write_file(instrument_take, {"selection": {"kind": "instrument", "id": 1}},
                          [[0.0, 0x90, 60, 10], [0.4, 0x80, 60, 0]])
    preset_take = root / "reference-preset.json"
    recordings.write_file(preset_take, {"selection": {"kind": "preset", "id": 9}},
                          [[0.0, 0x90, 60, 10], [0.4, 0x80, 60, 0]])

    def render(take, name):
        output = root / name
        result = subprocess.run(
            [str(state.RELEASE / "bin/pianobox-engine"), "--render", str(root),
             str(take), str(output)],
            capture_output=True, text=True, timeout=180)
        assert result.returncode == 0, result.stderr + result.stdout
        return rendered_peak(output)

    with state.database(write=True) as db:
        previous = state.settings(db)
        instrument_gain = db.execute(
            "SELECT gain_db FROM instruments WHERE id=1").fetchone()["gain_db"]
        db.execute("INSERT INTO presets (id,name,split,position) VALUES (9,'Reference',60,9)")
        db.execute("INSERT INTO preset_slots (preset,slot,instrument,gain_db) "
                   "VALUES (9,'upper1',1,0)")
        db.execute("UPDATE instruments SET gain_db=0 WHERE id=1")
        state.save_settings(db, previous | {
            "volumes": previous["volumes"] | {"master": 100, "live_instrument": 100}})
    state.sync_engine_state()
    try:
        instrument_base = render(instrument_take, "reference-instrument-base.wav")
        preset_base = render(preset_take, "reference-preset-base.wav")
        assert instrument_base > 0 and preset_base > 0, (instrument_base, preset_base)

        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {
                "volumes": values["volumes"] | {"master": 0, "live_instrument": 0}})
        state.sync_engine_state()
        for take, base, name in (
                (instrument_take, instrument_base, "reference-instrument-muted.wav"),
                (preset_take, preset_base, "reference-preset-muted.wav")):
            assert abs(render(take, name) - base) <= max(1, base // 1000), \
                "master or live volume changed the downloaded render"

        with state.database(write=True) as db:
            db.execute("UPDATE instruments SET gain_db=12 WHERE id=1")
            db.execute("UPDATE preset_slots SET gain_db=12 WHERE preset=9 AND slot='upper1'")
        state.sync_engine_state()
        assert render(instrument_take, "reference-instrument-gain.wav") > instrument_base, \
            "the instrument pre-gain was not applied to the downloaded render"
        assert render(preset_take, "reference-preset-gain.wav") > preset_base, \
            "the preset slot gain was not applied to the downloaded render"
    finally:
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {"volumes": previous["volumes"]})
            db.execute("DELETE FROM preset_slots WHERE preset=9")
            db.execute("DELETE FROM presets WHERE id=9")
            db.execute("UPDATE instruments SET gain_db=? WHERE id=1", (instrument_gain,))
        state.sync_engine_state()


def until(check, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if result := check():
                return result
        except (OSError, ValueError):
            pass
        time.sleep(0.05)
    raise RuntimeError(f"Timed out: {check.__name__}")


def exercise_octave_shift(state, send, root):
    selection = {"kind": "preset", "id": 2}

    def set_shift(value):
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {"pitch": values["pitch"] | {"octave_shift": value}})
        time.sleep(0.15)

    with state.database(write=True) as db:
        previous = state.settings(db)
        db.execute("INSERT INTO instruments (id,library,path,name,position) "
                   "VALUES (7,'test','OctaveUpper.sfz','Octave Upper',7)")
        db.execute("UPDATE instruments SET octave_shift=1 WHERE id=5")
        db.execute("INSERT INTO presets (id,name,split,position) VALUES (2,'Octave Split',60,2)")
        db.executemany("INSERT INTO preset_slots (preset,slot,instrument,octave_shift) VALUES (2,?,?,?)",
                       [("upper1", 7, 1), ("lower", 5, -3)])
        state.save_settings(db, previous | {
            "selection": selection, "pitch": {"transpose": 0, "octave_shift": 2},
            "volumes": previous["volumes"] | {"recording_playback": 100},
        })
    assert state.engine("play", **selection)["ok"]
    until(lambda: state.engine("status")["active"] == 2 and
          state.engine("status")["active_kind"] == "preset")
    time.sleep(0.12)
    send("peak")

    take = "d" * 32
    path = state.RECORDINGS / f"{take}.json"
    assert state.engine("record-start", id=take)["ok"]
    until(lambda: state.engine("status")["recorder"]["state"] == "recording")
    # Physical key 36 goes to Lower even though its global pitch is 60.
    # Instrument +1 and slot -3 move it back down to the Lower sample at 36.
    send("902464")
    time.sleep(0.2)
    assert int(send("peak")) > 150, "the shifted note missed its physical split layer"
    send("a02440")
    set_shift(1)
    send("903064")  # Physical key 48 now reaches the same sample as key 36.
    time.sleep(0.10)
    send("802400")
    time.sleep(0.20)
    send("peak")
    time.sleep(0.10)
    assert int(send("peak")) > 150, "releasing one key stopped another key's shifted note"
    send("803000")
    time.sleep(0.25)
    send("peak")
    time.sleep(0.10)
    assert int(send("peak")) < 10, "a held note was stuck after the global shift changed"
    assert state.engine("record-stop")["ok"]
    until(path.exists)
    captured = json.loads(path.read_text())
    assert [0x90, 60, 100, 36] in [event[1:] for event in captured["events"]]
    assert [0xA0, 60, 64, 36] in [event[1:] for event in captured["events"]]
    assert [0x80, 60, 0, 48] in [event[1:] for event in captured["events"]]

    # The file can be published before the controller finishes the save.
    until(lambda: state.engine("status")["recorder"]["state"] == "idle")
    result = state.engine("record-play", id=take, selection=selection)
    assert result["ok"], result
    until(lambda: state.engine("status")["recording_playback"]["playing"])
    time.sleep(0.2)
    assert int(send("peak")) > 150, "recorded split notes lost the original layer on replay"
    assert state.engine("record-stop-play")["ok"]
    until(lambda: not state.engine("status")["recording_playback"]["playing"])

    wav = root / "octave-shift.wav"
    subprocess.run([str(state.RELEASE / "bin/pianobox-engine"), "--render", str(root),
                    str(path), str(wav)], capture_output=True, text=True, timeout=180, check=True)
    with wave.open(str(wav), "rb") as audio:
        audio.setpos(round(0.15 * audio.getframerate()))
        assert any(audio.readframes(128)), "recorded split notes lost the original layer in WAV export"

    time.sleep(0.25)
    send("peak")
    send("907364")  # Global +1 makes MIDI 127; the Upper 1 shift takes it out of range.
    time.sleep(0.2)
    assert int(send("peak")) < 10, "the layer let an out-of-range note sound"
    send("807300")
    with state.database(write=True) as db:
        db.execute("UPDATE instruments SET octave_shift=0 WHERE id=5")
        state.save_settings(db, previous)
    assert state.engine("play", **previous["selection"])["ok"]
    until(lambda: not state.engine("status")["busy"])


def exercise_recording_transport(state, send):
    take = "e" * 32
    selection = {"kind": "instrument", "id": 1}
    path = state.RECORDINGS / f"{take}.json"
    path.write_text(json.dumps({"selection": selection, "events": [
        [1.0, 0x90, 60, 100], [1.1, 0xB0, 64, 127],
        [3.0, 0x80, 60, 0], [4.0, 0xB0, 64, 0],
    ]}))

    def playback():
        return state.engine("status")["recording_playback"]

    assert state.engine("record-play", id=take, selection=selection)["ok"]
    until(lambda: playback()["id"] == take and playback()["playing"])
    assert state.engine("recording-seek", position=2.0)["ok"]
    until(lambda: playback()["position"] >= 2.0)
    time.sleep(0.1)
    assert int(send("peak")) > 100, "seeking into a held note failed to restore it"
    assert state.engine("recording-pause", paused=True)["ok"]
    until(lambda: playback()["paused"])
    time.sleep(0.1)
    send("peak")
    time.sleep(0.1)
    assert int(send("peak")) == 0, "pause left the recording sounding"
    assert state.engine("recording-seek", position=0.0)["ok"]
    until(lambda: playback()["position"] == 0)
    assert state.engine("recording-pause", paused=False)["ok"]
    until(lambda: not playback()["paused"])
    time.sleep(0.1)
    assert int(send("peak")) == 0, "seeking behind a note left stale voices sounding"
    until(lambda: playback()["position"] > 1.15)
    assert int(send("peak")) > 100, "resuming after a seek skipped the next note"

    assert state.engine("recording-pause", paused=True)["ok"]
    until(lambda: playback()["paused"])
    assert state.engine("recording-marks", a=1.2, b=1.6)["ok"]
    assert abs(playback()["a"] - 1.2) < 0.01
    assert abs(playback()["b"] - 1.6) < 0.01
    assert state.engine("recording-seek", position=1.5)["ok"]
    until(lambda: 1.45 <= playback()["position"] <= 1.55)
    assert state.engine("recording-pause", paused=False)["ok"]
    until(lambda: playback()["position"] < 1.4, timeout=3)
    assert state.engine("recording-marks", a=None, b=None)["ok"]
    until(lambda: playback()["a"] is None and playback()["b"] is None)
    assert state.engine("record-stop-play")["ok"]
    until(lambda: not playback()["playing"])

    other = "f" * 32
    other_path = state.RECORDINGS / f"{other}.json"
    other_path.write_text(json.dumps({"selection": selection, "events": [
        [1.0, 0x90, 62, 100], [1.1, 0xB0, 64, 127],
        [3.0, 0x80, 62, 0], [4.0, 0xB0, 64, 0],
    ]}))
    with state.database(write=True) as db:
        for identifier, created in ((take, 1700000002), (other, 1700000003)):
            db.execute("INSERT OR REPLACE INTO recordings "
                       "(id,name,file,duration,created,selection_kind,selection_id) "
                       "VALUES (?,?,?,?,?,?,?)",
                       (identifier, identifier, identifier + ".json", 4.0, created,
                        "instrument", 1))
    state.sync_engine_state()
    time.sleep(0.3)

    def recording_loop(mode):
        with state.database(write=True) as db:
            values = state.settings(db)
            state.save_settings(db, values | {"recordings": {"loop": mode}})
        state.sync_engine_state()
        time.sleep(0.25)

    def playing_take():
        current = playback()
        return current if current["playing"] else None

    def wait_take(identifier):
        until(lambda: (playing_take() or {}).get("id") == identifier)

    recording_loop(False)
    assert state.engine("record-play", id=take, selection=selection)["ok"]
    wait_take(take)
    assert not state.engine("recording-next")["ok"], \
        "next past the last recording succeeded with loop off"
    assert state.engine("recording-previous")["ok"]
    wait_take(other)
    assert state.engine("recording-seek", position=1.0)["ok"]
    until(lambda: playback()["position"] >= 1.0)
    assert state.engine("recording-previous")["ok"], "previous at the first recording did not restart it"
    until(lambda: playing_take() and playing_take()["id"] == other
          and playing_take()["position"] < 1.0)
    assert state.engine("recording-seek", position=3.5)["ok"]
    until(lambda: playback()["position"] >= 3.4)
    assert state.engine("recording-previous")["ok"]
    until(lambda: playing_take() and playing_take()["id"] == other
          and playing_take()["position"] < 2.0)
    assert state.engine("recording-next")["ok"]
    wait_take(take)
    # With loop off a finished take stays put instead of advancing.
    assert state.engine("recording-seek", position=3.8)["ok"]
    until(lambda: not playback()["playing"])
    assert playback()["id"] == take, "playback advanced past the finished recording with loop off"
    recording_loop(True)
    assert not state.engine("recording-next")["ok"], \
        "next past the last recording wrapped with loop on"
    assert state.engine("record-play", id=other, selection=selection)["ok"]
    wait_take(other)
    until(lambda: not playback()["loading"])
    # Manual next still moves between takes with loop on.
    result = state.engine("recording-next")
    assert result["ok"], (result, playback())
    wait_take(take)
    until(lambda: not playback()["loading"])
    assert state.engine("recording-previous")["ok"]
    wait_take(other)
    until(lambda: not playback()["loading"])
    # With loop on the current take repeats when it ends.
    assert state.engine("recording-seek", position=3.8)["ok"]
    until(lambda: playing_take() and playing_take()["id"] == other
          and playing_take()["position"] < 1.0, timeout=8)
    recording_loop(False)
    assert state.engine("record-stop-play")["ok"]
    until(lambda: not playback()["playing"])
    with state.database(write=True) as db:
        db.execute("DELETE FROM recordings WHERE id IN (?,?)", (take, other))
    state.sync_engine_state()
    path.unlink()
    other_path.unlink()


def preflight():
    release = Path(os.environ.get("PIANOBOX_RELEASE", "/opt/pianobox/current"))
    problems = []
    if not (release / "bin/pianobox-engine").is_file():
        problems.append(f"no engine binary under {release} "
                        "(build a release or set PIANOBOX_RELEASE to one)")
    if not (release / "assets/metronomes").is_dir():
        problems.append(f"no extracted metronome samples under {release}/assets "
                        "(extract assets/Metronomes.zip there, as install.sh does)")
    for tool in ("g++", "pkg-config", "dbus-daemon"):
        if not shutil.which(tool):
            problems.append(f"{tool} not found on PATH")
    if problems:
        raise SystemExit("native probe prerequisites missing:\n- " + "\n- ".join(problems))


def main():
    preflight()
    with tempfile.TemporaryDirectory(prefix="pianobox-probe-") as folder, \
         ble_midi_probe.fake_bluez() as (bus_address, bluez, bus):
        root = Path(folder)
        os.environ.update(PIANOBOX_STATE=str(root), PIANOBOX_RUNTIME=str(root / "r"),
                          PIANOBOX_TEST_DUMMY="1", PIANOBOX_JACK_SERVER=PROBE_JACK_SERVER,
                          JACK_DEFAULT_SERVER=PROBE_JACK_SERVER,
                          XDG_RUNTIME_DIR=str(root / "r"),
                          DBUS_SYSTEM_BUS_ADDRESS=bus_address)
        from runtime import controls, engine_service, library as sample_library, metronome, recordings, state
        from test_hub import sample

        capabilities = engine_service.device_capabilities("null")
        assert {"PERIOD_SIZE", "PERIODS", "BUFFER_SIZE"} <= capabilities.keys(), capabilities

        binary = root / "probe"
        codec_probe = root / "ble-midi-codec"
        subprocess.run(["g++", "-std=c++17", str(Path(__file__).with_name("ble_midi_codec.cpp")),
                        "-o", str(codec_probe)], check=True)
        subprocess.run([codec_probe], check=True)
        recording_probe = root / "recording-probe"
        test_dir = Path(__file__).resolve().parent
        velocity_probe = root / "velocity-probe"
        subprocess.run(["g++", "-std=c++17", str(test_dir / "velocity_probe.cpp"),
                        "-o", str(velocity_probe)], check=True)
        subprocess.run([velocity_probe], check=True)
        json_c = subprocess.check_output(["pkg-config", "--cflags", "--libs", "json-c"],
                                        text=True).split()
        subprocess.run(["g++", "-std=c++17", str(test_dir / "recording_probe.cpp"),
                        str(test_dir.parent / "engine/recordings.cpp"), "-pthread",
                        *json_c, "-o", str(recording_probe)], check=True)
        subprocess.run([recording_probe, root / "recording-limit.json"], check=True)
        subprocess.run(["g++", "-std=c++17", str(Path(__file__).with_name("jack_probe.cpp")),
                        "-ljack", "-pthread", "-o", str(binary)], check=True)
        state.RUNTIME.mkdir()
        state.SNAPSHOT.parent.mkdir()
        library = state.LIBRARIES / "test"
        library.mkdir(parents=True)
        (library / "tone.wav").write_bytes(sample())
        for name in ("A", "B"):
            (library / f"{name}.sfz").write_text("<region> sample=tone.wav key=60")
        (library / "Low.sfz").write_text("<region> sample=tone.wav key=36 ampeg_release=0.02")
        (library / "Bass.sfz").write_text(
            "<region> sample=tone.wav lokey=24 hikey=63 ampeg_release=0.02")
        (library / "OctaveUpper.sfz").write_text("<region> sample=tone.wav key=127")
        (library / "Full.sfz").write_text("<region> sample=tone.wav")
        state.initialize()
        (state.TRACKS / "probe.wav").write_bytes(sample())
        (state.TRACKS / "long.wav").write_bytes(long_sample())
        (state.TRACKS / "third.wav").write_bytes(sample())
        with state.database(write=True) as db:
            db.execute("INSERT INTO libraries (id,name,entries,position) VALUES ('test', 'Test', '[]', 1)")
            for number, name in enumerate(("A", "B", "Missing"), 1):
                db.execute("INSERT INTO instruments (id,library,path,name,gain_db,position) VALUES (?, 'test', ?, ?, ?, ?)",
                           (number, name + ".sfz", name, 18 if number == 2 else 0, number))
            db.execute("INSERT INTO instruments (id,library,path,name,gain_db,position) VALUES (5, 'test', 'Low.sfz', 'Low', 0, 5)")
            db.execute("INSERT INTO instruments (id,library,path,name,gain_db,position) VALUES (6, 'test', 'Full.sfz', 'Full', 0, 6)")
            db.execute("INSERT INTO instruments (id,library,path,name,gain_db,position) VALUES (8, 'test', 'Bass.sfz', 'Bass', 0, 8)")
            db.execute("INSERT INTO tracks (id,name,file,position,duration,size) "
                       "VALUES ('probe','Probe','probe.wav',1,3,1)")
            db.execute("INSERT INTO tracks (id,name,file,position,duration,size) "
                       "VALUES ('long','Long','long.wav',2,7,1)")
            db.execute("INSERT INTO tracks (id,name,file,position,duration,size) "
                       "VALUES ('third','Third','third.wav',3,3,1)")
            state.save_settings(db, state.DEFAULTS | {
                "selection": {"kind": "instrument", "id": 1},
                "volumes": state.DEFAULTS["volumes"] | {"master": 100},
                "performance": {"buffer": 256, "periods": 2, "polyphony": 96}})
        with (root / "test.log").open("w+") as log:
            service = subprocess.Popen(["python3", "-m", "runtime.engine_service"], stdout=log, stderr=log)
            probe = None
            try:
                until(lambda: state.engine("status")["active"] == 1)
                assert isinstance(state.engine("status")["outputs_connected"], bool), \
                    "status did not report the output connection"
                # jackd/engine may still be settling when the instrument first
                # reports active, so retry instead of failing on one attempt.
                probe = None
                deadline = time.monotonic() + 15
                while probe is None:
                    candidate = subprocess.Popen([binary], stdin=subprocess.PIPE,
                                                 stdout=subprocess.PIPE, text=True, stderr=log)
                    readable, _, _ = select.select([candidate.stdout], [], [],
                                                   max(0, deadline - time.monotonic()))
                    if readable and candidate.stdout.readline().strip() == "ready":
                        probe = candidate
                    else:
                        candidate.kill()
                        candidate.wait(timeout=5)
                        if time.monotonic() >= deadline:
                            raise AssertionError("jack_probe did not become ready within 15s")
                        time.sleep(0.25)
                until(lambda: bool(state.engine("status")["midi_input"]))

                def send(line):
                    probe.stdin.write(line + "\n")
                    probe.stdin.flush()
                    return probe.stdout.readline().strip()

                send("903c64")
                notes = until(lambda: state.engine("notes")["notes"])
                assert any(note["key"] == 60 and note["velocity"] == 100 for note in notes), \
                    f"MIDI notes were not captured for calibration: {notes}"
                def held_status():
                    value = state.engine("status")
                    return value if value.get("held") else None
                observed = until(held_status)
                assert observed["note_count"] >= 1, "the status did not count the played note"
                held = until(lambda: state.engine("keys")["keys"])
                assert any(note["key"] == 60 and note["velocity"] == 100 for note in held), \
                    f"held keys did not include the played note: {held}"
                time.sleep(0.18)
                assert int(send("peak")) > 150, "no sound from the designated instrument"
                send("b0407f")
                pedals = until(lambda: state.engine("notes").get("pedals"))
                assert any(pedal["cc"] == 64 and pedal["value"] == 127 for pedal in pedals), \
                    f"pedal input was not captured for shortcut learning: {pedals}"
                assert state.engine("play", kind="instrument", id=2)["ok"]
                until(lambda: state.engine("status")["waiting"])
                send("803c00")
                until(lambda: not any(
                    note["key"] == 60 for note in state.engine("keys")["keys"]))
                time.sleep(0.20)
                assert state.engine("status")["active"] == 1, "switch while sustain was held"
                send("b04000")
                until(lambda: state.engine("status")["active"] == 2)
                send("903c64")
                time.sleep(0.20)
                assert 150 < int(send("peak")) <= 9200, "no sound, or the true-peak limiter did not engage"
                send("803c00")
                assert state.engine("play", kind="instrument", id=3)["ok"]
                until(lambda: state.engine("status")["error"])
                assert state.engine("status")["active"] == 2, "failure replaced current instrument"
                (library / "Outside.sfz").write_text("<region> sample=../other/tone.wav key=60")
                other = state.LIBRARIES / "other"
                other.mkdir()
                (other / "tone.wav").write_bytes(sample())
                try:
                    sample_library.validate(library, library / "Outside.sfz")
                except ValueError:
                    pass
                else:
                    raise AssertionError("The sample importer accepted a reference outside the archive.")
                (other / "Other.sfz").write_text("<region> sample=tone.wav key=60")
                (library / "Linked.sfz").symlink_to(other / "Other.sfz")
                with state.database(write=True) as db:
                    db.execute("INSERT INTO instruments (id,library,path,name,gain_db,position) VALUES (4, 'test', 'Linked.sfz', 'Outside', 0, 4)")
                assert state.engine("play", kind="instrument", id=4)["ok"]
                until(lambda: not state.engine("status")["busy"])
                result = state.engine("status")
                assert result["active"] == 2 and result["error"], f"outside-library reference was accepted: {result}"
                assert result["active_kind"] == "instrument"
                assert state.engine("reset-xruns")["ok"]
                assert state.engine("status")["xruns"] == 0

                with state.database(write=True) as db:
                    db.execute("INSERT INTO presets (id,name,split,position) VALUES (1,'Layered',60,1)")
                    db.execute("INSERT INTO preset_slots (preset,slot,instrument,gain_db) VALUES (1,'upper1',1,0)")
                    db.execute("INSERT INTO preset_slots (preset,slot,instrument,gain_db) VALUES (1,'upper2',2,-12)")
                    db.execute("INSERT INTO preset_slots (preset,slot,instrument,gain_db) VALUES (1,'lower',5,0)")
                assert state.engine("play", kind="preset", id=1)["ok"]
                until(lambda: state.engine("status")["active_kind"] == "preset")
                assert state.engine("status")["active"] == 1
                time.sleep(0.2)
                send("peak")
                send("903c64")
                time.sleep(0.2)
                assert int(send("peak")) > 150, "the layered upper preset produced no sound"
                send("803c00")
                send("902464")
                time.sleep(0.2)
                assert int(send("peak")) > 150, "the lower split instrument produced no sound"
                assert state.engine("panic")["ok"]
                assert state.engine("cue", sound="success")["ok"]
                assert state.engine("cue", sound="error")["ok"]
                assert not state.engine("cue", sound="loud")["ok"]
                time.sleep(0.2)
                send("802400")

                state.engine("controls", reset=True)
                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["controls"] = {
                        "hotkey": [{"kind": "key", "value": 108}, {"kind": "pedal", "value": 67}],
                        "actions": {action["id"]: [] for action in controls.ACTIONS},
                        "pedal_functions": {"64": "sustain", "66": "sostenuto", "67": "una_corda"},
                    }
                    values["controls"]["actions"]["master_volume_plus_5"] = [
                        {"kind": "key", "value": 60}, {"kind": "pedal", "value": 64}]
                    state.save_settings(db, values)
                assert state.engine("play", kind="instrument", id=6)["ok"]
                until(lambda: state.engine("status")["active"] == 6 and not state.engine("status")["busy"])
                time.sleep(0.2)
                send("peak")
                state.engine("controls", reset=True)
                send("906c64")
                time.sleep(0.2)
                assert int(send("peak")) > 150, "the hotkey key did not play on the instrument"
                send("903c64")
                events = until(lambda: state.engine("controls")["controls"])
                assert any(event["code"] == controls.ACTION_BY_ID["master_volume_plus_5"]["code"] for event in events), \
                    f"the action key did not produce a control event: {events}"
                send("803c00")
                send("806c00")
                time.sleep(0.3)
                send("peak")
                send("903c64")
                time.sleep(0.2)
                assert int(send("peak")) > 150, "action keys did not play without a hotkey"
                send("803c00")
                time.sleep(0.3)

                state.engine("controls", reset=True)
                send("b0407f")
                events = until(lambda: state.engine("controls")["controls"])
                assert any(event["code"] == controls.ACTION_BY_ID["master_volume_plus_5"]["code"] for event in events), \
                    f"the pedal action did not produce a control event: {events}"
                send("b04000")

                state.engine("controls", reset=True)
                send("b0437f")
                time.sleep(0.2)
                send("peak")
                send("903c64")
                events = until(lambda: state.engine("controls")["controls"])
                assert any(event["code"] == controls.ACTION_BY_ID["master_volume_plus_5"]["code"] for event in events), \
                    f"the pedal hotkey did not produce a control event: {events}"
                time.sleep(0.4)
                send("peak")
                time.sleep(0.2)
                assert int(send("peak")) <= 150, "the action key sounded while the hotkey was held"
                send("803c00")
                send("b04300")
                time.sleep(0.2)

                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["metronome"] = metronome.defaults() | {
                        "bpm": 240, "beats": 4, "sound": 1}
                    state.save_settings(db, values)
                assert state.engine("metronome", toggle=True)["ok"]
                until(lambda: state.engine("status")["metronome_beat"] >= 1)
                clicked = state.engine("status")
                assert clicked["metronome"], clicked
                assert clicked["metronome_beat"] >= 1, clicked
                assert 0 <= clicked["metronome_phase"] < 1, clicked
                assert clicked["metronome_bpm"] == 240, clicked
                assert clicked["metronome_beats"] == 4, clicked
                time.sleep(0.6)
                advanced = state.engine("status")
                assert advanced["metronome_beat"] >= clicked["metronome_beat"] + 2, advanced
                assert int(send("peak")) > 100, "the metronome produced no sound"

                # Cues stay silent while the metronome runs and the toggle
                # itself never cues, so the click is not interrupted.
                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["volumes"] = values["volumes"] | {"metronome": 0}
                    state.save_settings(db, values)
                time.sleep(0.2)
                send("peak")
                assert state.engine("cue", sound="success")["ok"]
                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["volumes"] = values["volumes"] | {"master": 90}
                    state.save_settings(db, values)
                time.sleep(0.4)
                assert int(send("peak")) == 0, "a cue interrupted the running metronome"
                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["volumes"] = values["volumes"] | {"master": 100, "metronome": 100}
                    state.save_settings(db, values)
                time.sleep(0.2)
                assert state.engine("metronome", toggle=True)["ok"]
                until(lambda: not state.engine("status")["metronome"])
                send("peak")
                time.sleep(0.12)
                assert int(send("peak")) == 0, "stopping the metronome produced a cue"
                time.sleep(0.3)
                send("peak")
                time.sleep(0.3)
                assert int(send("peak")) == 0, "the metronome kept sounding after stop"

                info = subprocess.run(
                    [str(state.RELEASE / "bin/pianobox-engine"), "--track-info",
                     str(state.TRACKS / "probe.wav")],
                    capture_output=True, text=True, check=True)
                metadata = json.loads(info.stdout)
                assert metadata["ok"] and 2.9 < metadata["duration"] < 3.1, metadata
                assert metadata["extension"] == "wav", metadata
                assert state.engine("track-play", id="probe")["ok"]
                until(lambda: state.engine("status")["track"]["id"] == "probe" and
                      state.engine("status")["track"]["playing"])
                time.sleep(0.25)
                assert int(send("peak")) > 100, "the backing track produced no sound"
                track_session = state.engine("status")["track"]["session"]
                assert not state.engine("track-seek", position=2.0, session="0")["ok"]
                assert state.engine("track-pause", paused=True, session=track_session)["ok"]
                until(lambda: not state.engine("status")["track"]["playing"])
                paused = state.engine("status")["track"]["position"]
                time.sleep(0.3)
                assert abs(state.engine("status")["track"]["position"] - paused) < 0.05, \
                    "the paused track kept moving"
                assert state.engine("track-seek", position=1.0)["ok"]
                time.sleep(0.2)
                assert abs(state.engine("status")["track"]["position"] - 1.0) < 0.1, \
                    "seeking while paused did not move the track"
                assert state.engine("track-pause", paused=False)["ok"]
                until(lambda: state.engine("status")["track"]["playing"])
                assert state.engine("track-seek", position=1.4)["ok"]
                until(lambda: state.engine("status")["track"]["position"] >= 1.2)
                assert state.engine("track-marks", a=0.3, b=0.8)["ok"]
                time.sleep(1.2)
                looped = state.engine("status")["track"]
                assert looped["playing"] and 0.25 <= looped["position"] < 0.85, looped
                assert state.engine("track-marks", a=None, b=None)["ok"]
                assert state.engine("track-stop")["ok"]
                until(lambda: not state.engine("status")["track"]["playing"])

                assert state.engine("track-play", id="probe")["ok"]
                until(lambda: state.engine("status")["track"]["id"] == "probe" and
                      state.engine("status")["track"]["playing"])
                time.sleep(0.2)
                assert int(send("peak")) > 100, "the stopped track did not restart"
                assert state.engine("track-stop")["ok"]
                until(lambda: not state.engine("status")["track"]["playing"])

                assert state.engine("track-speed", speed=0.75)["ok"]
                assert state.engine("track-play", id="probe")["ok"]
                until(lambda: state.engine("status")["track"]["position"] >= 0.4)
                assert int(send("peak")) > 100, "The stretched track produced no sound."
                assert state.engine("track-stop")["ok"]
                until(lambda: not state.engine("status")["track"]["playing"])
                assert state.engine("track-speed", speed=1.0)["ok"]

                assert state.engine("track-play", id="long")["ok"]
                until(lambda: state.engine("status")["track"]["id"] == "long" and
                      state.engine("status")["track"]["playing"])
                time.sleep(0.2)
                assert int(send("peak")) > 100, "the long track produced no sound"
                until(lambda: state.engine("status")["track"]["position"] >= 4.5, timeout=8)
                time.sleep(0.2)
                assert state.engine("status")["track"]["playing"] and int(send("peak")) > 100, \
                    "the long track stopped after the streaming ring wrapped"
                assert state.engine("track-seek", position=5.5)["ok"]
                until(lambda: state.engine("status")["track"]["position"] >= 5.5)
                time.sleep(0.2)
                assert int(send("peak")) > 100, "the long track did not resume after seeking"
                until(lambda: not state.engine("status")["track"]["playing"], timeout=5)
                assert state.engine("status")["track"]["position"] >= 6.8
                assert state.engine("track-pause", paused=False)["ok"]
                until(lambda: state.engine("status")["track"]["playing"])
                time.sleep(0.2)
                assert state.engine("status")["track"]["position"] < 1.0
                assert int(send("peak")) > 100, "the finished track did not restart"
                assert state.engine("track-stop")["ok"]
                until(lambda: not state.engine("status")["track"]["playing"])

                def track_settings(**changes):
                    with state.database(write=True) as db:
                        values = state.settings(db)
                        state.save_settings(db, values | {"tracks": values["tracks"] | changes})
                    state.sync_engine_state()

                def playing_track():
                    status = state.engine("status")["track"]
                    return status if status["playing"] else None

                def wait_track(identifier):
                    until(lambda: (playing_track() or {}).get("id") == identifier)

                def wait_next_track(previous):
                    def check():
                        status = playing_track()
                        return status["id"] if status and status["id"] != previous else None
                    return until(check)

                track_settings(loop="off", shuffle=False)
                assert state.engine("track-play", id="probe")["ok"]
                wait_track("probe")
                assert state.engine("track-next")["ok"]
                wait_track("long")
                assert state.engine("track-previous")["ok"]
                wait_track("probe")
                assert state.engine("track-play", id="long")["ok"]
                wait_track("long")
                assert state.engine("track-seek", position=4.0)["ok"]
                until(lambda: state.engine("status")["track"]["position"] >= 3.9)
                assert state.engine("track-previous")["ok"]
                until(lambda: playing_track() and playing_track()["id"] == "long"
                      and playing_track()["position"] < 2.0)
                assert state.engine("track-play", id="third")["ok"]
                wait_track("third")
                assert not state.engine("track-next")["ok"], "next past the last track succeeded with loop off"
                track_settings(loop="all")
                assert state.engine("track-next")["ok"]
                wait_track("probe")
                track_settings(loop="one")
                assert state.engine("track-seek", position=2.6)["ok"]
                until(lambda: state.engine("status")["track"]["position"] >= 2.5)
                until(lambda: playing_track() and playing_track()["id"] == "probe"
                      and playing_track()["position"] < 1.0, timeout=8)
                assert state.engine("track-next")["ok"], "manual next did not move with loop one"
                wait_track("long")
                track_settings(loop="off", shuffle=True)
                assert state.engine("track-play", id="probe")["ok"]
                wait_track("probe")
                seen = ["probe"]
                for _ in range(2):
                    assert state.engine("track-next")["ok"]
                    seen.append(wait_next_track(seen[-1]))
                assert set(seen) == {"probe", "long", "third"}, seen
                assert not state.engine("track-next")["ok"], "next succeeded after the shuffled pass ended"
                assert state.engine("track-previous")["ok"]
                wait_track(seen[1])
                assert state.engine("track-previous")["ok"]
                wait_track(seen[0])
                assert state.engine("track-next")["ok"]
                wait_track(seen[1])
                track_settings(loop="all")
                assert state.engine("track-next")["ok"]
                wait_track(seen[2])
                assert state.engine("track-next")["ok"]
                assert wait_next_track(seen[2]) in seen
                track_settings(loop="off", shuffle=False)
                assert state.engine("track-stop")["ok"]
                until(lambda: not state.engine("status")["track"]["playing"])

                with state.database(write=True) as db:
                    values = state.settings(db)
                    state.save_settings(db, values | {"selection": {"kind": "instrument", "id": 6}})
                take = "b" * 32
                assert state.engine("record-start", id=take)["ok"]
                until(lambda: state.engine("status")["recorder"]["state"] == "recording")
                send("906c64")
                send("903c64")
                time.sleep(0.12)
                send("803c00")
                send("806c00")
                send("903e64")
                time.sleep(0.8)
                send("803e00")
                assert state.engine("record-stop")["ok"]
                take_path = state.RECORDINGS / f"{take}.json"
                until(lambda: take_path.exists())
                take_data = json.loads(take_path.read_text())
                recorded_keys = {event[2] for event in take_data["events"]
                                 if event[1] & 0xF0 in (0x80, 0x90)}
                assert 62 in recorded_keys, f"the musical note was not recorded: {recorded_keys}"
                assert 108 in recorded_keys, "The normally sounding hotkey was not recorded."
                assert 60 not in recorded_keys, f"The suppressed shortcut key was recorded: {recorded_keys}"

                until(lambda: not state.engine("status")["recorder"].get("events"))
                assert state.engine("record-play", id=take,
                                    selection=take_data["selection"])["ok"]
                until(lambda: state.engine("status")["recording_playback"]["playing"])
                time.sleep(0.2)
                assert int(send("peak")) > 150, "recording playback produced no sound"
                assert state.engine("record-stop-play")["ok"]
                until(lambda: not state.engine("status")["recording_playback"]["playing"])

                exercise_recording_transport(state, send)

                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["general"]["cues"] = False
                    values["volumes"]["live_instrument"] = 0
                    state.save_settings(db, values)
                time.sleep(0.3)
                send("peak")
                assert not state.engine("last-minute-play")["ok"]
                assert state.engine("auto-record-play")["ok"]
                until(lambda: state.engine("status")["recording_playback"]["playing"])
                preview = state.engine("status")["recording_playback"]
                peaks = state.engine("auto-record-peaks", session=preview["session"])
                assert peaks["ok"] and 1 < len(peaks["peaks"]) <= 2401 and max(peaks["peaks"]) > 0, peaks
                assert abs(peaks["duration"] - preview["duration"]) < .01, (peaks["duration"], preview)
                assert not state.engine("auto-record-peaks", session="0")["ok"]
                assert not state.engine("recording-pause", paused=True, session="0")["ok"]
                time.sleep(0.2)
                assert int(send("peak")) > 100, "live play volume muted the auto-record playback"

                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["volumes"]["live_instrument"] = 100
                    values["volumes"]["recording_playback"] = 0
                    state.save_settings(db, values)
                time.sleep(0.2)
                send("peak")
                time.sleep(0.2)
                assert state.engine("status")["recording_playback"]["playing"]
                assert int(send("peak")) == 0, "recording playback volume did not mute auto-record playback"
                send("903c64")
                time.sleep(0.2)
                assert int(send("peak")) > 100, "muting auto-record playback also muted live play"
                send("803c00")

                assert state.engine("record-stop-play")["ok"]

                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["volumes"]["recording_playback"] = 100
                    state.save_settings(db, values)
                send("peak")
                started = state.engine("sound-preview",
                                       selection={"kind": "instrument", "id": 6})
                assert started["ok"], started
                preview_session = started["session"]
                until(lambda: state.engine("status")["sound_preview"]["playing"])
                status = state.engine("status")
                assert status["sound_preview"]["session"] == preview_session
                assert status["recording_playback"]["id"] == "", status["recording_playback"]
                assert (status["active_kind"], status["active"]) == ("instrument", 6)
                time.sleep(0.2)
                assert int(send("peak")) > 100, "sound preview produced no sound"
                assert not state.engine("recording-pause", paused=True,
                                         session=preview_session)["ok"]
                assert state.engine("sound-preview-stop", session=preview_session)["ok"]
                until(lambda: not state.engine("status")["sound_preview"]["playing"])
                assert not state.engine("sound-preview-stop", session="0")["ok"]

                with state.database() as db:
                    sample_row = db.execute(
                        "SELECT library, path FROM instruments WHERE id=6").fetchone()
                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["recordings"] = values["recordings"] | {"loop": True}
                    state.save_settings(db, values)
                started = state.engine("sound-preview", sample={
                    "library": sample_row["library"], "path": sample_row["path"],
                    "gain_db": 0, "octave_shift": 0})
                assert started["ok"], started
                preview_session = started["session"]
                until(lambda: state.engine("status")["sound_preview"]["playing"])

                def preview_finished():
                    current = state.engine("status")["sound_preview"]
                    return (current["session"] == preview_session
                            and not current["playing"] and not current["loading"]
                            and not current["error"])

                until(preview_finished, timeout=20)
                time.sleep(1)
                assert preview_finished(), "preview looped or stayed loaded after finishing"
                with state.database(write=True) as db:
                    values = state.settings(db)
                    values["recordings"] = values["recordings"] | {"loop": False}
                    state.save_settings(db, values)

                # Bass.sfz covers keys 24-63, so the preview phrase must be
                # transposed down: unshifted, only its first note (C4) sounds.
                started = state.engine("sound-preview",
                                       selection={"kind": "instrument", "id": 8})
                assert started["ok"], started
                bass_session = started["session"]
                until(lambda: state.engine("status")["sound_preview"]["playing"])
                time.sleep(0.65)
                send("peak")
                time.sleep(0.45)
                assert int(send("peak")) > 100, \
                    "bass sound preview was not transposed into its range"
                assert state.engine("sound-preview-stop", session=bass_session)["ok"]
                until(lambda: not state.engine("status")["sound_preview"]["playing"])

                auto_record = "c" * 32
                assert state.engine("auto-record-save", id=auto_record)["ok"]
                auto_path = state.RECORDINGS / f"{auto_record}.json"
                until(auto_path.is_file)
                assert json.loads(auto_path.read_text())["auto_record"] is True

                wav = root / "recording.wav"
                rendered = subprocess.run(
                    [str(state.RELEASE / "bin/pianobox-engine"), "--render", str(root),
                     str(take_path), str(wav)],
                    capture_output=True, text=True, timeout=180)
                assert rendered.returncode == 0, rendered.stderr + rendered.stdout
                info = subprocess.run(
                    [str(state.RELEASE / "bin/pianobox-engine"), "--track-info", str(wav)],
                    capture_output=True, text=True, check=True)
                metadata = json.loads(info.stdout)
                assert metadata["ok"] and metadata["duration"] > 0.5, metadata

                preset_take = root / "preset-take.json"
                recordings.write_file(preset_take, {"selection": {"kind": "preset", "id": 1}},
                                      [[0.0, 0x90, 36, 90], [0.3, 0x80, 36, 0],
                                       [0.6, 0x90, 60, 90], [0.9, 0x80, 60, 0]])
                preset_wav = root / "preset.wav"
                rendered = subprocess.run(
                    [str(state.RELEASE / "bin/pianobox-engine"), "--render", str(root),
                     str(preset_take), str(preset_wav)],
                    capture_output=True, text=True, timeout=180)
                assert rendered.returncode == 0, rendered.stderr + rendered.stdout
                with wave.open(str(preset_wav), "rb") as audio:
                    rate = audio.getframerate()
                    for offset in (0.15, 0.75):
                        audio.setpos(round(offset * rate))
                        assert any(audio.readframes(128)), "The rendered preset slot produced no sound."

                exercise_render_reference(state, root, recordings)
                exercise_octave_shift(state, send, root)
                ble_midi_probe.exercise(state, send, bluez, bus)
                print("JACK and Bluetooth MIDI, layered presets, split, panic, sustain-safe switching, "
                      "control shortcuts, key suppression, metronome, backing track playback, "
                      "A-B repeat, octave shift, recording capture/auto-record/export, and native path checks passed.")
            except BaseException:
                log.seek(0)
                print(log.read())
                raise
            finally:
                if probe:
                    probe.stdin.close()
                    probe.wait(timeout=5)
                service.terminate()
                service.wait(timeout=12)


if __name__ == "__main__":
    main()
