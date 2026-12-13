"""Move legacy partner clients into their own orgs (partner-design.md section 4).

    python -m api.scripts.migrate_partner_clients --dry-run [--partner-org ID]   # default
    python -m api.scripts.migrate_partner_clients --execute --partner-org ID [--no-trial]
    python -m api.scripts.migrate_partner_clients --verify [--partner-org ID]
    python -m api.scripts.migrate_partner_clients --rollback --batch UUID [--client-org ID]

Take a pg_dump before --execute: it is the only complete undo. Restart API, ARQ
and ARI workers afterwards (cached telephony configs and org counters).
"""

import argparse
import asyncio
import json
import sys
import uuid

from api.services.partners import client_migration


async def _main(args) -> int:
    if args.verify:
        problems = await client_migration.verify(args.partner_org)
        print(json.dumps({"ok": not problems, "problems": problems}, indent=2))
        return 1 if problems else 0
    if args.rollback:
        if not args.batch:
            print("--rollback needs --batch UUID", file=sys.stderr)
            return 2
        result = await client_migration.rollback(uuid.UUID(args.batch), args.client_org)
        print(json.dumps(result, indent=2, default=str))
        return 1 if any(r["status"] == "refused" for r in result) else 0
    try:
        report = await client_migration.migrate(
            execute=args.execute, partner_org_id=args.partner_org, no_trial=args.no_trial
        )
    except client_migration.MigrationRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, default=str))
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="default: run for real, then roll back")
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    p.add_argument("--partner-org", type=int)
    p.add_argument("--no-trial", action="store_true")
    p.add_argument("--batch")
    p.add_argument("--client-org", type=int)
    sys.exit(asyncio.run(_main(p.parse_args())))


if __name__ == "__main__":
    main()
