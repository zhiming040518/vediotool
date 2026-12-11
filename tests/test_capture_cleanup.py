"""Capture handles must close before HDR temporary videos are cleaned up."""

import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from videotool import __main__ as cli


class CaptureCleanupTests(unittest.TestCase):
    def capture(self):
        capture = Mock()
        capture.isOpened.return_value = True
        capture.read.return_value = (True, np.zeros((4, 4, 3), dtype=np.uint8))
        return capture

    def test_extraction_closes_capture_on_processing_failures(self):
        failures = (
            ("correction", ValueError("invalid frame")),
            ("encoding", cv2.error("encode failed")),
            ("directory", OSError("permission denied")),
            ("interrupt", KeyboardInterrupt()),
        )
        for stage, error in failures:
            with self.subTest(stage=stage), contextlib.ExitStack() as stack:
                capture = self.capture()
                stack.enter_context(patch.object(cli.cv2, "VideoCapture", return_value=capture))
                stack.enter_context(patch.object(cli, "get_video_info", return_value=(1, 25.0)))
                directories = stack.enter_context(patch.object(cli.os, "makedirs"))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                corrector = None
                if stage == "correction":
                    corrector = Mock()
                    corrector.apply.side_effect = error
                elif stage == "encoding":
                    stack.enter_context(patch.object(cli.cv2, "imencode", side_effect=error))
                elif stage == "directory":
                    directories.side_effect = error
                else:
                    capture.read.side_effect = error
                with self.assertRaises(type(error)) as raised:
                    cli.extract_frames("temporary.mkv", [0], "unused", corrector=corrector)
                self.assertIs(raised.exception, error)
                capture.release.assert_called_once_with()

    def test_extraction_closes_capture_after_success(self):
        capture = self.capture()
        with patch.object(cli.cv2, "VideoCapture", return_value=capture), \
                patch.object(cli, "get_video_info", return_value=(1, 25.0)), \
                patch.object(cli.os, "makedirs"), \
                patch.object(cli, "_imwrite_safe", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.extract_frames("temporary.mkv", [0], "unused"), 1)
        capture.release.assert_called_once_with()

    def test_scanning_closes_capture_on_decode_error_and_interrupt(self):
        for error in (cv2.error("decode failed"), KeyboardInterrupt()):
            with self.subTest(error=type(error)):
                capture = self.capture()
                capture.read.side_effect = error
                with patch.object(cli.cv2, "VideoCapture", return_value=capture):
                    with self.assertRaises(type(error)) as raised:
                        cli.count_frames_by_reading("temporary.mkv")
                self.assertIs(raised.exception, error)
                capture.release.assert_called_once_with()

    def test_metadata_capture_closes_when_info_reading_fails(self):
        for error in (ValueError("invalid frame count"), KeyboardInterrupt()):
            with self.subTest(error=type(error)):
                capture = self.capture()
                with patch.object(cli.cv2, "VideoCapture", return_value=capture), \
                        patch.object(cli, "get_video_info", side_effect=error):
                    with self.assertRaises(type(error)) as raised:
                        cli.process_video("temporary.mkv", None, "unused", "frame")
                self.assertIs(raised.exception, error)
                capture.release.assert_called_once_with()

    def test_failed_open_releases_all_capture_types(self):
        operations = (
            lambda: cli.count_frames_by_reading("missing.mkv"),
            lambda: cli.extract_frames("missing.mkv", [0], "unused"),
            lambda: cli.process_video("missing.mkv", None, "unused", "frame"),
        )
        for index, operation in enumerate(operations):
            with self.subTest(operation=index):
                capture = self.capture()
                capture.isOpened.return_value = False
                with patch.object(cli.cv2, "VideoCapture", return_value=capture), \
                        contextlib.redirect_stderr(io.StringIO()):
                    if index == 0:
                        self.assertEqual(operation(), 0)
                    else:
                        with self.assertRaises(SystemExit):
                            operation()
                capture.release.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
