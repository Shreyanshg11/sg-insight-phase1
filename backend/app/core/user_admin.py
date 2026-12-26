"""Offline account provisioning and explicit legacy-data migration tools.

No public registration route is provided. Run from ``backend/`` with the same
``SG_INSIGHT_DATA_DIR`` configured for the service.
"""
import argparse
from getpass import getpass

from app.core import audit
from app.core import persistence
from app.core.auth import hash_password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-user", help="Provision an account without public registration.")
    create.add_argument("username")
    sub.add_parser("list-unowned", help="List only IDs of quarantined legacy datasets.")
    assign = sub.add_parser("assign-unowned", help="Explicitly attach one reviewed legacy dataset to an account.")
    assign.add_argument("dataset_id")
    assign.add_argument("username")
    assign.add_argument("--confirm-backup", action="store_true", required=True,
                         help="Confirm a verified backup exists before changing the owner mapping.")
    for name in ("set-password", "disable-user", "enable-user"):
        sub.add_parser(name).add_argument("username")
    sub.add_parser("list-users")
    sub.add_parser("audit-log")
    args = parser.parse_args()

    persistence.init_db()
    if args.command == "create-user":
        password = getpass("New account password (12+ characters): ")
        confirmation = getpass("Confirm password: ")
        if len(password) < 12 or password != confirmation:
            raise SystemExit("Passwords must match and contain at least 12 characters.")
        account = persistence.create_user(args.username, hash_password(password))
        print(f"Provisioned account {account['username']} ({account['user_id']}).")
        return 0
    if args.command == "list-users":
        for row in persistence.list_users():
            print(row["username"], row["user_id"], "active" if row["active"] else "disabled")
        return 0
    if args.command == "audit-log":
        for row in audit.recent():
            print(row["at"], row["event"], row["user_id"], row["target"])
        return 0
    if args.command in ("set-password", "disable-user", "enable-user"):
        if args.command == "set-password":
            password = getpass("New password (12+ characters): ")
            if len(password) < 12 or password != getpass("Confirm password: "):
                raise SystemExit("Passwords must match and contain at least 12 characters.")
            user_id = persistence.set_user_password(args.username, hash_password(password))
        else:
            user_id = persistence.set_user_active(args.username, args.command == "enable-user")
        if not user_id:
            raise SystemExit("No such account.")
        audit.record(args.command, user_id)
        print("Done.")
        return 0
    if args.command == "list-unowned":
        for dataset_id in persistence.list_unowned_sessions():
            print(dataset_id)
        return 0
    user = persistence.get_user(args.username)
    if not user or not user["active"]:
        raise SystemExit("Target account was not found or is inactive.")
    if not persistence.assign_unowned_session(args.dataset_id, user["user_id"]):
        raise SystemExit("No quarantined legacy dataset with that ID was changed.")
    print("Reviewed legacy dataset ownership mapping updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
