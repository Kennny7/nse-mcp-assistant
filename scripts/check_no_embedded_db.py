"""Static policy check prohibiting SQLite, DuckDB, TinyDB, or embedded DBs."""

from __future__ import annotations

import re
import sys
from pathlib import Path

BANNED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sqlite3 import/ref", re.compile(r"\b(?:import|from)\s+(?:aiosqlite|sqlite3)\b")),
    ("sqlite URL", re.compile(r"sqlite(?:\+aiosqlite)?://", re.IGNORECASE)),
    ("duckdb import", re.compile(r"\b(?:import|from)\s+duckdb\b")),
    ("tinydb import", re.compile(r"\b(?:import|from)\s+tinydb\b")),
    ("shelve/dbm import", re.compile(r"\b(?:import|from)\s+(?:shelve|dbm)\b")),
)

SCAN_ROOTS = (Path("src"), Path("tests"), Path("alembic"))
SKIP_FILES = {Path("scripts/check_no_embedded_db.py")}


def main() -> int:
    violations: list[str] = []
    for root in SCAN_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            if path in SKIP_FILES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(text.splitlines(), start=1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                for label, pattern in BANNED_PATTERNS:
                    if pattern.search(line):
                        violations.append(f"{path}:{lineno}: {label} -> {stripped}")
    if violations:
        print("ERROR: Embedded database usage detected:")
        for item in violations:
            print(f"  {item}")
        return 1
    print("OK: No embedded databases detected in src/, tests/, or alembic/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
