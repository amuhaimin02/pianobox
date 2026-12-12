"""Own the private JACK server, run the engine, and report ALSA status."""

import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

try:
    import dbus
except ImportError:  # The engine service runs on Linux, but keep tests portable.
    dbus = None

from . import audio_sleep, bluetooth
from .performance import parse_hw_params, recommend, resolve
from .state import RELEASE, RUNTIME, SNAPSHOT, STATE, atomic_json, engine as engine_command

# The native probe sets a unique name so it can run beside the live service.
# The default must differ from the engine's JACK client name
# ("pianobox-engine" in engine/main.cpp): libjack unlinks
# /dev/shm/jack_<client>_999_0 on open, so a shared name deletes the server
# socket and later clients cannot connect.
JACK = os.environ.get("PIANOBOX_JACK_SERVER", "pianobox-server")
ALSA_DEVICE = re.compile(r"^card \d+: (\S+) \[(.+?)\], device (\d+): (.+)$")
RUNNING = True
RECOMMENDATIONS = {}
OUTPUT_CACHE_SECONDS = 5.0
OUTPUTS = {"at": 0.0, "value": None}
SNAPSHOT_CACHE = {"key": None, "value": None}
BLUETOOTH_MIDI_CACHE = {}


def parse_bluealsa_pcms(text):
    """Return the properties printed by bluealsa-cli --verbose list-pcms."""
    pcms = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("/"):
            current = {"path": line}
            pcms.append(current)
            continue
        if line.startswith("PCM:") and "/org/bluealsa/" in line:
            current = {"path": line.split(":", 1)[1].strip()}
            pcms.append(current)
            continue
        if current is None or ": " not in line:
            continue
        name, value = line.split(": ", 1)
        current[name.strip().lower().replace(" ", "_")] = value.strip()
    for pcm in pcms:
        address = re.search(r"dev_([0-9A-Fa-f_]+)", pcm.get("device", ""))
        pcm["address"] = address.group(1).replace("_", ":") if address else ""
        pcm["running"] = pcm.get("running", "").lower() in ("true", "yes", "1")
        pcm["transport"] = pcm.get("transport", "")
        sampling = re.search(r"\d+", pcm.get("sampling", ""))
        pcm["sampling"] = int(sampling.group(0)) if sampling else 48000
        pcm["alsa_device"] = "bluealsa" + (f":DEV={pcm['address']}" if pcm["address"] else "")
    return pcms


def bluealsa_objects(objects):
    """Convert BlueALSA ObjectManager data into the small PCM view used here."""
    pcms = []
    for path, interfaces in objects.items():
        properties = interfaces.get("org.bluealsa.PCM1")
        if not properties:
            continue
        device = str(properties.get("Device", ""))
        source = device or str(path)
        address = re.search(r"dev_([0-9A-Fa-f_]+)", source)
        address = address.group(1).replace("_", ":") if address else ""
        try:
            sampling = int(properties.get("Sampling", 48000))
        except (TypeError, ValueError):
            sampling = 48000
        pcms.append({
            "path": str(path),
            "device": device,
            "address": address,
            "running": bool(properties.get("Running", False)),
            "transport": str(properties.get("Transport", "")),
            "sampling": sampling,
            "alsa_device": "bluealsa" + (f":DEV={address}" if address else ""),
        })
    pcms.sort(key=lambda pcm: pcm["path"])
    return pcms


def bluealsa_cli_pcms():
    """Fallback for BlueALSA versions or installs without ObjectManager."""
    try:
        result = subprocess.run(["bluealsa-cli", "-q", "-v", "list-pcms"],
                                capture_output=True, text=True, timeout=2,
                                env=os.environ | {"LC_ALL": "C"})
    except FileNotFoundError:
        return [], "Bluetooth audio isn’t set up on this device."
    except subprocess.TimeoutExpired:
        return [], "Bluetooth audio isn’t responding."
    if result.returncode != 0:
        return [], "Bluetooth audio is unavailable."
    return parse_bluealsa_pcms(result.stdout), ""


def bridge_command(pcm):
    # bluealsa-aplay owns the BlueALSA PCM lifecycle and writes through the
    # ALSA JACK plugin into the engine's aux ports.
    return [
        "bluealsa-aplay",
        "-D", "pianobox_bt",
        "--volume=software",
        "--profile-a2dp",
        pcm.get("address") or "00:00:00:00:00:00",
    ]


def bluealsa_pcms():
    """Read BlueALSA's PCM list without letting a missing service stop audio."""
    if dbus is not None:
        try:
            bus = dbus.SystemBus()
            objects = bus.call_blocking("org.bluealsa", "/org/bluealsa",
                                        "org.freedesktop.DBus.ObjectManager",
                                        "GetManagedObjects", "", (), timeout=2)
            if isinstance(objects, dict):
                return bluealsa_objects(objects), ""
            return [], "Bluetooth audio is unavailable."
        except dbus.exceptions.DBusException as error:
            if error.get_dbus_name() not in (
                    "org.freedesktop.DBus.Error.UnknownMethod",
                    "org.freedesktop.DBus.Error.UnknownObject",
                    "org.freedesktop.DBus.Error.UnknownInterface"):
                return [], "Bluetooth audio is unavailable."
    return bluealsa_cli_pcms()


def stop_requested(*_):
    global RUNNING
    RUNNING = False


def playback_outputs(*, refresh=False):
    """Enumerate ALSA outputs, reusing the list for five seconds.

    aplay is a subprocess, so probing it every loop kept a full process spawn
    alive on an otherwise idle box. A plugged-in interface still appears within
    the cache window.
    """
    now = time.monotonic()
    cached = OUTPUTS["value"]
    if not refresh and cached is not None and now - OUTPUTS["at"] < OUTPUT_CACHE_SECONDS:
        return cached
    result = subprocess.run(["aplay", "-l"], capture_output=True, text=True,
                            timeout=3, env=os.environ | {"LC_ALL": "C"})
    outputs = []
    for line in result.stdout.splitlines():
        match = ALSA_DEVICE.match(line)
        if match:
            card, name, number, label = match.groups()
            outputs.append({"id": f"hw:CARD={card},DEV={number}", "name": f"{name} · {label}",
                            "hdmi": "HDMI" in label.upper()})
    OUTPUTS.update(at=now, value=outputs)
    return outputs


MIXER_CARD = re.compile(r"CARD=([^,]+)")
MIXER_CONTROL = re.compile(r"^Simple mixer control '(.+)',\d+\s*$")
MIXER_PREFERRED = ("Master", "PCM", "Front", "Playback", "Front Playback",
                   "Host Playback", "Speaker", "Headphone", "Line Out",
                   "Line-Out", "Digital")


def mixer_card(output):
    """Return the ALSA card identifier from an output ID, if it has one."""
    match = MIXER_CARD.search(output or "")
    return match.group(1) if match else None


def card_index(card, text):
    """Map a card identifier to its index using ``/proc/asound/cards`` text."""
    for line in text.splitlines():
        match = re.match(r"\s*(\d+) \[([^\s\]]+)\s*\]:", line)
        if match and match.group(2) == card:
            return match.group(1)
    return card


def playback_controls(text):
    """Return preferred playback mixer controls from ``amixer scontrols``."""
    names = [match.group(1) for line in text.splitlines()
             if (match := MIXER_CONTROL.match(line))]
    return [name for name in MIXER_PREFERRED if name in names]


def has_playback(text):
    """Whether ``amixer get`` output describes a playback control."""
    if "Playback channels" in text:
        return True
    match = re.search(r"^Caps: (.+)$", text, re.MULTILINE)
    return bool(match and any(token.startswith("p") for token in match.group(1).split()))


UNMUTE_FALLBACK_SECONDS = 5.0


def should_unmute(audio_online, unmuted, outputs_connected, now, engine_started_at):
    """Whether to open the hardware mute for the current audio run.

    True once the engine's outputs are routed to the device, regardless of
    whether the pre-stream mute succeeded, so an output left muted by
    restored ALSA state still recovers. The fallback deadline covers an
    engine that never connects its outputs.
    """
    return bool(audio_online and not unmuted and
                (outputs_connected or now >= engine_started_at + UNMUTE_FALLBACK_SECONDS))


def startup_cue_replay(status):
    """Whether the first-load cue already played while the output was muted.

    A sound that is active (and no longer switching) when the supervisor
    unmutes had its one-shot switch cue mixed into the muted output, so the
    supervisor plays the cue again through the engine.
    """
    return bool(status and status.get("active") and not status.get("busy"))


def set_output_muted(output, muted):
    """Best-effort hardware mute around opening or closing the audio stream.

    Many interfaces pop when their stream opens after the device has powered
    down in audio sleep. Muting a playback mixer control before JACK starts
    and unmuting once the engine runs silently avoids that where the device
    exposes such a control; devices without one are left alone. Returns
    whether a control was actually switched.
    """
    card = mixer_card(output)
    amixer = shutil.which("amixer") if card else None
    if not card or not amixer:
        return False
    try:
        cards = Path("/proc/asound/cards").read_text()
    except OSError:
        cards = ""
    card = card_index(card, cards)
    env = os.environ | {"LC_ALL": "C"}
    try:
        listing = subprocess.run([amixer, "-c", card, "scontrols"], capture_output=True,
                                 text=True, timeout=2, env=env)
        if listing.returncode != 0:
            print(f"Could not list mixer controls on card {card}: "
                  f"{(listing.stderr or '').strip()}", flush=True)
            return False
        for name in playback_controls(listing.stdout):
            info = subprocess.run([amixer, "-c", card, "get", name], capture_output=True,
                                  text=True, timeout=2, env=env)
            if info.returncode != 0 or not has_playback(info.stdout):
                continue
            result = subprocess.run(
                [amixer, "-c", card, "sset", name, "mute" if muted else "unmute"],
                capture_output=True, text=True, timeout=2, env=env)
            if result.returncode == 0:
                return True
            print(f"Could not {'mute' if muted else 'unmute'} mixer control "
                  f"{name} on card {card}: {(result.stderr or '').strip()}", flush=True)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"Could not {'mute' if muted else 'unmute'} the output on card "
              f"{card}: {error}", flush=True)
        return False
    return False


def bluetooth_enabled():
    """Honour the installer's choice; a missing value means enabled."""
    return os.environ.get("PIANOBOX_BLUETOOTH", "1") != "0"


def default_output(outputs):
    return next((item for item in outputs if not item["hdmi"]),
                outputs[0] if outputs else None)


def stop(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=4)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def device_capabilities(device):
    try:
        result = subprocess.run(
            [RELEASE / "bin/pianobox-engine", "--output-capabilities", device],
            capture_output=True, text=True, timeout=4, env=os.environ | {"LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return parse_hw_params(result.stdout) if result.returncode == 0 else {}


def recommendation(device):
    """Prefer the device's reported ranges, with a safe fallback when it is busy."""
    if device in RECOMMENDATIONS:
        return RECOMMENDATIONS[device]
    capabilities = device_capabilities(device)
    choice = recommend(capabilities)
    if capabilities:
        RECOMMENDATIONS[device] = choice
    return choice


def _stat_key(stat):
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def snapshot_config():
    # Callers only read the config, so an unchanged stat reuses the dict.
    try:
        key = _stat_key(SNAPSHOT.stat())
    except OSError:
        SNAPSHOT_CACHE.update(key=None, value=None)
        return {}
    if SNAPSHOT_CACHE["key"] == key and SNAPSHOT_CACHE["value"] is not None:
        return SNAPSHOT_CACHE["value"]
    try:
        value = json.loads(SNAPSHOT.read_text())
    except (OSError, ValueError):
        return {}
    value = value if isinstance(value, dict) else {}
    SNAPSHOT_CACHE.update(key=key, value=value)
    return value


def bluetooth_midi_status(path):
    try:
        key = _stat_key(path.stat())
    except OSError:
        BLUETOOTH_MIDI_CACHE.pop(str(path), None)
        return {"available": False, "message": "Starting Bluetooth MIDI…"}
    cached = BLUETOOTH_MIDI_CACHE.get(str(path))
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        value = json.loads(path.read_text())
        if isinstance(value, dict):
            BLUETOOTH_MIDI_CACHE[str(path)] = (key, value)
            return value
    except (OSError, ValueError):
        pass
    return {"available": False, "message": "Starting Bluetooth MIDI…"}


def main():
    signal.signal(signal.SIGTERM, stop_requested)
    signal.signal(signal.SIGINT, stop_requested)
    env = os.environ | {"JACK_DEFAULT_SERVER": JACK, "XDG_RUNTIME_DIR": str(RUNTIME)}
    jack = engine = bridge = midi_bridge = None
    midi_status_path = RUNTIME / "ble-midi.json"
    midi_retry_at = 0
    midi_probe_at = 0
    midi_available = False
    bridge_device = None
    selected = None
    running_buffer = running_periods = 0
    recommendation_for_output = recommend()
    retry_at = 0
    bt_next = 0
    bt_retry_at = 0
    bt_pcms = []
    bt_probe_error = ""
    bt_bridge_error = ""
    bt_available = False
    status = None
    dummy = os.environ.get("PIANOBOX_TEST_DUMMY") == "1"
    configured = bluetooth_enabled()
    probe_at = 0
    last_notes = last_pedals = None
    idle_since = None
    last_inputs = []
    last_midi_input = ""
    midi_wake = []
    awaiting_unmute = ""
    unmuted = False
    engine_started_at = 0.0
    wake_path = RUNTIME / "wake.sock"
    wake_path.unlink(missing_ok=True)
    wake_listener = None
    try:
        while RUNNING:
            outputs = ([{"id": "dummy", "name": "JACK dummy", "hdmi": False}]
                       if dummy else playback_outputs())
            config = snapshot_config()
            device = config.get("output", "")
            audio = config.get("performance")
            if not isinstance(audio, dict):
                audio = {}
            default = default_output(outputs)
            if device == "auto":
                device = ""
            output = device or (default["id"] if default else "")
            attached = any(item["id"] == output for item in outputs)
            recommendation_for_output = (
                recommend() if dummy or not output else
                RECOMMENDATIONS.get(output) or recommend())
            wanted = resolve(audio, recommendation_for_output)
            restart = (output != selected or not attached or (jack and jack.poll() is not None)
                       or wanted["buffer"] != running_buffer
                       or wanted["periods"] != running_periods)
            if restart:
                stop(midi_bridge)
                stop(bridge)
                stop(engine)
                if set_output_muted(selected or output, True):
                    awaiting_unmute = selected or output
                stop(jack)
                bridge = None
                bridge_device = None
                engine = jack = None
                midi_bridge = None
                midi_retry_at = 0
                midi_probe_at = 0
                midi_status_path.unlink(missing_ok=True)
                bt_next = bt_retry_at = 0
                bt_pcms = []
                bt_probe_error = ""
                bt_bridge_error = ""
                bt_available = False
                probe_at = 0
                last_notes = last_pedals = None
                idle_since = None
                last_inputs = []
                last_midi_input = ""
                (RUNTIME / "control.sock").unlink(missing_ok=True)
                if (output != selected or wanted["buffer"] != running_buffer
                        or wanted["periods"] != running_periods):
                    retry_at = 0
                selected = output
                if attached and output:
                    recommendation_for_output = recommend() if dummy else recommendation(output)
                    wanted = resolve(audio, recommendation_for_output)
                    running_buffer = wanted["buffer"]
                    running_periods = wanted["periods"]
                else:
                    running_buffer = running_periods = 0
            message = "Waiting for the selected audio output."
            now = time.monotonic()
            if attached:
                message = "Audio is starting…"
                if jack is None and now >= retry_at:
                    if awaiting_unmute != output and set_output_muted(output, True):
                        awaiting_unmute = output
                    unmuted = False
                    buffer = running_buffer or wanted["buffer"]
                    periods = running_periods or wanted["periods"]
                    driver = (["-d", "dummy", "-r", "48000", "-p", str(buffer)] if dummy else
                              ["-d", "alsa", "-P", output, "-r", "48000", "-p", str(buffer),
                               "-n", str(periods), "-X", "seq"])
                    scheduling = "--no-realtime" if dummy else "--realtime"
                    jack = subprocess.Popen(["jackd", "--name", JACK, scheduling, "--sync",
                                             "--port-max", "64", *driver], env=env)
                    retry_at = now + 4
                if jack and (engine is None or engine.poll() is not None) and now >= retry_at - 3:
                    engine = subprocess.Popen([RELEASE / "bin/pianobox-engine", RUNTIME, STATE, RELEASE / "assets"],
                                              env=env)
                    engine_started_at = now
            audio_online = bool(jack and jack.poll() is None
                                and engine and engine.poll() is None)
            status_now = None
            if audio_online and not unmuted:
                try:
                    status_now = engine_command("status")
                except (OSError, ValueError):
                    status_now = None
            if should_unmute(audio_online, unmuted,
                             bool(status_now and status_now.get("outputs_connected")),
                             now, engine_started_at):
                # Opening the mute as soon as the engine's outputs connect
                # keeps the stream-open pop out of the speakers without
                # holding a fast first load's cue in the muted window.
                # Attempt this for every audio run, even when the pre-stream
                # mute failed, so an output restored muted (for example from
                # ALSA state saved while audio slept) still recovers.
                set_output_muted(awaiting_unmute or output, False)
                awaiting_unmute = ""
                unmuted = True
                if startup_cue_replay(status_now):
                    try:
                        engine_command("cue", sound="success")
                    except (OSError, ValueError):
                        pass
            if audio_online and configured and midi_bridge is None and now >= midi_probe_at:
                # The native probe supplies a simulated BlueZ bus for dummy mode.
                midi_available = dummy or bluetooth.adapter_available()
                midi_probe_at = now + 5
            midi_error = ""
            if midi_bridge is not None and (not audio_online or midi_bridge.poll() is not None):
                if midi_bridge.poll() is not None:
                    midi_retry_at = now + 4
                    midi_probe_at = 0
                stop(midi_bridge)
                midi_bridge = None
                midi_status_path.unlink(missing_ok=True)
            if not audio_online:
                midi_error = "Waiting for audio."
            elif not configured:
                midi_error = "Bluetooth is off."
            elif midi_available and midi_bridge is None and now >= midi_retry_at:
                midi_status_path.unlink(missing_ok=True)
                try:
                    midi_bridge = subprocess.Popen(
                        [RELEASE / "bin/pianobox-midi-bridge", midi_status_path], env=env)
                except OSError as error:
                    print(f"Could not start Bluetooth MIDI: {error}", flush=True)
                    midi_retry_at = now + 4
            if audio_online and midi_available and midi_bridge is None:
                midi_error = "Bluetooth MIDI stopped. Retrying."
            if dummy:
                bt_pcms, bt_probe_error, bt_available = [], "Bluetooth audio is disabled in test mode.", False
                bt_bridge_error = ""
            elif not configured:
                if bridge is not None:
                    stop(bridge)
                    bridge = None
                    bridge_device = None
                bt_pcms, bt_probe_error, bt_available = [], "", False
                bt_bridge_error = ""
            elif not audio_online:
                if bridge is not None:
                    stop(bridge)
                    bridge = None
                    bridge_device = None
                bt_pcms, bt_probe_error, bt_available = [], "", False
                bt_bridge_error = ""
            elif now >= bt_next:
                bt_pcms, bt_probe_error = bluealsa_pcms()
                bt_available = not bt_probe_error
                has_sink = any(pcm.get("transport", "").lower() == "a2dp-sink"
                               for pcm in bt_pcms)
                bt_next = now + (1.5 if has_sink and not bt_probe_error else 5.0)

            if bridge is not None and bridge.poll() is not None:
                stop(bridge)
                bridge = None
                bridge_device = None
                bt_retry_at = now + 4
                bt_bridge_error = "Bluetooth audio stopped. Retrying."

            active = None
            if bt_available and not bt_probe_error:
                sinks = [pcm for pcm in bt_pcms
                         if pcm.get("transport", "").lower() == "a2dp-sink"]
                active = next((pcm for pcm in sinks if pcm["running"]),
                              sinks[0] if sinks else None)
                if active is None:
                    if bridge is not None:
                        stop(bridge)
                        bridge = None
                        bridge_device = None
                    bt_bridge_error = ""
                else:
                    if bridge is None and now >= bt_retry_at:
                        try:
                            bridge = subprocess.Popen(
                                bridge_command(active), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                            bridge_device = active["address"]
                            bt_bridge_error = ""
                        except OSError:
                            bridge = None
                            bt_retry_at = now + 4
                            bt_bridge_error = "Bluetooth audio couldn’t start."
                    elif bridge is not None and bridge_device != active["address"]:
                        stop(bridge)
                        bridge = None
                        bridge_device = None
                        bt_retry_at = now
                        bt_bridge_error = ""

            bluetooth_audio = {
                "available": bt_available,
                "streaming": bool(active is not None and active["running"]
                                  and bridge is not None and bridge.poll() is None),
                "bridge": bool(bridge is not None and bridge.poll() is None),
                "device": active["address"] if active else "",
                "sampling": active.get("sampling", 0) if active else 0,
                "message": bt_probe_error or bt_bridge_error,
            }
            midi_state = ({"available": False, "message": midi_error} if midi_error
                          else bluetooth_midi_status(midi_status_path) if midi_bridge
                          else {"available": False, "message": ""})
            power = config.get("power") if isinstance(config.get("power"), dict) else {}
            sleep_minutes = power.get("sleep_minutes", 0)
            if type(sleep_minutes) is not int:
                sleep_minutes = 0
            if audio_online and sleep_minutes:
                if now >= probe_at:
                    probe_at = now + 5
                    try:
                        observed = engine_command("status")
                    except (OSError, ValueError):
                        observed = None
                    if observed is not None:
                        if isinstance(observed.get("inputs"), list):
                            last_inputs = observed["inputs"]
                        if isinstance(observed.get("midi_input"), str):
                            last_midi_input = observed["midi_input"]
                    active_now, last_notes, last_pedals = audio_sleep.status_active(
                        observed, last_notes, last_pedals)
                    if midi_state.get("device") or midi_state.get("sending"):
                        active_now = True
                    if bluetooth_audio.get("device"):
                        active_now = True
                    if active_now:
                        idle_since = now
                    elif idle_since is None:
                        idle_since = now
                    if idle_since is not None and now - idle_since >= sleep_minutes * 60:
                        print("Audio sleeping after inactivity.", flush=True)
                        stop(midi_bridge)
                        stop(bridge)
                        stop(engine)
                        if set_output_muted(selected or output, True):
                            awaiting_unmute = selected or output
                        stop(jack)
                        midi_bridge = bridge = engine = jack = None
                        bridge_device = None
                        midi_status_path.unlink(missing_ok=True)
                        (RUNTIME / "control.sock").unlink(missing_ok=True)
                        try:
                            wake_listener = audio_sleep.open_wake(wake_path)
                        except OSError as error:
                            print(f"Could not listen for a Hub wake: {error}", flush=True)
                            wake_listener = None
                        sleeping = {
                            "outputs": outputs,
                            "output": selected if attached else "",
                            "midi_input": last_midi_input,
                            "inputs": last_inputs,
                            "message": "Audio is sleeping.",
                            "recommended": recommendation_for_output,
                            "buffer": 0, "periods": 0,
                            "bluetooth": {"available": False, "streaming": False,
                                          "bridge": False, "device": "", "sampling": 0,
                                          "message": ""},
                            "bluetooth_midi": {"available": False,
                                               "message": "Audio is sleeping."},
                            "sleeping": True,
                        }
                        if sleeping != status:
                            atomic_json(RUNTIME / "runtime.json", sleeping, 0o640)
                            status = sleeping
                        midi_wake = audio_sleep.start()
                        next_bluetooth = 0

                        def probe_bluetooth():
                            nonlocal next_bluetooth
                            if not configured:
                                return False
                            current = time.monotonic()
                            if current < next_bluetooth:
                                return False
                            next_bluetooth = current + 3
                            try:
                                pcms, _ = bluealsa_pcms()
                            except Exception:
                                return False
                            return any(pcm.get("transport", "").lower() == "a2dp-sink"
                                       for pcm in pcms)

                        reason = audio_sleep.wait_for_wake(
                            wake_listener, midi_wake, lambda: RUNNING, probe_bluetooth)
                        audio_sleep.stop(midi_wake)
                        audio_sleep.close_wake(wake_listener, wake_path)
                        wake_listener = None
                        midi_wake = []
                        if reason:
                            print(f"Audio waking ({reason}).", flush=True)
                        status = None
                        retry_at = 0
                        probe_at = 0
                        last_notes = last_pedals = None
                        idle_since = None
                        midi_probe_at = 0
                        midi_retry_at = 0
                        midi_available = False
                        bt_next = bt_retry_at = 0
                        bt_pcms = []
                        bt_probe_error = ""
                        bt_bridge_error = ""
                        bt_available = False
                        continue
            else:
                probe_at = 0
                last_notes = last_pedals = None
                idle_since = None
            updated = {"outputs": outputs, "output": selected if attached else "", "message": message,
                       "recommended": recommendation_for_output,
                       "buffer": running_buffer if jack else 0,
                       "periods": running_periods if jack else 0,
                       "bluetooth": bluetooth_audio,
                       "bluetooth_midi": midi_state,
                       "sleeping": False}
            if updated != status:
                atomic_json(RUNTIME / "runtime.json", updated, 0o640)
                status = updated
            # Poll closely while the startup unmute is pending so a fast
            # first load cannot finish (and cue) before the mute opens.
            time.sleep(0.1 if audio_online and not unmuted else 0.75)
    finally:
        audio_sleep.stop(midi_wake)
        audio_sleep.close_wake(wake_listener, wake_path)
        stop(midi_bridge)
        stop(bridge)
        stop(engine)
        stop(jack)
        if selected and not dummy:
            # Leave the output open so ALSA state saved at shutdown does
            # not restore a muted output at the next boot.
            set_output_muted(selected, False)


if __name__ == "__main__":
    main()
