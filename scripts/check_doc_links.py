"""Check relative Markdown links in a scoped set of documentation.

The repository has a large pre-existing backlog of broken links (mostly links to
a removed ``06-Vaeloom-Enterprise-Paper.md`` and case-mismatched ``Enterprise/``
paths). A repo-wide gate would fail on that debt and be ignored, so this checker
runs on the files that are actively maintained and are expected to stay clean.

Checks performed:

- Relative file links resolve, including exact filename case (so a link that
  only works on Windows because NTFS is case-insensitive fails here).
- Directory links resolve.
- ``#anchor`` suffixes are stripped before resolution; anchor existence is not
  checked.
- External links (``http``, ``https``, ``mailto``, ...) are ignored.

Usage:
    python scripts/check_doc_links.py
    python scripts/check_doc_links.py docs/enterprise/README.md
    python scripts/check_doc_links.py --all-docs   # opt-in, includes known debt
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = REPO_ROOT / "scripts" / "doc_link_baseline.txt"

DEFAULT_PATHS = (
    "README.md",
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/enterprise",
    "docs/backend/API-Overview.md",
)

# ``![alt](target "title")`` and ``[text](<target>)``.
INLINE_LINK = re.compile(
    r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)"
)
# ``[label]: target`` reference definitions.
REFERENCE_DEFINITION = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)")
INLINE_CODE = re.compile(r"`[^`]*`")
FENCE = re.compile(r"^\s*(```|~~~)")

EXTERNAL_PREFIXES = (
    "http://",
    "https://",
    "mailto:",
    "tel:",
    "ftp://",
    "data:",
    "//",
)


def _iter_markdown(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted(path.rglob("*.md")))
        elif path.suffix.lower() == ".md":
            files.append(path)
        else:
            raise SystemExit(f"Not a Markdown file or directory: {path}")
    return files


def _strip_code(text: str) -> list[tuple[int, str]]:
    """Return ``(line_number, text)`` pairs outside fenced code blocks.

    Inline code spans are removed so ``[x](y)`` examples inside backticks are not
    treated as links. Fenced blocks are dropped entirely.
    """
    lines: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        lines.append((number, INLINE_CODE.sub("", line)))
    return lines


def _exists_exact(path: Path) -> bool:
    """``Path.exists`` with case-sensitive component matching on every OS."""
    resolved = path.resolve()
    parts = resolved.parts
    if not parts:
        return False
    current = Path(parts[0])
    for part in parts[1:]:
        try:
            entries = os.listdir(current)
        except OSError:
            return False
        if part not in entries:
            return False
        current = current / part
    return True


def _target_path(raw: str) -> str | None:
    target = raw.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    if not target or target.startswith("#"):
        return None
    if target.lower().startswith(EXTERNAL_PREFIXES):
        return None
    target = urllib.parse.unquote(target.split("#", 1)[0].split("?", 1)[0])
    return target or None


def check_file(markdown_file: Path) -> list[tuple[int, str, str]]:
    """Return ``(line_number, raw_target, message)`` for each broken link."""
    errors: list[tuple[int, str, str]] = []
    text = markdown_file.read_text(encoding="utf-8")
    for number, line in _strip_code(text):
        targets = [match.group(1) for match in INLINE_LINK.finditer(line)]
        definition = REFERENCE_DEFINITION.match(line)
        if definition:
            targets.append(definition.group(1))
        for raw in targets:
            target = _target_path(raw)
            if target is None:
                continue
            candidate = (markdown_file.parent / target).resolve()
            try:
                candidate.relative_to(REPO_ROOT)
            except ValueError:
                errors.append(
                    (number, raw, f"link escapes the repository: {raw}")
                )
                continue
            if not _exists_exact(candidate):
                errors.append((number, raw, f"missing target: {raw}"))
    return errors


def _load_baseline() -> set[tuple[str, str]]:
    if not BASELINE_PATH.exists():
        return set()
    entries: set[tuple[str, str]] = set()
    for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        file_part, _, target = line.partition("|")
        entries.add((file_part, target))
    return entries


def _write_baseline(entries: set[tuple[str, str]]) -> None:
    header = (
        "# Known broken relative links, frozen on 2026-12-05.\n"
        "# Format: <repo-relative markdown file>|<raw link target>\n"
        "# Remove an entry only after the target exists or the link is fixed.\n"
    )
    body = "\n".join(f"{file_part}|{target}" for file_part, target in sorted(entries))
    BASELINE_PATH.write_text(header + body + "\n", encoding="utf-8")
    print(f"Wrote {len(entries)} entries to {BASELINE_PATH}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="*",
        help="Markdown files or directories. Defaults to the maintained set.",
    )
    parser.add_argument(
        "--all-docs",
        action="store_true",
        help="Check every Markdown file under docs/ (includes known debt).",
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="Record current failures in scripts/doc_link_baseline.txt.",
    )
    args = parser.parse_args()

    if args.all_docs:
        paths = [REPO_ROOT / "docs"]
    elif args.paths:
        paths = [(REPO_ROOT / value).resolve() for value in args.paths]
    else:
        paths = [(REPO_ROOT / value).resolve() for value in DEFAULT_PATHS]

    files = _iter_markdown(paths)
    if not files:
        raise SystemExit("No Markdown files matched.")

    failures: list[tuple[str, int, str, str]] = []
    for markdown_file in files:
        display = markdown_file.relative_to(REPO_ROOT).as_posix()
        for number, raw, message in check_file(markdown_file):
            failures.append((display, number, raw, message))

    if args.write_baseline:
        _write_baseline({(file_part, raw) for file_part, _, raw, _ in failures})
        return 0

    baseline = _load_baseline()
    new_failures = [
        failure for failure in failures if (failure[0], failure[2]) not in baseline
    ]
    known = len(failures) - len(new_failures)

    if new_failures:
        for file_part, number, raw, message in new_failures:
            print(f"{file_part}:{number}: {message}", file=sys.stderr)
        print(
            f"\n{len(new_failures)} new broken link(s) in {len(files)} file(s); "
            f"{known} known baseline entry occurrence(s) ignored.",
            file=sys.stderr,
        )
        return 1

    print(
        f"OK: {len(files)} Markdown file(s) checked, no new broken relative links "
        f"({known} known baseline occurrence(s) ignored)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
