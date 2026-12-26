"""`python -m app.update_cli`: what `update` (scripts/install/pbo-update.sh) asks
to the installed version, from another process than PBO.

check              is something running? Changes nothing.
close FROM TO      the same, and closes the gate in the same transaction: from
                   there on PBO starts nothing new.

Exit status: 0 = go on, 3 = an operation is running (said on the output).
"""

from __future__ import annotations

import sys

BUSY = 3


def main(argv: list[str]) -> int:
    from app.db.session import SessionLocal
    from app.models import AppUpdate
    from app.services import update_gate

    if argv[:1] not in (["check"], ["close"]) or len(argv) != (3 if argv[0] == "close" else 1):
        print(__doc__)
        return 2
    with SessionLocal() as db:
        update_gate.hold(db)
        running = update_gate.operations(db)
        for item in running:
            run = f" (run {item['run_id']})" if item["run_id"] else ""
            print(f"Running: {item['kind']}{run}{', disk ' + item['disk'] if item['disk'] else ''}.")
        if running:
            return BUSY
        if argv[0] == "close":
            # Asked from the web UI: its row is there. By hand: this one.
            row = update_gate.current(db) or AppUpdate(trigger="command", from_version=argv[1][:128])
            row.status = "running"
            row.to_version = argv[2][:128]
            db.add(row)
            db.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
