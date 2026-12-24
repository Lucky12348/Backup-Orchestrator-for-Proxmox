-- Real PostgreSQL dump of tag v0.1.0 (its own create_tables() + demo data).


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
    prepared_as_pbs_datastore boolean NOT NULL
);

CREATE SEQUENCE public.external_disks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.external_disks_id_seq OWNED BY public.external_disks.id;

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

ALTER TABLE ONLY public.agent_heartbeats ALTER COLUMN id SET DEFAULT nextval('public.agent_heartbeats_id_seq'::regclass);

ALTER TABLE ONLY public.backup_runs ALTER COLUMN id SET DEFAULT nextval('public.backup_runs_id_seq'::regclass);

ALTER TABLE ONLY public.disk_assignments ALTER COLUMN id SET DEFAULT nextval('public.disk_assignments_id_seq'::regclass);

ALTER TABLE ONLY public.disk_preparation_runs ALTER COLUMN id SET DEFAULT nextval('public.disk_preparation_runs_id_seq'::regclass);

ALTER TABLE ONLY public.external_backup_runs ALTER COLUMN id SET DEFAULT nextval('public.external_backup_runs_id_seq'::regclass);

ALTER TABLE ONLY public.external_disks ALTER COLUMN id SET DEFAULT nextval('public.external_disks_id_seq'::regclass);

ALTER TABLE ONLY public.virtual_machines ALTER COLUMN id SET DEFAULT nextval('public.virtual_machines_id_seq'::regclass);

INSERT INTO public.backup_runs (id, status, started_at, finished_at, triggered_by, summary) VALUES (1, 'SUCCESS', '2026-03-28 22:00:00', '2026-03-28 22:18:00', 'schedule', 'Nightly backup completed for vm-app-01 and vm-db-01.');
INSERT INTO public.backup_runs (id, status, started_at, finished_at, triggered_by, summary) VALUES (2, 'FAILED', '2026-03-27 22:00:00', '2026-03-27 22:07:00', 'manual', 'Backup interrupted because Vault Beta was not connected.');

INSERT INTO public.disk_assignments (id, disk_id, vm_id, pinned) VALUES (1, 1, 1, true);
INSERT INTO public.disk_assignments (id, disk_id, vm_id, pinned) VALUES (2, 1, 2, true);
INSERT INTO public.disk_assignments (id, disk_id, vm_id, pinned) VALUES (3, 2, 3, false);

INSERT INTO public.disk_preparation_runs (id, disk_id, mode, status, started_at, finished_at, message, mount_path, filesystem_type, created_at) VALUES (1, 1, 'DEDICATED_BACKUP', 'SUCCESS', '2026-03-28 19:45:00', '2026-03-28 19:50:00', 'Seeded preparation mounted the dedicated disk at /mnt/pbs-alpha.', '/mnt/pbs-alpha', 'ext4', '2026-03-28 19:45:00');

INSERT INTO public.external_backup_runs (id, disk_id, status, started_at, finished_at, target_path, datastore_name, message, stdout_log, stderr_log, command_summary, execution_cwd, return_code, current_step, progress_message, last_log_at, mode, created_at) VALUES (1, 1, 'SUCCESS', '2026-03-28 23:00:00', '2026-03-28 23:12:00', '/mnt/pbs-alpha/pbs-datastore', 'backup', 'Seeded external export completed to dedicated target.', 'TASK OK
Summary: synced datastore backup to /mnt/pbs-alpha/pbs-datastore', NULL, 'proxmox-backup-manager sync-job run pbo-seeded-export', '/mnt/pbs-alpha', 0, NULL, NULL, NULL, 'DEDICATED', '2026-03-28 23:00:00');

INSERT INTO public.external_disks (id, serial_number, display_name, capacity_gb, connected, dedicated_backup_disk, allow_existing_data, preferred_root_path, notes, filesystem_type, model_name, mount_path, last_seen_at, detection_reason, candidate_type, trusted, usable_capacity_gb, reserved_capacity_gb, planning_notes, source, reported_by_hostname, active, handoff_status, proxmox_usb_mapping, pbs_handoff_slot, pbs_visible, pbs_device_path, pbs_datastore_name, pbs_mount_path, pbs_filesystem_type, prepared_as_pbs_datastore) VALUES (1, 'PBO-DISK-001', 'Vault Alpha', 2000, true, true, false, '/mnt/pbs-alpha', 'Primary rotating backup disk.', 'ext4', 'Seeded Backup Disk Alpha', '/mnt/pbs-alpha', '2026-03-28 20:00:00', 'seeded development disk', 'seed', false, NULL, 0, NULL, 'seed', NULL, true, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, false);
INSERT INTO public.external_disks (id, serial_number, display_name, capacity_gb, connected, dedicated_backup_disk, allow_existing_data, preferred_root_path, notes, filesystem_type, model_name, mount_path, last_seen_at, detection_reason, candidate_type, trusted, usable_capacity_gb, reserved_capacity_gb, planning_notes, source, reported_by_hostname, active, handoff_status, proxmox_usb_mapping, pbs_handoff_slot, pbs_visible, pbs_device_path, pbs_datastore_name, pbs_mount_path, pbs_filesystem_type, prepared_as_pbs_datastore) VALUES (2, 'PBO-DISK-002', 'Vault Beta', 4000, false, true, false, '/mnt/pbs-beta', 'Off-site disk currently disconnected.', 'ext4', 'Seeded Backup Disk Beta', NULL, '2026-03-27 18:00:00', 'seeded development disk', 'seed', false, NULL, 0, NULL, 'seed', NULL, true, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, false);
INSERT INTO public.external_disks (id, serial_number, display_name, capacity_gb, connected, dedicated_backup_disk, allow_existing_data, preferred_root_path, notes, filesystem_type, model_name, mount_path, last_seen_at, detection_reason, candidate_type, trusted, usable_capacity_gb, reserved_capacity_gb, planning_notes, source, reported_by_hostname, active, handoff_status, proxmox_usb_mapping, pbs_handoff_slot, pbs_visible, pbs_device_path, pbs_datastore_name, pbs_mount_path, pbs_filesystem_type, prepared_as_pbs_datastore) VALUES (3, 'PBO-DISK-003', 'Shared Utility Disk', 1000, true, true, false, NULL, 'General-purpose external storage.', 'exfat', 'Seeded Utility Disk', '/mnt/shared-utility', '2026-03-28 19:30:00', 'seeded development disk', 'seed', false, NULL, 0, NULL, 'seed', NULL, true, NULL, NULL, NULL, false, NULL, NULL, NULL, NULL, false);

INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (1, 'vm-app-01', 'VM', true, 120, true, 'seed', NULL, NULL, NULL, NULL, '2026-03-28 22:10:00');
INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (2, 'vm-db-01', 'VM', true, 240, true, 'seed', NULL, NULL, NULL, NULL, '2026-03-28 22:15:00');
INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (3, 'ct-logs-01', 'CT', false, 40, true, 'seed', NULL, NULL, NULL, NULL, NULL);
INSERT INTO public.virtual_machines (id, name, vm_type, critical, size_gb, enabled, source, external_id, node_name, runtime_status, last_seen_at, last_backup_at) VALUES (4, 'ct-lab-01', 'CT', false, 25, false, 'seed', NULL, NULL, NULL, NULL, NULL);

SELECT pg_catalog.setval('public.agent_heartbeats_id_seq', 1, false);

SELECT pg_catalog.setval('public.backup_runs_id_seq', 2, true);

SELECT pg_catalog.setval('public.disk_assignments_id_seq', 3, true);

SELECT pg_catalog.setval('public.disk_preparation_runs_id_seq', 1, true);

SELECT pg_catalog.setval('public.external_backup_runs_id_seq', 1, true);

SELECT pg_catalog.setval('public.external_disks_id_seq', 3, true);

SELECT pg_catalog.setval('public.virtual_machines_id_seq', 4, true);

ALTER TABLE ONLY public.agent_heartbeats
    ADD CONSTRAINT agent_heartbeats_pkey PRIMARY KEY (id);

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

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT uq_disk_assignment_disk_vm UNIQUE (disk_id, vm_id);

ALTER TABLE ONLY public.virtual_machines
    ADD CONSTRAINT uq_virtual_machines_source_external_id UNIQUE (source, external_id);

ALTER TABLE ONLY public.virtual_machines
    ADD CONSTRAINT virtual_machines_pkey PRIMARY KEY (id);

CREATE UNIQUE INDEX ix_virtual_machines_source_external_id ON public.virtual_machines USING btree (source, external_id) WHERE (external_id IS NOT NULL);

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT disk_assignments_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.disk_assignments
    ADD CONSTRAINT disk_assignments_vm_id_fkey FOREIGN KEY (vm_id) REFERENCES public.virtual_machines(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.disk_preparation_runs
    ADD CONSTRAINT disk_preparation_runs_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id);

ALTER TABLE ONLY public.external_backup_runs
    ADD CONSTRAINT external_backup_runs_disk_id_fkey FOREIGN KEY (disk_id) REFERENCES public.external_disks(id);

