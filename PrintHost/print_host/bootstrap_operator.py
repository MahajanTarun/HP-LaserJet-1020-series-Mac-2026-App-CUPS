"""Create the first operator without ever storing or echoing a password.

Usage:
    python -m print_host.bootstrap_operator --username admin
    print-host-bootstrap --config /etc/print-host/config.toml --username admin

The password is read interactively with ``getpass`` or, for automation, from
one line on standard input with ``--password-stdin``.  Shell arguments are
deliberately not accepted because process listings leak them.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from .config import ConfigError, load_config
from .domain.enums import OperatorRole
from .persistence.database import init_database
from .services.operator_service import create_operator, set_operator_password


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a local Print Host operator account.",
    )
    parser.add_argument("--config", help="Path to the TOML configuration file.")
    parser.add_argument("--username", required=True, help="Operator username (no spaces).")
    parser.add_argument(
        "--role",
        choices=[role.value for role in OperatorRole],
        default=OperatorRole.ADMIN.value,
        help="Operator role (default: admin).",
    )
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from one line on stdin instead of prompting.",
    )
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="Reset the password of an existing operator instead of creating one.",
    )
    return parser.parse_args(argv)


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        value = sys.stdin.readline().rstrip("\n")
        if not value:
            raise ValueError("No password was provided on stdin.")
        return value
    first = getpass.getpass("Operator password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        raise ValueError("Passwords do not match.")
    return first


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Configuration rejected: {exc}", file=sys.stderr)
        return 2
    try:
        password = read_password(args.password_stdin)
    except (ValueError, EOFError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    engine, factory = init_database(config)
    try:
        with factory() as db:
            if args.reset_password:
                operator = set_operator_password(db, args.username, password)
                if operator is None:
                    print(f"Operator {args.username!r} does not exist.", file=sys.stderr)
                    return 1
                db.commit()
                print(
                    f"Reset password for operator {operator.username!r}. "
                    "No password or hash was printed."
                )
            else:
                operator = create_operator(
                    db,
                    username=args.username,
                    password=password,
                    role=args.role,
                )
                db.commit()
                print(
                    f"Created operator {operator.username!r} with role {operator.role!r}. "
                    "No password or hash was printed."
                )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
