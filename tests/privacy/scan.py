"""Search all files in the Git history of this branch for private data.

This repository is public, and what was once pushed stays public. So the scan covers every
version of every file, all file names, all commit messages, and the names of branches and tags that
are given to it. It prints where a problem is, but not the private text itself.

It only knows typical patterns. It cannot recognise, for example, a Bluetooth address without
separators, an unusual password, or a private detail in a sentence or a picture.

Usage: python tests/privacy/scan.py [COMMIT [NAME_OF_BRANCH_OR_TAG...]]
"""

import re
import subprocess
import sys
from collections.abc import Sequence

RULES = {
    "Bluetooth or network address": r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[:_-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])",
    "sensor name": r"(?i:GVH\d{4}_\w+|Govee[_]H\d\w+)|Govee_\w+",
    "email address": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}",
    "private network address": r"(?<![\d.])(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?!\d|\.\d)",
    "home folder": r"/(?:Users|home)/[A-Za-z][\w.-]*",
    "key or token": r"-----BEGIN [A-Z ]*PRIVATE KEY|gh[pousr]_\w{30,}|github_pat_\w{20,}|sk-[\w-]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[\w-]{10,}",
    "password": r"(?i:(?:password|passwd|secret|token|api_?key)[\"']?\s*[:=]\s*[\"'][^\s\"'{}$][^\"'\n{}$]{5,}[\"'])"
    # Without quotes, as in .env. A comment can follow.
    r"|(?m:^\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY)\s*[:=]\s*[^\s\"'/$#{(<|][^\s]{5,}(?=\s*$|\s+#))",
    # Examples and tests use the years from 2029 to 2039.
    "real reading": r"[\"'](?:time|measured_at)[\"']\s*:\s*[\"'](?!2029|203\d)\d{4}-\d\d-\d\d",
}

# Without quotes and in any case, as in YAML. In source code, this would be the name of a type.
UNQUOTED_PASSWORD = r"(?m:^\s*(?:-\s+)?(?i:[\w-]*(?:password|passwd|secret|token|api[_-]?key)):[ \t]+[^\s\"'/$#{\[(<|&*!][^\s,;(){}\[\]]{5,}(?=\s*$|\s+#))"
SOURCE_CODE = (".py", ".ts", ".tsx", ".js")

# YAML also allows spaces and brackets in a text without quotes, quotes around the key, the value in
# the next lines, and all of this inside of {...} and [...]. In prose, this would find too much.
YAML = (".yaml", ".yml")
PASSWORD_IN_YAML = re.compile(
    r"""
    (?: ^[ \t]* (?:-[ \t]+)* | [{\[,][ \t]* ) ["']?     # the start of a line, a list or a group
    [\w.-]* (?:password|passwd|passphrase|secret|token|api[_-]?key)
    (?: ["']? [ \t]* : (?=\s) | (?-i:(?<=[A-Z]) = ) )      # KEY=value only with capital letters
    [ \t]* (?:[!&]\S*[ \t]+)*                           # a type or a name of the value
    (?: [|>][+-]?\d? [ \t]* (?:\#.*)? \n\s+             # a text in the next lines
      | (?:\#.*)? \n[ \t]+ (?!["']?[\w.-]+["']?[ \t]*:(?:\s|$) | -[ \t]) )?
    (?! \s | \$(?-i:[({A-Z_]) | /[\w.-]+/ | [{\[|>*#] | ["'][^"'\n]{0,5}["'] )
    (?: (?![ \t]\#) [^\n] ){6,}
    """,
    re.VERBOSE | re.MULTILINE | re.IGNORECASE,
)

# Invented on purpose. Addresses that start with 00:00:5E:00:53 are reserved for examples.
ALLOWED = {
    "Bluetooth or network address": r"00[:_-]00[:_-]5[Ee][:_-]00[:_-]53[:_-][0-9A-Fa-f]{2}",
    "sensor name": r"(?i:GVH5075_(?:AB12(?:_X)?|CD34|EF56|0000|9999|9F9F))",
    "email address": r"noreply@(?:anthropic|github)\.com|[\w.+-]+@(?:[\w-]+\.)*(?:example|invalid)"
    r"|(?:systemd-)?[\w-]+@govee-collector\.(?:conf|service|socket)|git@github\.com",
    # The invented home network of tests/deploy/test_https.sh.
    "private network address": r"192\.168\.77\.\d{1,3}",
    "home folder": r"/home/(?:tester|node|app)",
    # Passwords in tests and examples must contain one of these words.
    "password": r"(?is).*(?:invented|example|wrong|too_short).*",
}

FORBIDDEN_FILES = re.compile(
    r"(?:^|/)(?:config\.local\.|\.env(?!\.example$)|secrets/|data/|captures/)"
    r"|\.(?:pem|key|p12|jsonl|log|db|sqlite3|dump|tar\.gz|tgz|jpe?g|heic|mp4)$",
    re.IGNORECASE,
)


def git(*arguments: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *arguments], input=data, capture_output=True, check=True).stdout  # noqa: S603, S607


def problems_in(text: str, path: str = "") -> list[tuple[int, str]]:
    """Return the line number and the kind of each problem. `path` is the file with this text."""
    rules = list(RULES.items())
    if path.endswith(YAML):
        rules.append(("password", PASSWORD_IN_YAML))
    elif not path.endswith(SOURCE_CODE):
        rules.append(("password", UNQUOTED_PASSWORD))
    found = []
    for kind, pattern in rules:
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


def is_private(path: str) -> bool:
    return bool(FORBIDDEN_FILES.search(path) or problems_in(path))


def hidden(name: str) -> str:
    """Describe a name that may be private, so that its owner can find it."""
    return f"name with {len(name)} characters that starts with {name[:3]!r}"


def scan(commit: str, names: Sequence[str] = ()) -> tuple[set[str], str]:
    """Return the problems and a summary. `names` are the branches and tags to push."""
    problems = {
        f"branch or tag, {hidden(name.removeprefix('refs/heads/').removeprefix('refs/tags/'))}: {kind}"
        for name in names
        for _, kind in problems_in(name)
    }
    paths = paths_ever_used(commit)
    for path in paths:
        if FORBIDDEN_FILES.search(path):
            problems.add(f"file, {hidden(path)}: this kind of file must not be in Git")
        for _, kind in problems_in(path):
            problems.add(f"file, {hidden(path)}: {kind}")
    versions = file_versions(commit)
    for identifier, path in versions:
        text = git("cat-file", "blob", identifier).decode("utf-8", "replace")
        shown = f"file, {hidden(path)}" if is_private(path) else path
        problems |= {
            f"{shown}:{n}: {kind} ({identifier[:10]})" for n, kind in problems_in(text, path)
        }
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
    commit, *names = sys.argv[1:] or ["HEAD"]
    problems, summary = scan(commit, names)
    print("\n".join(sorted(problems)) or "No private data found.")
    print(f"Checked {summary}.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
