#!/usr/bin/env python3
"""Measure SFZ loudness and peak headroom through sfizz."""

import argparse
import array
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile


SAMPLE_RATE = 48000
PERIOD_SIZE = 512
VOICES = 64
PHRASE_END_MS = 14000
BRIGHTNESS_KNEE_HZ = 1600.0
BRIGHTNESS_SLOPE_DB_PER_HZ = 0.007
BRIGHTNESS_LIMIT_DB = 8.0
VOICINGS = (
    (36, 48, 55, 60, 64, 67, 72),
    (29, 41, 48, 57, 60, 65, 69),
    (31, 43, 50, 55, 59, 62, 67),
    (33, 45, 52, 57, 60, 64, 69),
)


def calibration_phrase():
    events = []
    windows = {"reference": (0, 7000), "single": (7000, 10000), 80: (10000, 14000)}

    def play(start, notes, velocity, hold):
        for note in notes:
            events.append((start, bytes((0x90, note, velocity))))
            events.append((start + hold, bytes((0x80, note, 0))))

    def pedal(start, value):
        events.append((start, bytes((0xB0, 64, value))))

    for index, root in enumerate(range(36, 85, 12)):
        play(250 + 1250 * index, (root, root + 4, root + 7), 80, 700)
    for index, note in enumerate((21, 33, 45, 57, 69, 81, 93, 105, 108)):
        play(7000 + 300 * index, (note,), 127, 250)

    start = 10000
    play(start + 250, VOICINGS[0], 80, 750)
    pedal(start + 750, 127)
    for offset, notes in enumerate(VOICINGS):
        play(start + 1000 + 550 * offset, notes, 80, 380)
    pedal(start + 3200, 0)

    # sfizz_render uses the last playable event to determine the render length.
    pedal(PHRASE_END_MS, 0)
    return sorted(events, key=lambda event: event[0]), windows


def midi_delta(value):
    digits = [value & 127]
    value >>= 7
    while value:
        digits.append(128 | (value & 127))
        value >>= 7
    return bytes(reversed(digits))


def write_midi(path, events):
    # At 120 BPM, 500 ticks per quarter note gives one tick per millisecond.
    track = bytearray(b"\x00\xff\x51\x03\x07\xa1\x20")
    previous = 0
    for timestamp, message in events:
        track.extend(midi_delta(timestamp - previous) + message)
        previous = timestamp
    track.extend(b"\x00\xff\x2f\x00")
    with open(path, "wb") as file:
        file.write(b"MThd" + struct.pack(">IHHH", 6, 0, 1, 500))
        file.write(b"MTrk" + struct.pack(">I", len(track)) + track)


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def read_wav(path):
    try:
        with open(path, "rb") as file:
            data = file.read()
    except OSError as error:
        fail(f"Cannot read WAV file {path}: {error}")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        fail(f"Not a WAV file: {path}")
    position = 12
    rate = None
    channels = None
    bits = None
    samples = None
    while position + 8 <= len(data):
        chunk = data[position : position + 4]
        size = struct.unpack("<I", data[position + 4 : position + 8])[0]
        body = data[position + 8 : position + 8 + size]
        if chunk == b"fmt " and len(body) >= 16:
            channels = struct.unpack("<H", body[2:4])[0]
            rate = struct.unpack("<I", body[4:8])[0]
            bits = struct.unpack("<H", body[14:16])[0]
        elif chunk == b"data":
            samples = body
            break
        position += 8 + size + (size & 1)
    if bits != 16 or not samples:
        fail("Expected a 16-bit WAV recording.")
    if not rate:
        fail("Cannot determine the WAV sample rate.")
    values = array.array("h")
    values.frombytes(samples[: len(samples) // 2 * 2])
    if sys.byteorder == "big":
        values.byteswap()
    if not values:
        fail("The recording is empty.")
    if channels and channels > 1:
        return rate, [values[index::channels] for index in range(channels)]
    return rate, [values]


def sample_peak(channels):
    return max(max(max(channel), -min(channel)) for channel in channels)


def peak_db(peak):
    return 20 * math.log10(peak / 32768.0) if peak else -math.inf


def true_peak(channels):
    """Estimate intersample peaks with 4x windowed-sinc interpolation."""
    radius = 16

    def sinc(value):
        return math.sin(math.pi * value) / (math.pi * value) if value else 1.0

    kernels = []
    for phase in (0.25, 0.5, 0.75):
        distances = [phase - tap for tap in range(-radius, radius + 1)]
        weights = [sinc(distance) * sinc(distance / radius) for distance in distances]
        total = sum(weights)
        kernels.append([weight / total for weight in weights])
    gain_bound = max(sum(map(abs, kernel)) for kernel in kernels)
    peak = sample_peak(channels)
    for channel in channels:
        padded = array.array("h", [0]) * radius + channel + array.array("h", [0]) * radius
        for start in range(0, len(channel), 128):
            stop = min(start + 128, len(channel))
            block = padded[start : stop + 2 * radius]
            # If the maximum possible interpolation is below the known peak, skip this block.
            if max(max(block), -min(block)) * gain_bound <= peak:
                continue
            for index in range(stop - start):
                taps = block[index : index + 2 * radius + 1]
                for kernel in kernels:
                    peak = max(peak, abs(sum(sample * weight for sample, weight in zip(taps, kernel))))
    return peak_db(peak)


def k_weighting(rate):
    # ITU-R BS.1770 K-weighting: a high shelf followed by a high-pass.
    gain = 3.999843853973347
    q = 0.7071752369554196
    frequency = 1681.974450955533
    k = math.tan(math.pi * frequency / rate)
    vh = 10 ** (gain / 20.0)
    vb = vh ** 0.4996667741545416
    a0 = 1.0 + k / q + k * k
    shelf_b = [
        (vh + vb * k / q + k * k) / a0,
        2.0 * (k * k - vh) / a0,
        (vh - vb * k / q + k * k) / a0,
    ]
    shelf_a = [
        1.0,
        2.0 * (k * k - 1.0) / a0,
        (1.0 - k / q + k * k) / a0,
    ]
    q = 0.5003270373253953
    frequency = 38.13547087613982
    k = math.tan(math.pi * frequency / rate)
    a0 = 1.0 + k / q + k * k
    highpass_b = [1.0 / a0, -2.0 / a0, 1.0 / a0]
    highpass_a = [
        1.0,
        2.0 * (k * k - 1.0) / a0,
        (1.0 - k / q + k * k) / a0,
    ]
    return (shelf_b, shelf_a), (highpass_b, highpass_a)


def apply_biquad(values, coefficients):
    b, a = coefficients
    b0, b1, b2 = b
    _, a1, a2 = a
    x1 = x2 = y1 = y2 = 0.0
    output = array.array("d")
    append = output.append
    for value in values:
        y = b0 * value + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, value
        y2, y1 = y1, y
        append(y)
    return output


def integrated_loudness(rate, channels):
    if len(channels) < 2:
        fail("Expected a stereo WAV recording from sfizz.")

    shelf, highpass = k_weighting(rate)
    weighted = []
    for channel in channels[:2]:
        values = [value / 32768.0 for value in channel]
        values = apply_biquad(values, shelf)
        values = apply_biquad(values, highpass)
        weighted.append(values)

    block = int(0.4 * rate)
    step = int(0.1 * rate)
    if len(weighted[0]) < block:
        return -math.inf
    powers = []
    for start in range(0, len(weighted[0]) - block + 1, step):
        power = 0.0
        for channel in weighted:
            segment = channel[start : start + block]
            power += sum(value * value for value in segment) / block
        powers.append(power)

    def loudness(value):
        return -0.691 + 10 * math.log10(value) if value > 0 else -math.inf

    gated = [power for power in powers if loudness(power) > -70.0]
    if not gated:
        return -math.inf
    relative = loudness(sum(gated) / len(gated)) - 10.0
    gated = [power for power in gated if loudness(power) > relative]
    if not gated:
        return -math.inf
    return loudness(sum(gated) / len(gated))


def spectral_centroid(path, start_ms, end_ms):
    """Average spectral centroid of a rendered section."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        fail("The spectral centroid needs ffmpeg, which isn’t installed.")
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats",
             "-ss", f"{start_ms / 1000:.3f}", "-t", f"{(end_ms - start_ms) / 1000:.3f}",
             "-i", path, "-af", "aspectralstats=measure=centroid,ametadata=mode=print",
             "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        fail("The spectral centroid couldn’t be measured. "
             "Check that ffmpeg supports the aspectralstats filter.")
    values = [float(value) for value in
              re.findall(r"aspectralstats\.\d+\.centroid=([0-9.]+)", result.stdout)]
    values = [value for value in values if value > 0]
    if not values:
        fail("The spectral centroid couldn’t be measured from the calibration chords.")
    return sum(values) / len(values)


def brightness_trim(centroid):
    """Estimate how much louder a bright timbre sounds than its loudness level."""
    return min(BRIGHTNESS_LIMIT_DB,
               max(0.0, (centroid - BRIGHTNESS_KNEE_HZ) * BRIGHTNESS_SLOPE_DB_PER_HZ))


def report(args, wav_path, windows):
    rate, channels = read_wav(wav_path)
    if rate != SAMPLE_RATE:
        fail(f"Expected a {SAMPLE_RATE} Hz recording. Got {rate} Hz.")

    def section(name):
        start, end = windows[name]
        first = start * rate // 1000
        last = end * rate // 1000
        if len(channels[0]) < last:
            fail(f"The recording was too short to measure {name}.")
        return [channel[first:last] for channel in channels]

    single = section("single")
    reference = section("reference")
    chord = section(80)
    single_peak = peak_db(sample_peak(single))
    loudness = integrated_loudness(rate, reference)
    if not math.isfinite(single_peak) or not math.isfinite(loudness):
        fail("The single-note or reference phrase was silent. Check the sample paths and default controls.")

    peak_gain = round(args.target_peak - single_peak, 1)
    loudness_gain = round(args.target_lufs - loudness, 1)
    # The calibration phrase never runs through the live limiter, so every
    # measured peak, including the full-velocity single note, must stay inside
    # the headroom budget below its ceiling.
    true_peaks = {"reference": true_peak(reference), "single": true_peak(single),
                  "chord": true_peak(chord)}
    headroom_ceiling = args.limiter_threshold - args.peak_headroom
    headroom_gain = math.floor(2 * (headroom_ceiling - max(true_peaks.values()))) / 2

    reference_clipped = sample_peak(reference) >= 32767
    chord_clipped = sample_peak(chord) >= 32767
    single_clipped = sample_peak(single) >= 32767
    calibration_peak_clipped = single_clipped if args.peak_safe else chord_clipped
    if reference_clipped or (calibration_peak_clipped and not args.allow_limiting):
        fail("The 16-bit calibration recording hit full scale, so peak headroom can’t be measured. "
             "The sound’s samples are already at full scale.")

    if args.allow_limiting:
        mode, limit, candidate = "loudness", None, "loudness"
    elif args.peak_safe:
        mode, limit = "peak-safe", peak_gain
        candidate = "single-peak" if peak_gain <= loudness_gain else "loudness"
    else:
        mode, limit = "headroom", headroom_gain
        candidate = "peak-headroom" if headroom_gain <= loudness_gain else "loudness"
    gain = loudness_gain if limit is None else min(limit, loudness_gain)
    # Bright timbres read louder than their K-weighted level, so take a
    # deterministic trim from the calibration chords' spectral centroid.
    centroid = spectral_centroid(wav_path, *windows[80])
    trim = round(brightness_trim(centroid), 1)
    base = gain
    if trim:
        gain = round(gain - trim, 1)
        candidate = "brightness"
    capped_by = candidate if args.min_gain <= gain <= args.max_gain else "slider"
    gain = max(args.min_gain, min(args.max_gain, gain))
    peak_after_gain = single_peak + gain
    # The limiter sees the whole phrase, so report the loudest true peak against
    # its ceiling rather than the single-note sample peak.
    limiter_reduction = max(0.0, max(true_peaks.values()) + gain - args.limiter_threshold)
    print(f"path={args.sfz}")
    print(f"mode={mode}")
    print(f"capped_by={capped_by}")
    print(f"peak_dbfs={single_peak:.2f}")
    print(f"loudness_lufs={loudness:.2f}")
    print(f"target_peak_dbfs={args.target_peak:.2f}")
    print(f"target_lufs={args.target_lufs:.2f}")
    print(f"peak_gain_db={peak_gain:g}")
    print(f"loudness_gain_db={loudness_gain:g}")
    print(f"headroom_gain_db={headroom_gain:g}")
    print(f"spectral_centroid_hz={centroid:.2f}")
    print(f"brightness_trim_db={trim:g}")
    print(f"base_gain_db={base:g}")
    print(f"gain_db={gain:g}")
    print(f"peak_after_gain_dbfs={peak_after_gain:.2f}")
    print(f"limiter_reduction_db={limiter_reduction:.1f}")
    print(f"limiter_threshold_dbtp={args.limiter_threshold:.2f}")
    print(f"peak_headroom_db={args.peak_headroom:.2f}")
    print(f"headroom_ceiling_dbtp={headroom_ceiling:.2f}")
    for name, peak in true_peaks.items():
        print(f"{name}_true_peak_dbtp={peak:.2f}")
        print(f"{name}_peak_after_gain_dbtp={peak + gain:.2f}")
        print(f"{name}_overshoot_db={max(0.0, peak + gain - headroom_ceiling):.2f}")
    if single_clipped or chord_clipped:
        print("note=The raw 16-bit recording hit full scale. Peak overshoot may be underestimated.")


def render_phrase(renderer, sfz_path, work, events, wav_path):
    midi_path = os.path.join(work, "phrase.mid")
    write_midi(midi_path, events)
    try:
        result = subprocess.run(
            [renderer, "--sfz", sfz_path, "--midi", midi_path, "--wav", wav_path,
             "--samplerate", str(SAMPLE_RATE), "--blocksize", str(PERIOD_SIZE),
             "--polyphony", str(VOICES), "--quality", "2", "--use-eot"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=True,
        )
    except OSError as error:
        fail(f"Could not run {renderer}: {error}. Use --sfizz-render to give its executable path.")
    except subprocess.CalledProcessError as error:
        fail(f"sfizz_render failed with exit code {error.returncode}.\n{error.stdout.strip()}")
    if not os.path.isfile(wav_path):
        fail("sfizz_render did not create a recording:\n" + result.stdout)


def main():
    project = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    libraries = os.path.abspath(os.environ.get(
        "PIANOBOX_LIBRARIES", os.path.join(project, "libraries")))
    parser = argparse.ArgumentParser(
        prog="suggest-gain", description=__doc__, allow_abbrev=False,
        epilog="Peak-safe and loudness-only modes default to -22 LUFS unless --target-lufs is specified.",
    )
    parser.add_argument("sfz",
                        help="SFZ path relative to the sample library root, or an absolute path inside it")
    parser.add_argument("--sfizz-render", default="sfizz_render",
                        help="local renderer executable (default: sfizz_render on PATH)")
    parser.add_argument("--target-peak", "--target", type=float,
                        help="use peak-safe mode with this single-note ceiling in dBFS")
    parser.add_argument("--target-lufs", type=float, help="loudness target (default: -17 in headroom mode)")
    parser.add_argument("--limiter-threshold", type=float, default=-1.0,
                        help="limiter ceiling in dBTP (default: -1.0)")
    parser.add_argument("--peak-headroom", type=float, default=1.0,
                        help="headroom kept below the ceiling for every measured peak (default: 1.0 dB)")
    parser.add_argument("--allow-limiting", action="store_true",
                        help="use the loudness match alone")
    parser.add_argument("--min-gain", type=float, default=-20.0)
    parser.add_argument("--max-gain", type=float, default=20.0)
    args = parser.parse_args()

    prefix = os.path.join(libraries, "") if os.path.isabs(args.sfz) else "libraries/"
    args.sfz = args.sfz.removeprefix(prefix)
    if os.path.isabs(args.sfz) or ".." in args.sfz.split(os.sep):
        fail(f"Use an SFZ path inside {libraries}: {args.sfz}")

    args.peak_safe = args.target_peak is not None
    if args.target_peak is None:
        args.target_peak = -2.0
    if args.target_lufs is None:
        args.target_lufs = -22.0 if args.peak_safe or args.allow_limiting else -17.0
    numbers = (args.target_peak, args.target_lufs, args.limiter_threshold, args.peak_headroom,
               args.min_gain, args.max_gain)
    if not all(math.isfinite(value) for value in numbers):
        parser.error("calibration values must be finite")
    if args.peak_headroom < 0 or args.min_gain > args.max_gain:
        parser.error("expected nonnegative peak headroom and an ordered gain range")

    sfz_path = os.path.abspath(os.path.join(libraries, args.sfz))
    if not os.path.isfile(sfz_path):
        fail(f"Missing SFZ file: {sfz_path}")

    events, windows = calibration_phrase()
    with tempfile.TemporaryDirectory(prefix="pianobox-suggest-gain.") as work:
        wav_path = os.path.join(work, "phrase.wav")
        render_phrase(args.sfizz_render, sfz_path, work, events, wav_path)
        report(args, wav_path, windows)


if __name__ == "__main__":
    main()
