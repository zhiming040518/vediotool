"""HDR policy regressions and optional real FFmpeg colour/timing checks.

Set VIDEOTOOL_TEST_FFMPEG to a local ffmpeg executable to run integration tests
when FFmpeg/ffprobe are not on PATH. No downloads occur during tests.
"""

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from videotool import hdr


def hdr_stream(transfer="smpte2084", **updates):
    stream = {"color_transfer": transfer, "color_primaries": "bt2020",
              "color_space": "bt2020nc", "color_range": "tv"}
    stream.update(updates)
    return stream


class HDRPolicyTests(unittest.TestCase):
    def test_off_needs_no_tools_and_keeps_original_path(self):
        path = Path("original.mp4")
        with mock.patch.object(hdr, "_tools", side_effect=AssertionError("unexpected tools")):
            with hdr.prepare_video(path) as prepared:
                self.assertIs(prepared, path)

    def test_missing_tools_raise_actionable_error(self):
        with mock.patch.object(hdr.shutil, "which", return_value=None):
            for mode in ("auto", "on"):
                with self.subTest(mode=mode), self.assertRaisesRegex(hdr.HDRConversionError, "FFmpeg"):
                    with hdr.prepare_video("video.mp4", mode):
                        self.fail("should not yield")

    def test_invalid_mode_is_rejected(self):
        with self.assertRaises(hdr.HDRConversionError):
            with hdr.prepare_video("video.mp4", "incorrect"):
                pass

    def test_auto_passes_sdr_through_but_on_does_not_guess(self):
        for stream in ({}, {"color_transfer": "bt709"}):
            with mock.patch.object(hdr, "_tools", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(hdr, "_probe", return_value=stream), \
                    mock.patch.object(hdr, "_run") as run, \
                    contextlib.redirect_stdout(io.StringIO()):
                with hdr.prepare_video("video.mp4", "auto") as path:
                    self.assertEqual(path, "video.mp4")
                run.assert_not_called()
                with self.assertRaisesRegex(hdr.HDRConversionError, "不能猜测"):
                    with hdr.prepare_video("video.mp4", "on"):
                        pass

    def test_hdr_with_missing_colour_metadata_is_not_guessed(self):
        for update in ({"color_primaries": "unknown"}, {"color_space": "unknown"},
                       {"color_range": "unknown"}):
            with self.subTest(update=update), \
                    mock.patch.object(hdr, "_tools", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(hdr, "_probe", return_value=hdr_stream(**update)):
                with self.assertRaises(hdr.HDRConversionError):
                    with hdr.prepare_video("video.mp4", "auto"):
                        pass

    def test_conversion_command_and_temporary_file_cleanup(self):
        def convert(command, action, timeout=None):
            Path(command[-1]).write_bytes(b"intermediate")
            return ""

        with mock.patch.object(hdr, "_tools", return_value=("ffmpeg", "ffprobe")), \
                mock.patch.object(hdr, "_probe", return_value=hdr_stream()), \
                mock.patch.object(hdr, "_run", side_effect=convert) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            with hdr.prepare_video("video with spaces;literal.mp4", "on") as path:
                self.assertTrue(Path(path).exists())
                command = run.call_args.args[0]
                graph = command[command.index("-vf") + 1]
                self.assertIn("t=linear", graph)
                self.assertIn("format=gbrpf32le", graph)
                self.assertIn("tonemap=tonemap=mobius", graph)
                self.assertIn("zscale=t=709:m=709", graph)
                self.assertEqual(command[command.index("-fps_mode") + 1], "passthrough")
                self.assertIn("ffv1", command)
                self.assertNotIn("-r", command)
            self.assertFalse(Path(path).exists())

    def test_conversion_failure_and_body_failure_cleanup(self):
        paths = []

        def failing(command, action, timeout=None):
            paths.append(Path(command[-1]))
            paths[-1].write_bytes(b"partial")
            raise hdr.HDRConversionError("failed")

        with mock.patch.object(hdr, "_tools", return_value=("ffmpeg", "ffprobe")), \
                mock.patch.object(hdr, "_probe", return_value=hdr_stream()), \
                mock.patch.object(hdr, "_run", side_effect=failing), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(hdr.HDRConversionError):
                with hdr.prepare_video("video.mp4", "on"):
                    pass
        self.assertFalse(paths[0].parent.exists())

    def test_probe_failure_and_malformed_result_are_friendly(self):
        with mock.patch.object(hdr, "_run", return_value="{}"):
            with self.assertRaises(hdr.HDRConversionError):
                hdr._probe("video.mp4", "ffprobe")

    def test_downstream_failure_still_cleans_temporary_file(self):
        def convert(command, action, timeout=None):
            Path(command[-1]).write_bytes(b"intermediate")
            return ""

        with mock.patch.object(hdr, "_tools", return_value=("ffmpeg", "ffprobe")), \
                mock.patch.object(hdr, "_probe", return_value=hdr_stream()), \
                mock.patch.object(hdr, "_run", side_effect=convert), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "extraction failed"):
                with hdr.prepare_video("video.mp4", "on") as prepared:
                    raise ValueError("extraction failed")
        self.assertFalse(Path(prepared).parent.exists())
        with mock.patch.object(hdr.subprocess, "run", side_effect=OSError("cannot run")):
            with self.assertRaisesRegex(hdr.HDRConversionError, "读取HDR元数据"):
                hdr._probe("video.mp4", "ffprobe")

    def test_mastering_metadata_controls_peak(self):
        stream = hdr_stream(side_data_list=[{"max_luminance": "10000000/10000"}])
        self.assertEqual(hdr._peak(stream), 10)
        self.assertEqual(hdr._peak(hdr_stream()), 100)
        self.assertEqual(hdr._peak(hdr_stream("arib-std-b67")), 10)

    def test_explicit_ffmpeg_resolves_sibling_ffprobe(self):
        with tempfile.TemporaryDirectory() as directory:
            suffix = ".exe" if os.name == "nt" else ""
            ffmpeg = Path(directory) / ("ffmpeg" + suffix)
            ffprobe = Path(directory) / ("ffprobe" + suffix)
            ffmpeg.touch()
            ffprobe.touch()
            with mock.patch.object(hdr.shutil, "which", return_value=None):
                self.assertEqual(hdr._tools(str(ffmpeg)),
                                 (str(ffmpeg.resolve()), str(ffprobe.resolve())))


class RealHDRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        executable = os.environ.get("VIDEOTOOL_TEST_FFMPEG") or shutil.which("ffmpeg")
        if not executable:
            raise unittest.SkipTest("FFmpeg not installed; set VIDEOTOOL_TEST_FFMPEG for real HDR checks")
        cls.ffmpeg, cls.ffprobe = hdr._tools(executable)

    def test_pq_and_hlg_recover_known_sdr_colours_and_keep_frames(self):
        for transfer in ("smpte2084", "arib-std-b67"):
            with self.subTest(transfer=transfer), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                # Known linear BT.709 values, including 400-nit highlight and
                # an in-range colour patch. These are physically encoded to HDR
                # first, so checking recovered SDR values tests the inverse EOTF.
                values = [0.0, 0.02, 0.18, 0.5, 1.0, 4.0]
                planes = np.tile(np.repeat(np.array(values, dtype="float32"), 16), (32, 1))
                planes = np.pad(planes, ((0, 0), (0, 16)))
                red, green, blue = (planes.copy() for _ in range(3))
                red[:, -16:], green[:, -16:], blue[:, -16:] = 0.12, 0.06, 0.02
                frame = np.stack((green, blue, red)).astype("<f4").tobytes()
                raw = root / "linear.rgb"
                raw.write_bytes(frame * 5)
                video = root / "encoded hdr.mkv"
                encode_filter = (
                    "zscale=pin=709:tin=linear:min=0:rin=full:p=2020:"
                    "t={}:m=2020_ncl:r=limited:npl=100,format=yuv444p10le"
                ).format(transfer)
                command = [self.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "rawvideo",
                           "-pixel_format", "gbrpf32le", "-video_size", "112x32", "-framerate", "5",
                           "-i", str(raw), "-vf", encode_filter, "-c:v", "ffv1", "-level", "3",
                           "-color_trc", transfer, "-color_primaries", "bt2020",
                           "-colorspace", "bt2020nc", "-color_range", "tv", str(video)]
                subprocess.run(command, check=True, capture_output=True)
                original = video.read_bytes()
                with contextlib.redirect_stdout(io.StringIO()):
                    with hdr.prepare_video(video, "auto", self.ffmpeg) as prepared:
                        stream = hdr._probe(prepared, self.ffprobe)
                        self.assertEqual(stream["color_transfer"], "bt709")
                        self.assertEqual(stream["color_primaries"], "bt709")
                        self.assertEqual(stream["color_space"], "bt709")
                        cap = cv2.VideoCapture(prepared)
                        self.assertTrue(cap.isOpened())
                        self.assertAlmostEqual(cap.get(cv2.CAP_PROP_FPS), 5, places=2)
                        frames = []
                        while True:
                            ok, image = cap.read()
                            if not ok:
                                break
                            frames.append(image)
                        cap.release()
                        self.assertEqual(len(frames), 5)
                        image = frames[0]
                        self.assertEqual(image.shape, (32, 112, 3))
                        gray = float(image[:, 32:48].mean())
                        # zimg converts display-referred BT.709 using the
                        # BT.1886 inverse EOTF (gamma 2.4), rather than camera OETF.
                        # See upstream gamma.cpp/select_transfer_function.
                        expected = 0.18 ** (1 / 2.4) * 255
                        self.assertAlmostEqual(gray, expected, delta=5)
                        colour = image[:, -12:-4].mean(axis=(0, 1))
                        expected_colour = np.array([0.02, 0.06, 0.12]) ** (1 / 2.4) * 255
                        np.testing.assert_allclose(colour, expected_colour, atol=6)
                        self.assertGreater(image[:, 80:96].mean(), image[:, 64:80].mean())
                self.assertEqual(video.read_bytes(), original)
                self.assertFalse(Path(prepared).exists())


if __name__ == "__main__":
    unittest.main()
