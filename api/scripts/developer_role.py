"""Create, remove or list platform developers from the server shell.

This is the only way the first developer comes into existence: there is no
API or UI path to it, so nobody (super admins included) can promote themselves.

    python -m api.scripts.developer_role list
    python -m api.scripts.developer_role grant --email dev@example.com [--reason "..."]
    python -m api.scripts.developer_role revoke --email dev@example.com [--reason "..."]

The account must already exist (sign up first). Granting also makes the user a
super admin; revoking leaves them a super admin and signs them out everywhere.
The last developer cannot be revoked. Each change is written to
admin_audit_log with actor_role "cli".
"""

import argparse
import asyncio
import sys

from api.db import db_client
from api.db.developer_client import PlatformRoleConflict


async def _main(args) -> int:
    if args.command == "list":
        users = [u for u in await db_client.list_platform_users() if u.is_developer]
        for u in users:
            print(f"{u.id}\t{u.email}")
        if not users:
            print("No developers yet.", file=sys.stderr)
        return 0

    user = await db_client.get_user_by_email(args.email.strip().lower())
    if user is None:
        print(f"No user with email {args.email}", file=sys.stderr)
        return 2
    grant = args.command == "grant"
    try:
        updated = await db_client.change_platform_role(
            user.id,
            change="developer",
            value=grant,
            actor_user_id=None,
            reason=args.reason,
        )
    except PlatformRoleConflict as exc:
        print(f"refused: {exc.message}", file=sys.stderr)
        return 1
    if not grant:
        from api.services.auth.user_sessions import revoke_everything

        await revoke_everything(updated.id)
    print(
        f"{updated.email}: developer={bool(updated.is_developer)} "
        f"superuser={bool(updated.is_superuser)}"
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    for name in ("grant", "revoke"):
        p = sub.add_parser(name)
        p.add_argument("--email", required=True)
        p.add_argument("--reason", default="Changed from the server shell")
    sys.exit(asyncio.run(_main(parser.parse_args())))


if __name__ == "__main__":
    main()
