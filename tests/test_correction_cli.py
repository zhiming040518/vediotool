"""End-to-end coverage for optional exposure and HDR correction arguments."""

import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np


class CorrectionCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temp.name)
        height, width = 48, 64
        dark = np.zeros((height, width, 3), dtype=np.uint8)
        dark[:] = (12, 18, 24)
        dark += np.linspace(0, 24, width, dtype=np.uint8)[None, :, None]
        normal = np.zeros_like(dark)
        normal[:, :width // 3] = (80, 128, 176)
        normal[:, width // 3:2 * width // 3] = (128, 160, 96)
        normal[:, 2 * width // 3:] = (160, 112, 112)
        cls.videos = {}
        cls.decoded = {}
        for name, frame in (("dark", dark), ("normal", normal)):
            path = cls.directory / (name + " 测试.avi")
            # Prefer lossless input; use MJPG when the platform lacks FFV1.
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"FFV1"),
                                     5, (width, height))
            if not writer.isOpened():
                writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"),
                                         5, (width, height))
            if not writer.isOpened():
                cls.temp.cleanup()
                raise unittest.SkipTest("Neither FFV1 nor MJPG video encoding is available")
            for _ in range(6):
                writer.write(frame)
            writer.release()
            capture = cv2.VideoCapture(str(path))
            ok, decoded = capture.read()
            capture.release()
            if not ok:
                cls.temp.cleanup()
                raise unittest.SkipTest("The generated test video cannot be decoded")
            cls.videos[name] = path
            cls.decoded[name] = decoded

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_cli(self, *args, stdin=None):
        env = os.environ.copy()
        source = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
        env.pop("PYTHONIOENCODING", None)
        env.pop("PYTHONUTF8", None)
        return subprocess.run([sys.executable, "-m", "videotool", *map(str, args)],
                              input=stdin, capture_output=True, encoding="utf-8",
                              env=env, timeout=30)

    def extract(self, name="dark", options=(), stdin=None, interactive=False):
        output = self.directory / self.id().split(".")[-1]
        # Each subtest owns a separate output folder.
        output = output / str(len(list(output.glob("*"))) if output.exists() else 0)
        args = ["-t", "2", "-o", str(output), "-n", "pic", "--format", "png"]
        args.extend(options)
        if not interactive:
            args.append(str(self.videos[name]))
        result = self.run_cli(*args, stdin=stdin)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        files = sorted(output.glob("pic_*.png"))
        self.assertEqual(len(files), 2, result.stdout + result.stderr)
        frames = [cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
                  for path in files]
        self.assertTrue(all(frame is not None for frame in frames))
        return frames[0], result

    def test_correction_off_preserves_decoded_pixels(self):
        frame, _ = self.extract(options=("--exposure", "off", "--hdr", "off"))
        np.testing.assert_array_equal(frame, self.decoded["dark"])

    def test_omitted_correction_flags_preserve_noninteractive_output(self):
        frame, result = self.extract()
        np.testing.assert_array_equal(frame, self.decoded["dark"])
        self.assertNotIn("请输入", result.stdout)

    def test_manual_ev_can_brighten_and_darken(self):
        baseline = float(self.decoded["dark"].mean())
        for ev, direction in ((1, 1), (-1, -1)):
            with self.subTest(ev=ev):
                frame, _ = self.extract(options=("--exposure", "manual", "--ev", ev,
                                                 "--gamma", 1, "--hdr", "off"))
                self.assertGreater(direction * (float(frame.mean()) - baseline), 5)

    def test_gamma_can_brighten_and_darken(self):
        baseline = float(self.decoded["dark"].mean())
        for gamma, direction in ((2, 1), (0.5, -1)):
            with self.subTest(gamma=gamma):
                frame, _ = self.extract(options=("--gamma", gamma, "--hdr", "off"))
                self.assertGreater(direction * (float(frame.mean()) - baseline), 5)

    def test_ev_without_mode_infers_manual(self):
        frame, _ = self.extract(options=("--ev", 1, "--hdr", "off"))
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)

    def test_auto_improves_dark_exposure(self):
        frame, _ = self.extract(options=("--exposure", "auto", "--hdr", "off"))
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)
        self.assertLess(float((frame == 255).mean()), 0.05)

    def test_auto_preserves_normal_exposure_and_color_balance(self):
        frame, _ = self.extract(name="normal", options=("--exposure", "auto", "--hdr", "off"))
        before = self.decoded["normal"].astype(np.float32)
        after = frame.astype(np.float32)
        self.assertLess(float(np.abs(after - before).mean()), 15)
        before_ratios = before.mean(axis=(0, 1)) / before.mean(axis=(0, 1)).sum()
        after_ratios = after.mean(axis=(0, 1)) / after.mean(axis=(0, 1)).sum()
        np.testing.assert_allclose(after_ratios, before_ratios, atol=0.03)

    def test_zero_auto_strength_preserves_pixels(self):
        frame, _ = self.extract(options=("--exposure", "auto", "--strength", 0, "--hdr", "off"))
        np.testing.assert_array_equal(frame, self.decoded["dark"])

    def test_strength_without_mode_enables_auto(self):
        frame, _ = self.extract(options=("--strength", 1, "--hdr", "off"))
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)

    def test_multiple_videos_keep_frame_count_and_numbering_with_correction(self):
        output = self.directory / "corrected_batch"
        result = self.run_cli("-t", 2, "-o", output, "--format", "png",
                              "--exposure", "auto", "--hdr", "off",
                              self.videos["dark"], self.videos["normal"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(path.name for path in output.glob("*.png")),
                         ["frame_000001.png", "frame_000002.png",
                          "frame_000003.png", "frame_000004.png"])

    def test_invalid_correction_parameters_are_rejected_before_path_input(self):
        invalid = [
            ("--exposure", "invalid"), ("--hdr", "invalid"),
            ("--ev", "nan"), ("--ev", "inf"), ("--ev", "-inf"),
            ("--ev", "4.1"), ("--ev", "-4.1"),
            ("--gamma", "nan"), ("--gamma", "inf"), ("--gamma", "-inf"),
            ("--gamma", "0.09"), ("--gamma", "5.1"),
            ("--strength", "nan"), ("--strength", "inf"),
            ("--strength", "-0.1"), ("--strength", "1.1"),
            ("--exposure", "off", "--ev", "1"),
            ("--exposure", "off", "--gamma", "2"),
        ]
        for args in invalid:
            with self.subTest(args=args):
                result = self.run_cli("-f", 1, *args, stdin="")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("请输入", result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_interactive_can_select_auto_without_extra_parameter_questions(self):
        stdin = '"{}"\n\nauto\n'.format(self.videos["dark"])
        frame, _ = self.extract(options=("--hdr", "off"), stdin=stdin, interactive=True)
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)

    def test_interactive_can_select_manual_ev_and_gamma(self):
        stdin = '"{}"\n\nmanual\n1\n1\n'.format(self.videos["dark"])
        frame, _ = self.extract(options=("--hdr", "off"), stdin=stdin, interactive=True)
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)

    def test_interactive_preserves_explicit_modes_and_values(self):
        stdin = '"{}"\n\n'.format(self.videos["dark"])
        frame, _ = self.extract(options=("--hdr", "off", "--exposure", "manual",
                                        "--ev", 1, "--gamma", 1),
                                stdin=stdin, interactive=True)
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)

    def test_interactive_manual_only_asks_for_missing_value(self):
        stdin = '"{}"\n\n1\n'.format(self.videos["dark"])
        frame, _ = self.extract(options=("--hdr", "off", "--exposure", "manual", "--ev", 1),
                                stdin=stdin, interactive=True)
        self.assertGreater(float(frame.mean()), float(self.decoded["dark"].mean()) + 5)

    def test_interactive_blank_modes_keep_original_pixels(self):
        stdin = '"{}"\n\n\n\n'.format(self.videos["dark"])
        frame, _ = self.extract(stdin=stdin, interactive=True)
        np.testing.assert_array_equal(frame, self.decoded["dark"])

    def test_eof_during_exposure_selection_cancels_cleanly(self):
        output = self.directory / "cancelled"
        stdin = '"{}"\n\n'.format(self.videos["dark"])
        result = self.run_cli("-f", 1, "-o", output, "-n", "pic", "--hdr", "off", stdin=stdin)
        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(output.exists())

    def test_hdr_arguments_reach_preparer_and_prepared_video_is_extracted(self):
        import videotool.__main__ as cli

        @contextlib.contextmanager
        def prepared(*_args, **_kwargs):
            # Different pixels identify whether extraction uses the result.
            yield self.videos["normal"]

        executable = self.directory / "FFmpeg tools" / "ffmpeg.exe"
        for mode in ("auto", "on"):
            with self.subTest(mode=mode):
                output = self.directory / ("hdr_" + mode)
                argv = ["videotool", "-t", "1", "-o", str(output), "--format", "png",
                        "--exposure", "off", "--hdr", mode, "--ffmpeg", str(executable),
                        str(self.videos["dark"])]
                with mock.patch.object(sys, "argv", argv), \
                        mock.patch.object(cli, "prepare_video", side_effect=prepared) as prepare, \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    cli.main()
                prepare.assert_called_once_with(self.videos["dark"], mode=mode,
                                                ffmpeg_path=str(executable))
                files = list(output.glob("*.png"))
                self.assertEqual(len(files), 1)
                frame = cv2.imdecode(np.fromfile(str(files[0]), dtype=np.uint8), cv2.IMREAD_COLOR)
                np.testing.assert_array_equal(frame, self.decoded["normal"])

    def test_interactive_hdr_selection_reaches_preparer(self):
        import videotool.__main__ as cli

        @contextlib.contextmanager
        def prepared(*_args, **_kwargs):
            yield self.videos["dark"]

        output = self.directory / "interactive_hdr"
        argv = ["videotool", "-t", "1", "-o", str(output), "-n", "pic", "--exposure", "off"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(cli, "read_input", side_effect=[str(self.videos["dark"]), "", "auto"]), \
                mock.patch.object(cli, "prepare_video", side_effect=prepared) as prepare, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            cli.main()
        prepare.assert_called_once_with(self.videos["dark"], mode="auto", ffmpeg_path=None)
        self.assertEqual(len(list(output.glob("pic_*.jpg"))), 1)

    def test_hdr_preparation_failure_has_clean_nonzero_exit(self):
        import videotool.__main__ as cli

        output = self.directory / "failed_hdr"
        argv = ["videotool", "-t", "1", "-o", str(output), "--hdr", "on",
                str(self.videos["dark"])]
        error = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(cli, "prepare_video", side_effect=cli.HDRConversionError("FFmpeg failed")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(error), \
                self.assertRaises(SystemExit) as raised:
            cli.main()
        self.assertEqual(raised.exception.code, 1)
        self.assertIn("FFmpeg failed", error.getvalue())
        self.assertNotIn("Traceback", error.getvalue())
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
