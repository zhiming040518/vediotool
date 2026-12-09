"""Editable terminal prompts with a plain-input fallback for pipes and IDEs."""

import os
import sys


_sessions = {}
_missing_dependency_reported = False


def normalize_path(value):
    """Accept pasted/dragged paths with matching quotes and a home shortcut."""
    value = str(value).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return os.path.expanduser(value)


def read_input(prompt, is_path=False):
    """Read an editable line in a terminal, or use input for redirected input.

    Path prompts share their own in-memory history. No paths are saved to disk.
    EOF and keyboard interrupts propagate to the caller without retrying.
    """
    global _missing_dependency_reported
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return input(prompt)

    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import PathCompleter
        from prompt_toolkit.document import Document
        from prompt_toolkit.history import InMemoryHistory
    except ImportError:
        if not _missing_dependency_reported:
            print(
                "提示: 安装 prompt-toolkit 后可使用方向键编辑、历史记录及 Tab 路径补全。",
                file=sys.stderr,
            )
            _missing_dependency_reported = True
        return input(prompt)

    if is_path not in _sessions:
        completer = None
        if is_path:
            class QuotedPathCompleter(PathCompleter):
                """Complete paths pasted with a leading Explorer quote."""

                def get_completions(self, document, complete_event):
                    before = document.text_before_cursor
                    if before.startswith(('"', "'")):
                        document = Document(before[1:], cursor_position=len(before) - 1)
                    yield from super().get_completions(document, complete_event)

            completer = QuotedPathCompleter(expanduser=True)
        _sessions[is_path] = PromptSession(
            history=InMemoryHistory(),
            completer=completer,
            complete_while_typing=False,
            enable_history_search=False,
        )
    return _sessions[is_path].prompt(prompt)
