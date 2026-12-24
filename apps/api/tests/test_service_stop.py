"""B62: the service stops quickly while a browser keeps /api/v1/events open.

A real uvicorn process, with the options of the installed unit."""

import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
INSTALLERS = ["scripts/install/pbo-install.sh", "scripts/community/install/pbo-install.sh"]
STOP_OPTION = "--timeout-graceful-shutdown 5"


def _unit(installer: str) -> str:
    text = (ROOT / installer).read_text(encoding="utf-8")
    return re.search(r"^\[Unit\]\n.*?^WantedBy=\S+$", text, re.M | re.S).group(0)


@pytest.mark.parametrize("installer", INSTALLERS)
def test_units_bound_the_stop(installer):
    unit = _unit(installer)
    exec_start = re.search(r"^ExecStart=.*$", unit, re.M).group(0)
    assert exec_start.endswith(STOP_OPTION)
    assert re.findall(r"^TimeoutStopSec=(.*)$", unit, re.M) == ["20"]


def test_update_writes_the_unit_of_the_new_version():
    script = (ROOT / "scripts/install/pbo-update.sh").read_text(encoding="utf-8")
    main = script[script.index("pbo_update_main() {") :]
    steps = ['source "${PBO_DIR}/scripts/install/pbo-install.sh"', "pbo_write_service", "systemctl start pbo.service"]
    positions = [main.index(step) for step in steps]
    assert positions == sorted(positions)
    installer = (ROOT / INSTALLERS[0]).read_text(encoding="utf-8")
    write_service = installer[installer.index("pbo_write_service() {") :]
    assert "systemctl daemon-reload" in write_service[: write_service.index("\n}\n")]


def _settings(unit: str) -> list[str]:
    return [line for line in unit.splitlines() if line and not line.startswith("#")]


@pytest.mark.parametrize("installer", INSTALLERS)
def test_units_have_a_writable_data_directory(installer):
    settings = _settings(_unit(installer))
    assert settings.count("StateDirectory=pbo") == 1
    assert settings.count("StateDirectoryMode=0750") == 1


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("missing", [("graceful", "TimeoutStopSec", "StateDirectory"), ("StateDirectory",), ("StateDirectoryMode",), ()])
def test_community_update_completes_an_older_unit_once(tmp_path, missing):
    """The block of ct/pbo.sh itself, run twice on a unit of an older version."""
    script = (ROOT / "scripts/community/ct/pbo.sh").read_text(encoding="utf-8")
    block = re.search(r"^    UNIT=.*?^    systemctl daemon-reload$", script, re.M | re.S).group(0)
    block = "set -e\nsystemctl() { :; }\n" + block.replace("/etc/systemd/system/pbo.service", "pbo.service") + "\n"
    current = _settings(_unit(INSTALLERS[1]))
    older = [line for line in current if not line.startswith(tuple(name for name in missing if name != "graceful"))]
    if "graceful" in missing:
        older = [line.replace(f" {STOP_OPTION}", "") for line in older]
    unit = tmp_path / "pbo.service"
    unit.write_bytes(("\n".join(older) + "\n").encode())
    for _ in range(2):
        subprocess.run([shutil.which("bash"), "-s"], input=block.encode(), cwd=tmp_path, check=True)
        assert _settings(unit.read_text(encoding="utf-8")) == current


def test_stop_with_an_open_event_stream(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'pbo.sqlite').as_posix()}",
        "AUTH_SECRET_KEY": "x" * 48,
        "AUTH_COOKIE_SECURE": "false",
        "PBO_DATA_DIR": str(tmp_path / "data"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    windows = sys.platform == "win32"
    log_path = tmp_path / "uvicorn.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), *STOP_OPTION.split()],
            cwd=ROOT / "apps/api",
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0,
        )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            for _ in range(120):
                assert process.poll() is None, log_path.read_text(encoding="utf-8", errors="replace")
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.TransportError:
                    time.sleep(0.5)
            created = client.post("/api/v1/setup/admin", json={"username": "admin", "password": "correct-horse-battery"})
            assert created.is_success, created.text
            with client.stream("GET", "/api/v1/events") as stream:
                assert stream.status_code == 200
                chunks = stream.iter_text()  # kept: dropping the iterator closes the stream
                assert "connected" in next(chunks)
                time.sleep(1)  # the workers of the lifespan are waiting
                started = time.monotonic()
                process.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGTERM)
                process.wait(timeout=60)
                elapsed = time.monotonic() - started
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    output = log_path.read_text(encoding="utf-8", errors="replace")
    assert "Waiting for connections to close" in output, "the stream was not open any more"
    assert "Application shutdown complete." in output, output
    assert elapsed < 10, f"{elapsed:.1f} s\n{output}"
