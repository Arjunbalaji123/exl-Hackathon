#!/usr/bin/env python3
"""
scripts/seed_demo_policies.py — Explicit opt-in helper to seed demo payer policies.

Usage:
    python scripts/seed_demo_policies.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from ledger.config import get_dsn
from ledger.db import Database


def main() -> None:
    dsn = get_dsn()
    with Database(dsn) as db:
        inserted = db.seed_demo_policies()
    print(f"Seeded {inserted} demo payer polic{'y' if inserted == 1 else 'ies'}.")


if __name__ == "__main__":
    main()
