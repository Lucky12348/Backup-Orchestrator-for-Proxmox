#!/usr/bin/env python3
"""End-to-end bench of PBO (docs/E2E.md).

Runs as root on the TEST Proxmox host (a VM), with the Python standard library
only. It drives PBO through its HTTP API and checks the result outside PBO: files
on the disk, pct, qm, pvesm, vzdump tasks, sha256sum.

The USB disk is plugged and unplugged by whoever reads our output: we print
`@@USB plug b`, and "ok" or "error: ..." comes back on the standard input.

    pbo_e2e.py --sha <commit> [--only 3,4] [--keep]
    pbo_e2e.py --list | --cleanup

Adding a scenario: a method of `Scenarios` with `@scenario(number, "title")`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import io
import json
import os
import queue
import re
import secrets
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ENV_FILE = Path("/root/.pbo-e2e.env")
WORK = Path("/root/.pbo-e2e")
MOUNTINFO = Path("/proc/1/mountinfo")
MEMINFO = Path("/proc/meminfo")

SERIAL_PREFIX = "PBOTEST-"
NAME_PREFIX = "pbo-e2e-"
IDS = range(990, 1000)
VM_BYTES = 2 * 1024**3  # incompressible, so that an interruption falls in the middle
STARTED_BYTES = 64 * 1024**2  # a copy that wrote this much is well under way
MIB = 1024**2
USB_SECONDS = 20  # for this host to show a disk that was just plugged in
NEW_PBO_MIB = 2048  # memory of a new installation (docs/INSTALLATION.md)
NEW_PBO_GIB = 8  # and its disk
NEW_PBS_MIB = 1024  # scenarios 26 and 27: a small PBS
NEW_PBS_GIB = 8  # the system, and a datastore for a few backups of our machines
RESTART_TRIES = 3  # to restart PBO while a task of Proxmox runs
RECONNECT_SECONDS = 17  # PBO waits 15 s before it believes a disk that comes back after its eject

REPORT_MARK = "===== PBO E2E REPORT ====="
REPORT_LINES = 40
REPORT_WIDTH = 220
KEPT_ARCHIVES = 10

REQUIRED = ("PBO_URL", "PBO_FINGERPRINT", "PBO_USERNAME", "PBO_PASSWORD", "PBO_CTID", "E2E_HOSTNAME", "DISK_SERIAL", "USB_DISK", "REPO")
OPTIONAL = ("STORAGE", "CT_TEMPLATE")

SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
USB_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
STORAGE = re.compile(r"pbo-[A-Za-z0-9][A-Za-z0-9_-]*")
BACKUP = re.compile(r"vzdump-(?P<kind>qemu|lxc)-(?P<vmid>\d+)-\d{4}_\d\d_\d\d-\d\d_\d\d_\d\d\.(?:vma|tar)\.zst")
MAC = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", re.IGNORECASE)
ARCHIVE_LINE = re.compile(r"creating vzdump archive '(?:[^']*/)?(?P<name>vzdump-[^'/]+)'")
FAILED_LOG = re.compile(r"vzdump-(?:qemu|lxc)-(?P<vmid>\d+)-(?P<at>\d{4}_\d\d_\d\d-\d\d_\d\d_\d\d)\.log")
UNFINISHED = re.compile(r"\.?vzdump-(?:qemu|lxc)-(?P<vmid>\d+)-.*\.(?:dat|tmp)")


# Scenario 25. Everything here stays in the disposable container and goes with it.
RELEASES_DIR = "/root/pbo-e2e-releases"
RELEASES_URL = "http://127.0.0.1:8099"
# Makes one release out of the installed PBO. Arguments: folder, tag, kind, schema revision.
MAKE_RELEASE = """
import hashlib, io, json, sys, tarfile
from pathlib import Path

folder, tag, kind, revision = sys.argv[1:]
code, name = Path("/opt/pbo"), f"pbo-{tag[1:]}"
place = Path(folder, "download", tag)
place.mkdir(parents=True)

def keep(item):
    return None if {".venv", "__pycache__", "VERSION"} & set(item.name.split("/")) else item

def add(archive, path, text):
    item = tarfile.TarInfo(f"{name}/{path}")
    item.size = len(text.encode())
    archive.addfile(item, io.BytesIO(text.encode()))

with tarfile.open(place / f"{name}.tar.gz", "w:gz", compresslevel=1) as archive:
    archive.add(code, name, filter=keep)
    if kind == "broken":  # its migration loses data, then it does not start
        main = "apps/api/app/main.py"
        add(archive, main, (code / main).read_text(encoding="utf-8") + "\\nraise RuntimeError('e2e: this release is broken')\\n")
        lines = ["from alembic import op", "revision = '9999_e2e_broken'", f"down_revision = {revision!r}", "branch_labels = depends_on = None"]
        lines += ["def upgrade():", "    op.execute('DELETE FROM app_settings')", "def downgrade():", "    pass", ""]
        add(archive, "apps/api/app/db/migrations/versions/9999_e2e_broken.py", "\\n".join(lines))
total = hashlib.sha256((place / f"{name}.tar.gz").read_bytes()).hexdigest()
if kind != "no-sum":
    (place / f"{name}.tar.gz.sha256").write_text(("0" * 64 if kind == "wrong-sum" else total) + f"  {name}.tar.gz\\n")
release = {"tag_name": tag, "draft": False, "prerelease": False, "html_url": "", "published_at": "2026-01-01T00:00:00Z", "body": f"e2e notes of {tag}"}
Path(folder, "releases").write_text(json.dumps([release]))
"""
# What an update must keep, or change: the service, the code, the database, the leftovers.
UPDATE_FACTS = """
cd /opt/pbo
echo "active=$(systemctl is-active pbo.service)"
echo "start=$(systemctl show pbo.service --property=InvocationID --value)"
echo "code=$(find . -path ./.venv -prune -o -type f ! -path '*/__pycache__/*' -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)"
echo "config=$(sha256sum </etc/pbo/pbo.env | cut -d' ' -f1)"
echo "schema=$(cd / && runuser -u postgres -- psql -d pbo -tAc 'SELECT version_num FROM alembic_version')"
echo "left=$(ls -d /opt/pbo.new /opt/pbo.new.download /var/lib/pbo/update-request /var/lib/pbo-update/state /var/lib/pbo-update/hold 2>/dev/null | tr '\\n' ' ')"
"""

# Scenarios 26 and 27. What the bench adds to Proxmox beside machines, under reserved names.
PVE_ROLE = "PBO-E2E"
PVE_USER = "pbo-e2e@pve"
PVE_TOKEN = "pbo"
PBS_STORAGE = "pbo-e2e-pbs"
PBS_DATASTORE = "e2e"
PBS_USER = "e2e@pbs"  # of the Proxmox storage; PBO makes its own, pbo@pbs
# What it is, where Proxmox lists it, the name of the key there, its name.
ACCESS = {
    "storage": ("/storage", "storage", PBS_STORAGE),
    "token": (f"/access/users/{PVE_USER}/token", "tokenid", PVE_TOKEN),
    "user": ("/access/users", "userid", PVE_USER),
    "role": ("/access/roles", "roleid", PVE_ROLE),
}
# The key that signs the packages, and its checksum in the documentation of PBS
# (https://pbs.proxmox.com/docs/installation.html, "Debian Package Repositories").
PROXMOX_KEY = "https://enterprise.proxmox.com/debian/proxmox-archive-keyring-trixie.gpg"
PROXMOX_KEY_SHA256 = "136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45"
INSTALL_PBS = f"""
set -e
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 IFUPDOWN2_NO_IFRELOAD=1
cat >/etc/apt/sources.list.d/pbo-e2e-pbs.sources <<'EOF'
Types: deb
URIs: http://download.proxmox.com/debian/pbs
Suites: trixie
Components: pbs-no-subscription
Signed-By: /usr/share/keyrings/pbo-e2e-proxmox.gpg
EOF
apt-get update -qq
apt-get install -y -qq --no-install-recommends proxmox-backup-server python3
chpasswd </root/pbo-e2e.secret
rm -f /root/pbo-e2e.secret
proxmox-backup-manager datastore create {PBS_DATASTORE} /srv/{PBS_DATASTORE}
proxmox-backup-manager user create {PBS_USER}
"""
# The agent of this commit inside the new container, for the new PBO alone.
AGENT_DIR = "/opt/pbo-e2e-agent"
AGENT_PORT = 8090
UNPACK_AGENT = f"""
set -e
mkdir -m 0700 {AGENT_DIR}
cd {AGENT_DIR}
curl -fsSk https://127.0.0.1/agent/agent.tar.gz | tar -xz --strip-components=1
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 -subj /CN=pbo-e2e-agent -keyout key.pem -out cert.pem 2>/dev/null
"""
# Damages one chunk of a backup, as a failing disk would. Arguments: datastore, backup.
DAMAGE = """
import os, sys
from pathlib import Path

store, backup = Path(sys.argv[1]), sys.argv[2]
index = max((store / backup).glob("*.didx"), key=lambda path: path.stat().st_size)
entries = index.read_bytes()[4096:]  # after the header: end of the chunk (8 bytes), digest (32)
digests = {entries[at + 8 : at + 40].hex() for at in range(0, len(entries), 40)}
chunk = max((store / ".chunks" / digest[:4] / digest for digest in digests), key=lambda path: path.stat().st_size)
with chunk.open("r+b") as file:
    file.seek(chunk.stat().st_size // 2)
    block = file.read(16)
    file.seek(chunk.stat().st_size // 2)
    file.write(bytes(byte ^ 0xFF for byte in block))
    os.fsync(file.fileno())
print(chunk.name)
"""


# --- results -----------------------------------------------------------------------------


class Refused(Exception):
    """The bench must not start here."""


class Stopped(Exception):
    """Asked to stop: the scenarios end, the cleanup still runs."""


class Skip(Exception):
    """The scenario could not be played: never shown as a success."""


class CheckFailed(Exception):
    def __init__(self, expected: Any, observed: Any) -> None:
        super().__init__(f"expected {expected}, observed {observed}")
        self.expected, self.observed = str(expected), str(observed)


class Blocking(CheckFailed):
    """The next scenarios would prove nothing."""


def check(condition: Any, expected: Any, observed: Any) -> None:
    if not condition:
        raise CheckFailed(expected, observed)


def check_equal(what: str, observed: Any, expected: Any) -> None:
    if observed != expected:
        raise CheckFailed(f"{what}: {expected}", observed)


@dataclass
class Result:
    number: int
    title: str
    status: str  # PASS | FAIL | SKIP
    seconds: float = 0.0
    reason: str = ""
    expected: str = ""
    observed: str = ""
    logs: list[str] = field(default_factory=list)


def duration(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m{rest:02d}s" if minutes else f"{rest}s"


def one_line(text: Any, width: int = REPORT_WIDTH) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def build_report(head: list[str], results: list[Result], tail: list[str], limit: int = REPORT_LINES) -> list[str]:
    """`limit` lines at most: one per scenario, then the failures share the rest."""
    lines = [one_line(line) for line in head]
    for item in results:
        name = f"{item.number:>2}" if item.number else " -"
        reason = f": {item.reason}" if item.status == "SKIP" else ""
        lines.append(one_line(f"{item.status} {name}  {item.title} ({duration(item.seconds)}){reason}"))
    failed = [item for item in results if item.status == "FAIL"]
    room = limit - len(lines) - len(tail)
    share = max(1, room // len(failed)) if failed else 0
    for item in failed:
        if share < 3:
            lines.append(one_line(f"FAIL {item.number}: expected {item.expected[:100]} | observed {item.observed[:100]}"))
            continue
        block = [f"FAIL {item.number}  expected: {item.expected}", f"         observed: {item.observed}"]
        lines += [one_line(line) for line in [*block, *(f"    {line}" for line in item.logs[:10])][:share]]
    return [*lines, *(one_line(line) for line in tail)][:limit]


TROUBLE = re.compile(r"error|traceback|critical|fail|refus|exception|damaged|interrupted|warning", re.IGNORECASE)


def useful_lines(lines: Iterable[str], count: int = 10) -> list[str]:
    """The lines that tell of trouble, completed with the last ones, in order."""
    known = list(dict.fromkeys(line.strip() for line in lines if line.strip()))
    chosen = {index for index, line in enumerate(known) if TROUBLE.search(line)}
    chosen = set(sorted(chosen)[-count:])
    for index in range(len(known) - 1, -1, -1):
        if len(chosen) >= count:
            break
        chosen.add(index)
    return [known[index] for index in sorted(chosen)]


# --- secrets -----------------------------------------------------------------------------


class Redactor:
    """Hides the account and the address of PBO, and anything shaped like a secret."""

    SHAPES = (
        re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"),  # session cookie
        re.compile(r"\b[0-9A-HJKMNP-TV-Z]{5}(?:-[0-9A-HJKMNP-TV-Z]{5}){7}\b"),  # recovery key
        re.compile(r"(?<==)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),  # token of Proxmox
    )
    NAMED = re.compile(r"""(?i)((?:password|passwd|secret|token|api[_-]?key|secret[_-]?key|authorization|cookie)["']?\s*[:=]\s*["']?)(?!\*{3})[^\s"',;}&]{4,}""")

    def __init__(self, secrets: Iterable[str] = (), words: Iterable[str] = ()) -> None:
        self._values: list[str] = []
        for value in filter(None, secrets):
            self.hide(value)
        self._words = [re.compile(rf"(?<![\w-]){re.escape(word)}(?![\w-])") for word in words if word]

    def hide(self, value: str) -> str:
        """From now on; gives it back."""
        forms = {value, urllib.parse.quote_plus(value), urllib.parse.quote(value), json.dumps(value)[1:-1]}
        self._values = sorted({*self._values, *forms}, key=len, reverse=True)
        return value

    def __call__(self, text: Any) -> str:
        text = str(text)
        for value in self._values:
            text = text.replace(value, "***")
        for pattern in (*self._words, *self.SHAPES):
            text = pattern.sub("***", text)
        return self.NAMED.sub(r"\1***", text)

    def json(self, value: Any) -> str:
        """Each text by itself first: once in JSON, its quotes are escaped."""

        def clean(item: Any) -> Any:
            if isinstance(item, dict):
                return {self(key): clean(content) for key, content in item.items()}
            if isinstance(item, (list, tuple)):
                return [clean(content) for content in item]
            return self(item) if isinstance(item, str) else item

        return self(json.dumps(clean(value), indent=1, ensure_ascii=False))


# --- configuration -------------------------------------------------------------------------


def parse_env(text: str) -> dict[str, str]:
    values = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not separator or key not in (*REQUIRED, *OPTIONAL):
            raise Refused(f"line {number} of the configuration is not a known KEY=value")
        values[key] = value
    if missing := [key for key in REQUIRED if not values.get(key)]:
        raise Refused(f"missing in the configuration: {', '.join(missing)}")
    return values


def normalized(serial: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(serial or "").upper())


def validate_env(values: dict[str, str]) -> None:
    """Never quotes a value: some are secret."""
    url = urllib.parse.urlsplit(values["PBO_URL"])
    rules = {
        "PBO_URL": url.scheme == "https" and bool(url.hostname) and url.path in ("", "/") and not url.query and "@" not in url.netloc,
        "PBO_FINGERPRINT": bool(re.fullmatch(r"(?:[0-9A-Fa-f]{2}:?){32}", values["PBO_FINGERPRINT"])),
        "PBO_CTID": bool(re.fullmatch(r"[1-9]\d{2,8}", values["PBO_CTID"])) and int(values["PBO_CTID"]) not in IDS,
        "DISK_SERIAL": values["DISK_SERIAL"].startswith(SERIAL_PREFIX) and len(values["DISK_SERIAL"]) > len(SERIAL_PREFIX),
        "USB_DISK": bool(USB_NAME.fullmatch(values["USB_DISK"])),
        "REPO": bool(REPO.fullmatch(values["REPO"])),
        "STORAGE": not values.get("STORAGE") or bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*", values["STORAGE"])),
        "CT_TEMPLATE": not values.get("CT_TEMPLATE") or bool(re.fullmatch(r"[A-Za-z][\w.-]*:vztmpl/[\w.+-]+", values["CT_TEMPLATE"])),
    }
    if bad := [key for key, valid in rules.items() if not valid]:
        raise Refused(f"invalid in the configuration: {', '.join(bad)}")


def load_env(path: Path = ENV_FILE) -> dict[str, str]:
    try:
        info = path.lstat()
    except OSError:
        raise Refused(f"{path} is missing (docs/E2E.md)") from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o077:
        raise Refused(f"{path} must be a plain file of root, mode 600")
    values = parse_env(path.read_text(encoding="utf-8"))
    validate_env(values)
    return values


def parse_only(text: str | None, known: Iterable[int]) -> list[int]:
    known = sorted(known)
    if text is None:
        return known
    if not re.fullmatch(r"\d{1,3}(?:,\d{1,3})*", text):
        raise Refused("--only takes numbers separated by commas")
    wanted = {int(item) for item in text.split(",")}
    if unknown := wanted - set(known):
        raise Refused(f"unknown scenario: {', '.join(map(str, sorted(unknown)))}")
    return sorted(wanted)


# --- what the bench created ------------------------------------------------------------------


class State:
    """Written before each creation. The cleanup only removes what is in here."""

    EMPTY: dict[str, Any] = {"ids": [], "guests": {}, "files": [], "runs": [], "plannings": [], "temporary": [], "retention": None, "verify_recommended": None, "restoring": None, "access": []}

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = json.loads(json.dumps(self.EMPTY))
        if path.exists():
            self.data.update(json.loads(path.read_text(encoding="utf-8")))

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()

    def add(self, key: str, value: Any) -> None:
        if value not in self.data[key]:
            self.data[key].append(value)
            self.save()

    def drop(self, key: str, value: Any) -> None:
        if value in self.data[key]:
            self.data[key].remove(value)
            self.save()

    def save(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(self.data, file, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, self.path)

    def leftovers(self) -> list[str]:
        return [key for key in self.EMPTY if key not in ("ids", "verify_recommended") and self.data[key]]

    def owns_file(self, name: str) -> bool:
        """An exact name written down, of a machine number the bench took."""
        match = BACKUP.fullmatch(name) or FAILED_LOG.fullmatch(name)
        return bool(match) and name in self.data["files"] and int(match["vmid"]) in self.data["ids"] and int(match["vmid"]) in IDS

    def owns_guest(self, vmid: int, kind: str, name: str | None) -> bool:
        known = self.data["guests"].get(str(vmid))
        return bool(known) and vmid in IDS and known == {"kind": kind, "name": name} and str(name).startswith(NAME_PREFIX)


# --- PBO -------------------------------------------------------------------------------------


class ApiDown(Exception):
    """PBO does not answer (it restarts, or is broken)."""


class ApiError(Exception):
    def __init__(self, method: str, path: str, status: int, detail: Any) -> None:
        self.status = status
        self.code = detail.get("code") if isinstance(detail, dict) else None
        message = detail.get("message") if isinstance(detail, dict) else detail
        super().__init__(f"{method} {path}: HTTP {status} {self.code or ''} {one_line(message or '', 300)}")


class PinnedConnection(http.client.HTTPSConnection):
    """The certificate is self-signed: it must be exactly the expected one, checked
    before a single byte of the request is sent."""

    def __init__(self, host: str, port: int, fingerprint: str, timeout: float) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # replaced by the comparison in connect()
        super().__init__(host, port, timeout=timeout, context=context)
        self._expected = fingerprint.replace(":", "").lower()

    def connect(self) -> None:
        super().connect()
        found = hashlib.sha256(self.sock.getpeercert(binary_form=True) or b"").hexdigest()
        if found != self._expected:
            self.close()
            raise Refused("the certificate of PBO is not the one of PBO_FINGERPRINT")


class Api:
    def __init__(self, url: str, fingerprint: str, username: str, password: str) -> None:
        parts = urllib.parse.urlsplit(url)
        self._host, self._port = str(parts.hostname), parts.port or 443
        self._fingerprint, self.username, self.password = fingerprint, username, password
        self._cookie: str | None = None

    def _send(self, method: str, path: str, body: bytes | None, kind: str, timeout: float) -> tuple[int, bytes, str | None]:
        connection = PinnedConnection(self._host, self._port, self._fingerprint, timeout)
        headers = {"Accept": "application/json", "User-Agent": "pbo-e2e"}
        if body is not None:
            headers["Content-Type"] = kind
        if self._cookie:
            headers["Cookie"] = self._cookie
        try:
            connection.request(method, "/api/v1" + path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(), response.getheader("Set-Cookie")
        except (OSError, http.client.HTTPException) as exc:
            raise ApiDown(type(exc).__name__) from None
        finally:
            connection.close()

    def _login(self) -> None:
        form = urllib.parse.urlencode({"username": self.username, "password": self.password}).encode()
        self._cookie = None
        status, _, cookie = self._send("POST", "/auth/token", form, "application/x-www-form-urlencoded", 30)
        if status in (502, 503, 504):
            raise ApiDown(f"HTTP {status}")
        if status != 200 or not cookie:
            raise Refused(f"PBO refused the account of the configuration (HTTP {status})")
        self._cookie = cookie.split(";", 1)[0]

    def call(self, method: str, path: str, body: Any = None, *, timeout: float = 60, public: bool = False) -> Any:
        """`public`: a route that asks for no account."""
        data = None if body is None else json.dumps(body).encode()
        if self._cookie is None and not public:
            self._login()
        status, answer, _ = self._send(method, path, data, "application/json", timeout)
        if status == 401 and not public:  # refused before anything was done: safe to send again
            self._login()
            status, answer, _ = self._send(method, path, data, "application/json", timeout)
        if status in (502, 503, 504) and not answer.startswith(b"{"):
            raise ApiDown(f"HTTP {status}")
        try:
            value = json.loads(answer) if answer else None
        except ValueError:
            value = None
        if not 200 <= status < 300:
            raise ApiError(method, path, status, value.get("detail") if isinstance(value, dict) else None)
        return value

    def get(self, path: str) -> Any:
        return self.call("GET", path)

    def post(self, path: str, body: Any = None, *, timeout: float = 60) -> Any:
        return self.call("POST", path, {} if body is None else body, timeout=timeout)


# --- talking to the outside --------------------------------------------------------------------


class Console:
    """Our output is read by a program that obeys `@@USB ...`: nothing else we
    print may ever start with "@@"."""

    def __init__(self, redact: Callable[[Any], str], log: io.TextIOBase | None = None, out: Any = None) -> None:
        self.redact, self._log, self._out = redact, log, out or sys.stdout
        self.recent: list[str] = []
        self.broken = False
        self._lock = threading.Lock()

    def say(self, text: Any, *, quiet: bool = False) -> None:
        for line in self.redact(text).splitlines():
            line = re.sub(r"[^\t\x20-\x7e\xa0-\uffff]", "?", line)
            line = f" {line}" if line.startswith("@@") else line
            stamped = f"{datetime.now():%H:%M:%S} {line}"
            self.recent = [*self.recent[-100:], stamped]
            if self._log:
                self._log.write(stamped + "\n")
                self._log.flush()
            if not quiet:
                self._write(line)

    def order(self, action: str, name: str) -> None:
        if action not in ("plug", "unplug") or not USB_NAME.fullmatch(name):
            raise ValueError("not a USB order")
        self._write(f"@@USB {action} {name}")

    def _write(self, line: str) -> None:
        with self._lock:
            try:
                self._out.write(line + "\n")
                self._out.flush()
            except (OSError, ValueError):  # the reader left: the cleanup goes on
                self.broken = True


class UsbFailed(RuntimeError):
    """The other side answered that the order failed."""


class Bridge:
    """The answers to our USB orders, and the request to stop, on the standard input."""

    def __init__(self, console: Console, stop: threading.Event, source: Any) -> None:
        self._console, self._stop, self._source = console, stop, source
        self._answers: queue.Queue[str] = queue.Queue()
        self.closed = source is None
        if source is not None:
            threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self._source:
            line = line.strip()
            if line == "stop":
                self._stop.set()
            else:
                self._answers.put(line)
        self.closed = True
        self._answers.put("error: nobody answers")
        self._stop.set()

    def usb(self, action: str, name: str, timeout: float = 120) -> None:
        if self.closed:
            raise RuntimeError("nobody can plug the USB disk")
        self._console.say(f"USB {action} {name}", quiet=True)
        self._console.order(action, name)
        try:
            answer = self._answers.get(timeout=timeout)
        except queue.Empty:
            raise RuntimeError(f"no answer to USB {action} {name}") from None
        if answer != "ok":
            raise UsbFailed(f"USB {action} {name}: {one_line(answer, 200)}")


def run_command(*args: str, timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(args[:4])}: exit {done.returncode}: {one_line(' | '.join(done.stdout.splitlines()[-3:]), 400)}")
    return done


# --- the test machine -----------------------------------------------------------------------------


class Bench:
    """What the scenarios use: the disk, the machines, the runs, the cleanup."""

    def __init__(self, env: dict[str, str], api: Api, state: State, console: Console, bridge: Bridge, stop: threading.Event, command: Callable[..., Any] = run_command) -> None:
        self.env, self.api, self.state, self.console, self.bridge, self.stop, self.sh = env, api, state, console, bridge, stop, command
        self.node = socket.gethostname().split(".")[0]
        self.closing = False
        self.disk_id = 0
        self.storage = ""
        self.mount_point = Path("/nonexistent")
        self.baseline: dict[str, tuple[int, int]] | None = None
        self.run_ids: list[int] = []  # of the scenario being played
        self._place: str | None = None
        self.reserved: dict[str, int] = {}  # one number for every restore, one for every new PBO: they get no backup
        self._usb_fault: Blocking | None = None

    say = property(lambda self: self.console.say)

    # --- waiting ---
    def wait(self, what: str, probe: Callable[[], Any], timeout: float, *, every: float = 1.0, observed: Callable[[], Any] | None = None) -> Any:
        """Until `probe` gives something. PBO not answering is "not yet"."""
        deadline = time.monotonic() + timeout
        last = "nothing"
        while True:
            if self.stop.is_set() and not self.closing:
                raise Stopped
            try:
                if value := probe():
                    return value
            except ApiDown as exc:
                last = f"PBO does not answer ({exc})"
            if time.monotonic() >= deadline:
                raise CheckFailed(f"{what} within {duration(timeout)}", observed() if observed else last)
            time.sleep(every)

    # --- guards ---
    def guard(self) -> None:
        """Every reason not to start here."""
        if socket.gethostname().split(".")[0] != self.env["E2E_HOSTNAME"]:
            raise Refused("this is not the host named in the configuration")
        try:
            mode = self.api.get("/system/version").get("backup_mode")
        except (ApiDown, ApiError) as exc:
            raise Refused(f"PBO cannot be asked for its mode: {exc}") from None
        if mode != "direct":
            raise Refused(f"PBO is not in direct mode ({mode})")
        self.find_disk()
        self.guard_idle()

    def find_disk(self) -> None:
        wanted = normalized(self.env["DISK_SERIAL"])
        if not self.env["DISK_SERIAL"].startswith(SERIAL_PREFIX):
            raise Refused(f"the serial number of the disk must start with {SERIAL_PREFIX}")
        found = [disk for disk in self.api.get("/disks") if wanted in {normalized(disk.get("serial_number")), normalized(disk.get("reported_serial_number"))}]
        if len(found) != 1:
            raise Refused(f"{len(found)} disks of PBO have the serial number of the configuration")
        direct = found[0].get("direct_disk") or {}
        storage = str(direct.get("storage_id") or "")
        if direct.get("state") not in {"ready", "locked", "mounted"} or not STORAGE.fullmatch(storage):
            raise Refused("the test disk is not prepared in PBO")
        self.disk_id, self.storage = int(found[0]["id"]), storage
        self.mount_point = Path("/mnt/pbo") / storage.removeprefix("pbo-")

    def guard_idle(self) -> None:
        """A planning of the operator during the test could delete copies (the
        retention is changed for a moment) or start when the disk is plugged."""
        own = set(self.state["runs"])
        if any(run["status"] in ("pending", "running") and run["id"] not in own for run in self.api.get("/external-backups/runs")):
            raise Refused("a run of PBO is in progress")
        soon = datetime.now(timezone.utc).timestamp() + 90 * 60
        for event in self.api.get("/planning/events"):
            if event["id"] in self.state["plannings"] or not event.get("enabled"):
                continue
            upcoming = event.get("next_occurrence_at")
            if event.get("active_run") and event["active_run"]["window_starts_at"] and timestamp(event["active_run"]["window_starts_at"]) < soon:
                raise Refused("a planning of PBO is waiting or running")
            if upcoming and timestamp(upcoming) < soon:
                raise Refused("a planning of PBO starts within 90 minutes")

    # --- the disk ---
    @property
    def dump(self) -> Path:
        return self.mount_point / "dump"

    def disk(self) -> dict[str, Any]:
        return next(disk for disk in self.api.get("/disks") if disk["id"] == self.disk_id)

    def mounted(self) -> str | None:
        """The device mounted there, as the host sees it."""
        for line in MOUNTINFO.read_text(encoding="utf-8").splitlines():
            left, _, right = line.partition(" - ")
            if left.split()[4] == str(self.mount_point):
                return right.split()[1]
        return None

    def usb(self, action: str) -> None:
        self.bridge.usb(action, self.env["USB_DISK"])

    def unplug(self) -> None:
        self.usb("unplug")
        self._wait_gone()

    def _wait_gone(self) -> None:
        """After an eject, nothing to wait for: the port was already off, so pulling the
        disk out makes no event and PBO keeps "ejected". Plugging it in must be enough."""
        self.wait("PBO sees the disk leave", lambda: not self.disk()["connected"], 90, observed=self._disk_words)

    def on_host(self) -> bool:
        """This host shows the disk, whatever PBO says."""
        serials = self.sh("lsblk", "--nodeps", "--noheadings", "--output", "SERIAL").stdout.splitlines()
        return normalized(self.env["DISK_SERIAL"]) in map(normalized, serials)

    def plug(self) -> dict[str, Any]:
        """Out, then in. An eject powers the port off: the disk is no longer seen, by
        PBO nor by this host, but it is still in the port and `plug` alone does nothing."""
        if self._usb_fault:
            raise self._usb_fault
        if self.disk()["status"] == "ejected":
            # A disk that comes back within seconds of its eject is, for PBO, a bridge
            # that reconnects by itself: nobody plugs it back that fast.
            ready = time.monotonic() + RECONNECT_SECONDS
            self.wait("a plug that cannot be taken for a reconnection", lambda: time.monotonic() >= ready, RECONNECT_SECONDS + 5)
        try:
            self.usb("unplug")
        except UsbFailed:
            if self.on_host():
                raise
            self.say("the USB disk was already out", quiet=True)
        self._wait_gone()
        self.usb("plug")
        try:
            self.wait("the disk on this host", self.on_host, USB_SECONDS, every=0.5)
        except CheckFailed:
            self._usb_fault = Blocking(
                "the USB script really plugs the disk in",
                f"it answered ok, but lsblk on the test host does not show the disk after {USB_SECONDS} s: check the USB script, not PBO",
            )
            raise self._usb_fault from None
        return self.wait("PBO sees the disk, closed and usable", lambda: self._usable(("locked", "ready")), 120, observed=self._disk_words)

    def _usable(self, states: tuple[str, ...]) -> dict[str, Any] | None:
        disk = self.disk()
        direct = disk.get("direct_disk") or {}
        busy = (direct.get("operation") or {}).get("status") == "running"
        return disk if disk["connected"] and disk["status"] == "known" and not busy and direct.get("state") in states else None

    def _disk_words(self) -> str:
        disk = self.disk()
        direct = disk.get("direct_disk") or {}
        return f"connected={disk['connected']} status={disk['status']} state={direct.get('state')} operation={direct.get('operation')}"

    def usable_disk(self) -> None:
        """Plugged in and not ejected, whatever came before."""
        if self._usable(("locked", "ready", "mounted")):
            return
        if self.bridge.closed:  # nobody to pull the disk: PBO wakes it up itself
            self.api.post(f"/disks/{self.disk_id}/reactivate", timeout=120)
            self.wait("the disk is usable again", lambda: self._usable(("locked", "ready", "mounted")), 120, observed=self._disk_words)
            return
        self.plug()

    def mount(self) -> None:
        self.usable_disk()
        if self.disk()["direct_disk"]["state"] != "mounted" or not self.mounted():
            self.api.post(f"/disks/{self.disk_id}/direct/mount")
            self.wait("the disk is mounted", lambda: self._usable(("mounted",)) and self.mounted(), 120, observed=self._disk_words)
        if self.baseline is None:
            self.baseline = self.foreign_files()

    def eject(self) -> None:
        try:
            self.api.post(f"/disks/{self.disk_id}/eject", timeout=300)
        finally:  # PBO keeps an eject in its history, like a run
            with contextlib.suppress(ApiDown, ApiError):
                operation = self.disk()["direct_disk"]["operation"] or {}
                if operation.get("kind") == "eject" and operation.get("run_id"):
                    self._started(int(operation["run_id"]))

    def locked_disk(self) -> None:
        """Plugged in, but closed."""
        self.usable_disk()
        if self.mounted():
            self.eject()
            self.plug()

    # --- files ---
    def _entries(self) -> list[str]:
        return sorted(entry.name for entry in self.dump.iterdir()) if self.mounted() and self.dump.is_dir() else []

    def foreign_files(self) -> dict[str, tuple[int, int]]:
        """Everything on the disk that is not ours. A `.sha256` may appear: PBO
        writes one when it reads a backup for the first time."""
        found = {}
        for name in self._entries():
            match = re.match(r"\.?vzdump-(?:qemu|lxc)-(\d+)-", name)
            if not (match and int(match[1]) in self.state["ids"]) and not name.endswith((".sha256", ".sha256.tmp")):
                info = (self.dump / name).lstat()
                found[name] = (info.st_size, info.st_mtime_ns)
        return found

    def copies(self, guest: str | None = None) -> list[str]:
        """Our finished backups on the disk, oldest first."""
        found = []
        for name in self._entries():
            match = BACKUP.fullmatch(name)
            if match and int(match["vmid"]) in self.state["ids"] and guest in (None, f"{'vm' if match['kind'] == 'qemu' else 'ct'}/{match['vmid']}"):
                found.append(name)
        return sorted(found, key=lambda name: name.split("-", 3)[3])

    def debris(self) -> list[str]:
        return [name for name in self._entries() if (match := UNFINISHED.fullmatch(name)) and int(match["vmid"]) in self.state["ids"]]

    def writing(self, vmid: int) -> int:
        """Bytes of the unfinished copy of this machine."""
        for name in self._entries():
            if name.endswith(".dat") and f"-{vmid}-" in name:
                with contextlib.suppress(OSError):
                    return (self.dump / name).stat().st_size
        return 0

    def check_sums(self, names: Iterable[str]) -> None:
        for name in names:
            note = self.dump / f"{name}.sha256"
            check(note.is_file(), f"{note.name} exists", "no such file")
            done = subprocess.run(["sha256sum", "-c", note.name], cwd=self.dump, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600)
            check(done.returncode == 0, f"sha256sum -c {note.name} is good", one_line(done.stdout))

    def verified(self, guest: str | None = None) -> list[str]:
        """Our copies PBO read back: they have a checksum."""
        return [name for name in self.copies(guest) if (self.dump / f"{name}.sha256").is_file()]

    def check_intact(self, before: list[str], sums: list[str]) -> None:
        """The copies `before` are still there, and `sums` still have their content."""
        now = self.copies()
        check(set(before) <= set(now), f"the earlier copies are still there: {before}", now)
        self.check_sums(sums)

    def check_no_debris(self) -> None:
        check_equal("unfinished files on the disk", self.debris(), [])

    def protect(self, name: str, value: bool) -> None:
        self.sh("pvesh", "set", f"/nodes/{self.node}/storage/{self.storage}/content/{self.storage}:backup/{name}", "--protected", str(int(value)))

    def remove_copy(self, name: str) -> None:
        """One backup of ours, by its exact name. The disk must be mounted."""
        if not self.state.owns_file(name):
            raise RuntimeError(f"{name} is not in the state file: left alone")
        if name.endswith(".log"):  # not a volume for Proxmox
            (self.dump / name).unlink(missing_ok=True)
        elif (self.dump / name).exists():
            if (self.dump / f"{name}.protected").exists():
                self.protect(name, False)
            self.sh("pvesm", "free", f"{self.storage}:backup/{name}", timeout=300)
        with contextlib.suppress(FileNotFoundError):
            (self.dump / f"{name}.sha256").unlink()
        self.state.drop("files", name)

    def trim(self) -> None:
        """Keeps our newest copy of each machine: the disk is read faster."""
        self.mount()
        newest = {name.split("-")[2]: name for name in self.copies()}
        for name in self.copies():
            if name not in newest.values() and self.state.owns_file(name):
                self.remove_copy(name)
        self.refresh_contents()

    def refresh_contents(self) -> dict[str, Any]:
        return self.api.post(f"/disks/{self.disk_id}/contents/refresh", timeout=120)

    # --- machines ---
    def sync(self) -> None:
        """PBO reads the machines now. A reading already in progress may be too old."""
        self.wait("PBO reads the inventory", lambda: not self.api.post("/integrations/proxmox/sync", timeout=120).get("already_running"), 120)

    def config(self, kind: str, vmid: int) -> dict[str, str] | None:
        done = self.sh("qm" if kind == "vm" else "pct", "config", str(vmid), check=False)
        if done.returncode:
            return None
        return {key: value.strip() for key, _, value in (line.partition(":") for line in done.stdout.splitlines())}

    def lock_of(self, guest: str) -> str | None:
        kind, vmid = guest.split("/")
        return (self.config(kind, int(vmid)) or {}).get("lock")

    def _used_ids(self) -> set[int]:
        used = {int(item["vmid"]) for item in json.loads(self.sh("pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json").stdout) if item.get("vmid")}
        for item in self.api.get(f"/disks/{self.disk_id}/contents").get("items") or []:
            used.add(int(item["id"]))
        return used

    def new_guest(self, name: str, kind: str, vmid: int | None = None) -> int:
        """A free number, written down with its name before anything is created."""
        if vmid is None:
            used = self._used_ids()
            vmid = next((number for number in IDS if number not in used and number not in self.state["ids"]), None)
            if vmid is None:
                raise RuntimeError(f"no free machine number between {IDS[0]} and {IDS[-1]}")
            self.state.add("ids", vmid)
        elif self.config("ct", vmid) or self.config("vm", vmid):
            raise RuntimeError(f"machine {vmid} already exists")
        self.state["guests"][str(vmid)] = {"kind": kind, "name": NAME_PREFIX + name}
        self.state.save()
        return vmid

    def destroy_guest(self, vmid: int) -> None:
        """Only if it is still the machine written down."""
        known = self.state["guests"].get(str(vmid))
        if not known:
            raise RuntimeError(f"machine {vmid} is not in the state file: left alone")
        config = self.config(known["kind"], vmid)
        if config is not None:
            name = config.get("name" if known["kind"] == "vm" else "hostname")
            # Until its restore ends, a machine has no name: the number was ours, and written down.
            unfinished = name is None and self.state["restoring"] == vmid
            if not unfinished and not self.state.owns_guest(vmid, known["kind"], name):
                raise RuntimeError(f"machine {vmid} is no longer the one the bench created: left alone")
            if known["kind"] == "vm":
                self.sh("qm", "destroy", str(vmid), "--purge", "1", "--skiplock", "1", timeout=300)
            else:
                if config.get("lock") == "mounted":
                    self.sh("pct", "unmount", str(vmid), check=False)
                elif unfinished and config.get("lock"):
                    self.sh("pct", "unlock", str(vmid))
                self.sh("pct", "destroy", str(vmid), "--purge", "1", "--force", "1", timeout=300)
        del self.state["guests"][str(vmid)]
        if self.state["restoring"] == vmid:
            self.state["restoring"] = None
        self.state.save()

    def place(self) -> str:
        """The storage of our machines."""
        if self._place is None:
            self._place = self.env.get("STORAGE") or None
        if self._place is None:
            rooms = []
            for content in ("rootdir", "images"):
                rows = [line.split() for line in self.sh("pvesm", "status", "--content", content, "--enabled", "1").stdout.splitlines()[1:]]
                rooms.append({row[0]: int(row[5]) for row in rows if len(row) >= 6 and row[2] == "active" and not row[0].startswith("pbo-")})
            both = {name: free for name, free in rooms[0].items() if name in rooms[1]}
            if not both:
                raise RuntimeError("no active storage takes both containers and VM disks: set STORAGE")
            self._place = max(both, key=lambda name: both[name])
        return self._place

    def bridge_name(self) -> str:
        """For the MAC address of our machines: they are never started."""
        found = json.loads(self.sh("pvesh", "get", f"/nodes/{self.node}/network", "--type", "bridge", "--output-format", "json").stdout)
        if not found:
            raise RuntimeError("no network bridge on this host")
        return min(str(item["iface"]) for item in found)

    def templates(self) -> list[tuple[int, str]]:
        """The templates made for this host: Proxmox also offers arm64 ones, and
        creates a container it cannot start. Skip when there is none."""
        found, arch = [], self.architecture()
        for row in self.sh("pvesm", "status", "--content", "vztmpl", "--enabled", "1").stdout.splitlines()[1:]:
            for line in self.sh("pvesm", "list", row.split()[0], "--content", "vztmpl").stdout.splitlines()[1:]:
                words = line.split()
                if re.search(rf"_{re.escape(arch)}\.tar(\.\w+)?$", words[0]):
                    found.append((int(words[3]), words[0]))
        if not found:
            raise Skip(f"no container template for {arch}: {self.get_template()}")
        return found

    def architecture(self) -> str:
        return self.sh("dpkg", "--print-architecture").stdout.strip()

    def get_template(self) -> str:
        """The command that downloads the newest Debian 13 made for this host."""
        name = f"debian-13-standard_.*_{self.architecture()}[.]"
        return f"pveam update; pveam download local $(pveam available --section system | awk '/{name}/ {{print $2}}' | sort -V | tail -n1)"

    def template(self) -> str:
        if self.env.get("CT_TEMPLATE"):
            return self.env["CT_TEMPLATE"]
        return min(self.templates())[1]

    def _find(self, name: str) -> str | None:
        for vmid, known in self.state["guests"].items():
            if known["name"] == NAME_PREFIX + name and int(vmid) != self.reserved.get("spare") and self.config(known["kind"], int(vmid)):
                return f"{known['kind']}/{vmid}"
        return None

    def container(self, name: str, vmid: int | None = None) -> str:
        """Our container `name`, created if it is not there."""
        if guest := self._find(name):
            return guest
        vmid = self.new_guest(name, "ct", vmid)
        self.say(f"creating container {vmid}", quiet=True)
        self.sh(
            "pct", "create", str(vmid), self.template(), "--hostname", NAME_PREFIX + name, "--rootfs", f"{self.place()}:2",
            "--memory", "128", "--cores", "1", "--unprivileged", "1", "--onboot", "0", "--net0", f"name=eth0,bridge={self.bridge_name()}", timeout=300,
        )  # fmt: skip
        with self.rootfs(vmid) as root:
            folder = root / "root" / "pbo-e2e"
            owner = (root / "root").stat()
            folder.mkdir()
            (folder / "random.bin").write_bytes(os.urandom(8 * MIB))
            (folder / "accents é.txt").write_text(f"{NAME_PREFIX}{name}\n", encoding="utf-8")
            (folder / "empty").touch()
            (folder / "link").symlink_to("random.bin")
            for path in (folder, *folder.iterdir()):
                os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)
        self.sync()
        return f"ct/{vmid}"

    @contextlib.contextmanager
    def rootfs(self, vmid: int) -> Iterator[Path]:
        self.sh("pct", "mount", str(vmid))
        try:
            yield Path(f"/var/lib/lxc/{vmid}/rootfs")
        finally:
            self.sh("pct", "unmount", str(vmid))

    def machine(self) -> str:
        """Our VM, never started, with a disk full of random data."""
        if guest := self._find("vm"):
            return guest
        raw = WORK / "random.raw"
        self.state.add("temporary", str(raw))
        with raw.open("wb") as file:
            for _ in range(VM_BYTES // (4 * MIB)):
                file.write(os.urandom(4 * MIB))
        vmid = self.new_guest("vm", "vm")
        self.say(f"creating VM {vmid}", quiet=True)
        self.sh(
            "qm", "create", str(vmid), "--name", NAME_PREFIX + "vm", "--memory", "128", "--cores", "1", "--ostype", "l26", "--onboot", "0",
            "--kvm", str(int(Path("/dev/kvm").exists())), "--scsi0", f"{self.place()}:0,import-from={raw}",
            "--net0", f"virtio,bridge={self.bridge_name()}", timeout=600,
        )  # fmt: skip
        self._drop_temporary(str(raw))
        self.sync()
        return f"vm/{vmid}"

    # --- what a machine holds ---
    def content(self, guest: str) -> Any:
        """Its files, or the checksum of its disk. The machine is stopped."""
        kind, vmid = guest.split("/")
        if kind == "ct":
            with self.rootfs(int(vmid)) as root:
                return tree(root)
        digest = hashlib.sha256()
        with self._vm_disk(int(vmid)).open("rb") as file:
            while block := file.read(4 * MIB):
                digest.update(block)
        return digest.hexdigest()

    def change(self, guest: str) -> None:
        """Something its earlier backups do not have."""
        kind, vmid = guest.split("/")
        if kind == "ct":
            with self.rootfs(int(vmid)) as root:
                (root / "root" / "pbo-e2e" / "written since.txt").write_text("not in the backup\n", encoding="utf-8")
            return
        with self._vm_disk(int(vmid)).open("r+b") as file:
            invert(file, VM_BYTES // 2)

    def _vm_disk(self, vmid: int) -> Path:
        volume = (self.config("vm", vmid) or {})["scsi0"].split(",")[0]
        path = Path(self.sh("pvesm", "path", volume).stdout.strip())
        if path.suffix == ".qcow2":
            raise Skip("the disk of the VM is a qcow2 file: set STORAGE to a storage that keeps raw disks")
        if not path.exists():  # LVM: closed while the machine is stopped
            self.sh("lvchange", "--activate", "y", "--ignoreactivationskip", str(path))
        return path

    def macs(self, guest: str) -> set[str]:
        kind, vmid = guest.split("/")
        config = self.config(kind, int(vmid)) or {}
        return {match.upper() for key, value in config.items() if re.fullmatch(r"net\d+", key) for match in MAC.findall(value)}

    def volumes(self, vmid: int) -> list[str]:
        """What Proxmox keeps for this number on the storage of our machines."""
        return [line.split()[0] for line in self.sh("pvesm", "list", self.place(), "--vmid", str(vmid)).stdout.splitlines()[1:]]

    def check_stopped(self, guest: str) -> None:
        kind, vmid = guest.split("/")
        check_equal("machine after the restore", self.sh("qm" if kind == "vm" else "pct", "status", vmid).stdout.strip(), "status: stopped")
        check_equal("lock", self.lock_of(guest), None)

    def _drop_temporary(self, path: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            Path(path).unlink()
        self.state.drop("temporary", path)

    def all_guests(self) -> list[str]:
        return [self.container("a"), self.container("b"), self.machine()]

    # --- runs ---
    def _started(self, run_id: int) -> int:
        self.state.add("runs", run_id)
        if run_id not in self.run_ids:
            self.run_ids.append(run_id)
        return run_id

    def start_backup(self, guests: list[str], *, verify: bool = False, eject: bool = False) -> int:
        body = {"disk_id": self.disk_id, "confirmation": True, "vm_groups": guests, "verify_after_backup": verify, "auto_eject_after_success": eject}
        return self._started(int(self.api.post("/external-backups/run", body)["id"]))

    def start_verify(self) -> int:
        return self._started(int(self.api.post(f"/disks/{self.disk_id}/verify", {"confirmation": True})["run_id"]))

    def spare(self, name: str, kind: str) -> int:
        """A free number for a restore, which gives the machine the name of its original."""
        vmid = self.reserved["spare"] = self.new_guest(name, kind, self.reserved.get("spare"))
        self.state.set("restoring", vmid)
        return vmid

    def start_restore(self, copy: str, vmid: int | None = None, *, name: str | None = None) -> int:
        """To the number `vmid`; without one, over the existing machine called `name`."""
        body = {"disk_id": self.disk_id, "copy": copy, "replace": vmid is None, "vmid": None if vmid is None else str(vmid), "confirm_name": name, "confirmation": True}
        return self._started(int(self.api.post("/restores", body)["run_id"]))

    def refusal(self, copy: str, vmid: int | None = None, *, name: str | None = None) -> str:
        """The code of the refusal: PBO must not even start."""
        try:
            self.start_restore(copy, vmid, name=name)
        except ApiError as exc:
            return str(exc.code)
        return "accepted"

    def restored(self, copy: str, vmid: int | None = None, *, name: str | None = None) -> dict[str, Any]:
        """A restore that must succeed."""
        run = self.follow(self.start_restore(copy, vmid, name=name), timeout=1800)
        check(run["status"] == "success", f"the restore of {copy} succeeds", f"{run['status']}, {run['current_step']}: {run['message']}")
        return run

    def interruptible_restore(self, copy: str, vmid: int, *, written: bool = True) -> int:
        """The restore of the VM, not finished: it wrote something, or its task has just started."""
        run_id = self.start_restore(copy, vmid)

        def under_way(run: dict[str, Any]) -> bool:
            if written:
                return run["restoration"]["status"] == "running" and (run["restoration"]["written_bytes"] or 0) > 0
            return any("restore task started" in line for line in self.journal(run_id))

        run = self.follow(run_id, until=under_way)
        if run["status"] not in ("pending", "running"):
            check(run["status"] == "success", "the restore starts", f"{run['status']}: {run['message']}")
            raise Skip("the restore ended before it could be interrupted: this disk is too fast")
        return run_id

    def check_nothing_left(self, run_id: int, vmid: int) -> None:
        """PBO removed the unfinished machine by itself. Only a machine that still has
        the `create` lock of Proxmox is left to the operator, with the exact commands."""

        def known() -> dict[str, Any] | None:
            item = self.api.get(f"/external-backups/runs/{run_id}")["restoration"]
            return item if item["outcome"] and not item["clean_pending"] else None

        item = self.wait("PBO says what is left of the unfinished machine", known, 180)
        config = self.config("vm", vmid) or self.config("ct", vmid) or {}
        if config.get("lock") == "create":
            check_equal("what PBO says of a locked machine", item["outcome"], "left")
            for command in item["commands"]:
                ours = rf"(?:qm|pct) (?:unlock|destroy) {vmid}|pvesm free \S+[:/](?:vm|subvol)-{vmid}-\S+"
                check(re.fullmatch(ours, command), f"a command about machine {vmid} only", command)
                self.say(f"command shown by PBO: {command}")
                self.sh(*command.split(), timeout=300)
        else:
            check_equal("what PBO says is left, and its commands", (item["outcome"], item["commands"]), ("removed", []))
        check_equal(f"what is left of machine {vmid}", (self.config("vm", vmid), self.config("ct", vmid), self.volumes(vmid)), (None, None, []))

    def check_same(self, found: Any, expected: Any) -> None:
        """Two answers of `content`."""
        if isinstance(expected, str):
            check_equal("checksum of the disk", found, expected)
            return
        check(len(expected) > 100, "the original container has files", len(expected))
        different = sorted(name for name in expected.keys() | found.keys() if expected.get(name) != found.get(name))
        check(not different, f"{len(expected)} identical files", f"{len(different)} differ: {different[:5]}")

    def _forget_restore(self, vmid: int) -> None:
        self.settle()  # nothing of ours goes on under this number
        self.destroy_guest(vmid)

    def check_new_number(self, original: str, copy: str) -> None:
        kind, number = original.split("/")
        config = self.config(kind, int(number))
        vmid = self.spare(self.state["guests"][number]["name"].removeprefix(NAME_PREFIX), kind)
        restored = f"{kind}/{vmid}"
        try:
            self.restored(copy, vmid)
            self.check_stopped(restored)
            self.check_same(self.content(restored), self.content(original))
            check(self.macs(restored) and not self.macs(restored) & self.macs(original), "a new MAC address", f"{self.macs(restored)}, original {self.macs(original)}")
            check_equal("original machine", self.config(kind, int(number)), config)
        finally:
            self.destroy_guest(vmid)
            self.sync()

    def check_replaced(self, guest: str, copy: str) -> None:
        kind, vmid = guest.split("/")
        expected, macs = self.content(guest), self.macs(guest)
        self.state.set("restoring", int(vmid))
        try:
            self.change(guest)
            check(self.content(guest) != expected, "the machine is no longer the one of its backup", "the same content")
            self.restored(copy, name=self.state["guests"][vmid]["name"])
            self.check_stopped(guest)
            self.check_same(self.content(guest), expected)
            check_equal("MAC address", self.macs(guest), macs)
            check(self.config(kind, int(vmid)) and len(self.volumes(int(vmid))) == 1, "one volume left", self.volumes(int(vmid)))
            self.state.set("restoring", None)
        except Exception:  # changed, or lost: the next scenarios need a machine like its backups
            self.settle()
            self.destroy_guest(int(vmid))
            raise

    def check_cancelled_restore(self, copy: str) -> None:
        """`copy`: of the VM."""
        vmid = self.spare("vm", "vm")
        try:
            run_id = self.interruptible_restore(copy, vmid)
            self.api.post(f"/external-backups/runs/{run_id}/cancel")
            run = self.follow(run_id, timeout=600)
            check_equal("end of the run", run["current_step"], "cancelled")
            self.check_nothing_left(run_id, vmid)
        finally:
            self._forget_restore(vmid)

    def check_restored_across_a_restart(self, vm: str, copy: str) -> None:
        expected = self.content(vm)

        def attempt() -> bool:
            vmid, since = self.spare("vm", "vm"), time.time() - 1
            try:
                run_id = self.interruptible_restore(copy, vmid, written=False)
                stopped = self.restart_pbo()
                run = self.follow(run_id, timeout=1800)
                check_equal("end of the run", (run["status"], run["restoration"]["status"]), ("success", "done"))
                tasks = self.tasks(f"vm/{vmid}", since, "qmrestore")
                check_equal("restore tasks", [task.get("status") for task in tasks], ["OK"])
                self.check_stopped(f"vm/{vmid}")
                self.check_same(self.content(f"vm/{vmid}"), expected)
                check_equal("volumes of the machine", len(self.volumes(vmid)), 1)
                check_equal("what PBO says is left", (run["restoration"]["commands"], run["restoration"]["clean_pending"]), ([], False))
                if outlived := self.outlived(tasks[0], stopped):
                    check(any("PBO follows it again" in line for line in self.journal(run_id)), "the journal says that the run goes on", "nothing about a restart")
                return outlived
            finally:
                self._forget_restore(vmid)

        self.across_a_restart(attempt)

    def follow(self, run_id: int, until: Callable[[dict[str, Any]], Any] | None = None, timeout: float = 900) -> dict[str, Any]:
        """The run once it is over, or once `until` holds."""
        last: dict[str, Any] = {}

        def probe() -> dict[str, Any] | None:
            last.update(self.api.get(f"/external-backups/runs/{run_id}"))
            return dict(last) if last["status"] in ("success", "failed") or (until and until(last)) else None

        run = self.wait(f"run {run_id} goes on", probe, timeout, every=0.5, observed=lambda: f"status={last.get('status')} step={last.get('current_step')}")
        self.adopt(run_id)
        return run

    def journal(self, run_id: int) -> list[str]:
        entries = self.api.get(f"/external-backups/runs/{run_id}/log")["entries"]
        return [f"{entry.get('at') or ''} {entry.get('level') or ''} {entry.get('text') or ''}".strip() for entry in entries]

    def adopt(self, run_id: int) -> None:
        """Writes down the exact name of each file this run made."""
        for line in self.journal(run_id):
            if match := ARCHIVE_LINE.search(line):
                self.own(match["name"])

    def own(self, name: str) -> None:
        match = BACKUP.fullmatch(name)
        if match and int(match["vmid"]) in self.state["ids"]:
            self.state.add("files", name)

    def own_logs(self) -> None:
        """vzdump leaves a `.log` after a failure. Ours: our numbers, since our first run."""
        moments = []
        for run_id in self.state["runs"]:
            with contextlib.suppress(ApiError):
                run = self.api.get(f"/external-backups/runs/{run_id}")
                moments.append(timestamp(run["started_at"] or run["created_at"]))
        for name in self._entries():
            match = FAILED_LOG.fullmatch(name)
            if match and moments and int(match["vmid"]) in self.state["ids"] and time.mktime(time.strptime(match["at"], "%Y_%m_%d-%H_%M_%S")) >= min(moments) - 2:
                self.state.add("files", name)

    def backup(self, guests: list[str], *, verify: bool = False, eject: bool = False) -> dict[str, Any]:
        """A backup that must succeed."""
        self.usable_disk()
        run = self.follow(self.start_backup(guests, verify=verify, eject=eject))
        check(run["status"] == "success", f"backup of {', '.join(guests)} succeeds", f"{run['status']}, {run['current_step']}: {run['message']}")
        return run

    def need_copies(self, guests: list[str], count: int = 1) -> None:
        """At least `count` verified copies of each machine on the disk."""
        self.mount()
        for _ in range(count):
            if missing := [guest for guest in guests if len(self.verified(guest)) < count]:
                self.backup(missing, verify=True)

    def interruptible(self, guest: str) -> int:
        """A copy of the VM, well started and not finished."""
        vmid = int(guest.split("/")[1])
        self.usable_disk()
        run_id = self.start_backup([guest])
        run = self.follow(run_id, until=lambda _run: self.writing(vmid) >= STARTED_BYTES)
        if run["status"] not in ("pending", "running"):
            check(run["status"] == "success", "the copy starts", f"{run['status']}: {run['message']}")
            raise Skip("the copy ended before it could be interrupted: this disk is too fast")
        return run_id

    def tasks(self, guest: str, since: float, kind: str = "vzdump") -> list[dict[str, Any]]:
        """Tasks of this machine, asked to Proxmox."""
        args = ("--typefilter", kind, "--vmid", guest.split("/")[1], "--since", str(int(since)), "--source", "all", "--output-format", "json")
        return json.loads(self.sh("pvesh", "get", f"/nodes/{self.node}/tasks", *args).stdout)

    @contextlib.contextmanager
    def retention(self, keep_last: int) -> Iterator[dict[str, Any]]:
        """Another retention for a moment. The former one is written down first."""
        if not self.state["retention"]:
            self.state.set("retention", self.disk()["effective_retention"])
        wanted = {"keep_last": keep_last, "keep_weekly": None, "keep_monthly": None}
        try:
            self.api.call("PATCH", f"/disks/{self.disk_id}", {"retention": wanted})
            yield wanted
        finally:
            self.restore_retention()

    def restore_retention(self) -> None:
        if self.state["retention"]:
            wanted = self.state["retention"]
            self.wait("PBO takes the former retention back", lambda: self.api.call("PATCH", f"/disks/{self.disk_id}", {"retention": wanted}), 120)
            self.state.set("retention", None)

    # --- PBO itself ---
    def in_pbo(self, *args: str, timeout: float = 120, check: bool = True) -> Any:
        return self.sh("pct", "exec", self.env["PBO_CTID"], "--", *args, timeout=timeout, check=check)

    def restart_pbo(self) -> int:
        """When PBO had really stopped, in whole seconds, like the end of a Proxmox task:
        the container and this host have the same clock."""
        begun = int(time.time())
        self.in_pbo("systemctl", "restart", "pbo.service")
        shown = self.in_pbo("systemctl", "show", "pbo.service", "--timestamp=unix", "--property=InactiveEnterTimestamp", "--value").stdout.strip()
        stopped = int(shown.removeprefix("@")) if re.fullmatch(r"@\d+", shown) else 0
        check(begun <= stopped <= time.time(), "systemd says when PBO stopped", shown or "nothing")
        self.wait("PBO answers after its restart", lambda: self.api.get("/system/about"), 180)
        return stopped

    def across_a_restart(self, attempt: Callable[[], bool]) -> None:
        """`attempt` restarts PBO during a task of Proxmox, checks the result and tidies
        up. It says whether the task outlived PBO: only then was there something to
        take over. PBO finishes its work while it stops, up to some seconds."""
        for number in range(1, RESTART_TRIES + 1):
            if attempt():
                return
            self.say(f"try {number} of {RESTART_TRIES}: the task ended before PBO had stopped. The result is right, but nothing was taken over")
        raise Skip(f"nothing to take over in {RESTART_TRIES} tries: the task always ended before PBO had stopped")

    @staticmethod
    def outlived(task: dict[str, Any], stopped: int) -> bool:
        """Whole seconds: within the same one, nobody knows which came first."""
        return int(task["endtime"]) > stopped

    # --- the PBS mode: accounts, role and storage in Proxmox ---
    def has_access(self, what: str) -> bool:
        if what == "token" and not self.has_access("user"):
            return False
        path, key, name = ACCESS[what]
        return name in {str(item.get(key)) for item in json.loads(self.sh("pvesh", "get", path, "--output-format", "json").stdout)}

    def add_access(self, what: str, *command: str) -> str:
        """Written down first. Its output may hold a secret: it is given back, never shown."""
        if self.has_access(what):
            raise RuntimeError(f"{what} {ACCESS[what][2]} already exists in Proxmox: left alone")
        self.state.add("access", what)
        return self.sh(*command).stdout

    def remove_access(self, what: str) -> None:
        if what not in self.state["access"]:
            raise RuntimeError(f"{what} {ACCESS[what][2]} is not in the state file: left alone")
        if self.has_access(what):
            if what == "storage":
                known = json.loads(self.sh("pvesh", "get", f"/storage/{PBS_STORAGE}", "--output-format", "json").stdout)
                if (known.get("type"), known.get("datastore")) != ("pbs", PBS_DATASTORE):
                    raise RuntimeError(f"storage {PBS_STORAGE} is no longer the one the bench created: left alone")
                self.sh("pvesm", "remove", PBS_STORAGE)
            elif what == "token":
                self.sh("pveum", "acl", "delete", "/", "--tokens", f"{PVE_USER}!{PVE_TOKEN}", "--roles", PVE_ROLE, check=False)
                self.sh("pveum", "user", "token", "remove", PVE_USER, PVE_TOKEN)
            elif what == "user":
                self.sh("pveum", "acl", "delete", "/", "--users", PVE_USER, "--roles", PVE_ROLE, check=False)
                self.sh("pveum", "user", "delete", PVE_USER)
            else:
                self.sh("pveum", "role", "delete", PVE_ROLE)
            if self.has_access(what):
                raise RuntimeError(f"{what} {ACCESS[what][2]} is still there")
        self.state.drop("access", what)

    def stop_tasks(self) -> None:
        """The restores our PBO started: those of its token, and no other."""

        def active() -> list[str]:
            tasks = json.loads(self.sh("pvesh", "get", f"/nodes/{self.node}/tasks", "--source", "active", "--output-format", "json").stdout)
            return [str(task["upid"]) for task in tasks if str(task.get("user")).startswith(PVE_USER) and not task.get("endtime")]

        for upid in active():
            self.sh("pvesh", "delete", f"/nodes/{self.node}/tasks/{upid}")
        self.wait("the tasks of the new PBO are over", lambda: not active(), 120)

    def pbs_steps(self) -> list[tuple[str, Callable[[], Any]]]:
        """In this order: the PBO that could start something, what it started, what
        Proxmox knows of the PBS, and the PBS at last."""

        def named(name: str) -> list[tuple[str, Callable[[], Any]]]:
            found = [int(vmid) for vmid, known in self.state["guests"].items() if known["name"] == NAME_PREFIX + name]
            return [(f"machine {vmid}", lambda vmid=vmid: self.destroy_guest(vmid)) for vmid in found]

        steps = named("install")
        if self.state["access"]:
            steps.append(("restores in progress", self.stop_tasks))
        steps += [(f"{what} {ACCESS[what][2]}", lambda what=what: self.remove_access(what)) for what in ACCESS if what in self.state["access"]]
        return steps + named("pbs")

    # --- the end ---
    def settle(self) -> None:
        """After a scenario: no run of ours goes on, our machines are not locked."""
        for run_id in self.run_ids:
            self.end_run(run_id)
        if (guest := self._find("vm")) and self.lock_of(guest) == "snapshot":
            self.sh("qm", "unlock", guest.split("/")[1])

    def end_run(self, run_id: int) -> None:
        try:
            run = self.api.get(f"/external-backups/runs/{run_id}")
            if run["status"] in ("pending", "running"):
                if run["cancellable"]:
                    self.api.post(f"/external-backups/runs/{run_id}/cancel")
                self.follow(run_id, timeout=600)
        except ApiError as exc:
            if exc.status != 404:
                raise

    def cleanup(self, *, keep: bool = False) -> list[str]:
        """Removes what the state file holds, and nothing else. Returns the problems;
        what could not be removed stays in the file, for the next start."""
        problems: list[str] = []
        # Scenarios 26 and 27 alone use neither the disk nor the PBO under test.
        used = any(self.state[key] for key in ("runs", "files", "plannings", "retention")) or self.baseline is not None

        def attempt(what: str, action: Callable[[], Any]) -> None:
            try:
                action()
            except Exception as exc:  # noqa: BLE001 - one failure must not keep the rest
                problems.append(f"{what}: {exc}")
                self.say(f"cleanup, {what}: {exc}")

        for run_id in list(self.state["runs"]):
            attempt(f"run {run_id}", lambda run_id=run_id: (self.end_run(run_id), self._adopt_known(run_id)))
        for event_id in list(self.state["plannings"]):
            attempt(f"planning {event_id}", lambda event_id=event_id: self.delete_planning(event_id))
        attempt("retention", self.restore_retention)
        if not keep:
            for what, action in self.pbs_steps():
                attempt(what, action)
            if used and (self.state["files"] or self.state["guests"]):
                attempt("mount", self.mount)
            if used and self.mounted():
                attempt("logs of failed copies", self.own_logs)
                for name in list(self.state["files"]):
                    attempt(f"backup {name}", lambda name=name: self.remove_copy(name))
                attempt("contents", self.refresh_contents)
            for vmid in list(self.state["guests"]):
                attempt(f"machine {vmid}", lambda vmid=vmid: self.destroy_guest(int(vmid)))
            if used:
                attempt("inventory", self.sync)
        for path in list(self.state["temporary"]):
            attempt(path, lambda path=path: self._drop_temporary(path))
        if used:
            attempt("disk", self.close_disk)
        if not keep:  # last: closing the disk adds an eject to the history
            for run_id in list(self.state["runs"]):
                attempt(f"history of run {run_id}", lambda run_id=run_id: self.delete_run(run_id))
        if not problems and not keep and not self.state["guests"] and not self.state["files"]:
            self.state.set("ids", [])
            self.state.set("verify_recommended", None)
        return problems

    def _adopt_known(self, run_id: int) -> None:
        try:
            self.adopt(run_id)
        except ApiError as exc:
            if exc.status != 404:
                raise

    def delete_planning(self, event_id: int) -> None:
        try:
            self.api.call("DELETE", f"/planning/events/{event_id}")
        except ApiError as exc:
            if exc.status != 404:
                raise
        self.state.drop("plannings", event_id)

    def delete_run(self, run_id: int) -> None:
        try:
            self.api.call("DELETE", f"/external-backups/runs/{run_id}")
        except ApiError as exc:
            if exc.status != 404:
                raise
        self.state.drop("runs", run_id)

    def close_disk(self) -> None:
        """Unmounted, plugged in, and usable by PBO."""
        if self.mounted():
            self.eject()
        if self.state["verify_recommended"] is False:
            self.api.post(f"/disks/{self.disk_id}/verify/dismiss")
        self.state.set("verify_recommended", None)
        self.usable_disk()


def timestamp(text: str) -> float:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()


def invert(file: Any, offset: int) -> None:
    """Changes 16 bytes, for good."""
    file.seek(offset)
    block = file.read(16)
    file.seek(offset)
    file.write(bytes(byte ^ 0xFF for byte in block))
    file.flush()
    os.fsync(file.fileno())


def tree(root: Path) -> dict[str, tuple[Any, ...]]:
    """Each file of a container: kind, rights, owner, content."""
    found: dict[str, tuple[Any, ...]] = {}
    for folder, folders, files in os.walk(root):
        for name in (*folders, *files):
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if re.match(r"(?:tmp|var/tmp)/.|var/run/.*\.pid$|run/.*\.pid$", relative):
                continue  # vzdump leaves these out on purpose
            if relative == "etc/vzdump" or relative.startswith("etc/vzdump/"):
                continue  # vzdump adds it to the archive: pct.conf, pct.fw
            if relative == ".pxarexclude-cli":
                continue  # the client of PBS adds it at the root: the list of what vzdump leaves out
            info = path.lstat()
            content: Any = None
            if stat.S_ISREG(info.st_mode):
                with path.open("rb") as file:
                    digest = hashlib.sha256()
                    while block := file.read(MIB):
                        digest.update(block)
                content = digest.hexdigest()
            elif stat.S_ISLNK(info.st_mode):
                content = os.readlink(path)
            found[relative] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid, content)
    return found


def certificate_print(pem: str) -> str:
    """SHA-256 of the first certificate of a file, without colons."""
    first = re.search(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", pem, re.DOTALL)
    check(first, "a certificate", "none in this file")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(first[0])).hexdigest()  # type: ignore[index]


def plain(fingerprint: str) -> str:
    return fingerprint.replace(":", "").lower()


def colons(fingerprint: str) -> str:
    return ":".join(fingerprint[at : at + 2] for at in range(0, len(fingerprint), 2)).upper()


def address_towards(address: str) -> str:
    """The address of this host, as that one sees it. Nothing is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((address, 9))
        return probe.getsockname()[0]


def documented_privileges(text: str) -> str:
    """The role PBO as an operator copies it from docs/PERMISSIONS.md."""
    found = set(re.findall(r'^pveum role (?:add|modify) PBO --privs "([A-Za-z.,]+)"$', text, re.MULTILINE))
    check(len(found) == 1, "one list of privileges in docs/PERMISSIONS.md", sorted(found))
    return found.pop()


@dataclass
class NewPbs:
    vmid: int
    address: str
    fingerprint: str
    password: str = field(repr=False)  # of root@pam, given once to the wizard
    token: str  # of the Proxmox storage
    secret: str = field(repr=False)


class PbsMode(Bench):
    """A second PBO, disposable, in PBS mode, driven with the same tools. The machines
    are in the common state file; the runs are its own and go with it. It uses neither
    the PBO under test nor the USB disk."""

    def __init__(self, main: Bench, vmid: int, api: Api, pbs: NewPbs) -> None:
        super().__init__({**main.env, "PBO_CTID": str(vmid)}, api, main.state, main.console, main.bridge, main.stop, main.sh)
        self.node, self.reserved, self.pbs = main.node, main.reserved, pbs
        self.disk_id = None  # type: ignore[assignment]  # a restore from the datastore names no disk
        self._place = main.place()
        self._used_ids = main._used_ids  # type: ignore[method-assign]  # the numbers with backups on the USB disk too

    def _started(self, run_id: int) -> int:
        self.run_ids.append(run_id)
        return run_id

    def adopt(self, run_id: int) -> None:
        """No file on the USB disk."""

    def sync(self) -> None:
        super().sync()
        self.wait("PBO reads the backups", lambda: not self.api.post("/integrations/pbs/sync", timeout=120).get("already_running"), 120)

    # --- the backups, as Proxmox lists them ---
    def saved(self, guest: str) -> list[str]:
        """Names like "ct/990/2026-12-26T10:00:00Z", oldest first."""
        lines = self.sh("pvesm", "list", PBS_STORAGE, "--vmid", guest.split("/")[1]).stdout.splitlines()[1:]
        names = [line.split()[0].removeprefix(f"{PBS_STORAGE}:backup/") for line in lines if line.strip()]
        return sorted(name for name in names if name.startswith(guest + "/"))

    def save(self, guest: str) -> str:
        """Proxmox backs it up in this PBS; the name of the backup."""
        before = self.saved(guest)
        self.sh("vzdump", guest.split("/")[1], "--storage", PBS_STORAGE, "--mode", "stop", timeout=1800)
        new = [name for name in self.saved(guest) if name not in before]
        check_equal(f"new backups of {guest} in PBS", len(new), 1)
        return new[0]

    def need_backup(self, guest: str) -> str:
        found = self.saved(guest)
        return found[-1] if found else self.save(guest)

    def check_seen(self, guests: list[str]) -> None:
        """The inventory and the resources of PBO, against what Proxmox lists."""
        machines = {f"{item['vm_type']}/{item['external_id']}": item for item in self.api.get("/vms")}
        inventory = {item["vm_id"]: item for item in self.api.get("/integrations/pbs/inventory")}
        for guest in guests:
            check(guest in machines, f"{guest} in the resources", sorted(machines))
            item = machines[guest]
            listed = inventory.get(item["id"]) or {}
            name, taken = self.state["guests"][guest.split("/")[1]]["name"], timestamp(self.saved(guest)[-1].rpartition("/")[2])
            check_equal(f"{guest} in the resources", (item["name"], timestamp(item["last_backup_at"] or "1970-01-01T00:00:00Z")), (name, taken))
            check_equal(f"{guest} in the inventory", (listed.get("name"), listed.get("protected"), timestamp(listed.get("last_backup_at") or "1970-01-01T00:00:00Z")), (name, True, taken))
            offered = [copy["copy"] for copy in self.api.get(f"/restores/copies?guest={guest}") if copy["restorable"]]
            check_equal(f"backups of {guest} offered for a restore", sorted(offered), self.saved(guest))

    # --- restores ---
    def verifications(self) -> dict[str, str]:
        """The verifications PBS did, asked to PBS itself: task -> its end."""
        listed = self.sh("pct", "exec", str(self.pbs.vmid), "--", "proxmox-backup-manager", "task", "list", "--all", "true", "--output-format", "json").stdout
        return {task["upid"]: str(task.get("status")) for task in json.loads(listed) if str(task.get("worker_type")).startswith("verif")}

    def check_verified_then_replaced(self, guest: str, copy: str) -> None:
        before = self.verifications()
        self.check_replaced(guest, copy)
        done = [status for upid, status in self.verifications().items() if upid not in before]
        check_equal(f"verifications of PBS before {guest} was replaced", done, ["OK"])

    def damage(self, copy: str) -> None:
        if not re.fullmatch(r"ct/\d{3}/[0-9TZ:-]+", copy):
            raise ValueError(copy)
        self.sh("pct", "exec", str(self.pbs.vmid), "--", "python3", "-I", "-c", DAMAGE, f"/srv/{PBS_DATASTORE}", copy)

    def check_damaged(self, guest: str) -> None:
        """A backup PBS has not read yet, so that only the verification can find it. The
        other backups of this machine share its content: they are damaged too."""
        copy, vmid, since = self.save(guest), guest.split("/")[1], time.time() - 1
        name, config, content = self.state["guests"][vmid]["name"], self.config("ct", int(vmid)), self.content(guest)
        self.damage(copy)
        run = self.follow(self.start_restore(copy, name=name), timeout=1800)
        check_equal("end of the run", (run["status"], run["current_step"]), ("failed", "restore_copy_damaged"))
        check_equal("restore tasks of Proxmox", self.tasks(guest, since, "vzrestore"), [])
        check_equal("machine to replace", self.config("ct", int(vmid)), config)
        self.check_same(self.content(guest), content)
        spare = self.spare(name.removeprefix(NAME_PREFIX), "ct")
        try:
            check_equal("the damaged backup to a new number", self.refusal(copy, spare), "copy_damaged")
            check_equal("the damaged backup over the machine", self.refusal(copy, name=name), "copy_damaged")
        finally:
            self._forget_restore(spare)


# --- scenarios ----------------------------------------------------------------------------------------

SCENARIOS: dict[int, tuple[str, Callable[..., None]]] = {}


def scenario(number: int, title: str) -> Callable[[Callable[..., None]], Callable[..., None]]:
    def register(method: Callable[..., None]) -> Callable[..., None]:
        if number in SCENARIOS:
            raise ValueError(f"scenario {number} exists twice")
        SCENARIOS[number] = (title, method)
        return method

    return register


class Scenarios(Bench):
    """Each one prepares what it needs: any of them can be played alone."""

    sha = ""
    _pbs: PbsMode | None = None
    _pbs_reason = ""  # why there is none

    def download(self) -> tuple[Path, Path]:
        """The archive of the commit, and the sums of what an installation must hold."""
        if not SHA.fullmatch(self.sha):
            raise Skip("no commit given (--sha)")
        source = WORK / "source.tar.gz"
        manifest = WORK / "manifest"
        for path in (source, manifest):
            self.state.add("temporary", str(path))
        url = f"https://codeload.github.com/{self.env['REPO']}/tar.gz/{self.sha}"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "pbo-e2e"}), timeout=120) as answer, source.open("wb") as file:
            shutil.copyfileobj(answer, file)
        lines = []
        with tarfile.open(source) as archive:
            check_equal("commit written in the archive of GitHub", archive.pax_headers.get("comment"), self.sha)
            for member in archive:
                path = member.name.partition("/")[2]
                if member.isfile() and path.startswith(("apps/api/app/", "apps/agent/src/", "scripts/install/")):
                    lines.append(f"{hashlib.sha256(archive.extractfile(member).read()).hexdigest()}  {path}\n")  # type: ignore[union-attr]
        manifest.write_text("".join(lines), encoding="utf-8")
        return source, manifest

    @scenario(1, "Update PBO and its agent to the commit")
    def update(self) -> None:
        source, manifest = self.download()
        inside = "/root/pbo-e2e.tar.gz"
        try:
            self.sh("pct", "push", self.env["PBO_CTID"], str(source), inside)
            self.sh("pct", "push", self.env["PBO_CTID"], str(manifest), inside + ".sums")
            done = self.in_pbo("env", "HOME=/root", "/usr/local/bin/pbo-update", "--tarball", inside, "--force", timeout=1500, check=False)
            self.say(done.stdout, quiet=True)
            if done.returncode:
                raise Blocking("`update` ends well", one_line(" | ".join(done.stdout.splitlines()[-4:])))
            sums = self.in_pbo("sh", "-c", f"cd /opt/pbo && sha256sum -c --quiet {inside}.sums", check=False)
            if sums.returncode:
                raise Blocking("the installed files are the ones of the commit", one_line(sums.stdout))
        finally:
            self.in_pbo("rm", "-f", inside, inside + ".sums", check=False)
        agent = self.wait("the host agent has the build of this version", self._agent_up_to_date, 300, observed=lambda: self.api.get("/agents/updates")["agents"])
        build = Path("/opt/pbo-agent/current/BUILD_ID").read_text(encoding="ascii").strip()
        check_equal("build of the agent on the host", build, agent["build_id"])
        check_equal("mode after the update", self.api.get("/system/version")["backup_mode"], "direct")
        errors = [line for line in self.service_journals() if re.search(r"\b(?:ERROR|CRITICAL)\b|Traceback", line)]
        check(not errors, "no error in the journals since the start of the services", f"{len(errors)}: {one_line(errors[0] if errors else '')}")

    def _agent_up_to_date(self) -> dict[str, Any] | None:
        agents = self.api.get("/agents/updates")["agents"]
        return next((agent for agent in agents if agent["role"] == "host" and agent["state"] == "up_to_date"), None)

    def service_journals(self) -> list[str]:
        """PBO and its agent, since each was last started."""
        lines = []
        for unit, call in (("pbo.service", self.in_pbo), ("pbo-agent.service", self.sh)):
            invocation = call("systemctl", "show", unit, "--property=InvocationID", "--value").stdout.strip()
            check(re.fullmatch(r"[0-9a-f]{32}", invocation), f"{unit} runs", invocation or "not started")
            lines += call("journalctl", "--no-pager", "--output=short-iso", f"_SYSTEMD_INVOCATION_ID={invocation}").stdout.splitlines()
        return lines

    @scenario(2, "Plug the disk: a backup unlocks and mounts it by itself")
    def plug_and_mount(self) -> None:
        guest = self.container("a")
        if self.mounted():
            self.eject()
        try:
            disk = self.plug()
        except CheckFailed as exc:
            raise Blocking(exc.expected, exc.observed) from None
        check_equal("state of the disk once plugged in", disk["direct_disk"]["state"], "locked")
        check_equal("mount on the host", self.mounted(), None)
        self.backup([guest])
        source = self.mounted()
        check(source and source.startswith("/dev/mapper/pbo-"), "the host sees the encrypted volume mounted", source)
        status = self.sh("pvesm", "status", "--storage", self.storage).stdout
        check(re.search(rf"^{re.escape(self.storage)}\s+dir\s+active\s", status, re.MULTILINE), f"pvesm: {self.storage} active", one_line(status))

    @scenario(3, "Backup with verification: every copy is good, nothing left behind")
    def verified_backup(self) -> None:
        guests = self.all_guests()
        self.mount()
        before = self.copies()
        run = self.backup(guests, verify=True)
        machines = {item["group"]: (item["status"], item["verify_result"]) for item in run["machines"]}
        check_equal("result of each machine", machines, {guest: ("done", "ok") for guest in guests})
        new = [name for name in self.copies() if name not in before]
        check_equal("new files on the disk", len(new), len(guests))
        self.check_sums(new)
        self.check_no_debris()
        check_equal("locks", {guest: self.lock_of(guest) for guest in guests}, dict.fromkeys(guests))

    @scenario(4, "Retention at 1: only the new copy, the protected one and the manual one stay")
    def keep_one(self) -> None:
        guests = self.all_guests()
        a, b, _vm = guests
        self.need_copies([a], 2)
        self.need_copies(guests)
        protected = self.copies(a)[0]
        output = self.sh("vzdump", b.split("/")[1], "--storage", self.storage, "--mode", "snapshot", "--compress", "zstd", "--prune-backups", "keep-all=1", timeout=600).stdout
        found = ARCHIVE_LINE.search(output)
        check(found, "vzdump names its file", one_line(output[-300:]))
        manual = found["name"]  # type: ignore[index]
        self.own(manual)
        self.protect(protected, True)
        try:
            self.refresh_contents()
            before = self.copies()
            leaving = [name for name in before if name not in (protected, manual)]
            with self.retention(1) as wanted:
                preview = self.api.post(f"/disks/{self.disk_id}/retention/preview", {"retention": wanted})
                announced = {item["group"]: item["deleted"] for item in preview["groups"] if item["group"] in guests}
                self.backup(guests)
            after = self.copies()
            new = [name for name in after if name not in before]
            check_equal("new copies", len(new), len(guests))
            check_equal("copies on the disk", sorted(after), sorted([*new, protected, manual]))
            check_equal("copies deleted, as the preview announced", sum(announced.values()), len(leaving))
            for name in leaving:
                self.state.drop("files", name)
        finally:
            self.protect(protected, False)

    @scenario(5, "A locked machine fails alone: the others are copied, the disk is ejected")
    def locked_machine(self) -> None:
        a, b, vm = guests = self.all_guests()
        self.need_copies(guests)
        before, sums = self.copies(vm), self.verified(vm)
        self.sh("qm", "set", vm.split("/")[1], "--lock", "snapshot")
        check_equal("lock of the VM", self.lock_of(vm), "snapshot")
        try:
            run = self.follow(self.start_backup(guests, eject=True))
        finally:
            self.sh("qm", "unlock", vm.split("/")[1])
        machines = {item["group"]: (item["status"], item["code"]) for item in run["machines"]}
        check_equal("result of each machine", machines, {a: ("done", None), b: ("done", None), vm: ("failed", "guest_locked")})
        check_equal("end of the run", (run["status"], run["current_step"]), ("failed", "copy_partial"))
        check(run["progress_percent"] in (None, 100), "no percentage left in the middle", run["progress_percent"])
        check_equal("disk", self.disk()["status"], "ejected")
        check_equal("mount on the host", self.mounted(), None)
        self.mount()
        self.check_intact(before, sums)

    @scenario(6, "Disk unplugged during a verification: interrupted, nothing damaged")
    def unplug_verification(self) -> None:
        self.need_copies(self.all_guests())
        self.trim()
        damaged = self.disk()["damaged_snapshots"] or []
        run_id = self.start_verify()
        run = self.follow(run_id, until=lambda run: run["current_step"] == "verify" and (run["downloaded_bytes"] or 0) > 0)
        if run["status"] not in ("pending", "running"):
            raise Skip("the verification ended before the disk could be unplugged")
        self.unplug()
        run = self.follow(run_id, timeout=300)
        check_equal("end of the run", (run["status"], run["interrupted"], run["current_step"]), ("failed", "during_verify", "disk_pulled"))
        check_equal("damaged copies", self.disk()["damaged_snapshots"] or [], damaged)
        self.plug()
        run = self.follow(self.start_verify(), timeout=1800)
        check_equal("damaged copies after a full verification", self.disk()["damaged_snapshots"] or [], damaged)
        check(damaged or run["status"] == "success", "the verification succeeds", f"{run['status']}: {run['message']}")
        self.check_sums(self.copies())

    @scenario(7, "Disk unplugged during a copy: the rest is cleaned, the old copies are intact")
    def unplug_copy(self) -> None:
        vm = self.machine()
        self.need_copies([vm])
        before, sums = self.copies(), self.verified()
        run_id = self.interruptible(vm)
        self.unplug()
        run = self.follow(run_id, timeout=300)
        check_equal("end of the run", (run["status"], run["interrupted"], run["current_step"]), ("failed", "during_copy", "disk_pulled"))
        self.plug()
        self.mount()
        self.wait("the unfinished file is removed after the mount", lambda: not self.debris(), 120, observed=self.debris)
        check_equal("copies on the disk", self.copies(), before)
        self.check_intact(before, sums)
        self.wait("Proxmox unlocks the VM", lambda: self.lock_of(vm) is None, 60, observed=lambda: self.lock_of(vm))

    @scenario(8, "A corrupted copy is found, kept by the retention, deleted from PBO")
    def corrupted_copy(self) -> None:
        a = self.container("a")
        self.trim()
        self.need_copies([a])
        victim = self.verified(a)[-1]
        self.corrupt(victim)
        run = self.follow(self.start_verify(), timeout=1800)
        check_equal("end of the verification", run["current_step"], "copy_damaged")
        found = self._damaged(victim)
        check(found and found["kind"] == "damaged", f"{victim} is damaged", found)
        with self.retention(1):
            self.backup([a])
        check(victim in self.copies(a), "the retention keeps the damaged copy", self.copies(a))
        check(self._damaged(victim), "the copy is still shown as damaged", "no longer in the list")
        self.api.call("DELETE", f"/disks/{self.disk_id}/copies/{found['copy_id']}", timeout=300)
        check(not (self.dump / victim).exists(), "the damaged copy is deleted from PBO", "the file is still there")
        check_equal("damaged copy after the deletion", self._damaged(victim), None)
        self.state.drop("files", victim)

    def corrupt(self, name: str) -> None:
        if not self.state.owns_file(name):
            raise RuntimeError(f"{name} is not in the state file: not modified")
        with (self.dump / name).open("r+b") as file:
            invert(file, file.seek(0, os.SEEK_END) // 2)

    def _damaged(self, name: str) -> dict[str, Any] | None:
        return next((item for item in self.disk()["damaged_snapshots"] or [] if item["file"] == name), None)

    @scenario(9, "PBO restarted during a copy: one single task, the run goes on")
    def restart_during_copy(self) -> None:
        vm = self.machine()
        self.mount()

        def attempt() -> bool:
            before, since = self.copies(vm), time.time() - 1
            run_id = self.interruptible(vm)
            stopped = self.restart_pbo()
            run = self.follow(run_id)
            check_equal("end of the run", (run["status"], [item["status"] for item in run["machines"]]), ("success", ["done"]))
            tasks = self.tasks(vm, since)
            check_equal("vzdump tasks", [task.get("status") for task in tasks], ["OK"])
            new = [name for name in self.copies(vm) if name not in before]
            check_equal("new copies", len(new), 1)
            self.check_no_debris()
            check_equal("lock of the VM", self.lock_of(vm), None)
            if self.outlived(tasks[0], stopped):
                check(any("PBO restarted" in line for line in self.journal(run_id)), "the journal says that the run goes on", "nothing about a restart")
                return True
            self.remove_copy(new[0])
            self.refresh_contents()
            return False

        self.across_a_restart(attempt)

    @scenario(10, "Planning due while the disk is locked and PBO restarts: exactly one run")
    def planning(self) -> None:
        a = self.container("a")
        self.locked_disk()
        since = time.time()
        due = int(since) + 45
        body = {
            "title": NAME_PREFIX + "planning", "disk_serial": self.disk()["serial_number"], "datastore": self.node, "recurrence_type": "once",
            "window_starts_at": datetime.fromtimestamp(due, timezone.utc).isoformat(), "window_duration_minutes": 30, "notify_before_minutes": 0,
            "start_mode": "auto_on_disk_detected", "vm_groups": [a],
        }  # fmt: skip
        known = {run["id"] for run in self.api.get("/external-backups/runs")}
        event_id = int(self.api.post("/planning/events", body)["id"])
        self.state.add("plannings", event_id)
        self.wait("the planned time", lambda: time.time() >= due - 1, 90)
        self.restart_pbo()

        def planned() -> list[dict[str, Any]]:
            return [run for run in self.api.get("/planning/runs") if run["event_id"] == event_id]

        run = self.wait("the planning starts a backup", lambda: next((run for run in planned() if run["backup_run_id"]), None), 240, observed=planned)
        run = self.follow(self._started(int(run["backup_run_id"])))
        check(run["status"] == "success", "the planned backup succeeds", f"{run['status']}: {run['message']}")
        # The scheduler closes the planned run at its next pass: it had one more chance to start another.
        self.wait("the scheduler passes again", lambda: planned()[0]["status"] == "success", 180, observed=planned)
        new = {run["id"] for run in self.api.get("/external-backups/runs")} - known
        check_equal("planned runs, backups, vzdump tasks", (len(planned()), len(new), len(self.tasks(a, since))), (1, 1, 1))
        self.delete_planning(event_id)

    @scenario(11, "Cancelled during a copy: nothing left, the old copies are intact")
    def cancel_copy(self) -> None:
        vm = self.machine()
        self.need_copies([vm])
        before, sums = self.copies(), self.verified()
        run_id = self.interruptible(vm)
        self.api.post(f"/external-backups/runs/{run_id}/cancel")
        run = self.follow(run_id, timeout=600)
        check_equal("end of the run", (run["current_step"], [item["status"] for item in run["machines"]]), ("cancelled", ["cancelled"]))
        self.check_no_debris()
        check_equal("copies on the disk", self.copies(), before)
        self.check_intact(before, sums)
        check_equal("lock of the VM", self.lock_of(vm), None)

    @scenario(12, "Number reused by another kind of machine: its copies are not mixed up")
    def number_reused(self) -> None:
        old = self.container("b")
        vmid = int(old.split("/")[1])
        self.need_copies([old])
        copies = self.copies(old)
        self.destroy_guest(vmid)
        self.sync()
        check_equal("machine deleted in Proxmox, in PBO", self._inventory(vmid), [])
        self.new_guest("other", "vm", vmid)
        self.sh("qm", "create", str(vmid), "--name", NAME_PREFIX + "other", "--memory", "32", "--onboot", "0")
        try:
            self.sync()
            rows = self._inventory(vmid)
            check_equal("inventory", [(row["vm_type"], row["name"]) for row in rows], [("vm", NAME_PREFIX + "other")])
            check_equal("copies of the new VM", (rows[0]["external_copies"], rows[0]["last_external_copy_at"], rows[0]["last_backup_at"]), ([], None, None))
            groups = {item["group"]: item["versions"] for item in self.refresh_contents()["items"]}
            check_equal("copies of the former container", (groups.get(old), groups.get(f"vm/{vmid}")), (len(copies), None))
            check_equal("files of the former container", self.copies(old), copies)
        finally:
            self.destroy_guest(vmid)
            self.sync()

    def _inventory(self, vmid: int) -> list[dict[str, Any]]:
        return [row for row in self.api.get("/vms") if row["external_id"] == str(vmid)]

    @scenario(13, "Restore proof: a container restored elsewhere has the same files")
    def restore(self) -> None:
        a = self.container("a")
        self.need_copies([a])
        copy = self.copies(a)[-1]
        vmid = self.new_guest("restored", "ct")
        try:
            self.sh("pct", "restore", str(vmid), f"{self.storage}:backup/{copy}", "--storage", self.place(), "--hostname", NAME_PREFIX + "restored", timeout=600)
            self.check_same(self.content(f"ct/{vmid}"), self.content(a))
        finally:
            self.destroy_guest(vmid)

    @scenario(14, "Eject refused while the disk is used, then accepted; a quick replug is enough")
    def eject_in_use(self) -> None:
        self.mount()
        descriptor = os.open(self.dump, os.O_RDONLY)
        try:
            code = "accepted"
            try:
                self.eject()
            except ApiError as exc:
                code = str(exc.code)
            check_equal("eject while a program uses the disk", code, "disk_in_use")
            check(self.mounted(), "the disk stays mounted", "unmounted")
        finally:
            os.close(descriptor)
        self.wait("the storage is back in service", lambda: self._usable(("mounted",)) and self.disk()["direct_disk"]["storage_enabled"], 60, observed=self._disk_words)
        self.eject()
        check_equal("mount on the host", self.mounted(), None)
        name = self.storage.removeprefix("pbo-")
        check_equal("encrypted volumes open", [item for item in os.listdir("/dev/mapper") if item.startswith("pbo-") and name in item], [])
        config = json.loads(self.sh("pvesh", "get", f"/storage/{self.storage}", "--output-format", "json").stdout)
        check_equal("Proxmox storage disabled", bool(int(config.get("disable") or 0)), True)
        check_equal("disk", self.disk()["status"], "ejected")
        self.plug()  # out and in at once: no report of the agent ever showed the disk absent
        self.mount()

    # --- restores made by PBO ---
    def _to_new_number(self, original: str) -> None:
        self.need_copies([original])
        self.check_new_number(original, self.verified(original)[-1])

    @scenario(15, "Container restored by PBO to a new number: same files, new MAC address, stopped")
    def restore_container(self) -> None:
        self._to_new_number(self.container("a"))

    @scenario(16, "VM restored by PBO to a new number: same content of its disk, stopped")
    def restore_vm(self) -> None:
        self._to_new_number(self.machine())

    @scenario(17, "Machine replaced: refused with a wrong name or data missing from the backup, else identical to it")
    def replace(self) -> None:
        a, vm = self.container("a"), self.machine()
        self.need_copies([a, vm])
        self._replace_refused(a)
        for guest in (a, vm):
            self.check_replaced(guest, self.verified(guest)[-1])

    def _replace_refused(self, guest: str) -> None:
        vmid = guest.split("/")[1]
        name, copy = self.state["guests"][vmid]["name"], self.verified(guest)[-1]
        before = self.config("ct", int(vmid))
        check_equal("wrong name", self.refusal(copy, name=name + "x"), "name_mismatch")
        self.sh("pct", "set", vmid, "--mp0", f"{self.place()}:1,mp=/mnt/pbo-e2e,backup=0")
        try:
            check_equal("a volume excluded from the backup", self.refusal(copy, name=name), "volumes_missing")
            self.sh("pct", "set", vmid, "--delete", "mp0")  # the volume stays, unused
            check_equal("an unused volume", self.refusal(copy, name=name), "volumes_missing")
        finally:
            for key in ("mp0", "unused0"):  # in this order: deleting mp0 makes unused0
                if key in (self.config("ct", int(vmid)) or {}):
                    self.sh("pct", "set", vmid, "--delete", key)
        check_equal("machine after the refusals", self.config("ct", int(vmid)), before)

    @scenario(18, "Disk unplugged during a restore: explained, original and copies intact, nothing left")
    def unplug_restore(self) -> None:
        vm = self.machine()
        self.need_copies([vm])
        copies, sums, config, content = self.copies(), self.verified(), self.config("vm", int(vm.split("/")[1])), self.content(vm)
        vmid = self.spare("vm", "vm")
        try:
            run_id = self.interruptible_restore(self.verified(vm)[-1], vmid)
            self.unplug()
            run = self.follow(run_id, timeout=300)
            check_equal("end of the run", (run["status"], run["interrupted"], run["current_step"]), ("failed", "during_restore", "disk_pulled"))
            self.plug()
            self.mount()
            self.check_nothing_left(run_id, vmid)
            self.check_intact(copies, sums)
            check_equal("original VM", self.config("vm", int(vm.split("/")[1])), config)
            self.check_same(self.content(vm), content)
        finally:
            self._forget_restore(vmid)

    @scenario(19, "PBO restarted during a restore: one single task, the run goes on")
    def restart_during_restore(self) -> None:
        vm = self.machine()
        self.need_copies([vm])
        self.check_restored_across_a_restart(vm, self.verified(vm)[-1])

    @scenario(20, "Cancelled during a restore: nothing left")
    def cancel_restore(self) -> None:
        vm = self.machine()
        self.need_copies([vm])
        copies, sums = self.copies(), self.verified()
        self.check_cancelled_restore(self.verified(vm)[-1])
        self.check_intact(copies, sums)

    @scenario(21, "Machine deleted from Proxmox: restored to its former number")
    def restore_deleted(self) -> None:
        guest = self.container("b")
        vmid = int(guest.split("/")[1])
        self.need_copies([guest])
        copy, expected, macs = self.verified(guest)[-1], self.content(guest), self.macs(guest)
        self.destroy_guest(vmid)
        self.sync()
        listed = [item for item in self.api.get(f"/restores/copies?guest={guest}") if item["copy"] == copy]
        check_equal("the backup is listed, its machine is gone", [item["exists"] for item in listed], [False])
        self.new_guest("b", "ct", vmid)
        self.state.set("restoring", vmid)
        self.restored(copy, vmid)
        self.check_stopped(guest)
        self.check_same(self.content(guest), expected)
        check_equal("MAC address, the original is gone", self.macs(guest), macs)
        self.state.set("restoring", None)

    @scenario(22, "A damaged copy is refused, and found before anything is destroyed")
    def restore_damaged(self) -> None:
        a = self.container("a")
        vmid = a.split("/")[1]
        self.need_copies([a])
        self.backup([a], verify=True)  # one more: the others stay good
        victim, name = self.verified(a)[-1], self.state["guests"][vmid]["name"]
        config, content = self.config("ct", int(vmid)), self.content(a)
        self.corrupt(victim)
        run = self.follow(self.start_restore(victim, name=name))
        check_equal("end of the run", (run["status"], run["current_step"]), ("failed", "restore_copy_damaged"))
        check_equal("machine to replace", self.config("ct", int(vmid)), config)
        self.check_same(self.content(a), content)
        spare = self.spare("a", "ct")
        try:
            check_equal("the damaged copy to a new number", self.refusal(victim, spare), "copy_damaged")
            check_equal("the damaged copy over the machine", self.refusal(victim, name=name), "copy_damaged")
        finally:
            self._forget_restore(spare)
        found = self._damaged(victim)
        check(found, "the copy is shown as damaged", found)
        self.api.call("DELETE", f"/disks/{self.disk_id}/copies/{found['copy_id']}", timeout=300)
        self.state.drop("files", victim)

    @scenario(23, "Number taken between the preview and the start: refused, the other machine is intact")
    def number_taken(self) -> None:
        vm = self.machine()
        self.need_copies([vm])
        copy, vmid = self.verified(vm)[-1], self.new_guest("taken", "ct")
        seen = self.api.post("/restores/preview", {"disk_id": self.disk_id, "copy": copy, "vmid": str(vmid)})
        check_equal("refusals while the number is free", seen["reasons"], [])
        guest = self.container("taken", vmid)
        config, content, volumes = self.config("ct", vmid), self.content(guest), self.volumes(vmid)
        check_equal("the start", self.refusal(copy, vmid), "vmid_used")
        check_equal("machine that took the number", (self.config("ct", vmid), self.volumes(vmid)), (config, volumes))
        self.check_same(self.content(guest), content)
        self.destroy_guest(vmid)

    @scenario(24, "New installation without PBS, stopped before the agent (one agent serves one PBO)")
    def new_installation(self) -> None:
        host = self.pairing_of_the_host()
        vmid, new = self.install_pbo()
        status = new.call("GET", "/setup/status", public=True)
        known = {key: status[key] for key in ("needs_setup", "setup_completed", "mode_step", "backup_mode")}
        check_equal("a new PBO", known, {"needs_setup": True, "setup_completed": False, "mode_step": True, "backup_mode": None})
        new.call("POST", "/setup/admin", {"username": new.username, "password": new.password, "language": "en", "timezone": "Europe/Paris"}, public=True)

        progress = new.get("/setup/progress")
        check_equal("after the account", (progress["current_step"], progress["backup_mode"]), ("mode", None))
        check_equal("PBO_BACKUP_MODE only preselects", progress["preselected_mode"], "direct")
        check_equal("the end without a mode", self._setup_refusal(new), "mode_missing")
        started = self.started_at(vmid)
        for mode in ("pbs", "direct"):
            check_equal("mode chosen", new.post("/setup/mode", {"mode": mode})["backup_mode"], mode)
            check_equal("mode in use", new.get("/system/version")["backup_mode"], mode)
        check_equal("start of pbo.service: the change needs no restart", self.started_at(vmid), started)

        checks = {item["key"]: item["code"] for item in new.get("/setup/checks")}
        check_equal("checks without PBS", sorted(checks), ["agent", "agent_version", "clock", "host_tools", "pve", "pve_rights"])
        check_equal("check of the agent", checks["agent"], "agent_missing")
        check_equal("the end before the agent and Proxmox", self._setup_refusal(new), "pve_missing")

        self.restart_new_pbo(vmid)
        progress = self.wait("the new PBO answers after its restart", lambda: new.get("/setup/progress"), 180)
        check_equal("after a restart", (progress["backup_mode"], progress["completed"]), ("direct", False))
        check_equal("pairing of the agent, users and roles of Proxmox", self.pairing_of_the_host(), host)
        self.destroy_guest(vmid)

    @scenario(25, "Updates asked from PBO, in a disposable container: installed, undone when broken, refused without a good checksum")
    def update_from_pbo(self) -> None:
        vmid, new = self.install_pbo()
        new.call("POST", "/setup/admin", {"username": new.username, "password": new.password, "language": "en", "timezone": "Europe/Paris"}, public=True)
        new.call("PATCH", "/settings", {"values": {"ROTATION_STALE_DAYS": 47}})
        settings = new.get("/settings")
        self.serve_releases(vmid)
        try:
            before = self.update_facts(vmid)
            check_equal("PBO before the updates", (before["active"], before["left"]), ("active", ""))

            self.publish(vmid, "v0.0.2", "good", before["schema"])
            check_equal("the good release", self._ask_update(new, "v0.0.2"), ("success", None, "v0.0.2"))
            good = self.update_facts(vmid)
            check(good["start"] != before["start"], "PBO restarted on the new version", "the same start of pbo.service")
            check_equal("PBO after the good release", {**good, "start": "", "code": ""}, {**before, "start": "", "code": ""})
            check_equal("settings after the good release", new.get("/settings"), settings)

            self.publish(vmid, "v0.0.3", "broken", before["schema"])
            check_equal("the broken release", self._ask_update(new, "v0.0.3"), ("rolled_back", "not_healthy", "v0.0.2"))
            back = self.update_facts(vmid)
            check_equal("PBO after the return", {**back, "start": ""}, {**good, "start": ""})
            check_equal("settings after the return", new.get("/settings"), settings)
            check(new.get("/system/updates")["last"]["message"], "the reason of the return is shown", "nothing")

            for tag, kind, code in (("v0.0.4", "wrong-sum", "checksum_mismatch"), ("v0.0.5", "no-sum", "checksum_missing")):
                self.publish(vmid, tag, kind, before["schema"])
                check_equal(f"release {kind}", self._ask_update(new, tag), ("failed", code, "v0.0.2"))
                check_equal(f"PBO after a release {kind}: not even stopped", self.update_facts(vmid), back)
            check_equal("settings at the end", new.get("/settings"), settings)
        except CheckFailed:
            self.say(self.update_journal(vmid), quiet=True)
            raise
        self.destroy_guest(vmid)

    def _ask_update(self, new: Api, tag: str) -> tuple[str, str | None, str]:
        """How the update ended: status, code, version installed."""
        seen = new.get("/system/updates?refresh=true")
        check_equal("version offered", (seen["available"] or {}).get("version"), tag)
        check_equal("button instead of a command", seen["can_request"], True)
        new.post("/system/updates")

        def over() -> dict[str, Any] | None:
            state = new.get("/system/updates")
            return state if state["current"] is None and state["last"] and state["last"]["to_version"] == tag else None

        state = self.wait(f"the update to {tag} ends", over, 900, every=3)
        return state["last"]["status"], state["last"]["code"], state["installed"]

    def serve_releases(self, vmid: int) -> None:
        """The container serves the releases to itself: no port is opened, nothing to remove elsewhere."""
        setup = (
            f"mkdir -m 0700 {RELEASES_DIR} && echo v0.0.1 >/opt/pbo/VERSION && echo RELEASES_URL={RELEASES_URL} >>/etc/pbo/update.conf && "
            f"systemd-run --quiet --unit=pbo-e2e-releases python3 -I -m http.server 8099 --bind 127.0.0.1 --directory {RELEASES_DIR}"
        )
        self.inside(vmid, "sh", "-c", setup)

    def publish(self, vmid: int, tag: str, kind: str, schema: str) -> None:
        self.inside(vmid, "python3", "-I", "-c", MAKE_RELEASE, RELEASES_DIR, tag, kind, schema, timeout=300)

    def update_facts(self, vmid: int) -> dict[str, str]:
        lines = self.inside(vmid, "sh", "-c", UPDATE_FACTS, timeout=300).stdout.splitlines()
        return {key: value.strip() for key, _, value in (line.partition("=") for line in lines)}

    def update_journal(self, vmid: int) -> str:
        return self.inside(vmid, "tail", "-n", "60", "/var/lib/pbo-update/update.log", check=False).stdout

    @staticmethod
    def _setup_refusal(new: Api) -> str | None:
        try:
            new.post("/setup/complete", timeout=120)
        except ApiError as exc:
            return exc.code
        return None

    def pairing_of_the_host(self) -> dict[str, str]:
        """What a second PBO would overwrite: only compared, never shown."""
        return {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in ("/etc/pbo-agent/agent.env", "/etc/pve/user.cfg")}

    def started_at(self, vmid: int) -> str:
        return self.inside(vmid, "systemctl", "show", "pbo.service", "--property=InvocationID", "--value").stdout.strip()

    def restart_new_pbo(self, vmid: int) -> None:
        self.inside(vmid, "systemctl", "restart", "pbo.service")

    def _need_room(self, mib: int = NEW_PBO_MIB, gib: int = NEW_PBO_GIB) -> str:
        """The template to use; Skip when this host cannot take so much more."""
        free = int(re.search(r"^MemAvailable:\s+(\d+) kB", MEMINFO.read_text(encoding="ascii"), re.MULTILINE)[1]) // 1024  # type: ignore[index]
        if free < mib + 256:
            raise Skip(f"not enough memory: {free} MiB available, {mib + 256} needed")
        rows = [line.split() for line in self.sh("pvesm", "status", "--storage", self.place()).stdout.splitlines()[1:]]
        room = int(rows[0][5]) // 1024**2
        if room < gib + 1:
            raise Skip(f"not enough room on {self.place()}: {room} GiB free, {gib + 1} needed")
        templates = [name for _, name in self.templates() if "/debian-13-standard" in name]
        if not templates:
            raise Skip(f"no template of Debian 13 for {self.architecture()}: {self.get_template()}")
        return max(templates, key=lambda name: [int(number) for number in re.findall(r"\d+", name.partition("debian-13-standard_")[2].rpartition("_")[0])])

    def inside(self, vmid: int, *args: str, timeout: float = 120, check: bool = True) -> Any:
        return self.sh("pct", "exec", str(vmid), "--", *args, timeout=timeout, check=check)

    def push(self, vmid: int, path: Path, target: str) -> None:
        self.sh("pct", "push", str(vmid), str(path), target, "--perms", "600")

    def push_secret(self, vmid: int, text: str, target: str) -> None:
        """Through a file only root reads: never in the arguments of a command."""
        path = WORK / "secret"
        self.state.add("temporary", str(path))
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            file.write(text)
        try:
            self.push(vmid, path, target)
        finally:
            self._drop_temporary(str(path))

    def start_container(self, name: str, template: str, mib: int, gib: int) -> int:
        """A container of Debian that runs, with a network. One number for each name."""
        known = self.reserved.get(name)
        if str(known) in self.state["guests"]:  # of a scenario that failed
            self.destroy_guest(int(known))  # type: ignore[arg-type]
        # Where the PBO under test is: an address of the same network is reachable from here.
        net = self.config("ct", int(self.env["PBO_CTID"])) or {}
        found = re.search(r"\bbridge=([\w.-]+)", net.get("net0", ""))
        vmid = self.reserved[name] = self.new_guest(name, "ct", known)
        self.sh(
            "pct", "create", str(vmid), template, "--hostname", NAME_PREFIX + name, "--rootfs", f"{self.place()}:{gib}",
            "--memory", str(mib), "--swap", "512", "--cores", "2", "--unprivileged", "1", "--features", "nesting=1", "--onboot", "0",
            "--net0", f"name=eth0,bridge={found[1] if found else self.bridge_name()},ip=dhcp", timeout=300,
        )  # fmt: skip
        self.sh("pct", "start", str(vmid))
        try:
            self.wait("network of the new container", lambda: self.inside(vmid, "getent", "hosts", "deb.debian.org", check=False).returncode == 0, 120, every=3)
        except CheckFailed:
            raise Skip("the new container got no network (address by DHCP, then DNS)") from None
        return vmid

    def address_of(self, vmid: int) -> str:
        return self.inside(vmid, "hostname", "-I").stdout.split()[0]

    def install_pbo(self, mode: str = "direct", template: str | None = None) -> tuple[int, Api]:
        """Installs PBO from the commit, with its own script, in a new container."""
        template = template or self._need_room()
        source, manifest = self.download()
        self.say("installing PBO in a new container", quiet=True)
        vmid = self.start_container("install", template, NEW_PBO_MIB, NEW_PBO_GIB)
        installer = WORK / "pbo-install.sh"
        self.state.add("temporary", str(installer))
        installer.write_bytes(self.from_source("scripts/install/pbo-install.sh"))
        for path, name in ((source, "pbo.tar.gz"), (manifest, "pbo.sums"), (installer, "pbo-install.sh")):
            self.push(vmid, path, f"/root/{name}")
        done = self.inside(vmid, "env", "HOME=/root", f"PBO_BACKUP_MODE={mode}", "bash", "/root/pbo-install.sh", "--tarball", "/root/pbo.tar.gz", timeout=1500, check=False)
        self.say(done.stdout, quiet=True)
        check(done.returncode == 0, "the installation ends well", one_line(" | ".join(done.stdout.splitlines()[-4:])))
        sums = self.inside(vmid, "sh", "-c", "cd /opt/pbo && sha256sum -c --quiet /root/pbo.sums", check=False)
        check(sums.returncode == 0, "the installed files are the ones of the commit", one_line(sums.stdout))
        fingerprint = certificate_print(self.inside(vmid, "cat", "/etc/pbo/tls/cert.pem").stdout)
        return vmid, Api(f"https://{self.address_of(vmid)}", fingerprint, "e2e", self.new_secret())

    @staticmethod
    def from_source(path: str) -> bytes:
        """A file of the commit, from the archive already downloaded."""
        with tarfile.open(WORK / "source.tar.gz") as archive:
            member = next(item for item in archive if item.name.partition("/")[2] == path)
            return archive.extractfile(member).read()  # type: ignore[union-attr]

    def new_secret(self) -> str:
        return self.console.redact.hide(secrets.token_urlsafe(24))

    # --- the PBS mode, in two disposable containers ---
    def others(self) -> dict[str, Any]:
        """What the scenarios 26 and 27 must leave alone: the pairing of the agent, the
        accounts and the storages of others. Only compared, never shown."""
        accounts = [line for line in Path("/etc/pve/user.cfg").read_text(encoding="utf-8").splitlines() if line and PVE_USER not in line and PVE_ROLE not in line]
        storages = json.loads(self.sh("pvesh", "get", "/storage", "--output-format", "json").stdout)
        # Proxmox gives these lists in another order at each call.
        kept = [
            {key: sorted(str(value).split(",")) if key in ("content", "nodes") else value for key, value in item.items() if key != "digest"}
            for item in storages
            if item["storage"] != PBS_STORAGE
        ]
        facts = {"agent": Path("/etc/pbo-agent/agent.env").read_text(encoding="utf-8"), "accounts": sorted(accounts), "storages": sorted(kept, key=lambda item: item["storage"])}
        return {key: hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest() for key, value in facts.items()}

    def pbs_mode(self) -> PbsMode:
        """The new PBO connected to the new PBS: made once, for 26 and 27."""
        if self._pbs is None:
            if self._pbs_reason:
                raise Skip(self._pbs_reason)
            self._pbs_reason = "the PBS mode could not be installed (scenario 26)"
            try:
                self._pbs = self._build_pbs_mode()
            except Skip as exc:
                self._pbs_reason = str(exc)
                raise
            except Exception:
                self.new_journals()
                raise
        return self._pbs

    def new_journals(self) -> None:
        """The containers go: what they say stays in our log, without the secrets."""
        for name, unit in (("install", "pbo*"), ("pbs", "proxmox-backup*")):
            vmid = self.reserved.get(name)
            if str(vmid) in self.state["guests"]:
                lines = attempted(lambda vmid=vmid, unit=unit: self.inside(vmid, "journalctl", "--no-pager", "--lines=80", f"--unit={unit}", check=False).stdout.splitlines())
                self.say("\n".join(f"[{name}] {line}" for line in lines if '" 200' not in line), quiet=True)

    def _build_pbs_mode(self) -> PbsMode:
        machines = sum(1 for name in ("a", "vm") if not self._find(name))
        template = self._need_room(NEW_PBO_MIB + NEW_PBS_MIB, NEW_PBO_GIB + NEW_PBS_GIB + 2 * (machines + 1))  # and the one restored
        pbs = self.install_pbs(template)
        vmid, api = self.install_pbo("pbs", template)
        self.finish_wizard(vmid, api, pbs)
        self.add_pbs_storage(pbs)
        return PbsMode(self, vmid, api, pbs)

    def install_pbs(self, template: str) -> NewPbs:
        """From the official packages of Proxmox, with a datastore on its own disk."""
        key = WORK / "proxmox.gpg"
        self.state.add("temporary", str(key))
        with urllib.request.urlopen(urllib.request.Request(PROXMOX_KEY, headers={"User-Agent": "pbo-e2e"}), timeout=60) as answer:
            key.write_bytes(answer.read(MIB))
        check_equal("checksum of the key of Proxmox, as documented", hashlib.sha256(key.read_bytes()).hexdigest(), PROXMOX_KEY_SHA256)
        self.say("installing PBS in a new container", quiet=True)
        vmid = self.start_container("pbs", template, NEW_PBS_MIB, NEW_PBS_GIB)
        self.push(vmid, key, "/usr/share/keyrings/pbo-e2e-proxmox.gpg")
        self.inside(vmid, "chmod", "644", "/usr/share/keyrings/pbo-e2e-proxmox.gpg")  # read by the user _apt
        password = self.new_secret()
        self.push_secret(vmid, f"root:{password}\n", "/root/pbo-e2e.secret")
        done = self.inside(vmid, "sh", "-c", INSTALL_PBS, timeout=1500, check=False)
        self.say(done.stdout, quiet=True)
        check(done.returncode == 0, "PBS is installed from the packages of Proxmox", one_line(" | ".join(done.stdout.splitlines()[-4:])))
        token = f"{PBS_USER}!pve"
        made = self.inside(vmid, "proxmox-backup-manager", "user", "generate-token", PBS_USER, "pve").stdout
        secret = self.console.redact.hide(json.loads(made[made.index("{") : made.rindex("}") + 1])["value"])
        for owner in (PBS_USER, token):  # a token has the rights both of them have
            self.inside(vmid, "proxmox-backup-manager", "acl", "update", f"/datastore/{PBS_DATASTORE}", "DatastorePowerUser", "--auth-id", owner)
        address = self.address_of(vmid)

        def answers() -> bool:
            with contextlib.suppress(OSError), socket.create_connection((address, 8007), timeout=5):
                return True
            return False

        self.wait("PBS answers", answers, 120)
        return NewPbs(vmid, address, certificate_print(self.inside(vmid, "cat", "/etc/proxmox-backup/proxy.pem").stdout), password, token, secret)

    def proxmox_token(self) -> tuple[str, str]:
        """A user and its token, with exactly the rights of docs/PERMISSIONS.md."""
        privileges = documented_privileges(self.from_source("docs/PERMISSIONS.md").decode("utf-8"))
        self.add_access("role", "pveum", "role", "add", PVE_ROLE, "--privs", privileges)
        self.add_access("user", "pveum", "user", "add", PVE_USER, "--comment", "PBO e2e bench")
        made = json.loads(self.add_access("token", "pveum", "user", "token", "add", PVE_USER, PVE_TOKEN, "--privsep", "1", "--output-format", "json"))
        secret = self.console.redact.hide(made["value"])
        self.sh("pveum", "acl", "modify", "/", "--users", PVE_USER, "--roles", PVE_ROLE)
        self.sh("pveum", "acl", "modify", "/", "--tokens", f"{PVE_USER}!{PVE_TOKEN}", "--roles", PVE_ROLE)
        return f"{PVE_USER}!{PVE_TOKEN}", secret

    def add_pbs_storage(self, pbs: NewPbs) -> None:
        self.add_access(
            "storage", "pvesm", "add", "pbs", PBS_STORAGE, "--server", pbs.address, "--datastore", PBS_DATASTORE, "--username", pbs.token,
            "--password", pbs.secret, "--fingerprint", colons(pbs.fingerprint), "--content", "backup", "--nodes", self.node,
        )  # fmt: skip

    def finish_wizard(self, vmid: int, new: Api, pbs: NewPbs) -> None:
        """The first-run wizard to its end, with the real API of Proxmox and of this PBS."""
        new.call("POST", "/setup/admin", {"username": new.username, "password": new.password, "language": "en", "timezone": "Europe/Paris"}, public=True)
        check_equal("PBO_BACKUP_MODE only preselects", new.get("/setup/progress")["preselected_mode"], "pbs")
        check_equal("mode chosen", new.post("/setup/mode", {"mode": "pbs"})["backup_mode"], "pbs")
        self.pair_new_agent(vmid, new)

        token, secret = self.proxmox_token()
        proxmox = {"api_url": f"https://{address_towards(pbs.address)}:8006", "token_id": token, "token_secret": secret}
        seen = new.post("/setup/proxmox/test", proxmox)
        check_equal("Proxmox before its certificate is trusted", (seen["trust_required"], seen["nodes"]), (True, []))
        check_equal("fingerprint of Proxmox", plain(seen["fingerprint"]), certificate_print(self.proxmox_certificate()))
        proxmox["fingerprint"] = seen["fingerprint"]
        check(self.node in new.post("/setup/proxmox/test", proxmox)["nodes"], f"the token sees the node {self.node}", "it does not")
        new.call("PUT", "/setup/proxmox", {**proxmox, "node_name": self.node})

        url = f"https://{pbs.address}:8007"
        shown = new.post("/setup/pbs/fingerprint", {"api_url": url})["fingerprint"]
        check_equal("fingerprint of PBS", plain(shown), pbs.fingerprint)
        given = new.post("/setup/pbs/provision", {"api_url": url, "fingerprint": shown, "fingerprint_confirmed": True, "password": pbs.password}, timeout=180)
        check_equal("token and datastores on PBS", (given["token_id"], [item["name"] for item in given["datastores"]]), ("pbo@pbs!pbo", [PBS_DATASTORE]))
        new.call("PUT", "/setup/pbs/datastore", {"datastore": PBS_DATASTORE})

        checks = {item["key"]: item["code"] or item["status"] for item in new.get("/setup/checks")}
        check_equal("last checks", checks, dict.fromkeys(("pve", "pve_rights", "agent", "agent_version", "pbs", "pbs_rights", "clock"), "ok"))
        check_equal("end of the wizard", new.post("/setup/complete", timeout=120)["completed"], True)
        check_equal("mode in use", new.get("/system/version")["backup_mode"], "pbs")

    def pair_new_agent(self, vmid: int, new: Api) -> None:
        """The wizard only ends with an agent that answers, and the one of this host
        serves the PBO under test. A second one, of the same commit, runs inside the
        container: it answers the new PBO, and drives nothing."""
        self.inside(vmid, "sh", "-c", UNPACK_AGENT)
        fingerprint = certificate_print(self.inside(vmid, "cat", f"{AGENT_DIR}/cert.pem").stdout)
        code = new.post("/agents/pairing")["code"]
        body = {"code": code, "role": "host", "hostname": NAME_PREFIX + "install", "base_url": f"https://{self.address_of(vmid)}:{AGENT_PORT}", "fingerprint": colons(fingerprint)}
        given = new.call("POST", "/agents/register", body, public=True)
        values = {
            "PYTHONPATH": f"{AGENT_DIR}/src", "AGENT_REPO_PATH": AGENT_DIR, "AGENT_STATE_DIR": f"{AGENT_DIR}/state", "AGENT_ROLE": "host",
            "AGENT_HOSTNAME": body["hostname"], "AGENT_SERVER_HOST": "0.0.0.0", "AGENT_SERVER_PORT": str(AGENT_PORT),
            "AGENT_TLS_CERT_FILE": f"{AGENT_DIR}/cert.pem", "AGENT_TLS_KEY_FILE": f"{AGENT_DIR}/key.pem", "AGENT_API_BASE_URL": given["api_base_url"],
            "AGENT_API_FINGERPRINT": given["app_fingerprint"] or "", "AGENT_SERVER_TOKEN": self.console.redact.hide(given["agent_token"]),
            "AGENT_CALLBACK_TOKEN": self.console.redact.hide(given["callback_token"]),
        }  # fmt: skip
        self.push_secret(vmid, "".join(f"{key}={value}\n" for key, value in values.items()), f"{AGENT_DIR}/agent.env")
        run = ("systemd-run", "--quiet", f"--property=EnvironmentFile={AGENT_DIR}/agent.env", f"--property=WorkingDirectory={AGENT_DIR}")
        program = ("/opt/pbo/.venv/bin/python", "-m", "agent.main")
        self.inside(vmid, *run, "--unit=pbo-e2e-agent", *program, "serve")
        self.inside(vmid, *run, "--wait", "--unit=pbo-e2e-agent-heartbeat", *program, "heartbeat")
        self.wait("the new PBO hears its agent", lambda: new.get("/setup/agent")["connected"], 60, observed=lambda: new.get("/setup/agent"))

    @staticmethod
    def proxmox_certificate() -> str:
        """The one of the web interface: its own when the operator gave one."""
        own, made = Path("/etc/pve/local/pveproxy-ssl.pem"), Path("/etc/pve/local/pve-ssl.pem")
        return (own if own.exists() else made).read_text(encoding="ascii")

    @scenario(26, "Installation with PBS: the wizard to its end, two machines backed up and seen with their dates")
    def pbs_installation(self) -> None:
        others = self.others()
        side = self.pbs_mode()
        try:
            guests = [side.container("a"), side.machine()]
            for guest in guests:
                side.save(guest)
            side.sync()
            side.check_seen(guests)
            check_equal("pairing of the agent, accounts and storages of others", self.others(), others)
        except Exception:
            self.new_journals()
            raise

    @scenario(27, "Restores from PBS: new number, replacement, cancellation, restart of PBO, damaged backup refused")
    def pbs_restores(self) -> None:
        others = self.others()
        side = self.pbs_mode()
        try:
            ct, vm = side.container("a"), side.machine()
            copies = {guest: side.need_backup(guest) for guest in (ct, vm)}
            side.sync()
            for guest, copy in copies.items():
                side.check_new_number(guest, copy)
            check_equal("wrong name", side.refusal(copies[ct], name=self.state["guests"][ct.split("/")[1]]["name"] + "x"), "name_mismatch")
            for guest, copy in copies.items():
                side.check_verified_then_replaced(guest, copy)
            side.check_cancelled_restore(copies[vm])
            side.check_damaged(ct)
            # Last: only this one may prove nothing (Skip), once the others have passed.
            side.check_restored_across_a_restart(vm, copies[vm])
        except Exception:
            with contextlib.suppress(Exception):
                side.settle()
            for run_id in side.run_ids[-2:]:
                self.say("\n".join(attempted(lambda run_id=run_id: side.journal(run_id))), quiet=True)
            self.new_journals()
            raise
        self._pbs = None
        for _, action in self.pbs_steps():
            action()
        check_equal("pairing of the agent, accounts and storages of others", self.others(), others)


# --- a whole session --------------------------------------------------------------------------------------


def play(bench: Scenarios, numbers: list[int]) -> list[Result]:
    results: list[Result] = []
    blocked = ""
    for number in numbers:
        title, method = SCENARIOS[number]
        result = Result(number, title, "SKIP")
        results.append(result)
        if blocked or bench.stop.is_set():
            result.reason = blocked or "stopped"
            continue
        bench.say(f"--- {number}. {title}")
        started = time.monotonic()
        bench.run_ids = []
        wall = time.time()
        try:
            method(bench)
            result.status = "PASS"
        except Skip as exc:
            result.reason = str(exc)
        except Stopped:
            result.reason = "stopped"
        except Exception as exc:  # noqa: BLE001 - one failed scenario does not stop the others
            result.status = "FAIL"
            result.expected, result.observed = (exc.expected, exc.observed) if isinstance(exc, CheckFailed) else ("no error", f"{type(exc).__name__}: {exc}")
            if not isinstance(exc, CheckFailed):
                bench.say(traceback.format_exc(), quiet=True)
            result.logs = failure_logs(bench, wall)
            if isinstance(exc, Blocking):
                blocked = f"scenario {number} failed"
        try:
            if result.status != "PASS":
                bench.settle()
        except Exception as exc:  # noqa: BLE001
            bench.say(f"after scenario {number}: {exc}")
        result.seconds = time.monotonic() - started
        bench.say(f"{result.status} {number} ({duration(result.seconds)}) {result.reason or result.observed}")
    return results


def failure_logs(bench: Scenarios, since: float) -> list[str]:
    lines = [line for run_id in bench.run_ids for line in attempted(lambda run_id=run_id: bench.journal(run_id))]
    services = [line for name, line in journals(bench, since) if TROUBLE.search(line) and '" 200' not in line]
    return [one_line(bench.console.redact(line)) for line in useful_lines([*services[-20:], *lines, *([] if lines else bench.console.recent[-40:])])]


def attempted(action: Callable[[], list[Any]]) -> list[Any]:
    try:
        return action()
    except Exception:  # noqa: BLE001 - a missing log must not hide the failure itself
        return []


def journals(bench: Scenarios, since: float) -> list[tuple[str, str]]:
    lines = []
    for name, call in (("pbo", bench.in_pbo), ("pbo-agent", bench.sh)):
        # --since @epoch: the container and the host are not in the same time zone.
        args = ("journalctl", "--no-pager", "--output=short-iso", f"--unit={name}*", f"--since=@{int(since)}")
        lines += [(name, line) for line in attempted(lambda call=call, args=args: call(*args, check=False).stdout.splitlines())]
    return lines


def write_archive(bench: Scenarios, path: Path, results: list[Result], since: float, log: Path) -> None:
    """Everything needed to understand a failure, without any secret."""
    api = bench.api
    parts: dict[str, Any] = {"results.json": [item.__dict__ for item in results], "bench.log": log.read_text(encoding="utf-8")}
    for name in ("pbo", "pbo-agent"):
        parts[f"{name}.journal"] = "\n".join(line for unit, line in journals(bench, since) if unit == name)
    sources = {"disk.json": bench.disk, "about.json": lambda: api.get("/system/about"), "agents.json": lambda: api.get("/agents/updates")}
    for run_id in bench.state["runs"]:
        sources[f"runs/{run_id}.json"] = lambda run_id=run_id: api.get(f"/external-backups/runs/{run_id}")
        sources[f"runs/{run_id}.log.json"] = lambda run_id=run_id: api.get(f"/external-backups/runs/{run_id}/log")
    for name, read in sources.items():
        try:
            parts[name] = read()
        except Exception as exc:  # noqa: BLE001
            parts[name] = {"error": str(exc)}
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as file, tarfile.open(fileobj=file, mode="w:gz") as archive:
        for name, value in parts.items():
            redact = bench.console.redact
            data = (redact(value) if isinstance(value, str) else redact.json(value)).encode()
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
            archive.addfile(info, io.BytesIO(data))


@contextlib.contextmanager
def only_one(path: Path, patience: float) -> Iterator[None]:
    import fcntl

    with path.open("w") as file:
        deadline = time.monotonic() + patience
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Refused("another run of the bench is in progress") from None
                time.sleep(1)
        yield


def session(bench: Scenarios, numbers: list[int], keep: bool, log: Path) -> int:
    """Guards, scenarios, archive, cleanup, report. The exit code."""
    console, started, since = bench.console, time.monotonic(), time.time()
    bench.guard()
    if bench.state.leftovers():
        console.say("removing what an earlier run left")
        if problems := bench.cleanup():
            raise Refused(f"what an earlier run left cannot be removed: {one_line('; '.join(problems))}")
    bench.state.set("verify_recommended", bool(bench.disk().get("verify_recommended")))
    results = play(bench, numbers)
    bench.closing = True
    stopped = bench.stop.is_set()
    if bench.baseline is not None and not bench.bridge.closed:
        results.append(check_baseline(bench))
    folder = WORK / "archives"
    folder.mkdir(mode=0o700, exist_ok=True)
    archive = folder / f"pbo-e2e-{datetime.now():%Y%m%d-%H%M%S}.tar.gz"
    write_archive(bench, archive, results, since, log)
    for old in sorted(folder.glob("pbo-e2e-*.tar.gz"))[:-KEPT_ARCHIVES]:
        old.unlink()
    begun = time.monotonic()
    problems = bench.cleanup(keep=keep)
    if problems:
        results.append(Result(0, "Cleanup", "FAIL", time.monotonic() - begun, expected="everything the bench created is removed", observed="; ".join(problems)))
    count = {status: sum(item.status == status for item in results) for status in ("PASS", "FAIL", "SKIP")}
    verdict = "FAIL" if count["FAIL"] else "STOPPED" if stopped else "PASS"
    version = attempted(lambda: [bench.api.get("/system/about")["version"]])
    head = [
        f"PBO e2e: {verdict} ({count['PASS']} passed, {count['FAIL']} failed, {count['SKIP']} skipped) in {duration(time.monotonic() - started)}",
        f"commit {bench.sha or 'not given'}, installed {version[0] if version else 'unknown'}" + ("" if 1 in numbers else " (update not played: the installed version was tested)"),
    ]
    tail = [f"cleanup: {'kept on request (--keep)' if keep else 'incomplete' if problems else 'done'}; archive on the test host: {archive}"]
    console.say(REPORT_MARK)
    console.say("\n".join(build_report([console.redact(line) for line in head], results, tail)))
    return 1 if count["FAIL"] else 2 if stopped else 0


def check_baseline(bench: Scenarios) -> Result:
    started = time.monotonic()
    result = Result(0, "The backups that were already on the disk are untouched", "PASS")
    try:
        bench.mount()
        now = bench.foreign_files()
        changed = sorted(name for name, info in (bench.baseline or {}).items() if now.get(name) != info)
        check(not changed, f"{len(bench.baseline or {})} files unchanged", f"changed or missing: {changed[:5]}")
    except Exception as exc:  # noqa: BLE001
        result.status = "FAIL"
        result.expected, result.observed = (exc.expected, exc.observed) if isinstance(exc, CheckFailed) else ("the disk can be read", str(exc))
    result.seconds = time.monotonic() - started
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="End-to-end bench of PBO (docs/E2E.md)")
    parser.add_argument("--sha", default="", help="full commit to install and test")
    parser.add_argument("--only", help="numbers separated by commas")
    parser.add_argument("--list", action="store_true", help="the scenarios")
    parser.add_argument("--keep", action="store_true", help="keep the test machines and their backups until the next start")
    parser.add_argument("--cleanup", action="store_true", help="only remove what an earlier run left")
    options = parser.parse_args(argv)
    if options.list:
        for number, (title, _) in sorted(SCENARIOS.items()):
            print(f"{number:>2}  {title}")
        return 0
    redact = Redactor()
    try:
        numbers = parse_only(options.only, SCENARIOS)
        if options.sha and not SHA.fullmatch(options.sha):
            raise Refused("--sha takes a full commit (40 hexadecimal digits)")
        if os.geteuid() != 0:
            raise Refused("root is needed")
        env = load_env()
        host = urllib.parse.urlsplit(env["PBO_URL"]).hostname
        redact = Redactor([env["PBO_PASSWORD"], env["PBO_URL"].rstrip("/"), str(host)], [env["PBO_USERNAME"]])
        WORK.mkdir(mode=0o700, exist_ok=True)
        with only_one(WORK / "lock", 600 if options.cleanup else 5):
            log = WORK / ("cleanup.log" if options.cleanup else "bench.log")
            with os.fdopen(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
                console, stop = Console(redact, file), threading.Event()
                for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                    signal.signal(number, lambda *_: stop.set())
                bridge = Bridge(console, stop, None if options.cleanup else sys.stdin)
                api = Api(env["PBO_URL"], env["PBO_FINGERPRINT"], env["PBO_USERNAME"], env["PBO_PASSWORD"])
                bench = Scenarios(env, api, State(WORK / "state.json"), console, bridge, stop)
                bench.sha = options.sha
                try:
                    if not options.cleanup:
                        return session(bench, numbers, options.keep, log)
                    bench.closing = True
                    bench.find_disk()
                    problems = bench.cleanup()
                    console.say("cleanup: " + ("; ".join(problems) or "done"))
                    return 1 if problems else 0
                except (Refused, ApiDown, ApiError) as exc:
                    console.say(REPORT_MARK)
                    console.say(f"PBO e2e: NOT RUN: {exc}")
                    return 3
    except Refused as exc:
        print(f"{REPORT_MARK}\nPBO e2e: NOT RUN: {redact(exc)}", flush=True)
        return 3


if __name__ == "__main__":
    sys.exit(main())
