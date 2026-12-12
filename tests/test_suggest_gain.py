"""Checks for the calibration phrase and gain calculation behind Suggest."""

import array
import contextlib
import io
import subprocess
import types
import unittest
from unittest import mock

from runtime import suggest_gain


def note_ons(events, start, end):
    return [message for timestamp, message in events
            if start <= timestamp < end and message[0] == 0x90]


class CalibrationPhraseTest(unittest.TestCase):
    def test_phrase_is_short_and_windows_fit_inside_it(self):
        events, windows = suggest_gain.calibration_phrase()
        self.assertLessEqual(suggest_gain.PHRASE_END_MS, 15000)
        self.assertEqual(max(timestamp for timestamp, _ in events),
                         suggest_gain.PHRASE_END_MS)
        self.assertEqual([timestamp for timestamp, _ in events],
                         sorted(timestamp for timestamp, _ in events))
        self.assertEqual(set(windows), {"reference", "single", 80})
        ordered = [windows["reference"], windows["single"], windows[80]]
        for (_, end), (next_start, _) in zip(ordered, ordered[1:]):
            self.assertLessEqual(end, next_start)
        self.assertLessEqual(ordered[-1][1], suggest_gain.PHRASE_END_MS)

    def test_phrase_only_plays_measured_material(self):
        events, windows = suggest_gain.calibration_phrase()
        reference = note_ons(events, *windows["reference"])
        self.assertEqual(len(reference), 15)
        self.assertEqual({message[2] for message in reference}, {80})
        single = note_ons(events, *windows["single"])
        self.assertEqual(len(single), 9)
        self.assertEqual({message[2] for message in single}, {127})
        chord = note_ons(events, *windows[80])
        self.assertEqual(len(chord), 35)
        self.assertEqual({message[2] for message in chord}, {80})


def make_args(**overrides):
    values = {
        "sfz": "tone.sfz",
        "target_peak": -2.0,
        "target_lufs": -17.0,
        "limiter_threshold": -1.0,
        "peak_headroom": 1.0,
        "allow_limiting": False,
        "peak_safe": False,
        "min_gain": -20.0,
        "max_gain": 20.0,
    }
    values.update(overrides)
    return types.SimpleNamespace(**values)


class ReportTest(unittest.TestCase):
    def run_report(self, loudness=-20.0, peaks=None, reference_sample=8192,
                   single_sample=16384, centroid=1000.0, **arg_overrides):
        _, windows = suggest_gain.calibration_phrase()
        samples = array.array("h", [0]) * (suggest_gain.PHRASE_END_MS * 48)
        samples[48000] = reference_sample
        samples[384000] = single_sample
        peaks = peaks or {}
        with mock.patch.object(suggest_gain, "read_wav",
                               return_value=(48000, [samples, samples])), \
                mock.patch.object(suggest_gain, "integrated_loudness",
                                  return_value=loudness), \
                mock.patch.object(suggest_gain, "spectral_centroid",
                                  return_value=centroid), \
                mock.patch.object(
                    suggest_gain, "true_peak",
                    side_effect=lambda channels: peaks.get(len(channels[0]), -12.0)):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(io.StringIO()):
                suggest_gain.report(make_args(**arg_overrides), "unused.wav", windows)
        return output.getvalue()

    def test_headroom_gain_reserves_a_db_below_the_limiter_ceiling(self):
        output = self.run_report(peaks={336000: -6.0, 144000: -9.0, 192000: -3.0})
        lines = output.splitlines()
        self.assertIn("mode=headroom", lines)
        self.assertIn("headroom_ceiling_dbtp=-2.00", lines)
        self.assertIn("headroom_gain_db=1", lines)
        self.assertIn("gain_db=1", lines)
        self.assertIn("capped_by=peak-headroom", lines)

    def test_headroom_gain_includes_the_velocity_127_single_note(self):
        output = self.run_report(loudness=-24.0,
                                 peaks={336000: -12.0, 144000: -0.5, 192000: -12.0})
        lines = output.splitlines()
        self.assertIn("loudness_gain_db=7", lines)
        self.assertIn("headroom_gain_db=-1.5", lines)
        self.assertIn("gain_db=-1.5", lines)
        self.assertIn("capped_by=peak-headroom", lines)

    def test_headroom_gain_is_limited_by_loudness_match(self):
        output = self.run_report(loudness=-23.0, peaks={336000: -12.0, 192000: -12.0})
        lines = output.splitlines()
        self.assertIn("gain_db=6", lines)
        self.assertIn("capped_by=loudness", lines)

    def test_gain_is_clamped_to_the_slider_range(self):
        output = self.run_report(loudness=-40.0,
                                 peaks={336000: -30.0, 144000: -30.0, 192000: -30.0})
        lines = output.splitlines()
        self.assertIn("gain_db=20", lines)
        self.assertIn("capped_by=slider", lines)

    def test_peak_safe_mode_uses_the_single_note_peak(self):
        output = self.run_report(peaks={336000: -6.0, 192000: -3.0},
                                 peak_safe=True, target_lufs=-22.0)
        lines = output.splitlines()
        self.assertIn("mode=peak-safe", lines)
        self.assertIn("gain_db=-2", lines)

    def test_bright_sound_is_trimmed_below_the_peak_cap(self):
        output = self.run_report(loudness=-33.4, centroid=2764.2,
                                 peaks={336000: -17.12, 144000: -23.2, 192000: -13.35})
        lines = output.splitlines()
        self.assertIn("base_gain_db=11", lines)
        self.assertIn("spectral_centroid_hz=2764.20", lines)
        self.assertIn("brightness_trim_db=8", lines)
        self.assertIn("gain_db=3", lines)
        self.assertIn("capped_by=brightness", lines)

    def test_brightness_trim_leaves_warm_sounds_alone(self):
        output = self.run_report(loudness=-26.0, centroid=1500.0,
                                 peaks={336000: -11.0, 144000: -11.0, 192000: -11.0})
        lines = output.splitlines()
        self.assertIn("brightness_trim_db=0", lines)
        self.assertIn("gain_db=9", lines)
        self.assertIn("capped_by=peak-headroom", lines)

    def test_brightness_trim_is_capped(self):
        output = self.run_report(centroid=5000.0,
                                 peaks={336000: -6.0, 144000: -9.0, 192000: -3.0})
        self.assertIn("brightness_trim_db=8", output.splitlines())

    def test_clipped_reference_fails(self):
        with self.assertRaises(SystemExit):
            self.run_report(reference_sample=32767,
                            peaks={336000: -6.0, 192000: -3.0})

    def test_silent_phrase_fails(self):
        with self.assertRaises(SystemExit):
            self.run_report(reference_sample=0, single_sample=0,
                            peaks={336000: -6.0, 192000: -3.0})


class BrightnessTest(unittest.TestCase):
    def test_trim_curve(self):
        self.assertEqual(suggest_gain.brightness_trim(1000.0), 0.0)
        self.assertEqual(suggest_gain.brightness_trim(1600.0), 0.0)
        self.assertAlmostEqual(suggest_gain.brightness_trim(2000.0), 2.8)
        self.assertEqual(suggest_gain.brightness_trim(4000.0), 8.0)


class CentroidTest(unittest.TestCase):
    def measure(self, *, error=None, result=None):
        patched = ({"side_effect": error} if error is not None
                   else {"return_value": result})
        with mock.patch.object(suggest_gain.shutil, "which", return_value="/usr/bin/ffmpeg"), \
                mock.patch.object(suggest_gain.subprocess, "run", **patched):
            with contextlib.redirect_stderr(io.StringIO()):
                return suggest_gain.spectral_centroid("unused.wav", 0, 1000)

    def test_missing_ffmpeg_fails(self):
        with mock.patch.object(suggest_gain.shutil, "which", return_value=None), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                suggest_gain.spectral_centroid("unused.wav", 0, 1000)

    def test_renderer_failure_fails(self):
        error = subprocess.CalledProcessError(1, "ffmpeg", output="no filter")
        with self.assertRaises(SystemExit):
            self.measure(error=error)

    def test_empty_measurement_fails(self):
        with self.assertRaises(SystemExit):
            self.measure(result=subprocess.CompletedProcess([], 0, stdout=""))

    def test_averages_frames(self):
        result = subprocess.CompletedProcess([], 0, stdout=(
            "[x] lavfi.aspectralstats.1.centroid=1000\n"
            "[x] lavfi.aspectralstats.1.centroid=2000\n"))
        self.assertEqual(self.measure(result=result), 1500.0)


if __name__ == "__main__":
    unittest.main()
