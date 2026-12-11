"""Regression tests for editable input and command-line/interactive extraction."""

import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import cv2
import numpy as np

from videotool import interactive
from videotool.__main__ import interactive_mode


class InputTests(unittest.TestCase):
    def tearDown(self):
        interactive._sessions.clear()

    def test_quoted_home_path(self):
        self.assertEqual(interactive.normalize_path(' "~/含 空格" '),
                         os.path.expanduser("~/含 空格"))
        self.assertEqual(interactive.normalize_path("'unmatched"), "'unmatched")

    def test_redirected_input_uses_plain_input(self):
        with mock.patch.object(sys, "stdin", io.StringIO("a path\n")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(interactive.read_input("path: ", is_path=True), "a path")
        self.assertFalse(interactive._sessions)

    def test_eof_is_not_retried(self):
        with mock.patch.object(sys, "stdin", io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(EOFError):
                interactive.read_input("path: ", is_path=True)

    def test_real_terminal_arrow_keys_and_history(self):
        try:
            from prompt_toolkit import PromptSession
            from prompt_toolkit.input import create_pipe_input
            from prompt_toolkit.output import DummyOutput
        except ImportError:
            self.skipTest("prompt-toolkit is not installed")

        with create_pipe_input() as pipe:
            def session_factory(**kwargs):
                return PromptSession(input=pipe, output=DummyOutput(), **kwargs)

            with mock.patch("prompt_toolkit.PromptSession", side_effect=session_factory), \
                    mock.patch.object(sys.stdin, "isatty", return_value=True), \
                    mock.patch.object(sys.stdout, "isatty", return_value=True):
                def feed_and_read(keys, finish_later=False):
                    # Let the prompt finish loading its asynchronous history.
                    timer = threading.Timer(0.05, pipe.send_bytes, args=(keys,))
                    timer.start()
                    finish = None
                    if finish_later:
                        # Completion runs asynchronously after the Tab event.
                        finish = threading.Timer(0.3, pipe.send_bytes, args=(b"\r",))
                        finish.start()
                    try:
                        return interactive.read_input("path: ", is_path=True)
                    finally:
                        timer.join()
                        if finish is not None:
                            finish.join()

                # Insert after moving left, Home/Right/Delete, then End/Backspace.
                self.assertEqual(feed_and_read(b"ac\x1b[Db\x1b[H\x1b[C\x1b[3~\x1b[F\x7fZ\r"), "aZ")
                self.assertEqual(feed_and_read(b"\x1b[A\r"), "aZ")
                self.assertEqual(feed_and_read(b"\x1b[A\x1b[Bfresh\r"), "fresh")
                with tempfile.TemporaryDirectory() as directory:
                    target = Path(directory) / "测试 文件.avi"
                    target.touch()
                    prefix = (Path(directory) / "测试").as_posix()
                    self.assertEqual(feed_and_read((prefix + "\t").encode("utf-8"), finish_later=True),
                                     target.as_posix())
                with self.assertRaises(KeyboardInterrupt):
                    feed_and_read(b"\x03")
                with self.assertRaises(EOFError):
                    feed_and_read(b"\x04")

    def test_provided_output_and_prefix_skip_their_prompts(self):
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "a.avi"
            video.touch()
            with mock.patch("videotool.__main__.read_input", side_effect=[str(video), ""]) as read, \
                    contextlib.redirect_stdout(io.StringIO()):
                paths, output, name, multi = interactive_mode(output="frames", name="pic")
            self.assertEqual((paths, output, name, multi), ([video], "frames", "pic", False))
            self.assertEqual(read.call_count, 2)


class ExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temp.name)
        cls.video = cls.directory / "测试 视频.avi"
        writer = cv2.VideoWriter(str(cls.video), cv2.VideoWriter_fourcc(*"MJPG"), 5, (32, 24))
        if not writer.isOpened():
            cls.temp.cleanup()
            raise unittest.SkipTest("MJPG encoder unavailable")
        for i in range(6):
            writer.write(np.full((24, 32, 3), i * 30, dtype=np.uint8))
        writer.release()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_cli(self, *args, stdin=None):
        env = os.environ.copy()
        source = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
        # Exercise the application's stream configuration, not an env override.
        env.pop("PYTHONIOENCODING", None)
        env.pop("PYTHONUTF8", None)
        return subprocess.run([sys.executable, "-m", "videotool", *map(str, args)],
                              input=stdin, capture_output=True, encoding="utf-8", env=env,
                              timeout=30)

    def test_interval_extraction_with_unicode_path(self):
        output = self.directory / "间隔 帧"
        result = self.run_cli("-f", 2, "-o", output, self.video)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(output.glob("frame_*.jpg"))), 3)

    def test_count_extraction(self):
        output = self.directory / "count"
        result = self.run_cli("-t", 2, "-o", output, "-n", "pic", self.video)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in output.glob("*.jpg")),
                         ["pic_000001.jpg", "pic_000002.jpg"])

    def test_multiple_videos_have_distinct_filenames(self):
        output = self.directory / "multi"
        result = self.run_cli("-f", 3, "-o", output, self.video, self.video)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in output.glob("*.jpg")),
                         ["frame_000001.jpg", "frame_000002.jpg",
                          "frame_000003.jpg", "frame_000004.jpg"])

    def test_interactive_cli_preserves_options_and_supports_piped_paths(self):
        output = self.directory / "interactive"
        result = self.run_cli("-f", 2, "-o", output, "-n", "pic",
                              stdin='"{}"\n\n\n\n'.format(self.video))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(output.glob("pic_*.jpg"))), 3)
        self.assertNotIn("请输入输出路径", result.stdout)
        self.assertNotIn("请输入输出文件名前缀", result.stdout)

    def test_invalid_interval_is_rejected_before_input(self):
        result = self.run_cli("-f", 0, stdin="")
        self.assertEqual(result.returncode, 2)
        self.assertIn("positive integer", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_interactive_eof_cancels_without_traceback(self):
        result = self.run_cli("-f", 1, stdin="")
        self.assertEqual(result.returncode, 130)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
