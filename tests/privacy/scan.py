"""Search all files in the Git history of this branch for private data.

This repository is public, and what was once pushed stays public. So the scan covers every
version of every file, and all commit messages. It prints where a problem is, but not the
private text itself.

Usage: python tests/privacy/scan.py
"""

import re
import subprocess
import sys

RULES = {
    "Bluetooth or network address": r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:_-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])",
    "sensor name": r"GVH\d{4}_\w+|Govee_\w+",
    "email address": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}",
    "private network address": r"(?<![\d.])(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])",
    "home folder": r"/(?:Users|home)/[A-Za-z][\w.-]*",
    "key or token": r"-----BEGIN [A-Z ]*PRIVATE KEY|gh[pousr]_\w{30,}|github_pat_\w{20,}|sk-[\w-]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[\w-]{10,}",
}

# Invented on purpose. Addresses that start with 00:00:5E:00:53 are reserved for examples.
ALLOWED = {
    "Bluetooth or network address": r"00[:_-]00[:_-]5[Ee][:_-]00[:_-]53[:_-][0-9A-Fa-f]{2}",
    "sensor name": r"GVH5075_(?:AB12(?:_X)?|CD34|EF56|0000|9999|9F9F)",
    "email address": r"noreply@(?:anthropic|github)\.com|[\w.+-]+@(?:[\w-]+\.)*(?:example|invalid)"
    r"|(?:systemd-)?[\w-]+@govee-collector\.(?:conf|service|socket)|git@github\.com",
    "home folder": r"/home/(?:tester|node|app)",
}

FORBIDDEN_FILES = re.compile(
    r"(?:^|/)(?:config\.local\.|\.env(?!\.example$)|secrets/|data/|captures/)"
    r"|\.(?:pem|key|p12|jsonl|log|db|sqlite3|dump|jpe?g|heic|mp4)$"
)


def git(*arguments: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *arguments], input=data, capture_output=True, check=True).stdout  # noqa: S603, S607


def problems_in(text: str) -> list[tuple[int, str]]:
    """Return the line number and the kind of each problem."""
    found = []
    for kind, pattern in RULES.items():
        for match in re.finditer(pattern, text):
            if not re.fullmatch(ALLOWED.get(kind, r"(?!)"), match.group()):
                found.append((text.count("\n", 0, match.start()) + 1, kind))
    return found


def file_versions() -> list[tuple[str, str]]:
    """Return the ID and path of every file version in the history."""
    listed = git("rev-list", "--objects", "HEAD").decode().splitlines()
    objects = [line.partition(" ")[::2] for line in listed]
    kinds = git("cat-file", "--batch-check", data="\n".join(i for i, _ in objects).encode())
    lines = kinds.decode().splitlines()
    return [item for item, line in zip(objects, lines, strict=True) if line.split()[1] == "blob"]


def main() -> int:
    problems = []
    versions = file_versions()
    for identifier, path in versions:
        if FORBIDDEN_FILES.search(path):
            problems.append(f"{path}: this kind of file must not be in Git ({identifier[:10]})")
        text = git("cat-file", "blob", identifier).decode("utf-8", "replace")
        problems += [f"{path}:{n}: {kind} ({identifier[:10]})" for n, kind in problems_in(text)]
    commits = git("rev-list", "HEAD").decode().split()
    for commit in commits:
        message = git("log", "-1", "--format=%B", commit).decode()
        problems += [f"message of commit {commit[:10]}: {kind}" for _, kind in problems_in(message)]
        for email in git("log", "-1", "--format=%ae%n%ce", commit).decode().split():
            if not email.endswith("noreply.github.com") and email != "noreply@github.com":
                problems.append(f"author of commit {commit[:10]}: real email address")

    print("\n".join(sorted(set(problems))) or "No private data found.")
    print(f"Checked {len(versions)} file versions and {len(commits)} commits.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
