-- Real PostgreSQL dump of public-release at ec0f3e6 (create_tables() + Alembic 0016, demo data + a few rows).


CREATE TABLE public.activity_events (
    id integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    category character varying(64) NOT NULL,
    action character varying(64) NOT NULL,
    status character varying(16) NOT NULL,
    summary text NOT NULL,
    details json
);

CREATE SEQUENCE public.activity_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.activity_events_id_seq OWNED BY public.activity_events.id;

CREATE TABLE public.agent_heartbeats (
    id integer NOT NULL,
    hostname character varying(255) NOT NULL,
    agent_version character varying(64) NOT NULL,
    observed_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.agent_heartbeats_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.agent_heartbeats_id_seq OWNED BY public.agent_heartbeats.id;

CREATE TABLE public.agent_pairing_codes (
    id integer NOT NULL,
    code_hash character varying(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    agent_id integer
);

CREATE SEQUENCE public.agent_pairing_codes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.agent_pairing_codes_id_seq OWNED BY public.agent_pairing_codes.id;

CREATE TABLE public.agent_updates (
    id integer NOT NULL,
    agent_id integer,
    role character varying(16) NOT NULL,
    trigger character varying(32) NOT NULL,
    status character varying(16) NOT NULL,
    from_build character varying(64),
    to_build character varying(64) NOT NULL,
    from_version character varying(64),
    to_version character varying(64),
    code character varying(64),
    message text,
    started_at timestamp with time zone NOT NULL,
    finished_at timestamp with time zone
);

CREATE SEQUENCE public.agent_updates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.agent_updates_id_seq OWNED BY public.agent_updates.id;

CREATE TABLE public.agents (
    id integer NOT NULL,
    role character varying(16) NOT NULL,
    hostname character varying(253) NOT NULL,
    base_url character varying(512) NOT NULL,
    fingerprint character varying(95) NOT NULL,
    token_encrypted text NOT NULL,
    callback_token_hash character varying(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone,
    revoked_at timestamp with time zone,
    agent_version character varying(64),
    build_id character varying(64),
    version_seen_at timestamp with time zone
);

CREATE SEQUENCE public.agents_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.agents_id_seq OWNED BY public.agents.id;

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);

CREATE TABLE public.app_settings (
    key character varying(128) NOT NULL,
    value text,
    is_secret boolean DEFAULT false NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.asset_ignores (
    id integer NOT NULL,
    source character varying(32) NOT NULL,
    node character varying(255) NOT NULL,
    vmid character varying(64) NOT NULL,
    ignored boolean NOT NULL,
    reason text,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.asset_ignores_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.asset_ignores_id_seq OWNED BY public.asset_ignores.id;

CREATE TABLE public.backup_runs (
    id integer NOT NULL,
    status character varying(7) NOT NULL,
    started_at timestamp without time zone NOT NULL,
    finished_at timestamp without time zone,
    triggered_by character varying(64) NOT NULL,
    summary text
);

CREATE SEQUENCE public.backup_runs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.backup_runs_id_seq OWNED BY public.backup_runs.id;

CREATE TABLE public.disk_assignments (
    id integer NOT NULL,
    disk_id integer NOT NULL,
    vm_id integer NOT NULL,
    pinned boolean NOT NULL
);

CREATE SEQUENCE public.disk_assignments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.disk_assignments_id_seq OWNED BY public.disk_assignments.id;

CREATE TABLE public.disk_preparation_runs (
    id integer NOT NULL,
    disk_id integer NOT NULL,
    mode character varying(22) NOT NULL,
    status character varying(7) NOT NULL,
    started_at timestamp without time zone NOT NULL,
    finished_at timestamp without time zone,
    message text,
    mount_path character varying(512),
    filesystem_type character varying(64),
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.disk_preparation_runs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.disk_preparation_runs_id_seq OWNED BY public.disk_preparation_runs.id;

CREATE TABLE public.external_backup_runs (
    id integer NOT NULL,
    disk_id integer NOT NULL,
    status character varying(7) NOT NULL,
    started_at timestamp without time zone NOT NULL,
    finished_at timestamp without time zone,
    target_path character varying(512) NOT NULL,
    datastore_name character varying(255) NOT NULL,
    message text,
    stdout_log text,
    stderr_log text,
    command_summary text,
    execution_cwd character varying(512),
    return_code integer,
    current_step character varying(128),
    progress_message text,
    last_log_at timestamp without time zone,
    progress_percent double precision,
    total_groups integer,
    completed_groups integer,
    current_group character varying(255),
    current_snapshot character varying(255),
    current_archive character varying(255),
    downloaded_bytes bigint,
    current_speed character varying(64),
    last_progress_at timestamp without time zone,
    warning_messages json,
    failed_groups json,
    pbs_sync_job_id character varying(255),
    pbs_remote_id character varying(255),
    pbs_task_upid text,
    elapsed_seconds integer,
    auto_eject_after_success boolean NOT NULL,
    group_filter json,
    verify_after_backup boolean,
    verify_only boolean,
    interrupted character varying(32),
    repair boolean,
    mode character varying(11) NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.external_backup_runs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.external_backup_runs_id_seq OWNED BY public.external_backup_runs.id;

CREATE TABLE public.external_disks (
    id integer NOT NULL,
    serial_number character varying(255) NOT NULL,
    reported_serial_number character varying(255),
    reported_display_name character varying(255),
    reported_model_name character varying(255),
    reported_mount_path character varying(255),
    canonical_serial_number character varying(255),
    serial_aliases json,
    display_name character varying(255) NOT NULL,
    capacity_gb integer NOT NULL,
    connected boolean NOT NULL,
    dedicated_backup_disk boolean NOT NULL,
    allow_existing_data boolean NOT NULL,
    preferred_root_path character varying(255),
    notes text,
    filesystem_type character varying(64),
    model_name character varying(255),
    mount_path character varying(255),
    filesystem_total_gb integer,
    filesystem_used_gb integer,
    filesystem_free_gb integer,
    last_seen_at timestamp without time zone,
    detection_reason character varying(255),
    candidate_type character varying(64),
    trusted boolean NOT NULL,
    usable_capacity_gb integer,
    reserved_capacity_gb integer NOT NULL,
    planning_notes text,
    source character varying(32) NOT NULL,
    reported_by_hostname character varying(255),
    active boolean NOT NULL,
    handoff_status character varying(32),
    proxmox_usb_mapping character varying(255),
    pbs_handoff_slot character varying(32),
    pbs_visible boolean NOT NULL,
    pbs_device_path character varying(255),
    pbs_datastore_name character varying(255),
    pbs_mount_path character varying(512),
    pbs_filesystem_type character varying(64),
    pbs_backing_device character varying(128),
    pbs_datastore_path character varying(512),
    pbs_marker_source character varying(16),
    pbs_marker_recorded_at timestamp without time zone,
    prepared_as_pbs_datastore boolean NOT NULL,
    presence_state character varying(16) NOT NULL,
    usb_location json,
    usb_location_seen_at timestamp without time zone,
    last_detection_notified_at timestamp without time zone,
    operator_decision character varying(16),
    partitions json,
    color character varying(16),
    location_note character varying(500),
    photo_file character varying(128),
    rotational boolean,
    transport character varying(32),
    usb_speed_mbps integer,
    smart_status character varying(16),
    smart_details json,
    smart_checked_at timestamp without time zone,
    retention json,
    contents_cache json,
    contents_cached_at timestamp without time zone,
    usage_history json,
    usage_alert_level integer,
    verify_recommended boolean,
    unsafe_removal_at timestamp without time zone,
    verify_required boolean,
    damaged_snapshots json
);

CREATE SEQUENCE public.external_disks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.external_disks_id_seq OWNED BY public.external_disks.id;

CREATE TABLE public.inbox_items (
    id integer NOT NULL,
    source character varying(8) DEFAULT 'event'::character varying NOT NULL,
    event character varying(64) NOT NULL,
    level character varying(8) NOT NULL,
    dedup_key character varying(255) NOT NULL,
    params json,
    title character varying(255),
    body text,
    link character varying(255),
    disk_id integer,
    count integer DEFAULT 1 NOT NULL,
    read_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE SEQUENCE public.inbox_items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.inbox_items_id_seq OWNED BY public.inbox_items.id;

CREATE TABLE public.notification_channels (
    id integer NOT NULL,
    name character varying(120) NOT NULL,
    kind character varying(16) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    config json NOT NULL,
    secrets_encrypted text,
    events json NOT NULL,
    min_level character varying(8) DEFAULT 'info'::character varying NOT NULL,
    quiet_start character varying(5),
    quiet_end character varying(5),
    digest boolean DEFAULT false NOT NULL,
    digest_time character varying(5) DEFAULT '08:00'::character varying NOT NULL,
    last_digest_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE SEQUENCE public.notification_channels_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.notification_channels_id_seq OWNED BY public.notification_channels.id;

CREATE TABLE public.notification_deliveries (
    id integer NOT NULL,
    channel_id integer,
    channel_name character varying(120) DEFAULT ''::character varying NOT NULL,
    event character varying(48) NOT NULL,
    level character varying(8) NOT NULL,
    dedup_key character varying(255) NOT NULL,
    title character varying(255) NOT NULL,
    body text NOT NULL,
    link text,
    status character varying(12) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    duplicates integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    created_at timestamp with time zone NOT NULL,
    sent_at timestamp with time zone,
    params json
);

CREATE SEQUENCE public.notification_deliveries_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.notification_deliveries_id_seq OWNED BY public.notification_deliveries.id;

CREATE TABLE public.notification_preferences (
    id integer NOT NULL,
    notifications_enabled_override boolean,
    notify_on_backup_success boolean NOT NULL,
    notify_on_backup_failure boolean NOT NULL,
    notify_on_disk_eject_ready boolean NOT NULL,
    notify_on_update_result boolean NOT NULL,
    notify_on_agent_degraded boolean NOT NULL,
    notify_on_low_coverage boolean NOT NULL,
    notify_on_disk_new_detected boolean NOT NULL,
    notify_on_disk_known_detected boolean NOT NULL,
    notify_on_planned_disk_detected boolean NOT NULL,
    notify_on_planned_backup_reminder boolean NOT NULL,
    notify_on_planned_backup_started boolean NOT NULL,
    notify_on_planned_confirmation_required boolean NOT NULL,
    notify_on_planned_backup_missed boolean NOT NULL,
    low_coverage_threshold_percent double precision NOT NULL,
    disk_detection_notify_cooldown_seconds integer NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

CREATE TABLE public.pbs_usb_mappings (
    id integer NOT NULL,
    vmid integer NOT NULL,
    slot character varying(16) NOT NULL,
    host_value character varying(128) NOT NULL,
    disk_id integer,
    disk_serial character varying(255),
    created_at timestamp without time zone NOT NULL,
    released_at timestamp without time zone,
    release_reason character varying(32)
);

CREATE SEQUENCE public.pbs_usb_mappings_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.pbs_usb_mappings_id_seq OWNED BY public.pbs_usb_mappings.id;

CREATE TABLE public.scheduled_backup_events (
    id integer NOT NULL,
    title character varying(255) NOT NULL,
    enabled boolean NOT NULL,
    disk_serial character varying(255) NOT NULL,
    disk_label_or_model character varying(255),
    datastore character varying(255) NOT NULL,
    recurrence_type character varying(7) NOT NULL,
    recurrence_config json,
    timezone character varying(64) NOT NULL,
    window_starts_at timestamp without time zone NOT NULL,
    window_duration_minutes integer NOT NULL,
    notify_before_minutes integer NOT NULL,
    start_mode character varying(21) NOT NULL,
    auto_eject_after_success boolean NOT NULL,
    rotation_disk_serials json,
    vm_groups json,
    verify_after_backup boolean,
    last_status character varying(32),
    last_triggered_at timestamp without time zone,
    last_completed_at timestamp without time zone,
    deleted_at timestamp without time zone,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.scheduled_backup_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.scheduled_backup_events_id_seq OWNED BY public.scheduled_backup_events.id;

CREATE TABLE public.scheduled_backup_runs (
    id integer NOT NULL,
    event_id integer NOT NULL,
    scheduled_for timestamp without time zone NOT NULL,
    window_starts_at timestamp without time zone NOT NULL,
    window_ends_at timestamp without time zone NOT NULL,
    status character varying(27) NOT NULL,
    disk_seen_at timestamp without time zone,
    reminder_sent_at timestamp without time zone,
    backup_run_id integer,
    disk_serial character varying(255),
    started_at timestamp without time zone,
    finished_at timestamp without time zone,
    error text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.scheduled_backup_runs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.scheduled_backup_runs_id_seq OWNED BY public.scheduled_backup_runs.id;

CREATE TABLE public.setup_progress (
    id integer NOT NULL,
    current_step character varying(32) NOT NULL,
    data text NOT NULL,
    completed_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.setup_progress_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.setup_progress_id_seq OWNED BY public.setup_progress.id;

CREATE TABLE public.users (
    id integer NOT NULL,
    username character varying(64) NOT NULL,
    password_hash character varying(255) NOT NULL,
    is_admin boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_login_at timestamp with time zone,
    language character varying(8)
);

CREATE SEQUENCE public.users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.users_id_seq OWNED BY public.users.id;

CREATE TABLE public.virtual_machines (
    id integer NOT NULL,
    name character varying(255) NOT NULL,
    vm_type character varying(2) NOT NULL,
    critical boolean NOT NULL,
    size_gb integer NOT NULL,
    enabled boolean NOT NULL,
    source character varying(32) NOT NULL,
    external_id character varying(64),
    node_name character varying(255),
    runtime_status character varying(64),
    last_seen_at timestamp without time zone,
    last_backup_at timestamp without time zone
);

CREATE SEQUENCE public.virtual_machines_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.virtual_machines_id_seq OWNED BY public.virtual_machines.id;

ALTER TABLE ONLY public.activity_events ALTER COLUMN id SET DEFAULT nextval('public.activity_events_id_seq'::regclass);

ALTER TABLE ONLY public.agent_heartbeats ALTER COLUMN id SET DEFAULT nextval('public.agent_heartbeats_id_seq'::regclass);

ALTER TABLE ONLY public.agent_pairing_codes ALTER COLUMN id SET DEFAULT nextval('public.agent_pairing_codes_id_seq'::regclass);

ALTER TABLE ONLY public.agent_updates ALTER COLUMN id SET DEFAULT nextval('public.agent_updates_id_seq'::regclass);

ALTER TABLE ONLY public.agents ALTER COLUMN id SET DEFAULT nextval('public.agents_id_seq'::regclass);

ALTER TABLE ONLY public.asset_ignores ALTER COLUMN id SET DEFAULT nextval('public.asset_ignores_id_seq'::regclass);

ALTER TABLE ONLY public.backup_runs ALTER COLUMN id SET DEFAULT nextval('public.backup_runs_id_seq'::regclass);

ALTER TABLE ONLY public.disk_assignments ALTER COLUMN id SET DEFAULT nextval('public.disk_assignments_id_seq'::regclass);

ALTER TABLE ONLY public.disk_preparation_runs ALTER COLUMN id SET DEFAULT nextval('public.disk_preparation_runs_id_seq'::regclass);

ALTER TABLE ONLY public.external_backup_runs ALTER COLUMN id SET DEFAULT nextval('public.external_backup_runs_id_seq'::regclass);

ALTER TABLE ONLY public.external_disks ALTER COLUMN id SET DEFAULT nextval('public.external_disks_id_seq'::regclass);

ALTER TABLE ONLY public.inbox_items ALTER COLUMN id SET DEFAULT nextval('public.inbox_items_id_seq'::regclass);

ALTER TABLE ONLY public.notification_channels ALTER COLUMN id SET DEFAULT nextval('public.notification_channels_id_seq'::regclass);

ALTER TABLE ONLY public.notification_deliveries ALTER COLUMN id SET DEFAULT nextval('public.notification_deliveries_id_seq'::regclass);

ALTER TABLE ONLY public.pbs_usb_mappings ALTER COLUMN id SET DEFAULT nextval('public.pbs_usb_mappings_id_seq'::regclass);

ALTER TABLE ONLY public.scheduled_backup_events ALTER COLUMN id SET DEFAULT nextval('public.scheduled_backup_events_id_seq'::regclass);

ALTER TABLE ONLY public.scheduled_backup_runs ALTER COLUMN id SET DEFAULT nextval('public.scheduled_backup_runs_id_seq'::regclass);

ALTER TABLE ONLY public.setup_progress ALTER COLUMN id SET DEFAULT nextval('public.setup_progress_id_seq'::regclass);

ALTER TABLE ONLY public.users ALTER COLUMN id SET DEFAULT nextval('public.users_id_seq'::regclass);

ALTER TABLE ONLY public.virtual_machines ALTER COLUMN id SET DEFAULT nextval('public.virtual_machines_id_seq'::regclass);

INSERT INTO public.activity_events (id, created_at, category, action, status, summary, details) VALUES (1, '2026-11-18 10:00:00', 'disk', 'added', 'info', 'plugged', NULL);

INSERT INTO public.alembic_version (version_num) VALUES ('0016_inbox');

INSERT INTO public.app_settings (key, value, is_secret, updated_at) VALUES ('TIMEZONE', '"Europe/Paris"', false, '2026-11-18 10:00:00+00');

INSERT INTO public.asset_ignores (id, source, node, vmid, ignored, reason, updated_at) VALUES (1, 'proxmox', 'pve', '900', true, 'test', '2026-11-18 10:00:00');

INSERT INTO public.backup_runs (id, status, started_at, finished_at, triggered_by, summary) VALUES (1, 'SUCCESS', '2026-03-28 22:00:00', '2026-03-28 22:18:00', 'schedule', 'Nightly backup completed for vm-app-01 and vm-db-01.');
INSERT INTO public.backup_runs (id, status, started_at, finished_at, triggered_by, summary) VALUES (2, 'FAILED', '2026-03-27 22:00:00', '2026-03-27 22:07:00', 'manual', 'Backup interrupted because Vault Beta was not connected.');

INSERT INTO public.disk_assignments (id, disk_id, vm_id, pinned) VALUES (1, 1, 1, true);
INSERT INTO public.disk_assignments (id, disk_id, vm_id, pinned) VALUES (2, 1, 2, true);
INSERT INTO public.disk_assignments (id, disk_id, vm_id, pinned) VALUES (3, 2, 3, false);

INSERT INTO public.disk_preparation_runs (id, disk_id, mode, status, started_at, finished_at, message, mount_path, filesystem_type, created_at) VALUES (1, 1, 'DEDICATED_BACKUP', 'SUCCESS', '2026-03-28 19:45:00', '2026-03-28 19:50:00', 'Seeded preparation mounted the dedicated disk at /mnt/pbs-alpha.', '/mnt/pbs-alpha', 'ext4', '2026-03-28 19:45:00');

INSERT INTO public.external_backup_runs (id, disk_id, status, started_at, finished_at, target_path, datastore_name, message, stdout_log, stderr_log, command_summary, execution_cwd, return_code, current_step, progress_message, last_log_at, progress_percent, total_groups, completed_groups, current_group, current_snapshot, current_archive, downloaded_bytes, current_speed, last_progress_at, warning_messages, failed_groups, pbs_sync_job_id, pbs_remote_id, pbs_task_upid, elapsed_seconds, auto_eject_after_success, group_filter, verify_after_backup, verify_only, interrupted, repair, mode, created_at) VALUES (1, 1, 'SUCCESS', '2026-03-28 23:00:00', '2026-03-28 23:12:00', '/mnt/pbs-alpha/pbs-datastore', 'backup', 'Seeded external export completed to dedicated target.', 'TASK OK
Summary: synced datastore backup to /mnt/pbs-alpha/pbs-datastore', NULL, 'proxmox-backup-manager sync-job run pbo-seeded-export', '/mnt/pbs-alpha', 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, NULL, 'DEDICATED', '2026-03-28 23:00:00');

INSERT INTO public.external_disks (id, serial_number, reported_serial_number, reported_display_name, reported_model_name, reported_mount_path, canonical_serial_number, serial_aliases, display_name, capacity_gb, connected, dedicated_backup_disk, allow_existing_data, preferred_root_path, notes, filesystem_type, model_name, mount_path, filesystem_total_gb, filesystem_used_gb, filesystem_free_gb, last_seen_at, detection_reason, candidate_type, trusted, usable_capacity_gb, reserved_capacity_gb, planning_notes, source, reported_by_hostname, active, handoff_status, proxmox_usb_mapping, pbs_handoff_slot, pbs_visible, pbs_device_path, pbs_datastore_name, pbs_mount_path, pbs_filesystem_type, pbs_backing_device, pbs_datastore_path, pbs_marker_source, pbs_marker_recorded_at, prepared_as_pbs_datastore, presence_state, usb_location, usb_location_seen_at, last_detection_notified_at, operator_decision, partitions, color, location_note, photo_file, rotational, transport, usb_speed_mbps, smart_status, smart_details, smart_checked_at, retention, contents_cache, contents_cached_at, usage_history, usage_alert_level, verify_recommended, unsafe_removal_at, verify_required, damaged_snapshots) VALUES (1, 'PBO-DISK-001', NULL, NULL, NULL, NULL, NULL, NULL, 'Vault Alpha', 2000, true, true, false, '/mnt/pbs-alpha', 'Primary rotating backup disk.', 'ext4', 'Seeded Backup Disk Alpha', '/mnt/pbs-alpha', NULL, NULL, NULL, '2026-03-28 20:00:00', 'seeded development disk', 'seed', false, NULL, 0, NULL, 'seed', NULL, true, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, false, 'absent', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
INSERT INTO public.external_disks (id, serial_number, reported_serial_number, reported_display_name, reported_model_name, reported_mount_path, canonical_serial_number, serial_aliases, display_name, capacity_gb, connected, dedicated_backup_disk, allow_existing_data, preferred_root_path, notes, filesystem_type, model_name, mount_path, filesystem_total_gb, filesystem_used_gb, filesystem_free_gb, last_seen_at, detection_reason, candidate_type, trusted, usable_capacity_gb, reserved_capacity_gb, planning_notes, source, reported_by_hostname, active, handoff_status, proxmox_usb_mapping, pbs_handoff_slot, pbs_visible, pbs_device_path, pbs_datastore_name, pbs_mount_path, pbs_filesystem_type, pbs_backing_device, pbs_datastore_path, pbs_marker_source, pbs_marker_recorded_at, prepared_as_pbs_datastore, presence_state, usb_location, usb_location_seen_at, last_detection_notified_at, operator_decision, partitions, color, location_note, photo_file, rotational, transport, usb_speed_mbps, smart_status, smart_details, smart_checked_at, retention, contents_cache, contents_cached_at, usage_history, usage_alert_level, verify_recommended, unsafe_removal_at, verify_required, damaged_snapshots) VALUES (2, 'PBO-DISK-002', NULL, NULL, NULL, NULL, NULL, NULL, 'Vault Beta', 4000, false, true, false, '/mnt/pbs-beta', 'Off-site disk currently disconnected.', 'ext4', 'Seeded Backup Disk Beta', NULL, NULL, NULL, NULL, '2026-03-27 18:00:00', 'seeded development disk', 'seed', false, NULL, 0, NULL, 'seed', NULL, true, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, false, 'absent', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
INSERT INTO public.external_disks (id, serial_number, reported_serial_number, reported_display_name, reported_model_name, reported_mount_path, canonical_serial_number, serial_aliases, display_name, capacity_gb, connected, dedicated_backup_disk, allow_existing_data, preferred_root_path, notes, filesystem_type, model_name, mount_path, filesystem_total_gb, filesystem_used_gb, filesystem_free_gb, last_seen_at, detection_reason, candidate_type, trusted, usable_capacity_gb, reserved_capacity_gb, planning_notes, source, reported_by_hostname, active, handoff_status, proxmox_usb_mapping, pbs_handoff_slot, pbs_visible, pbs_device_path, pbs_datastore_name, pbs_mount_path, pbs_filesystem_type, pbs_backing_device, pbs_datastore_path, pbs_marker_source, pbs_marker_recorded_at, prepared_as_pbs_datastore, presence_state, usb_location, usb_location_seen_at, last_detection_notified_at, operator_decision, partitions, color, location_note, photo_file, rotational, transport, usb_speed_mbps, smart_status, smart_details, smart_checked_at, retention, contents_cache, contents_cached_at, usage_history, usage_alert_level, verify_recommended, unsafe_removal_at, verify_required, damaged_snapshots) VALUES (3, 'PBO-DISK-003', NULL, NULL, NULL, NULL, NULL, NULL, 'Shared Utility Disk', 1000, true, true, false, NULL, 'General-purpose external storage.', 'exfat', 'Seeded Utility Disk', '/mnt/shared-utility', NULL, NULL, NULL, '2026-03-28 19:30:00', 'seeded development disk', 'seed', false, NULL, 0, NULL, 'seed', NULL, true, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, false, 'absent', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);

INSERT INTO public.inbox_items (id, source, event, level, dedup_key, params, title, body, link, disk_id, count, read_at, created_at, updated_at) VALUES (1, 'event', 'run_finished', 'info', 'k', NULL, NULL, NULL, NULL, NULL, 1, NULL, '2026-11-18 10:00:00+00', '2026-11-18 10:00:00+00');

INSERT INTO public.notification_preferences (id, notifications_enabled_override, notify_on_backup_success, notify_on_backup_failure, notify_on_disk_eject_ready, notify_on_update_result, notify_on_agent_degraded, notify_on_low_coverage, notify_on_disk_new_detected, notify_on_disk_known_detected, notify_on_planned_disk_detected, notify_on_planned_backup_reminder, notify_on_planned_backup_started, notify_on_planned_confirmation_required, notify_on_planned_backup_missed, low_coverage_threshold_percent, disk_detection_notify_cooldown_seconds, updated_at) VALUES (1, NULL, false, true, true, true, true, true, true, true, true, true, true, true, true, 100, 1800, '2026-11-18 10:00:00');

INSERT INTO public.pbs_usb_mappings (id, vmid, slot, host_value, disk_id, disk_serial, created_at, released_at, release_reason) VALUES (1, 101, 'usb1', 'host=2-3', 1, 'PBO-DISK-001', '2026-11-18 10:00:00', NULL, NULL);

INSERT INTO public.scheduled_backup_events (id, title, enabled, disk_serial, disk_label_or_model, datastore, recurrence_type, recurrence_config, timezone, window_starts_at, window_duration_minutes, notify_before_minutes, start_mode, auto_eject_after_success, rotation_disk_serials, vm_groups, verify_after_backup, last_status, last_triggered_at, last_completed_at, deleted_at, created_at, updated_at) VALUES (1, 'Rotation', true, 'PBO-DISK-001', NULL, 'backup', 'WEEKLY', '{"interval": 1}', 'Europe/Paris', '2026-11-20 18:00:00', 300, 60, 'AUTO_ON_DISK_DETECTED', true, '["PBO-DISK-001", "PBO-DISK-002"]', NULL, NULL, NULL, NULL, NULL, NULL, '2026-11-18 10:00:00', '2026-11-18 10:00:00');

INSERT INTO public.scheduled_backup_runs (id, event_id, scheduled_for, window_starts_at, window_ends_at, status, disk_seen_at, reminder_sent_at, backup_run_id, disk_serial, started_at, finished_at, error, created_at, updated_at) VALUES (1, 1, '2026-11-13 18:00:00', '2026-11-13 18:00:00', '2026-11-13 23:00:00', 'SUCCESS', NULL, NULL, 1, 'PBO-DISK-001', NULL, NULL, NULL, '2026-11-12 18:00:00', '2026-11-13 20:00:00');

INSERT INTO public.users (id, username, password_hash, is_admin, created_at, last_login_at, language) VALUES (1, 'admin', 'x-hash', true, '2026-11-18 10:00:00+00', NULL, 'fr');

INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (1, 'vm-app-01', 'VM', true, 120, true, 'seed', NULL, NULL, NULL, NULL, '2026-03-28 22:10:00');
INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (2, 'vm-db-01', 'VM', true, 240, true, 'seed', NULL, NULL, NULL, NULL, '2026-03-28 22:15:00');
INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (3, 'ct-logs-01', 'CT', false, 40, true, 'seed', NULL, NULL, NULL, NULL, NULL);
INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (4, 'ct-lab-01', 'CT', false, 25, false, 'seed', NULL, NULL, NULL, NULL, NULL);

SELECT pg_catalog.setval('public.activity_events_id_seq', 1, true);

SELECT pg_catalog.setval('public.agent_heartbeats_id_seq', 1, false);

SELECT pg_catalog.setval('public.agent_pairing_codes_id_seq', 1, false);

SELECT pg_catalog.setval('public.agent_updates_id_seq', 1, false);

SELECT pg_catalog.setval('public.agents_id_seq', 1, false);

SELECT pg_catalog.setval('public.asset_ignores_id_seq', 1, true);

SELECT pg_catalog.setval('public.backup_runs_id_seq', 2, true);

SELECT pg_catalog.setval('public.disk_assignments_id_seq', 3, true);

SELECT pg_catalog.setval('public.disk_preparation_runs_id_seq', 1, true);

SELECT pg_catalog.setval('public.external_backup_runs_id_seq', 1, true);

SELECT pg_catalog.setval('public.external_disks_id_seq', 3, true);

SELECT pg_catalog.setval('public.inbox_items_id_seq', 1, true);

SELECT pg_catalog.setval('public.notification_channels_id_seq', 1, false);

SELECT pg_catalog.setval('public.notification_deliveries_id_seq', 1, false);

SELECT pg_catalog.setval('public.pbs_usb_mappings_id_seq', 1, true);

SELECT pg_catalog.setval('public.scheduled_backup_events_id_seq', 1, true);

SELECT pg_catalog.setval('public.scheduled_backup_runs_id_seq', 1, true);

SELECT pg_catalog.setval('public.setup_progress_id_seq', 1, false);

SELECT pg_catalog.setval('public.users_id_seq', 1, true);

SELECT pg_catalog.setval('public.virtual_machines_id_seq', 4, true);

ALTER TABLE ONLY public.activity_events
    ADD CONSTRAINT activity_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_heartbeats
    ADD CONSTRAINT agent_heartbeats_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_pairing_codes
    ADD CONSTRAINT agent_pairing_codes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_updates
    ADD CONSTRAINT agent_updates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.agents
    ADD CONSTRAINT agents_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);

ALTER TABLE ONLY public.app_settings
    ADD CONSTRAINT app_settings_pkey PRIMARY KEY (key);

ALTER TABLE ONLY public.asset_ignores
    ADD CONSTRAINT asset_ignores_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.backup_runs
    ADD CONSTRAINT backup_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT disk_assignments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.disk_preparation_runs
    ADD CONSTRAINT disk_preparation_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.external_backup_runs
    ADD CONSTRAINT external_backup_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.external_disks
    ADD CONSTRAINT external_disks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.external_disks
    ADD CONSTRAINT external_disks_serial_number_key UNIQUE (serial_number);

ALTER TABLE ONLY public.inbox_items
    ADD CONSTRAINT inbox_items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notification_channels
    ADD CONSTRAINT notification_channels_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notification_preferences
    ADD CONSTRAINT notification_preferences_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.pbs_usb_mappings
    ADD CONSTRAINT pbs_usb_mappings_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.scheduled_backup_events
    ADD CONSTRAINT scheduled_backup_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.scheduled_backup_runs
    ADD CONSTRAINT scheduled_backup_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.setup_progress
    ADD CONSTRAINT setup_progress_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_pairing_codes
    ADD CONSTRAINT uq_agent_pairing_codes_code_hash UNIQUE (code_hash);

ALTER TABLE ONLY public.agents
    ADD CONSTRAINT uq_agents_callback_token_hash UNIQUE (callback_token_hash);

ALTER TABLE ONLY public.asset_ignores
    ADD CONSTRAINT uq_asset_ignores_source_node_vmid UNIQUE (source, node, vmid);

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT uq_disk_assignment_disk_vm UNIQUE (disk_id, vm_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_username UNIQUE (username);

ALTER TABLE ONLY public.virtual_machines
    ADD CONSTRAINT uq_virtual_machines_source_external_id UNIQUE (source, external_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.virtual_machines
    ADD CONSTRAINT virtual_machines_pkey PRIMARY KEY (id);

CREATE INDEX ix_activity_events_created_at ON public.activity_events USING btree (created_at);

CREATE INDEX ix_agent_updates_agent_id ON public.agent_updates USING btree (agent_id);

CREATE UNIQUE INDEX ix_asset_ignores_source_node_vmid ON public.asset_ignores USING btree (source, node, vmid);

CREATE INDEX ix_external_disks_canonical_serial_number ON public.external_disks USING btree (canonical_serial_number);

CREATE INDEX ix_inbox_items_dedup_key ON public.inbox_items USING btree (dedup_key);

CREATE INDEX ix_inbox_items_updated_at ON public.inbox_items USING btree (updated_at);

CREATE INDEX ix_notification_deliveries_channel_id ON public.notification_deliveries USING btree (channel_id);

CREATE INDEX ix_notification_deliveries_dedup_key ON public.notification_deliveries USING btree (dedup_key);

CREATE INDEX ix_notification_deliveries_status ON public.notification_deliveries USING btree (status);

CREATE INDEX ix_pbs_usb_mappings_open ON public.pbs_usb_mappings USING btree (released_at);

CREATE UNIQUE INDEX ix_virtual_machines_source_external_id ON public.virtual_machines USING btree (source, external_id) WHERE (external_id IS NOT NULL);

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT disk_assignments_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT disk_assignments_vm_id_fkey FOREIGN KEY (vm_id) REFERENCES public.virtual_machines(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.disk_preparation_runs
    ADD CONSTRAINT disk_preparation_runs_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id);

ALTER TABLE ONLY public.external_backup_runs
    ADD CONSTRAINT external_backup_runs_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id);

ALTER TABLE ONLY public.pbs_usb_mappings
    ADD CONSTRAINT pbs_usb_mappings_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.scheduled_backup_runs
    ADD CONSTRAINT scheduled_backup_runs_backup_run_id_fkey FOREIGN KEY (backup_run_id) REFERENCES public.external_backup_runs(id);

ALTER TABLE ONLY public.scheduled_backup_runs
    ADD CONSTRAINT scheduled_backup_runs_event_id_fkey FOREIGN KEY (event_id) REFERENCES public.scheduled_backup_events(id);

