from datetime import datetime

from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (register tables on Base.metadata)
from app.db.base import Base
from app.db.migrate import alembic_config, run_migrations
from app.models import BackupRunStatus, ExternalBackupMode, ExternalBackupRun, ExternalDisk, GuestRestore


def test_upgrade_creates_every_table_and_is_idempotent(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'pbo.sqlite'}")
    run_migrations(engine)
    run_migrations(engine)  # second start: nothing to do

    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == {*Base.metadata.tables, "alembic_version"}
    for name, table in Base.metadata.tables.items():
        assert {column["name"] for column in inspector.get_columns(name)} == set(table.columns.keys()), name
    engine.dispose()


def test_update_command_of_older_installs_still_finds_create_tables(tmp_path, monkeypatch):
    """The `update` script of an installed version runs `create_tables();
    run_migrations(engine)` against the NEW code (pbo-update.sh)."""
    from app.db import init

    engine = create_engine(f"sqlite:///{tmp_path / 'update.sqlite'}")
    monkeypatch.setattr(init, "engine", engine)
    init.create_tables()
    run_migrations(engine)
    assert "external_disks" in inspect(engine).get_table_names()
    engine.dispose()


def downgrade(engine, revision):
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, revision)


def check_restores_both_ways(engine):
    """0020: up, down with data, up again. Also run on PostgreSQL."""

    def tables():
        return {name: {column["name"] for column in inspect(engine).get_columns(name)} for name in inspect(engine).get_table_names()}

    run_migrations(engine, "0019_verify_retention")
    before = tables()
    run_migrations(engine)
    with Session(engine) as db:
        db.add(ExternalDisk(id=1, serial_number="A", display_name="A"))
        db.flush()
        for number, restore in ((1, False), (2, True), (3, None)):
            db.add(ExternalBackupRun(
                id=number, disk_id=1, status=BackupRunStatus.SUCCESS, mode=ExternalBackupMode.DEDICATED, started_at=datetime(2026, 12, 25), created_at=datetime(2026, 12, 25),
                datastore_name="x", target_path="/x", restore=restore,
            ))  # fmt: skip
        db.flush()
        db.add(GuestRestore(run_id=2, disk_id=1, file_name="f", guest="vm/100", vmid="104"))
        db.commit()
    downgrade(engine, "0019_verify_retention")
    assert tables() == before
    with engine.connect() as connection:  # the older version never takes a restore for a backup
        assert connection.execute(text("SELECT id FROM external_backup_runs ORDER BY id")).scalars().all() == [1, 3]
    run_migrations(engine)
    assert "guest_restores" in tables()

    # 0021: a restore from PBS has no disk; the older version cannot hold it.
    with Session(engine) as db:
        db.add(ExternalBackupRun(
            id=4, disk_id=None, status=BackupRunStatus.SUCCESS, mode=ExternalBackupMode.DEDICATED, started_at=datetime(2026, 12, 25), created_at=datetime(2026, 12, 25),
            datastore_name="main", target_path="pve1", restore=True,
        ))  # fmt: skip
        db.flush()
        db.add(GuestRestore(run_id=4, disk_id=None, file_name="f", guest="vm/100", vmid="104"))
        db.add(GuestRestore(run_id=1, disk_id=1, file_name="g", guest="vm/100", vmid="105"))
        db.commit()
    downgrade(engine, "0020_guest_restores")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT id FROM external_backup_runs ORDER BY id")).scalars().all() == [1, 3]
        assert connection.execute(text("SELECT file_name FROM guest_restores")).scalars().all() == ["g"]
    assert all(not column["nullable"] for name in ("external_backup_runs", "guest_restores") for column in inspect(engine).get_columns(name) if column["name"] == "disk_id")
    run_migrations(engine)


def test_the_restores_migration_goes_both_ways(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'both.sqlite'}")
    check_restores_both_ways(engine)
    engine.dispose()
