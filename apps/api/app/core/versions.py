"""Release versions, compared the same way by PBO and by `update`.

Standard library only: scripts/install/pbo-update.sh runs this file by itself
(`python3 -I versions.py pick stable < releases.json`).
scripts/install/pbo-install.sh carries an exact copy: change both.

"v1.0.0-beta.2" < "v1.0.0-beta.10" < "v1.0.0" (semver order). Anything else
("main@1a2b3c4", "local-…") is not a release: it has no order.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

CHANNELS = ("stable", "beta")
_RELEASE = re.compile(r"v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?", re.ASCII)


def parse(version: str | None) -> tuple | None:
    """A key to sort releases with; None when it is not one."""
    match = _RELEASE.fullmatch((version or "").strip())
    if match is None:
        return None
    numbers = tuple(int(part) for part in match.groups()[:3])
    suffix = match.group(4)
    if suffix is None:
        return (*numbers, 1, ())  # after all its own previews
    parts = tuple((0, int(part), "") if part.isdecimal() else (1, 0, part) for part in suffix.split("."))
    return (*numbers, 0, parts)


def compare(left: str | None, right: str | None) -> int | None:
    """-1, 0 or 1; None when one of them has no order."""
    a, b = parse(left), parse(right)
    if a is None or b is None:
        return None
    return (a > b) - (a < b)


def is_preview(version: str | None) -> bool:
    key = parse(version)
    return key is not None and key[3] == 0


def is_major(installed: str | None, target: str | None) -> bool:
    """The first number changes. Unknown counts as major: never installed alone."""
    a, b = parse(installed), parse(target)
    return a is None or b is None or a[0] != b[0]


def pick(releases: Any, channel: str) -> dict[str, Any] | None:
    """The newest release of a channel, in a list as GitHub gives it. `beta` also
    takes the previews; a final version still wins over its own previews."""
    found = []
    for release in releases if isinstance(releases, list) else []:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        tag = release.get("tag_name")
        key = parse(tag) if isinstance(tag, str) else None
        if key is None or (channel != "beta" and (release.get("prerelease") or key[3] == 0)):
            continue
        found.append((key, release))
    return max(found, key=lambda item: item[0])[1] if found else None


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "pick":
        release = pick(json.load(sys.stdin), argv[1])
        if release is None:
            return 1
        print(release["tag_name"])
        return 0
    if len(argv) == 3 and argv[0] == "compare":
        order = compare(argv[1], argv[2])
        print("unknown" if order is None else order)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
