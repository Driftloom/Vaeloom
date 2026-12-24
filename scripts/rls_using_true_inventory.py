"""List RLS policies that grant ``vaeloom_app`` an unconditional predicate.

The security question is not "does the table have RLS?" but "is there a
permissive policy that makes the scoped policies irrelevant for the app role?".
PostgreSQL combines permissive policies with OR, so one ``USING (true)`` grant
covering ``vaeloom_app`` defeats every narrower policy on that table for that
role.

This script asks the live catalog, which is the only source that cannot drift
from the migration chain:

    SELECT tablename, policyname, cmd, qual, with_check
    FROM pg_policies
    WHERE schemaname = 'public'
      AND 'vaeloom_app' = ANY(roles)
      AND (qual = 'true' OR with_check = 'true')
    ORDER BY tablename, policyname;

Usage:
    python scripts/rls_using_true_inventory.py
    python scripts/rls_using_true_inventory.py --url postgresql://...
    python scripts/rls_using_true_inventory.py --count

The default URL comes from ``DATABASE_MIGRATION__URL`` then ``DATABASE__URL``.
It must point at a database that has the full migration chain applied; an empty
or partially migrated database proves nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

QUERY = """
    SELECT tablename, policyname, cmd, qual, with_check
    FROM pg_policies
    WHERE schemaname = 'public'
      AND 'vaeloom_app' = ANY(roles)
      AND (qual = 'true' OR with_check = 'true')
    ORDER BY tablename, policyname;
"""


def _normalise(url: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgres+asyncpg://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


async def _run(url: str, count_only: bool) -> int:
    try:
        import asyncpg
    except ImportError:
        raise SystemExit(
            "asyncpg is required. Run through `uv run --project apps/api python ...`."
        )

    connection = await asyncpg.connect(_normalise(url))
    try:
        rows = await connection.fetch(QUERY)
    finally:
        await connection.close()

    if count_only:
        print(len(rows))
        return 0

    if not rows:
        print("No unconditional vaeloom_app policies found.")
        return 0

    print(f"{'table':40} {'policy':45} {'cmd':6} qual / with_check")
    for row in rows:
        clauses = []
        if row["qual"] == "true":
            clauses.append("USING true")
        if row["with_check"] == "true":
            clauses.append("WITH CHECK true")
        print(
            f"{row['tablename']:40} {row['policyname']:45} "
            f"{row['cmd']:6} {', '.join(clauses)}"
        )
    print(f"\n{len(rows)} policy row(s) covering vaeloom_app with an unconditional predicate.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default=os.environ.get("DATABASE_MIGRATION__URL")
        or os.environ.get("DATABASE__URL"),
        help="PostgreSQL URL with the full migration chain applied.",
    )
    parser.add_argument("--count", action="store_true", help="Print only the count.")
    args = parser.parse_args()

    if not args.url:
        print(
            "No database URL. Set DATABASE_MIGRATION__URL or DATABASE__URL, "
            "or pass --url.",
            file=sys.stderr,
        )
        return 2

    return asyncio.run(_run(args.url, args.count))


if __name__ == "__main__":
    raise SystemExit(main())
