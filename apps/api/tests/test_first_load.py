"""Phase 8.3.2: the first load after the wizard asks for /overview, /vms and
/integrations/proxmox/inventory at the same time, and all three record the
infrastructure VMs. Real sessions in real threads, held together by a barrier.

On SQLite (a file, one connection per session) everywhere, and on PostgreSQL
when PBO_TEST_POSTGRES_URL is set (CI job "migrations"), like
test_migrations_postgres.py.
"""

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.models import AssetIgnore, VirtualMachine
from app.models.virtual_machine import VMType
from app.services import asset_ignores, infrastructure

SERVER_URL = os.environ.get("PBO_TEST_POSTGRES_URL", "")
FIRST_LOAD = ("/api/v1/overview", "/api/v1/vms", "/api/v1/integrations/proxmox/inventory")
IGNORE_URL = "/api/v1/assets/proxmox/pve/100/ignore"


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param("postgresql", marks=pytest.mark.skipif(not SERVER_URL, reason="PBO_TEST_POSTGRES_URL is not set")),
    ]
)
def session_factory(request, tmp_path):
    """Replaces the shared in-memory connection of conftest.py: here each
    session has its own connection, as in production."""
    server = None
    if request.param == "sqlite":
        engine = create_engine(f"sqlite:///{(tmp_path / 'pbo.sqlite').as_posix()}")
    else:
        name = f"pbo_test_{uuid.uuid4().hex[:12]}"
        server = create_engine(SERVER_URL, isolation_level="AUTOCOMMIT")
        with server.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}" ENCODING \'UTF8\' TEMPLATE template0'))
        engine = create_engine(make_url(SERVER_URL).set(database=name))
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
    engine.dispose()
    if server is not None:
        with server.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        server.dispose()


@pytest.fixture
def signed_in(client, session_factory, monkeypatch):
    """What the wizard leaves behind: an account, the inventory, no ignore row."""
    client = TestClient(client.app, base_url="https://testserver", raise_server_exceptions=False)
    created = client.post("/api/v1/setup/admin", json={"username": "admin", "password": "a-long-password"})
    assert created.status_code == 201
    monkeypatch.setattr(infrastructure, "configured_pbs_vmid", lambda db: 100)
    monkeypatch.setattr(infrastructure, "_hostnames", lambda: {"pbo"})
    with session_factory() as db:
        for name, vmid, kind in (("pbs", "100", VMType.VM), ("web", "101", VMType.VM), ("pbo", "105", VMType.CT)):
            db.add(VirtualMachine(name=name, vm_type=kind, source="proxmox", external_id=vmid, node_name="pve", enabled=True))
        db.commit()
    return client


def _together(calls):
    with ThreadPoolExecutor(len(calls)) as pool:
        return [future.result(timeout=60) for future in [pool.submit(call) for call in calls]]


def _hold_after_first_read(monkeypatch, parties):
    """Every request has read "no row yet" before any of them writes."""
    barrier = threading.Barrier(parties, timeout=30)
    seen = threading.local()
    read = infrastructure.get_asset_ignore_map

    def held(db, vms=None):
        rows = read(db, vms)
        if not getattr(seen, "done", False):
            seen.done = True
            barrier.wait()
        return rows

    monkeypatch.setattr(infrastructure, "get_asset_ignore_map", held)


def _rows(session_factory):
    with session_factory() as db:
        return {row.vmid: row for row in db.scalars(select(AssetIgnore))}


def test_the_three_requests_of_the_first_load_all_answer(signed_in, session_factory, monkeypatch):
    _hold_after_first_read(monkeypatch, len(FIRST_LOAD))
    answers = _together([lambda url=url: signed_in.get(url) for url in FIRST_LOAD])

    assert [answer.status_code for answer in answers] == [200, 200, 200]
    overview, vms, inventory = (answer.json() for answer in answers)
    assert vms == inventory
    assert {vm["name"]: vm["ignored"] for vm in vms} == {"pbs": True, "web": False, "pbo": True}
    assert (overview["infrastructure_ignored"], overview["ignored_vms"], overview["total_vms"]) == (2, 2, 1)
    rows = _rows(session_factory)
    assert {vmid: (row.ignored, row.reason) for vmid, row in rows.items()} == {
        "100": (True, "infrastructure"),
        "105": (True, "infrastructure"),
    }


def test_the_choice_of_the_user_wins_over_a_first_load_that_already_read(signed_in, session_factory, monkeypatch):
    """The user re-includes the PBS VM between the read and the write of a page load."""
    read = infrastructure.get_asset_ignore_map
    choices = []

    def choose_meanwhile(db, vms=None):
        rows = read(db, vms)
        if not choices:
            choices.append(signed_in.patch(IGNORE_URL, json={"ignored": False}))
        return rows

    monkeypatch.setattr(infrastructure, "get_asset_ignore_map", choose_meanwhile)
    answer = signed_in.get("/api/v1/vms")

    assert choices[0].status_code == 200 and answer.status_code == 200
    assert {vm["name"]: vm["ignored"] for vm in answer.json()} == {"pbs": False, "web": False, "pbo": True}
    assert _rows(session_factory)["100"].ignored is False


def test_the_choice_of_the_user_wins_when_both_write_at_once(signed_in, session_factory, monkeypatch):
    for _ in range(10):
        with session_factory() as db:
            db.query(AssetIgnore).delete()
            db.commit()
        barrier = threading.Barrier(2, timeout=30)

        def choose(barrier=barrier):
            barrier.wait()
            return signed_in.patch(IGNORE_URL, json={"ignored": False})

        def load(barrier=barrier):
            barrier.wait()
            return signed_in.get("/api/v1/vms")

        assert [answer.status_code for answer in _together([choose, load])] == [200, 200]
        assert _rows(session_factory)["100"].ignored is False


def test_two_choices_at_once_are_both_accepted(signed_in, session_factory):
    for _ in range(10):
        with session_factory() as db:
            db.query(AssetIgnore).delete()
            db.commit()
        barrier = threading.Barrier(2, timeout=30)

        def choose(ignored, barrier=barrier):
            barrier.wait()
            return signed_in.patch(IGNORE_URL, json={"ignored": ignored, "reason": f"asked {ignored}"})

        answers = _together([lambda: choose(True), lambda: choose(False)])
        assert [answer.status_code for answer in answers] == [200, 200]
        # Each request is told what it asked for, and the row is one of them, whole.
        assert [answer.json()["ignored"] for answer in answers] == [True, False]
        row = _rows(session_factory)["100"]
        assert row.reason == f"asked {row.ignored}"


def test_a_choice_replaces_the_former_one(session_factory):
    with session_factory() as db:
        key = {"source": "proxmox", "node": "pve", "vmid": "100"}
        first = asset_ignores.upsert_asset_ignore(db, **key, ignored=True, reason="lab")
        second = asset_ignores.upsert_asset_ignore(db, **key, ignored=False)
        assert (second.id, second.ignored, second.reason) == (first.id, False, None)


def test_the_session_still_works_after_a_conflict(session_factory):
    key = {"source": "proxmox", "node": "pve", "vmid": "100"}
    with session_factory() as db, session_factory() as other:
        vm = VirtualMachine(name="web", vm_type=VMType.VM, source="proxmox", external_id="101", node_name="pve", enabled=True)
        asset_ignores.upsert_asset_ignore(other, **key, ignored=False, reason="mine")
        asset_ignores.add_asset_ignore_if_absent(db, **key, ignored=True, reason="infrastructure")
        db.add(vm)
        db.commit()
        row = asset_ignores.get_asset_ignore_map(db)[("proxmox", "pve", "100")]
        assert (row.ignored, row.reason) == (False, "mine")


@contextmanager
def _writes(engine):
    seen = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            seen.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", record)
    yield seen
    event.remove(engine, "before_cursor_execute", record)


def test_a_first_get_inserts_nothing_that_can_collide(signed_in, session_factory):
    """Every GET on a database that was never read: an insert there would be sent
    twice by two pages opened together, so it must tolerate a row already there."""
    routes = [
        path
        for path, operations in signed_in.app.openapi()["paths"].items()
        if "get" in operations and path != "/api/v1/events"  # endless stream, reads no table
    ]
    assert set(FIRST_LOAD) <= set(routes)
    params = {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00", "vmid": "100"}
    with _writes(session_factory.kw["bind"]) as writes:
        for route in routes:
            path = route
            for name in ("disk_id", "run_id", "event_id", "channel_id"):
                path = path.replace(f"{{{name}}}", "1")
            signed_in.get(path, params=params)
    assert writes, "the infrastructure rows are written by the first load"
    assert [statement for statement in writes if "ON CONFLICT" not in statement] == []
