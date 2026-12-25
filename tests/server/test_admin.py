import os
import pty
import select
import signal
import subprocess
import sys

import psycopg
import pytest

from home_control_room.server import accounts

PASSWORD = "invented admin word"


@pytest.fixture
def run(owner, database_url, tmp_path):
    """Run a command in a real terminal. Return its exit code and everything it showed."""
    info = psycopg.conninfo.conninfo_to_dict(database_url)
    (tmp_path / "password").write_text(str(info.get("password", "unused")), encoding="utf-8")
    environment = {
        **os.environ,
        "PGHOST": info["host"],
        "PGPORT": str(info.get("port", 5432)),
        "PGDATABASE": info["dbname"],
        "PGUSER": info["user"],
        "HCR_DB_PASSWORD_FILE": str(tmp_path / "password"),
    }

    def start(*arguments, answers=(), terminal=True):
        command = [sys.executable, "-m", "home_control_room.server.admin", *arguments]
        if not terminal:
            done = subprocess.run(  # noqa: S603
                command, env=environment, input="\n".join(answers), capture_output=True, text=True
            )
            return done.returncode, done.stdout + done.stderr
        ours, theirs = pty.openpty()

        def use_terminal():
            os.login_tty(theirs)
            # Ctrl+C is ignored if the tests themselves run in the background of a shell.
            signal.signal(signal.SIGINT, signal.SIG_DFL)

        process = subprocess.Popen(  # noqa: S603
            command, env=environment, preexec_fn=use_terminal
        )  # fmt: skip
        os.close(theirs)
        shown = b""
        answers = list(answers)
        asked = 0
        while True:
            ready, _, _ = select.select([ours], [], [], 20)
            assert ready, shown
            try:
                data = os.read(ours, 4096)
            except OSError:  # Linux: the program ended
                break
            if not data:  # macOS
                break
            shown += data
            if shown[asked:].rstrip(b" ").endswith(b":") and answers:
                asked = len(shown)
                os.write(ours, answers.pop(0).encode() + b"\n")
        os.close(ours)
        return process.wait(10), shown.decode()

    return start


def test_create_the_first_admin(run, owner, passwords):
    code, shown = run(
        "create-admin",
        answers=["Al ex", "ALEX", "", " Alex ", "short", PASSWORD, "different", PASSWORD, PASSWORD],
    )
    assert code == 0, shown
    assert "Created the admin alex." in shown
    assert PASSWORD not in shown
    user = accounts.find(owner, "alex")
    assert (user.display_name, user.role, user.active) == ("Alex", "admin", True)
    assert user.must_change_password is False
    with passwords.slot() as hasher:
        assert hasher.verify(PASSWORD, user.password_hash)
    assert owner.execute("SELECT actor_id, action, target, details FROM audit_log").fetchall() == [
        (None, "user.created", "user:1", {"username": "alex", "role": "admin"})
    ]

    code, shown = run("create-admin")
    assert code == 1
    assert "already an active admin" in shown
    assert "reset-password" in shown


def test_an_inactive_admin_does_not_count(run, add_user):
    add_user("robin", "admin", active=False)
    code, shown = run("create-admin", answers=["robin", "Robin", PASSWORD, PASSWORD])
    assert code == 1
    assert "already taken" in shown
    code, shown = run("create-admin", answers=["alex", "Alex", PASSWORD, PASSWORD])
    assert code == 0, shown


def test_reset_a_password(run, add_user, owner):
    user = add_user("alex", "admin")
    owner.execute("INSERT INTO sessions (token_hash, user_id) VALUES (sha256('x'), %s)", [user.id])
    code, shown = run("reset-password", "Alex", answers=[PASSWORD, PASSWORD])
    assert code == 0, shown
    assert PASSWORD not in shown
    after = accounts.find(owner, "alex")
    assert after.must_change_password
    assert after.password_hash != user.password_hash
    assert owner.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
    assert owner.execute(
        "SELECT actor_id, action, target FROM audit_log ORDER BY id DESC LIMIT 1"
    ).fetchone() == (None, "password.reset", "user:1")


def test_refused_resets(run, add_user):
    add_user("robin", active=False)
    for name, reason in (("nobody", "no such user"), ("robin", "inactive"), ("a b", "no such")):
        code, shown = run("reset-password", name)
        assert code == 1
        assert reason in shown


def test_passwords_come_only_from_a_terminal(run, owner):
    code, shown = run("create-admin", answers=["alex", "Alex", PASSWORD, PASSWORD], terminal=False)
    assert code == 1
    assert "terminal" in shown
    assert run("create-admin", "--password", PASSWORD)[0] == 2
    assert owner.execute("SELECT count(*) FROM users").fetchone() == (0,)


def test_stop_in_the_middle(run, owner):
    code, shown = run("create-admin", answers=["alex", "\x03"])
    assert code == 1
    assert "Nothing was changed" in shown
    assert "Traceback" not in shown
    assert owner.execute("SELECT count(*) FROM users").fetchone() == (0,)
