"""Numerical and edge-case regression coverage for exposure correction."""

import unittest

import numpy as np

from videotool.exposure import ExposureCorrector


class ExposureTests(unittest.TestCase):
    def gray(self, level, shape=(12, 16, 3)):
        return np.full(shape, level, dtype=np.uint8)

    def test_default_is_exact_identity_and_does_not_alias_input(self):
        frame = np.arange(256, dtype=np.uint8).reshape(16, 16, 1).repeat(3, axis=2)
        before = frame.copy()
        result = ExposureCorrector().apply(frame)
        np.testing.assert_array_equal(result, before)
        self.assertEqual(result.dtype, np.uint8)
        self.assertEqual(result.shape, frame.shape)
        self.assertFalse(np.shares_memory(result, frame))
        np.testing.assert_array_equal(frame, before)

    def test_manual_ev_uses_linear_light_not_encoded_multiplication(self):
        # sRGB code 64 is linear 0.05127: +1 EV encodes to code 90.
        frame = self.gray(64)
        brighter = ExposureCorrector("manual", ev=1).apply(frame)
        darker = ExposureCorrector("manual", ev=-1).apply(frame)
        self.assertEqual(int(brighter[0, 0, 0]), 90)
        self.assertEqual(int(darker[0, 0, 0]), 44)
        np.testing.assert_array_equal(frame, self.gray(64))

    def test_gamma_above_one_brightens_and_below_one_darkens(self):
        frame = self.gray(64)
        self.assertEqual(int(ExposureCorrector("manual", gamma=2).apply(frame)[0, 0, 0]), 128)
        self.assertEqual(int(ExposureCorrector("manual", gamma=0.5).apply(frame)[0, 0, 0]), 16)

    def test_explicit_parameters_apply_in_off_mode(self):
        frame = self.gray(64)
        np.testing.assert_array_equal(ExposureCorrector("off", ev=1, gamma=1.2).apply(frame),
                                      ExposureCorrector("manual", ev=1, gamma=1.2).apply(frame))

    def test_auto_moves_dark_and_bright_frames_toward_midgray(self):
        for level in (24, 48, 220, 240):
            with self.subTest(level=level):
                result = ExposureCorrector("auto").apply(self.gray(level))
                corrected = int(result[0, 0, 0])
                self.assertLess(abs(corrected - 118), abs(level - 118))
                if level < 118:
                    self.assertGreater(corrected, level)
                else:
                    self.assertLess(corrected, level)

    def test_normal_neutral_exposures_are_unchanged(self):
        for level in (110, 118, 128, 135):
            with self.subTest(level=level):
                frame = self.gray(level)
                np.testing.assert_array_equal(ExposureCorrector("auto").apply(frame), frame)

    def test_solid_extremes_and_near_black_noise_are_stable(self):
        for level in (0, 1, 2, 3, 4, 251, 252, 253, 254, 255):
            with self.subTest(level=level):
                frame = self.gray(level)
                np.testing.assert_array_equal(ExposureCorrector("auto").apply(frame), frame)
        noise = np.random.default_rng(9).integers(0, 5, size=(30, 30, 3), dtype=np.uint8)
        np.testing.assert_array_equal(ExposureCorrector("auto").apply(noise), noise)

    def test_strength_zero_and_manual_ev_overlay(self):
        frame = self.gray(30)
        np.testing.assert_array_equal(ExposureCorrector("auto", ev=0.7, gamma=1.3, strength=0).apply(frame),
                                      ExposureCorrector("manual", ev=0.7, gamma=1.3).apply(frame))
        automatic = ExposureCorrector("auto").apply(frame)
        stronger = ExposureCorrector("auto", ev=1).apply(frame)
        weaker = ExposureCorrector("auto", strength=0.5).apply(frame)
        self.assertLess(int(frame[0, 0, 0]), int(weaker[0, 0, 0]))
        self.assertLess(int(weaker[0, 0, 0]), int(automatic[0, 0, 0]))
        self.assertLess(int(automatic[0, 0, 0]), int(stronger[0, 0, 0]))

    def test_clipped_extremes_do_not_drive_the_estimate(self):
        reference = ExposureCorrector("auto").apply(self.gray(35))[0, 0]
        frame = np.concatenate((self.gray(0), self.gray(35), self.gray(255)), axis=1)
        result = ExposureCorrector("auto").apply(frame)
        np.testing.assert_array_equal(result[0, 16], reference)
        self.assertEqual(int(result[0, 0, 0]), 0)
        self.assertEqual(int(result[0, -1, 0]), 255)

    def test_auto_gain_is_limited_to_two_stops(self):
        for level in (6, 20, 248):
            frame = self.gray(level)
            automatic = ExposureCorrector("auto").apply(frame)
            manual_min = ExposureCorrector("manual", ev=-2).apply(frame)
            manual_max = ExposureCorrector("manual", ev=2).apply(frame)
            self.assertTrue(np.all(automatic >= manual_min))
            self.assertTrue(np.all(automatic <= manual_max))

    def test_monotonic_mapping_preserves_order_and_neutral_channels(self):
        frame = np.arange(256, dtype=np.uint8).reshape(16, 16, 1).repeat(3, axis=2)
        for mode in ("manual", "auto"):
            result = ExposureCorrector(mode, ev=0.5, gamma=1.2).apply(frame)
            self.assertTrue(np.all(np.diff(result[..., 0].ravel().astype(int)) >= 0))
            np.testing.assert_array_equal(result[..., 0], result[..., 1])
            np.testing.assert_array_equal(result[..., 1], result[..., 2])

    def test_linear_colour_ratios_preserved_without_clipping(self):
        frame = np.array([[[30, 50, 80]]], dtype=np.uint8)
        result = ExposureCorrector("manual", ev=1).apply(frame)[0, 0] / 255.0
        original = frame[0, 0] / 255.0
        decode = lambda values: np.where(values <= 0.04045, values / 12.92,
                                         ((values + 0.055) / 1.055) ** 2.4)
        # Allow quantization error from encoding three 8-bit channels.
        np.testing.assert_allclose(decode(result) / decode(original), 2.0, rtol=0.025)

    def test_noncontiguous_input_and_repeated_calls_are_supported(self):
        frame = np.arange(18 * 14 * 3, dtype=np.uint8).reshape(18, 14, 3)[::2, ::-1]
        before = frame.copy()
        corrector = ExposureCorrector("auto", ev=-0.2, gamma=1.1)
        first = corrector.apply(frame)
        corrector.apply(self.gray(250))
        np.testing.assert_array_equal(first, corrector.apply(frame))
        np.testing.assert_array_equal(frame, before)
        self.assertEqual(first.shape, frame.shape)

    def test_invalid_parameters_rejected_even_when_disabled(self):
        cases = ({"mode": "unknown"}, {"ev": -4.01}, {"ev": 4.01},
                 {"gamma": 0}, {"gamma": 5.01}, {"strength": -0.01}, {"strength": 1.01})
        for options in cases:
            with self.subTest(options=options), self.assertRaises(ValueError):
                ExposureCorrector(**options)
        for name in ("ev", "gamma", "strength"):
            for value in (float("nan"), float("inf"), -float("inf"), None, "invalid"):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    ExposureCorrector(**{name: value})

    def test_parameter_boundaries_and_extreme_luts_are_finite(self):
        frame = np.arange(256, dtype=np.uint8).reshape(16, 16, 1).repeat(3, axis=2)
        for ev, gamma in ((-4, 0.1), (4, 5)):
            result = ExposureCorrector("auto", ev=ev, gamma=gamma).apply(frame)
            self.assertEqual(result.dtype, np.uint8)
            self.assertEqual(result.shape, frame.shape)
            self.assertEqual(int(result.min()), 0)
            self.assertTrue(np.all(np.diff(result[..., 0].ravel().astype(int)) >= 0))
            if ev > 0:
                self.assertEqual(int(result.max()), 255)

    def test_invalid_frames_rejected_without_modification(self):
        for frame in (None, [], np.zeros((0, 4, 3), np.uint8), np.zeros((4, 0, 3), np.uint8),
                      np.zeros((4, 4), np.uint8), np.zeros((4, 4, 4), np.uint8),
                      np.zeros((4, 4, 3), np.float32), np.zeros((4, 4, 3), np.uint16)):
            with self.subTest(frame_type=type(frame)), self.assertRaises(ValueError):
                ExposureCorrector("auto").apply(frame)


if __name__ == "__main__":
    unittest.main()
