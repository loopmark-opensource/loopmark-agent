#!/usr/bin/env python3
"""
Flag patterns typical of malicious contributions in the lines a PR adds.

    python scripts/scan_suspicious.py origin/main          # scan HEAD's changes vs a base ref
    git diff -U0 base...HEAD | python scripts/scan_suspicious.py -   # scan a diff on stdin

Covers every file type, including tests, scripts, and workflows (bandit only sees app code).
A finding is a prompt for a human to look closely, not proof of malice: maintainers review
and approve the PR anyway, and that review is the gate.
"""

from __future__ import annotations

import re
import subprocess  # nosec B404  # used only for `git diff` with a fixed argv
import sys
from dataclasses import dataclass

# Files that legitimately contain these patterns as data.
SELF_PATHS = ("scripts/scan_suspicious.py", "tests/test_scan_suspicious.py")

# Prose can't execute, but it can tell readers to run something or hide text.
DOC_SUFFIXES = (".md", ".rst", ".txt")
DOC_RULES = {"pipe-to-shell", "package-index", "bidi-control", "zero-width"}

BINARY_SUFFIXES = (".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyo", ".whl", ".egg", ".jar", ".class", ".apk", ".dmg", ".msi", ".deb", ".rpm")

# (rule id, regex applied to each added line, explanation)
RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("pipe-to-shell", re.compile(r"\b(curl|wget|iwr|Invoke-WebRequest)\b[^\n|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", re.I),
     "downloads and executes a remote script"),
    ("exec-decoded", re.compile(r"\b(exec|eval)\s*\(.*\b(b64decode|b32decode|a85decode|decompress|fromhex|codecs\.decode|bytes\.fromhex|rot.?13)\b"),
     "executes decoded/obfuscated data"),
    ("dynamic-exec", re.compile(r"(?<![\w.])(exec|eval)\s*\((?!\s*\))"), "dynamic code execution"),
    ("compile-exec", re.compile(r"\bcompile\s*\(.*['\"]exec['\"]"), "compiles code at runtime"),
    ("unsafe-deserialize", re.compile(r"\b(marshal|pickle|cPickle|dill|shelve)\.loads?\s*\(|\byaml\.load\s*\((?![^)]*SafeLoader)"),
     "deserializes data that can execute code"),
    ("dunder-import", re.compile(r"__import__\s*\("), "hidden dynamic import"),
    ("shell-exec", re.compile(r"\bos\.(system|popen|exec[lv]p?e?)\s*\(|shell\s*=\s*True"), "runs shell commands"),
    ("raw-socket", re.compile(r"\bsocket\.socket\s*\(|/dev/tcp/|\bnc\s+-e\b"), "raw network socket / reverse-shell pattern"),
    ("secrets-dump", re.compile(r"toJSON\(\s*secrets\s*\)|\$\{\{\s*secrets\.[A-Z0-9_]+\s*\}\}.*\b(curl|wget|echo)\b", re.I),
     "may leak repository secrets"),
    ("env-dump", re.compile(r"^(?=.*\b(os\.environ|process\.env)\b)(?=.*(\brequests\.|\bhttpx\.|\burlopen|\bfetch\(|\bpost\())"),
     "sends environment variables over the network"),
    ("package-index", re.compile(r"--(extra-)?index-url|\bindex-url\s*=|\bgit\+(https?|ssh)://(?!github\.com/loopmark-opensource/)|https?://[^\s\"']+\.(whl|tar\.gz)\b"),
     "pulls packages from a non-default source (dependency confusion risk)"),
    ("install-hook", re.compile(r"\bcmdclass\b|\[tool\.setuptools\.cmdclass\]|\"(pre|post)install\"\s*:"),
     "code that runs at package install time"),
    ("bidi-control", re.compile("[\u202a-\u202e\u2066-\u2069]"), "invisible bidi control character (Trojan Source)"),
    ("zero-width", re.compile("[\u200b-\u200d\u2060\ufeff]"), "invisible zero-width character"),
    ("encoded-blob", re.compile(r"['\"][A-Za-z0-9+/=]{240,}['\"]|['\"](?:[0-9a-fA-F]{2}){120,}['\"]|(?:\\x[0-9a-fA-F]{2}){40,}"),
     "long encoded blob (possible hidden payload)"),
]


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str
    text: str


def scan_diff(diff: str) -> list[Finding]:
    findings: list[Finding] = []
    path = ""
    line_no = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].removeprefix("b/") if raw[4:] != "/dev/null" else ""
            if path.endswith(".pth") or path.lower().endswith(BINARY_SUFFIXES):
                findings.append(Finding(path, 1, "risky-file",
                                        ".pth files run on Python startup" if path.endswith(".pth") else "binary/executable file added",
                                        ""))
            continue
        if raw.startswith("Binary files ") and " and b/" in raw:
            bin_path = raw.split(" and b/", 1)[1].removesuffix(" differ")
            if bin_path.lower().endswith(BINARY_SUFFIXES):  # images and other media are fine
                findings.append(Finding(bin_path, 1, "risky-file", "executable/binary file added or changed", ""))
            continue
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            line_no = int(match.group(1)) if match else 0
            continue
        if not path or path in SELF_PATHS:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            text = raw[1:]
            is_doc = path.lower().endswith(DOC_SUFFIXES) and not path.startswith("requirements")
            for rule, pattern, message in RULES:
                if is_doc and rule not in DOC_RULES:
                    continue
                if pattern.search(text):
                    findings.append(Finding(path, line_no, rule, message, text.strip()[:160]))
            line_no += 1
        elif not raw.startswith("-"):
            line_no += 1
    return findings


def git_diff(base: str) -> str:
    return subprocess.run(  # nosec B603 B607
        ["git", "diff", "--unified=0", "--no-color", f"{base}...HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    diff = sys.stdin.read() if argv[1] == "-" else git_diff(argv[1])
    findings = scan_diff(diff)
    for f in findings:
        # GitHub annotation, shown inline on the PR's "Files changed" tab.
        print(f"::error file={f.path},line={f.line},title=Suspicious code ({f.rule})::{f.message}: {f.text}")
    print(f"Suspicious code scan: {len(findings)} finding(s).")
    if findings:
        print("A maintainer must review these lines before merging. If they are legitimate, say why in the PR.")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
