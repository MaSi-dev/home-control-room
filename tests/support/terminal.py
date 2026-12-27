"""Run a command in a real terminal and type answers when it asks.

Programs read passwords directly from the terminal and throw away what was typed too early. So
this waits for each question, which must end with a colon, and after which the program waits.

Usage: python terminal.py ANSWER... -- COMMAND...
"""

import os
import pty
import select
import signal
import subprocess
import sys

TIMEOUT = 60  # seconds without any output
PAUSE = 0.2  # seconds; a line that ends with a colon can arrive before its end of line


def run_in_terminal(command, answers, **options):
    """Return the exit code and everything that the terminal showed."""
    ours, theirs = pty.openpty()

    def use_terminal():
        os.login_tty(theirs)
        # Ctrl+C is ignored if the tests themselves run in the background of a shell.
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    process = subprocess.Popen(command, preexec_fn=use_terminal, **options)  # noqa: S603
    os.close(theirs)
    shown = b""
    answers = list(answers)
    asked = 0
    try:
        while select.select([ours], [], [], TIMEOUT)[0]:
            try:
                data = os.read(ours, 4096)
            except OSError:  # Linux: the program ended
                break
            if not data:  # macOS
                break
            shown += data
            is_question = shown[asked:].rstrip(b" ").endswith(b":")
            if is_question and answers and not select.select([ours], [], [], PAUSE)[0]:
                asked = len(shown)
                os.write(ours, answers.pop(0).encode() + b"\n")
        return process.wait(TIMEOUT), shown.decode()
    finally:
        os.close(ours)
        process.kill()
        process.wait()


if __name__ == "__main__":
    end = sys.argv.index("--")
    code, shown = run_in_terminal(sys.argv[end + 1 :], sys.argv[1:end])
    print(shown)
    sys.exit(code)
