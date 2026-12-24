from sqlalchemy import create_engine, inspect

import app.models  # noqa: F401  (register tables on Base.metadata)
from app.db.base import Base
from app.db.migrate import run_migrations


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
