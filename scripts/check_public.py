"""Scan the exact Git index before sharing a release. Never print matched data."""

from base64 import b64encode
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FILES = re.compile(
    r"(?:\.gitattributes|\.gitignore|README(?:\.en)?\.md|docs/[\w-]+(?:\.en)?\.md"
    r"|LICENSE|index\.html|demo/(?:cases\.js|style\.css|view\.js)"
    r"|(?:ewertrace|tests|scripts)/[\w-]+\.py|scripts/sdk-smoke\.mjs"
    r"|ewertrace/jobs\.json|\.github/workflows/check\.yml)"
)
# Only screenshots reviewed for the two README pages may bypass text validation.
PREVIEWS = {
    "docs/preview.png": b"u6IAjcxJbkGoR41+Ni97nueW1GuG24+Dx0N1GSaaoQg=",
    "docs/preview.en.png": b"Jm6XPGSYQmyZBt+f8HrQDMlyIgw+6P3x069UAo/8nrI=",
}
RULES = {
    "absolute drive": r"(?i)(?<!\w)[a-z]:[\\/]",
    "home path": r"(?i)/(?:home|users|documents and settings)/[^/\s]+",
    "UNC path": r"(?m)^[ \t]*\\\\[\w.-]+\\",
    "email": r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}",
    "private key": r"-----BEGIN [\w ]*PRIVATE KEY-----",
    "credential": r"(?i)(?:bearer\s+|(?:api[_-]?key|password|access[_-]?token)\s*[:=]\s*['\"]?)[\w./+-]{8,}",
    "token prefix": r"(?:gh[pousr]_|github_pat_|sk-|AKIA)[a-zA-Z0-9_-]{16,}",
    "recorded fingerprint": r"(?i)\b[a-f0-9]{32,}\b",
    "session identifier": r"(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b",
    "IP address": r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])",
    "embedded data": r"(?i)data:[\w.+/-]+;base64,|[A-Za-z0-9+/]{160,}",
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def check(path, data):
    if path in PREVIEWS:
        if b64encode(sha256(data).digest()) != PREVIEWS[path]:
            yield "unreviewed preview"
        return
    if not FILES.fullmatch(path):
        yield "unexpected path"
    if len(data) > 128 * 1024 or b"\0" in data:
        yield "binary or oversized file"
        return
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        yield "invalid UTF-8"
        return
    for label, rule in RULES.items():
        for match in re.finditer(rule, text):
            line = text.count("\n", 0, match.start()) + 1
            yield f"line {line}: {label}"


def main():
    entries = git("ls-files", "--stage", "-z").split(b"\0")
    files = 0
    errors = 0
    for entry in entries:
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, oid, stage = meta.split()
        path = name.decode("utf-8")
        files += 1
        if mode not in (b"100644", b"100755") or stage != b"0":
            print(f"Rejected entry {files}: file type or merge conflict", file=sys.stderr)
            errors += 1
            continue
        for issue in check(path, git("cat-file", "blob", oid.decode("ascii"))):
            print(f"Entry {files}: {issue}", file=sys.stderr)
            errors += 1
    print(f"Public index: {files} files, {errors} findings")
    return int(errors > 0 or not files)


if __name__ == "__main__":
    raise SystemExit(main())
