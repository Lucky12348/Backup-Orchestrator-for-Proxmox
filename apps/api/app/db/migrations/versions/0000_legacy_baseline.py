"""Baseline (B8): the tables that `create_all()` + `ensure_*_schema()` used to
create at every start, now owned by Alembic like the others.

It is the root revision, before 0001, because 0011 references `external_disks`:

* new database: creates the tables as they were before 0005..0013, which then
  add their own columns;
* database without Alembic history (v0.1.0 and later, before 0001): creates
  the missing tables and adds the missing columns, the data is kept;
* database already at 0001 or later: Alembic considers this revision applied
  (it is an ancestor) and does not run it. Those databases already have these
  tables: every start ran `create_tables()` before Alembic.

The tables are described here, not read from the models: a revision must not
change when the models do.

Revision ID: 0000_legacy_baseline
Revises:
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0000_legacy_baseline"
down_revision = None
branch_labels = None
depends_on = None

# SqlAlchemy enums stored as VARCHAR(longest member name).
VM_TYPE = sa.String(2)
RUN_STATUS = sa.String(7)
NOW = sa.text("CURRENT_TIMESTAMP")


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), primary_key=True)


def _flag(name: str, default: bool | None = None) -> sa.Column:
    server_default = None if default is None else (sa.true() if default else sa.false())
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=server_default)


def _required(name: str, type_, server_default=None) -> sa.Column:
    return sa.Column(name, type_, nullable=False, server_default=server_default)


def _tables() -> dict[str, list]:
    """Parents first. `server_default` = columns that may have to be added to a
    table that already holds rows."""
    return {
        "agent_heartbeats": [
            _id(),
            _required("hostname", sa.String(255)),
            _required("agent_version", sa.String(64)),
            _required("observed_at", sa.DateTime()),
        ],
        "backup_runs": [
            _id(),
            _required("status", RUN_STATUS),
            _required("started_at", sa.DateTime()),
            sa.Column("finished_at", sa.DateTime()),
            _required("triggered_by", sa.String(64)),
            sa.Column("summary", sa.Text()),
        ],
        "virtual_machines": [
            _id(),
            _required("name", sa.String(255)),
            _required("vm_type", VM_TYPE),
            _flag("critical"),
            _required("size_gb", sa.Integer()),
            _flag("enabled"),
            _required("source", sa.String(32), "seed"),
            sa.Column("external_id", sa.String(64)),
            sa.Column("node_name", sa.String(255)),
            sa.Column("runtime_status", sa.String(64)),
            sa.Column("last_seen_at", sa.DateTime()),
            sa.Column("last_backup_at", sa.DateTime()),
            sa.UniqueConstraint("source", "external_id", name="uq_virtual_machines_source_external_id"),
        ],
        "external_disks": [
            _id(),
            _required("serial_number", sa.String(255)),
            sa.Column("reported_serial_number", sa.String(255)),
            sa.Column("reported_display_name", sa.String(255)),
            sa.Column("reported_model_name", sa.String(255)),
            sa.Column("reported_mount_path", sa.String(255)),
            sa.Column("canonical_serial_number", sa.String(255)),
            sa.Column("serial_aliases", sa.JSON()),
            _required("display_name", sa.String(255)),
            _required("capacity_gb", sa.Integer()),
            _flag("connected"),
            _flag("dedicated_backup_disk"),
            _flag("allow_existing_data"),
            sa.Column("preferred_root_path", sa.String(255)),
            sa.Column("notes", sa.Text()),
            sa.Column("filesystem_type", sa.String(64)),
            sa.Column("model_name", sa.String(255)),
            sa.Column("mount_path", sa.String(255)),
            sa.Column("filesystem_total_gb", sa.Integer()),
            sa.Column("filesystem_used_gb", sa.Integer()),
            sa.Column("filesystem_free_gb", sa.Integer()),
            sa.Column("last_seen_at", sa.DateTime()),
            sa.Column("detection_reason", sa.String(255)),
            sa.Column("candidate_type", sa.String(64)),
            _flag("trusted", False),
            sa.Column("usable_capacity_gb", sa.Integer()),
            _required("reserved_capacity_gb", sa.Integer(), "0"),
            sa.Column("planning_notes", sa.Text()),
            _required("source", sa.String(32), "seed"),
            sa.Column("reported_by_hostname", sa.String(255)),
            _flag("active", True),
            sa.Column("handoff_status", sa.String(32)),
            sa.Column("proxmox_usb_mapping", sa.String(255)),
            sa.Column("pbs_handoff_slot", sa.String(32)),
            _flag("pbs_visible", False),
            sa.Column("pbs_device_path", sa.String(255)),
            sa.Column("pbs_datastore_name", sa.String(255)),
            sa.Column("pbs_mount_path", sa.String(512)),
            sa.Column("pbs_filesystem_type", sa.String(64)),
            _flag("prepared_as_pbs_datastore", False),
            _required("presence_state", sa.String(16), "absent"),
            sa.Column("last_detection_notified_at", sa.DateTime()),
            sa.UniqueConstraint("serial_number", name="external_disks_serial_number_key"),
        ],
        "disk_assignments": [
            _id(),
            sa.Column("disk_id", sa.Integer(), sa.ForeignKey("external_disks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("vm_id", sa.Integer(), sa.ForeignKey("virtual_machines.id", ondelete="CASCADE"), nullable=False),
            _flag("pinned"),
            sa.UniqueConstraint("disk_id", "vm_id", name="uq_disk_assignment_disk_vm"),
        ],
        "disk_preparation_runs": [
            _id(),
            sa.Column("disk_id", sa.Integer(), sa.ForeignKey("external_disks.id"), nullable=False),
            _required("mode", sa.String(22)),
            _required("status", RUN_STATUS),
            _required("started_at", sa.DateTime()),
            sa.Column("finished_at", sa.DateTime()),
            sa.Column("message", sa.Text()),
            sa.Column("mount_path", sa.String(512)),
            sa.Column("filesystem_type", sa.String(64)),
            _required("created_at", sa.DateTime(), NOW),
        ],
        "external_backup_runs": [
            _id(),
            sa.Column("disk_id", sa.Integer(), sa.ForeignKey("external_disks.id"), nullable=False),
            _required("status", RUN_STATUS),
            _required("started_at", sa.DateTime()),
            sa.Column("finished_at", sa.DateTime()),
            _required("target_path", sa.String(512)),
            _required("datastore_name", sa.String(255)),
            sa.Column("message", sa.Text()),
            sa.Column("stdout_log", sa.Text()),
            sa.Column("stderr_log", sa.Text()),
            sa.Column("command_summary", sa.Text()),
            sa.Column("execution_cwd", sa.String(512)),
            sa.Column("return_code", sa.Integer()),
            sa.Column("current_step", sa.String(128)),
            sa.Column("progress_message", sa.Text()),
            sa.Column("last_log_at", sa.DateTime()),
            sa.Column("progress_percent", sa.Float()),
            sa.Column("total_groups", sa.Integer()),
            sa.Column("completed_groups", sa.Integer()),
            sa.Column("current_group", sa.String(255)),
            sa.Column("current_snapshot", sa.String(255)),
            sa.Column("current_archive", sa.String(255)),
            sa.Column("downloaded_bytes", sa.BigInteger()),
            sa.Column("current_speed", sa.String(64)),
            sa.Column("last_progress_at", sa.DateTime()),
            sa.Column("warning_messages", sa.JSON()),
            sa.Column("failed_groups", sa.JSON()),
            sa.Column("pbs_sync_job_id", sa.String(255)),
            sa.Column("pbs_remote_id", sa.String(255)),
            sa.Column("pbs_task_upid", sa.Text()),
            sa.Column("elapsed_seconds", sa.Integer()),
            _flag("auto_eject_after_success", False),
            _required("mode", sa.String(11)),
            _required("created_at", sa.DateTime(), NOW),
        ],
        "scheduled_backup_events": [
            _id(),
            _required("title", sa.String(255)),
            _flag("enabled"),
            _required("disk_serial", sa.String(255)),
            sa.Column("disk_label_or_model", sa.String(255)),
            _required("datastore", sa.String(255)),
            _required("recurrence_type", sa.String(7)),
            sa.Column("recurrence_config", sa.JSON()),
            _required("timezone", sa.String(64)),
            _required("window_starts_at", sa.DateTime()),
            _required("window_duration_minutes", sa.Integer()),
            _required("notify_before_minutes", sa.Integer()),
            _required("start_mode", sa.String(21)),
            _flag("auto_eject_after_success"),
            sa.Column("last_status", sa.String(32)),
            sa.Column("last_triggered_at", sa.DateTime()),
            sa.Column("last_completed_at", sa.DateTime()),
            sa.Column("deleted_at", sa.DateTime()),
            _required("created_at", sa.DateTime()),
            _required("updated_at", sa.DateTime()),
        ],
        "scheduled_backup_runs": [
            _id(),
            sa.Column("event_id", sa.Integer(), sa.ForeignKey("scheduled_backup_events.id"), nullable=False),
            _required("scheduled_for", sa.DateTime()),
            _required("window_starts_at", sa.DateTime()),
            _required("window_ends_at", sa.DateTime()),
            _required("status", sa.String(27)),
            sa.Column("disk_seen_at", sa.DateTime()),
            sa.Column("reminder_sent_at", sa.DateTime()),
            sa.Column("backup_run_id", sa.Integer(), sa.ForeignKey("external_backup_runs.id")),
            sa.Column("started_at", sa.DateTime()),
            sa.Column("finished_at", sa.DateTime()),
            sa.Column("error", sa.Text()),
            _required("created_at", sa.DateTime()),
            _required("updated_at", sa.DateTime()),
        ],
        "notification_preferences": [
            _id(),
            sa.Column("notifications_enabled_override", sa.Boolean()),
            _flag("notify_on_backup_success"),
            _flag("notify_on_backup_failure"),
            _flag("notify_on_disk_eject_ready"),
            _flag("notify_on_update_result"),
            _flag("notify_on_agent_degraded"),
            _flag("notify_on_low_coverage"),
            _flag("notify_on_disk_new_detected", True),
            _flag("notify_on_disk_known_detected", True),
            _flag("notify_on_planned_disk_detected", True),
            _flag("notify_on_planned_backup_reminder", True),
            _flag("notify_on_planned_backup_started", True),
            _flag("notify_on_planned_confirmation_required", True),
            _flag("notify_on_planned_backup_missed", True),
            _required("low_coverage_threshold_percent", sa.Float()),
            _required("disk_detection_notify_cooldown_seconds", sa.Integer()),
            _required("updated_at", sa.DateTime()),
        ],
        "asset_ignores": [
            _id(),
            _required("source", sa.String(32), "proxmox"),
            _required("node", sa.String(255), ""),
            _required("vmid", sa.String(64), ""),
            _flag("ignored", False),
            sa.Column("reason", sa.Text()),
            _required("updated_at", sa.DateTime(), NOW),
            sa.UniqueConstraint("source", "node", "vmid", name="uq_asset_ignores_source_node_vmid"),
        ],
        "activity_events": [
            _id(),
            _required("created_at", sa.DateTime()),
            _required("category", sa.String(64)),
            _required("action", sa.String(64)),
            _required("status", sa.String(16)),
            _required("summary", sa.Text()),
            sa.Column("details", sa.JSON()),
        ],
    }


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    present = set(inspector.get_table_names())
    for name, items in _tables().items():
        if name not in present:
            op.create_table(name, *items)
            continue
        existing = {column["name"] for column in inspector.get_columns(name)}
        for item in items:
            if isinstance(item, sa.Column) and item.name not in existing:
                op.add_column(name, item)

    op.create_index(
        "ix_virtual_machines_source_external_id",
        "virtual_machines",
        ["source", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
        sqlite_where=sa.text("external_id IS NOT NULL"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_external_disks_canonical_serial_number", "external_disks", ["canonical_serial_number"], if_not_exists=True
    )
    op.create_index(
        "ix_asset_ignores_source_node_vmid", "asset_ignores", ["source", "node", "vmid"], unique=True, if_not_exists=True
    )
    op.create_index("ix_activity_events_created_at", "activity_events", ["created_at"], if_not_exists=True)


def downgrade() -> None:
    """Keeps the tables: they hold the operator's data and predate Alembic."""
