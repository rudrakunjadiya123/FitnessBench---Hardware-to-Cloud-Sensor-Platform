"""Local administrator command for registering users, devices, and memberships."""

import argparse
from uuid import UUID, uuid4

from sqlalchemy import select

from app.config import Settings
from app.database import make_engine, make_session_factory
from app.models import Device, DeviceMembership, User


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    user = actions.add_parser("user")
    user.add_argument("auth_subject")
    device = actions.add_parser("device")
    device.add_argument("hardware_id")
    device.add_argument("display_name")
    membership = actions.add_parser("membership")
    membership.add_argument("user_id", type=UUID)
    membership.add_argument("device_id", type=UUID)
    membership.add_argument("role", choices=["manager", "member"])
    args = parser.parse_args()

    engine = make_engine(Settings.from_environment().database_url)
    factory = make_session_factory(engine)
    try:
        with factory.begin() as db:
            if args.action == "user":
                if not args.auth_subject.strip():
                    parser.error("auth_subject cannot be empty")
                record = db.scalar(
                    select(User).where(User.auth_subject == args.auth_subject)
                )
                if record is None:
                    record = User(id=uuid4(), auth_subject=args.auth_subject)
                    db.add(record)
            elif args.action == "device":
                if len(args.hardware_id) != 16 or any(
                    c not in "0123456789abcdef" for c in args.hardware_id
                ):
                    parser.error(
                        "hardware_id must be 16 lowercase hexadecimal characters"
                    )
                record = db.scalar(
                    select(Device).where(Device.hardware_id == args.hardware_id)
                )
                if record is None:
                    record = Device(
                        id=uuid4(),
                        hardware_id=args.hardware_id,
                        display_name=args.display_name,
                    )
                    db.add(record)
                elif record.display_name != args.display_name:
                    parser.error("Existing device has a different display name")
            else:
                if (
                    db.get(User, args.user_id) is None
                    or db.get(Device, args.device_id) is None
                ):
                    parser.error("User and device must already exist")
                record = db.get(DeviceMembership, (args.device_id, args.user_id))
                if record is None:
                    record = DeviceMembership(
                        device_id=args.device_id, user_id=args.user_id, role=args.role
                    )
                    db.add(record)
                elif record.role != args.role or record.revoked_at is not None:
                    parser.error("Existing membership has a different state")
            db.flush()
            print(
                record.id
                if args.action != "membership"
                else f"{record.user_id} {record.device_id}"
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
