"""Commands for the person at the Pi: create the first admin, or reset a password.

deploy/server.sh runs them. The passwords are asked here, so they never appear in a command
line, an environment variable or a log.
"""

import argparse
import getpass
import os
import sys
from collections.abc import Callable, Sequence

import psycopg

from home_control_room.mqtt import SettingsError
from home_control_room.server import accounts
from home_control_room.server.database import connection_options
from home_control_room.server.errors import Refused
from home_control_room.server.passwords import MAX_LENGTH, MIN_LENGTH, Passwords


def _ask(question: str, check: Callable[[str], str | None], problem: str) -> str:
    """Ask until the answer is allowed."""
    while True:
        answer = check(input(question).strip())
        if answer is not None:
            return answer
        print(problem)


def _display_name(text: str) -> str | None:
    is_valid = 1 <= len(text) <= accounts.MAX_DISPLAY_NAME and accounts.is_readable(text)
    return text if is_valid else None


def _ask_password(question: str) -> str:
    while True:
        password = getpass.getpass(f"{question} ({MIN_LENGTH} to {MAX_LENGTH} characters): ")
        if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
            print(f"The password needs {MIN_LENGTH} to {MAX_LENGTH} characters.")
        elif getpass.getpass("Again: ") != password:
            print("The two passwords are different.")
        else:
            return password


def _hash(password: str) -> str:
    with Passwords().slot() as hasher:
        return hasher.hash(password)


def create_admin(connection: psycopg.Connection) -> None:
    if accounts.has_active_admin(connection):
        raise Refused(
            "conflict",
            "There is already an active admin, who can add users in the web app. "
            "For a forgotten password, use: deploy/server.sh reset-password USERNAME",
        )
    username = _ask(
        "User name: ",
        accounts.normal_username,
        "Use 3 to 32 characters: a to z, 0 to 9, dot, dash or underscore.",
    )
    display_name = _ask("Name to show: ", _display_name, "Use 1 to 60 normal characters.")
    password_hash = _hash(_ask_password("Password"))
    user = accounts.create_first_admin(
        connection, username=username, display_name=display_name, password_hash=password_hash
    )
    print(f"Created the admin {user.username}.")


def reset_password(connection: psycopg.Connection, username: str) -> None:
    user = accounts.find(connection, accounts.normal_username(username) or "")
    if user is None:
        raise Refused("not_found", "There is no such user.")
    if not user.active:
        raise Refused("conflict", "This user is inactive. An admin can change that in the web app.")
    password_hash = _hash(_ask_password(f"Temporary password for {user.username}"))
    accounts.set_temporary_password(connection, None, user.id, password_hash)
    print("The password is changed and all sessions are ended.")
    print("After the next login, the web app asks for a new password.")


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage users on the command line.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create-admin")
    commands.add_parser("reset-password").add_argument("username")
    options = parser.parse_args(arguments)
    if not sys.stdin.isatty():
        print("Error: run this in a terminal, because it asks for a password.", file=sys.stderr)
        return 1
    try:
        with psycopg.connect(**connection_options(os.environ)) as connection:
            if options.command == "create-admin":
                create_admin(connection)
            else:
                reset_password(connection, options.username)
    except (Refused, SettingsError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except psycopg.Error as error:
        # The full text could contain what was typed.
        print(f"Error: database problem ({type(error).__name__})", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Nothing was changed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
