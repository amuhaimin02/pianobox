"""Idle audio sleep: activity checks and MIDI wake listeners."""

import os
import re
import select
import shutil
import socket
import subprocess

AMIDI_DEVICE = re.compile(r"^(?:IO|I)\s+(\S+)\s+")


def parse_devices(text):
    """Return the hardware input devices from an ``amidi -l`` listing."""
    devices = []
    for line in text.splitlines():
        match = AMIDI_DEVICE.match(line)
        if match and match.group(1) not in devices:
            devices.append(match.group(1))
    return devices


def list_devices():
    executable = shutil.which("amidi")
    if not executable:
        return []
    try:
        result = subprocess.run([executable, "-l"], capture_output=True, text=True,
                                timeout=2, env=os.environ | {"LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_devices(result.stdout) if result.returncode == 0 else []


def start(devices=None):
    """Spawn one blocking reader per hardware MIDI input.

    ``amidi -d`` ignores clock and active-sensing bytes, so a controller that
    keeps sending either cannot keep the box awake.
    """
    executable = shutil.which("amidi")
    if not executable:
        return []
    devices = list_devices() if devices is None else devices
    stdbuf = shutil.which("stdbuf")
    listeners = []
    for device in devices:
        command = ([stdbuf, "-oL"] if stdbuf else []) + [executable, "-d", "-p", device]
        try:
            listeners.append(subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                env=os.environ | {"LC_ALL": "C"}))
        except OSError:
            continue
    return listeners


def stop(listeners):
    for process in listeners:
        if process.poll() is None:
            process.terminate()
    for process in listeners:
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        if process.stdout is not None:
            process.stdout.close()
    listeners.clear()


def open_wake(path):
    """Create the socket the Hub uses to request audio."""
    path.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(path))
        os.chmod(path, 0o660)
        listener.listen(4)
        listener.setblocking(False)
    except OSError:
        listener.close()
        path.unlink(missing_ok=True)
        raise
    return listener


def close_wake(listener, path):
    if listener is not None:
        try:
            listener.close()
        except OSError:
            pass
    path.unlink(missing_ok=True)


def status_active(observed, last_notes=None, last_pedals=None):
    """Return ``(active, notes, pedals)`` from an engine status reply.

    The counters catch notes that start and end between polls; ``held`` covers
    a sustained key. Track, recording, metronome, and sound-switch activity also
    count. An unreadable status is treated as active so a transition cannot
    accidentally sleep.
    """
    if not isinstance(observed, dict):
        return True, last_notes, last_pedals
    if "note_count" not in observed and "pedal_count" not in observed and "held" not in observed:
        # An engine from before the activity counters existed must not sleep.
        return True, last_notes, last_pedals
    notes = observed.get("note_count")
    pedals = observed.get("pedal_count")
    changed = ((last_notes is not None and notes != last_notes)
               or (last_pedals is not None and pedals != last_pedals))
    track = observed.get("track") if isinstance(observed.get("track"), dict) else {}
    playback = (observed.get("recording_playback")
                if isinstance(observed.get("recording_playback"), dict) else {})
    recorder = observed.get("recorder") if isinstance(observed.get("recorder"), dict) else {}
    active = bool(
        changed or observed.get("held") or observed.get("busy") or observed.get("waiting")
        or observed.get("metronome") or track.get("playing") or playback.get("playing")
        or recorder.get("state") not in (None, "idle"))
    return active, notes, pedals


def wait_for_wake(listener, listeners, running, probe_bluetooth, timeout=1.0):
    """Block until the Hub, a MIDI device, or Bluetooth audio wants audio.

    ``probe_bluetooth`` is called at most once per ``timeout`` and should be
    cheap; the caller throttles the actual BlueALSA query.
    """
    while running():
        for process in list(listeners):
            if process.poll() is not None:
                if process.stdout is not None:
                    process.stdout.close()
                listeners.remove(process)
        streams = {process.stdout: process for process in listeners
                   if process.stdout is not None}
        watch = [listener] if listener is not None else []
        try:
            ready, _, _ = select.select([*watch, *streams], [], [], timeout)
        except (OSError, ValueError):
            return None
        if listener is not None and listener in ready:
            try:
                connection, _ = listener.accept()
                connection.close()
            except OSError:
                pass
            return "hub"
        for stream in ready:
            try:
                data = stream.read(64)
            except (OSError, ValueError):
                data = b""
            if data:
                return "midi"
            process = streams.get(stream)
            if process is not None:
                if process.poll() is None:
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                stream.close()
                listeners.remove(process)
        if probe_bluetooth():
            return "bluetooth"
    return None
