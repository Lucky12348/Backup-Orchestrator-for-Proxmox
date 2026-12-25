"""B8: the Alembic baseline on a real PostgreSQL (CI service container).

PBO_TEST_POSTGRES_URL = a server where databases can be created, e.g.
postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres. Skipped without it.
"""

import os
import uuid
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from test_migrations import check_restores_both_ways

import app.models  # noqa: F401  (register tables on Base.metadata)
from app.db.base import Base
from app.db.migrate import run_migrations

SERVER_URL = os.environ.get("PBO_TEST_POSTGRES_URL", "")
FIXTURES = Path(__file__).parent / "fixtures"

pytestmark = pytest.mark.skipif(not SERVER_URL, reason="PBO_TEST_POSTGRES_URL is not set")


@pytest.fixture
def engine():
    name = f"pbo_test_{uuid.uuid4().hex[:12]}"
    server = create_engine(SERVER_URL, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}" ENCODING \'UTF8\' TEMPLATE template0'))
    engine = create_engine(make_url(SERVER_URL).set(database=name))
    yield engine
    engine.dispose()
    with server.connect() as connection:
        connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    server.dispose()


def _load(engine, fixture: str) -> None:
    with engine.begin() as connection:
        # One simple-protocol call: the dump holds many statements.
        connection.connection.driver_connection.execute((FIXTURES / fixture).read_bytes(), prepare=False)


def _rows(engine) -> dict[str, list[dict]]:
    with engine.connect() as connection:
        return {
            table: [dict(row) for row in connection.execute(text(f'SELECT * FROM "{table}" ORDER BY 1')).mappings()]
            for table in inspect(engine).get_table_names()
        }


def _schema(engine) -> list[tuple]:
    with engine.connect() as connection:
        columns = connection.execute(
            text(
                "SELECT table_name, column_name, data_type, character_maximum_length, is_nullable, column_default "
                "FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2"
            )
        )
        indexes = connection.execute(text("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2"))
        constraints = connection.execute(
            text(
                "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2"
            )
        )
        return [tuple(row) for result in (columns, indexes, constraints) for row in result]


def _assert_matches_models(engine) -> None:
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def _assert_second_run_changes_nothing(engine) -> None:
    before = (_schema(engine), _rows(engine))
    run_migrations(engine)
    assert (_schema(engine), _rows(engine)) == before


def _assert_data_kept(before: dict[str, list[dict]], after: dict[str, list[dict]]) -> None:
    for table, rows in before.items():
        if table == "alembic_version":
            continue
        assert len(after[table]) == len(rows), table
        for old, new in zip(rows, after[table], strict=True):
            assert {key: new[key] for key in old} == old, table


def test_new_database(engine):
    run_migrations(engine)
    _assert_matches_models(engine)
    _assert_second_run_changes_nothing(engine)


def test_the_restores_migration_goes_both_ways(engine):
    check_restores_both_ways(engine)


@pytest.mark.parametrize(
    ("fixture", "filled"),
    [
        ("db_v0_1_0.sql", {"virtual_machines", "external_disks", "disk_assignments", "backup_runs", "external_backup_runs", "disk_preparation_runs"}),
        ("db_public_release_0016.sql", {"external_disks", "users", "app_settings", "scheduled_backup_runs", "notification_preferences", "pbs_usb_mappings", "inbox_items"}),
    ],
)
def test_existing_database_keeps_its_data(engine, fixture, filled):
    _load(engine, fixture)
    before = _rows(engine)
    assert filled <= {table for table, rows in before.items() if rows}
    run_migrations(engine)
    _assert_matches_models(engine)
    _assert_data_kept(before, _rows(engine))
    _assert_second_run_changes_nothing(engine)


def test_v0_1_0_rows_get_the_documented_defaults(engine):
    _load(engine, "db_v0_1_0.sql")
    run_migrations(engine)
    disk = _rows(engine)["external_disks"][0]
    assert (disk["presence_state"], disk["verify_recommended"], disk["serial_aliases"]) == ("absent", None, None)
    assert _rows(engine)["external_backup_runs"][0]["auto_eject_after_success"] is False


def test_ids_continue_after_the_upgrade(engine):
    _load(engine, "db_v0_1_0.sql")
    run_migrations(engine)
    with engine.begin() as connection:
        last = connection.execute(text("SELECT max(id) FROM backup_runs")).scalar_one()
        new = connection.execute(
            text("INSERT INTO backup_runs (status, started_at, triggered_by) VALUES ('SUCCESS', now(), 'test') RETURNING id")
        ).scalar_one()
    assert new == last + 1


def test_a_failed_migration_leaves_the_database_untouched(engine):
    """One transaction for the whole upgrade: nothing half-applied."""
    _load(engine, "db_v0_1_0.sql")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE inbox_items (id integer)"))  # 0016 cannot create it
    before = (_schema(engine), _rows(engine))
    with pytest.raises(Exception, match="inbox_items"):
        run_migrations(engine)
    assert (_schema(engine), _rows(engine)) == before
