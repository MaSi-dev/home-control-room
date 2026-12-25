"""Search all files in the Git history of this branch for private data.

This repository is public, and what was once pushed stays public. So the scan covers every
version of every file, all file names, and all commit messages. It prints where a problem is,
but not the private text itself.

It only knows typical patterns. It cannot recognise, for example, a Bluetooth address without
separators, an unusual password, or a private detail in a sentence or a picture.

Usage: python tests/privacy/scan.py [COMMIT]
"""

import re
import subprocess
import sys

RULES = {
    "Bluetooth or network address": r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[:_-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])",
    "sensor name": r"GVH\d{4}_\w+|Govee_\w+",
    "email address": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}",
    "private network address": r"(?<![\d.])(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?!\d|\.\d)",
    "home folder": r"/(?:Users|home)/[A-Za-z][\w.-]*",
    "key or token": r"-----BEGIN [A-Z ]*PRIVATE KEY|gh[pousr]_\w{30,}|github_pat_\w{20,}|sk-[\w-]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[\w-]{10,}",
    "password": r"(?i:(?:password|passwd|secret|token|api_?key)[\"']?\s*[:=]\s*[\"'][^\s\"'{}$][^\"'\n{}$]{5,}[\"'])"
    r"|(?m:^\s*[A-Z_]*(?:PASSWORD|SECRET|TOKEN|API_KEY)\s*[:=]\s*[^\s\"'/$#{(<|][^\s]{5,}$)",
    # Examples and tests use the years from 2029 to 2039.
    "real reading": r"[\"'](?:time|measured_at)[\"']\s*:\s*[\"'](?!2029|203\d)\d{4}-\d\d-\d\d",
}

# Invented on purpose. Addresses that start with 00:00:5E:00:53 are reserved for examples.
ALLOWED = {
    "Bluetooth or network address": r"00[:_-]00[:_-]5[Ee][:_-]00[:_-]53[:_-][0-9A-Fa-f]{2}",
    "sensor name": r"GVH5075_(?:AB12(?:_X)?|CD34|EF56|0000|9999|9F9F)",
    "email address": r"noreply@(?:anthropic|github)\.com|[\w.+-]+@(?:[\w-]+\.)*(?:example|invalid)"
    r"|(?:systemd-)?[\w-]+@govee-collector\.(?:conf|service|socket)|git@github\.com",
    "home folder": r"/home/(?:tester|node|app)",
    # Passwords in tests and examples must contain one of these words.
    "password": r"(?is).*(?:invented|example|wrong|too_short).*",
}

FORBIDDEN_FILES = re.compile(
    r"(?:^|/)(?:config\.local\.|\.env(?!\.example$)|secrets/|data/|captures/)"
    r"|\.(?:pem|key|p12|jsonl|log|db|sqlite3|dump|jpe?g|heic|mp4)$",
    re.IGNORECASE,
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


def file_versions(commit: str) -> list[tuple[str, str]]:
    """Return the ID and one path of every different file content in the history."""
    listed = git("rev-list", "--objects", commit).decode().splitlines()
    objects = [line.partition(" ")[::2] for line in listed]
    kinds = git("cat-file", "--batch-check", data="\n".join(i for i, _ in objects).encode())
    lines = kinds.decode().splitlines()
    return [item for item, line in zip(objects, lines, strict=True) if line.split()[1] == "blob"]


def paths_ever_used(commit: str) -> set[str]:
    """Return all paths. The list above has only one of them for files with equal content."""
    listed = git("log", "-m", "--root", "--no-renames", "--name-only", "--format=", "-z", commit)
    return {path.strip("\n") for path in listed.decode("utf-8", "replace").split("\0")} - {""}


def scan(commit: str) -> tuple[set[str], str]:
    """Return the problems and a summary."""
    problems = set()
    paths = paths_ever_used(commit)
    for path in paths:
        if FORBIDDEN_FILES.search(path):
            problems.add(f"{path}: this kind of file must not be in Git")
        for _, kind in problems_in(path):
            problems.add(f"a file name that starts with {path[:3]!r}: {kind}")
    versions = file_versions(commit)
    for identifier, path in versions:
        text = git("cat-file", "blob", identifier).decode("utf-8", "replace")
        shown = "(private file name)" if problems_in(path) else path
        problems |= {f"{shown}:{n}: {kind} ({identifier[:10]})" for n, kind in problems_in(text)}
    commits = git("rev-list", commit).decode().split()
    for one in commits:
        message = git("log", "-1", "--format=%B", one).decode()
        problems |= {f"message of commit {one[:10]}: {kind}" for _, kind in problems_in(message)}
        for email in git("log", "-1", "--format=%ae%n%ce", one).decode().split():
            if email != "noreply@github.com" and not email.endswith("@users.noreply.github.com"):
                problems.add(f"author of commit {one[:10]}: real email address")
    summary = f"{len(versions)} file versions, {len(paths)} paths, {len(commits)} commits"
    return problems, summary


def main() -> int:
    problems, summary = scan(sys.argv[1] if len(sys.argv) > 1 else "HEAD")
    print("\n".join(sorted(problems)) or "No private data found.")
    print(f"Checked {summary}.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
