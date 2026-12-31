"""clams-admin: server-side chores.

  clams-admin migrate              create any missing tables
  clams-admin grant EMAIL          make an account an admin
  clams-admin revoke EMAIL         remove admin
  clams-admin clean-tracking [--dry-run]
                                   strip tracking tags from every stored Clam
  clams-admin review [--dry-run]   check public Clams for scams (run daily)
"""

from __future__ import annotations

import sys

from . import abuse, db, links, users


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        return 1
    cmd = args[0]
    if cmd == "migrate":
        db.create_all()
        print("schema current")
        return 0
    if cmd in ("grant", "revoke") and len(args) == 2:
        ok = users.set_admin(args[1], cmd == "grant")
        print("done" if ok else f"no account for {args[1]}")
        return 0 if ok else 1
    if cmd == "clean-tracking" and args[1:] in ([], ["--dry-run"]):
        dry = args[1:] == ["--dry-run"]
        changed = links.clean_tracking(dry_run=dry)
        for code, old, new in changed:
            print(f"{code}\n  - {old}\n  + {new}")
        print(f"{len(changed)} Clam(s) {'would change' if dry else 'cleaned'}")
        return 0
    if cmd == "review" and args[1:] in ([], ["--dry-run"]):
        r = abuse.review(dry_run=args[1:] == ["--dry-run"])
        print(f"Google rechecked {r.checked}, listed {len(r.turned_off)}. Claude read {r.read}, marked {len(r.suspicious)}.")
        for link in r.turned_off:
            print(f"  unsafe      {link.code}  {link.url}")
        for link, why in r.suspicious:
            print(f"  suspicious  {link.code}  {link.url}  ({why})")
        for problem in r.problems:
            print(f"  problem: {problem}", file=sys.stderr)
        return 1 if r.problems else 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
