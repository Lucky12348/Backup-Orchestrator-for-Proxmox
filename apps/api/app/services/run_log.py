"""Readable run journal (B22, B23), built from a run's raw stdout/stderr.

The raw log mixes three things: PBO entries (`[ISO-Z] step message`), PBS
task lines (`2026-11-16T02:40:00+01:00: text`, sometimes glued after a PBO
message), and raw blocks merged at the end of a step. This module turns it
into entries every view can show:

* progress lines (`percentage done`, `Chunkstore create: n%`) are not journal
  lines: they feed the progress bar (`progress_from_log`);
* a PBS line seen twice (same PBS timestamp + text, e.g. the live copy and the
  merged block) is kept once; identical consecutive lines collapse (`count`);
* PBO messages get a stable `code` + `params` (translated by the UI); PBS
  lines are kept verbatim and marked `source="pbs"`;
* the transfer statistics come from PBS's `Summary:` line.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Any

_PBO_ENTRY_RE = re.compile(r"^\[(?P<at>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\]\s+(?P<step>[a-z_]+)\s?(?P<text>.*)$")
_PBS_TS = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)"
_PBS_LINE_RE = re.compile(rf"^(?P<at>{_PBS_TS}):\s?(?P<text>.*)$")
_PBS_INLINE_RE = re.compile(rf"\s(?={_PBS_TS}:\s)")

_PERCENT_DONE_RE = re.compile(r"percentage done:\s*(?P<pct>\d+(?:\.\d+)?)%", re.IGNORECASE)
_CHUNKSTORE_RE = re.compile(r"chunkstore create:\s*(?P<pct>\d+(?:\.\d+)?)%", re.IGNORECASE)
_SIZE_RE = re.compile(r"(?P<n>\d+(?:\.\d+)?)\s*(?P<unit>B|KiB|MiB|GiB|TiB)\b")
_RATE_RE = re.compile(r"(?P<n>\d+(?:\.\d+)?)\s*(?P<unit>B|KiB|MiB|GiB|TiB)/s\b")
_UNITS = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}
_SYNCED_VERSION_RE = re.compile(r"\]: sync snapshot \S+")

FAILURE_STEPS = {
    "failure", "verify_failed", "disk_pulled", "eject_not_finished", "usb_device_not_found", "usb_location_not_in_proxmox", "disk_not_plugged", "usb_device_ambiguous",
    "direct_mount_failed", "copy_partial", "copy_failed", "copy_disk_full", "copy_disk_unavailable", "copy_storage_unavailable",
    "copy_proxmox_unreachable", "copy_agent_unreachable", "copy_host_restarted", "copy_damaged",
    "restore_failed", "restore_refused", "restore_copy_damaged", "restore_copy_unverified", "restore_disk_unavailable",
    "restore_proxmox_unreachable", "restore_host_restarted", "restore_machine_lost",
}

# Step of the lines copied from the log of a vzdump task, "INFO: text".
VZDUMP_STEP = "vzdump"
_VZDUMP_LEVELS = {"INFO": "info", "WARN": "warn", "ERROR": "err"}

# PBO messages → stable code + params (the UI holds the FR/EN texts).
# Keep in sync with `runLog` in apps/web/src/i18n.ts (a test checks it).
PBO_MESSAGES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (code, re.compile(pattern))
    for code, pattern in (
        ("run_created", r"^External backup run created\. Background execution will start shortly\.$"),
        ("run_starting", r"^Starting external backup execution\.$"),
        ("run_created_verify", r"^Verification run created, starting shortly\.$"),
        ("run_created_repair", r"^Repair run created, starting shortly\.$"),
        ("run_starting_verify", r"^Starting the verification\.$"),
        ("run_starting_repair", r"^Starting the repair\.$"),
        ("verify_completed", r"^Verification completed on `(?P<store>[^`]+)`\.$"),
        ("repair_completed", r"^Repair completed on `(?P<store>[^`]+)`\.$"),
        ("handoff_start", r"^Handing off USB disk to PBS VM\.$"),
        ("handoff_usb_chosen", r"^USB device chosen by (?P<method>[a-z_]+): (?P<port>\S+?)\.?$"),
        ("handoff_mapping", r"^Selected USB mapping `(?P<mapping>[^`]+)` for `(?P<serial>[^`]+)`\.$"),
        ("handoff_attach_payload", r"^Attach payload: `(?P<payload>[^`]+)`\.$"),
        ("handoff_attach_response", r"^Host agent USB attach response: `(?P<detail>.+)`\.$"),
        ("handoff_verify", r"^VM config verification attempt (?P<n>\d+)/(?P<total>\d+) for `(?P<slot>[^`]+)`: `(?P<value>[^`]*)`\.$"),
        ("usb_moved", r"^Disk moved from USB port (?P<old>\S+) to (?P<new>\S+): using the new port\.$"),
        ("inspect_retry_failed", r"^PBS inspect retry (?P<n>\d+)/(?P<total>\d+) failed: (?P<reason>.+)$"),
        ("inspect_retry_identifier", r"^PBS inspect retry (?P<n>\d+)/(?P<total>\d+) used identifier `(?P<identifier>[^`]+)`\.$"),
        ("inspect_retry_ok", r"^PBS inspect retry (?P<n>\d+)/(?P<total>\d+) succeeded: (?P<device>\S+?)\.$"),
        ("success_summary", r"^Disk is now visible on PBS as (?P<device>\S+?)\. PBS local sync job completed\.$"),
        ("disk_visible", r"^Disk is now visible on PBS as (?P<device>\S+?)\.$"),
        ("inspect_disk", r"^Inspecting disk on PBS agent\.$"),
        ("prepare_datastore", r"^Preparing or reusing dedicated PBS datastore\.$"),
        ("datastore_reused", r"^Existing dedicated PBS datastore reused\. No formatting performed\.$"),
        ("guard_check", r"^Guard check: (?P<reason>.+?)\.?$"),
        ("wiping", r"^Wiping `(?P<device>[^`]+)` on PBS"),
        ("creating_datastore", r"^Creating removable datastore `(?P<store>[^`]+)` \(ext4\) on `(?P<device>[^`]+)`\.$"),
        ("datastore_marked", r"^PBO-marked datastore `(?P<store>[^`]+)` found on this disk\.$"),
        ("datastore_recreate_start", r"^Filesystem (?P<uuid>\S+) on `(?P<device>[^`]+)` is the one PBO recorded for `(?P<store>[^`]+)`: re-creating its PBS configuration \(reuse-datastore\)\.$"),
        ("datastore_recreated", r"^PBS configuration of `(?P<store>[^`]+)` re-created from the existing data \(filesystem (?P<uuid>\S+), (?P<count>\d+) snapshot\(s\) found\), no formatting\.$"),
        ("mounting", r"^Mounting removable datastore `(?P<store>[^`]+)`\.$"),
        ("export_start", r"^Starting PBS datastore export to dedicated disk\.$"),
        ("sync_job_create", r"^Creating local PBS sync job `(?P<job>[^`]+)`: `(?P<source>[^`]+)` → `(?P<target>[^`]+)` \(no remote\)\.$"),
        ("sync_task_started", r"^PBS sync task started: (?P<upid>\S+)$"),
        ("vm_selection", r"^Copying only: (?P<groups>.+)\.$"),
        ("vm_selection_agent_mode", r"^VM selection needs PBS_MODE=api: the whole datastore is copied\.$"),
        ("auto_ejected", r"^Disk ejected automatically after a successful backup\.$"),
        ("auto_eject_failed", r"^Automatic eject failed: (?P<reason>.+)$"),
        ("auto_eject_unsupported", r"^Automatic eject was requested, but this disk mode does not support it yet"),
        ("handoff_disk_not_plugged", r"^The disk is no longer plugged into the Proxmox host\.$"),
        ("handoff_usb_not_found", r"^Disk not found in the Proxmox USB device list\.$"),
        ("handoff_usb_location_missing", r"^The disk's USB port is not in the Proxmox USB device list\.$"),
        ("handoff_usb_ambiguous", r"^Several USB devices could be this disk\."),
        ("eject_unmount", r"^Unmounting dedicated PBS datastore on PBS\.$"),
        ("eject_host_only", r"^Disk not handed to PBS: spinning it down on the Proxmox host\.$"),
        ("direct_storage_disabled", r"^Proxmox storage `(?P<storage>[^`]+)` disabled\.$"),
        ("direct_storage_not_disabled", r"^Proxmox storage `(?P<storage>[^`]+)` could not be disabled: (?P<reason>.+)$"),
        ("direct_unmounting", r"^Writing the last data, then unmounting the disk on the Proxmox host\.$"),
        ("direct_unmounted", r"^Disk unmounted on the Proxmox host\.$"),
        ("direct_in_use", r"^The disk is in use by (?P<users>.+): nothing was unmounted\.$"),
        ("direct_eject_failed", r"^The disk could not be ejected: (?P<reason>.+)$"),
        ("eject_unmount_store", r"^Unmounting removable datastore `(?P<store>[^`]+)`"),
        ("eject_already_unmounted", r"^Datastore `(?P<store>[^`]+)` is already unmounted\.$"),
        ("eject_detach", r"^Detaching USB disk from PBS VM\.$"),
        ("spin_down", r"^Disk spin-down/power-off attempted\.$"),
        ("usb_slot_removed", r"^USB passthrough slot `(?P<slot>[^`]+)` removed from the PBS VM\.$"),
        ("target_path_requested", r"^Requested target path: (?P<path>\S+)$"),
        ("target_path_actual", r"^Actual datastore path: (?P<path>\S+)$"),
        ("cancel_requested", r"^Cancellation requested by (?P<user>\S+)\.$"),
        ("run_cancelled", r"^Cancelled by the operator\.$"),
        # Phase 5f: cleanup, contents, verification, guards.
        ("cleanup_retention", r"^Applying retention on `(?P<store>[^`]+)`: (?P<options>.+?) \(POST"),
        ("cleanup_gc", r"^Garbage collection on `(?P<store>[^`]+)`"),
        ("cleanup_done", r"^Retention applied on `(?P<store>[^`]+)` \((?P<options>.+)\), garbage collection done\.$"),
        ("cleanup_nothing", r"^Retention applied on `(?P<store>[^`]+)` \((?P<options>.+)\): no old version to delete\.$"),
        ("cleanup_freed", r"^Retention applied on `(?P<store>[^`]+)` \((?P<options>.+)\): (?P<removed>\d+) old version\(s\) deleted, (?P<freed_bytes>\d+) bytes freed\.$"),
        ("cleanup_pending", r"^Retention applied on `(?P<store>[^`]+)` \((?P<options>.+)\): (?P<removed>\d+) old version\(s\) deleted; PBS frees their space after 24 h\.$"),
        ("cleanup_failed", r"^Retention warning: (?P<reason>.+)$"),
        ("cleanup_agent_mode", r"^Retention needs PBS_MODE=api: nothing was pruned on the disk\.$"),
        ("contents_updated", r"^Disk contents updated: (?P<groups>\d+) VM/CT, (?P<versions>\d+) version\(s\)\.$"),
        ("verify_copied", r"^Verifying (?P<count>\d+) copied snapshot\(s\) on `(?P<store>[^`]+)`\.$"),
        ("verify_all", r"^Verifying every snapshot of `(?P<store>[^`]+)`"),
        ("verify_ok", r"^PBS verify OK on `(?P<store>[^`]+)`"),
        ("verify_failed", r"^PBS verify failed: (?P<reason>.+)$"),
        ("verify_nothing", r"^(?:Verification skipped: no new version was copied|Nothing new was copied: no snapshot to verify)\.$"),
        ("verify_requested", r"^Verification of the copy requested: it runs after the sync\.$"),
        ("disk_pulled_during_sync", r"^Interrupted: the disk was pulled out during the copy\. The copy is incomplete and not guaranteed: the next backup starts with a verification\.$"),
        ("disk_pulled_after_sync", r"^Interrupted: the disk was pulled out before its datastore was unmounted\. The copy is not guaranteed: a verification is required\.$"),
        ("datastore_sync_level", r"^Durable writes enabled on `(?P<store>[^`]+)`: sync-level=file \(each chunk is flushed to the disk\)\.$"),
        ("datastore_sync_level_failed", r"^Durable writes could not be enabled on `(?P<store>[^`]+)`: (?P<reason>.+)$"),
        ("verify_required_first", r"^Verification required first: the disk was pulled out before its datastore was unmounted\.$"),
        ("verify_damaged", r"^Damaged on the disk: (?P<group>\S+), (?P<count>\d+) version\(s\) \((?P<times>[^)]*)\); still in the source `(?P<source>[^`]+)`: they can be repaired\.$"),
        ("verify_damaged_lost", r"^Damaged on the disk: (?P<group>\S+), (?P<count>\d+) version\(s\) \((?P<times>[^)]*)\); no longer in the source `(?P<source>[^`]+)`: (?P<lost>.+)\.$"),
        ("repair_start", r"^Repair: (?P<count>\d+) damaged version\(s\) to delete on the disk only, then copy again from `(?P<source>[^`]+)`\.$"),
        ("repair_collateral", r"^Repair: (?P<group>\S+) — (?P<count>\d+) newer version\(s\) deleted on the disk to be copied again \(PBS skips versions older than the newest one on the disk\)\.$"),
        ("repair_blocked", r"^Repair: (?P<version>.+) cannot be copied again: a newer version exists only on the disk \(PBS would skip it\)\. It is kept\.$"),
        ("repair_lost_deleted", r"^Repair: (?P<version>.+) deleted — it no longer existed anywhere else\.$"),
        ("repair_deleted", r"^(?P<count>\d+) version\(s\) deleted on `(?P<store>[^`]+)` \(the disk only\)\.$"),
        ("repair_done", r"^Repair finished: (?P<repaired>\d+) version\(s\) copied again and verified\.$"),
        ("cleanup_gc_failed", r"^Garbage collection warning: (?P<reason>.+)$"),
        ("spin_down_unresolved", r"^Could not resolve disk `(?P<disk>[^`]+)` to spin it down"),
        ("stale_mount_removed", r"^Stale mount removed from (?P<path>\S+): (?P<source>\S+) \((?P<reason>[^)]+)\), lazy unmount\.$"),
        ("stale_mounts_unchecked", r"^Stale mounts of (?P<path>\S+) not checked: no QEMU guest agent answering in the PBS VM\.$"),
        ("release_start", r"^Releasing the disk: unmounting its datastore on PBS\.$"),
        ("released", r"^Disk released: unmounted on PBS and detached from the PBS VM\. It is connected to the Proxmox host again\.$"),
        ("release_failed", r"^Release failed: (?P<reason>.+)$"),
        ("verify_agent_mode", r"^Verification needs PBS_MODE=api: skipped\.$"),
        ("verify_only_start", r"^Verify-only run: the disk's datastore is checked, nothing is copied\.$"),
        ("pbs_token_cannot_create_datastore", r"^The PBO token cannot create a datastore on PBS \(missing: (?P<privileges>.+?)\)\. On PBS, run: (?P<command>.+)$"),
        ("pbs_token_missing_privileges", r"^The PBO token lacks PBS privileges \(missing: (?P<privileges>.+?)\)\. On PBS, run: (?P<command>.+)$"),
        ("pbs_permission_denied", r"^PBS refused (?P<operation>.+?): the PBO token lacks a privilege\. On PBS, run: (?P<command>.+)$"),
        ("smart_override", r"^SMART reports this disk as failing: backup started anyway on explicit confirmation\.$"),
        ("usb2_warning", r"^USB 2\.0 link \((?P<speed>\d+) Mbit/s\): the copy will be about 10× slower\.$"),
        ("space_estimate", r"^Space check: about (?P<needed>\S+) GiB to copy, (?P<free>\S+) GiB free\.$"),
        # Direct mode: copies made by vzdump on the Proxmox host (direct_backup.py).
        ("space_estimate_max", r"^Space check: at most (?P<needed>\S+) GiB to copy, (?P<free>\S+) GiB free\.$"),
        ("run_resumed", r"^PBO restarted: the run goes on where it stopped\.$"),
        ("direct_mounting", r"^Making sure the disk is mounted on the Proxmox host\.$"),
        ("direct_ready", r"^The disk is mounted, its Proxmox storage is `(?P<storage>[^`]+)`\.$"),
        ("direct_mount_failed", r"^The disk could not be mounted: (?P<reason>.+)$"),
        ("copy_start", r"^Copying (?P<guest>\S+) \((?P<n>\d+)/(?P<total>\d+)\)\.$"),
        ("copy_followed_again", r"^The copy of (?P<guest>\S+) was started before PBO stopped: PBO follows it again\.$"),
        ("copy_task_started", r"^vzdump task started for (?P<guest>\S+): (?P<upid>\S+)$"),
        ("copy_lock_wait", r"^Another backup is running on this Proxmox host: vzdump waits for it to finish\.$"),
        ("copy_lock_got", r"^The other backup is over: vzdump goes on\.$"),
        ("copy_done", r"^Copy of (?P<guest>\S+) completed: (?P<size_bytes>\d+) bytes in (?P<seconds>\d+) s\.$"),
        *(
            (f"copy_failed_{cause}", rf"^Copy of (?P<guest>\S+) failed \({cause}\): (?P<reason>.+)$")
            for cause in (
                "disk_full", "lock_timeout", "guest_locked", "guest_missing", "permission", "storage_offline", "disk_error",
                "stopped", "copy_failed", "no_file", "launch_failed", "host_restarted", "unreachable",
            )
        ),
        *(
            (f"copy_excluded_{why}", rf"^Warning: Proxmox does not save (?P<volume>\S+) of (?P<guest>\S+) \({why}\): (?P<path>.+)$")
            for why in ("no_backup", "bind_mount", "device")
        ),
        ("copy_summary", r"^Copied (?P<done>\d+) of (?P<total>\d+) machine\(s\): (?P<size_bytes>\d+) bytes in (?P<seconds>\d+) s\.$"),
        ("copy_partial", r"^(?P<failed>\d+) of (?P<total>\d+) machine\(s\) could not be copied: (?P<guests>.+)\.$"),
        ("copy_none", r"^No machine could be copied: (?P<guests>.+)\.$"),
        ("copy_no_space", r"^Not enough space left to copy (?P<guest>\S+): about (?P<needed_bytes>\d+) bytes needed, (?P<free_bytes>\d+) bytes free\. Nothing was deleted: remove backups you no longer need from the Proxmox storage `(?P<storage>[^`]+)`, or use a larger disk\.$"),
        ("copy_disk_full", r"^The disk is full: (?P<guest>\S+) could not be copied\. The backups already on the disk are intact\.$"),
        ("copy_disk_unavailable", r"^The disk is no longer mounted on the Proxmox host: the copy stopped\.$"),
        ("copy_storage_unavailable", r"^The Proxmox storage `(?P<storage>[^`]+)` is not active: nothing more is copied\.$"),
        ("copy_proxmox_unreachable", r"^Proxmox does not answer any more: PBO stopped following the copy\.$"),
        ("copy_agent_unreachable", r"^The host agent does not answer any more: nothing more is copied\.$"),
        ("copy_host_restarted", r"^The Proxmox host restarted during the copy of (?P<guest>\S+): this copy is lost\.$"),
        ("copy_file_removed", r"^Unfinished file removed from the disk: (?P<file>\S+)$"),
        ("copy_file_kept", r"^The unfinished file of (?P<guest>\S+) is still on the disk: PBO removes it as soon as it can\.$"),
        ("copy_guest_locked", r"^(?P<guest>\S+) is still locked by this backup\. On the Proxmox host, run: (?P<command>.+)$"),
        ("copy_log_removed", r"^Log of an earlier copy removed from the disk: (?P<file>\S+)$"),
        ("copy_guest_gone", r"^Warning: (?P<guest>\S+) no longer exists on this Proxmox host: skipped\.$"),
        ("copy_inventory_known", r"^Warning: the list of machines could not be read again in Proxmox: the last known one is used\.$"),
        # Direct mode: verification (direct_verify.py) and retention (direct_retention.py).
        ("read_back_start", r"^Reading (?P<guest>\S+) back from the disk \((?P<n>\d+)/(?P<total>\d+)\): (?P<file>\S+)$"),
        ("read_back_ok", r"^Backup of (?P<guest>\S+) read back, good: (?P<size_bytes>\d+) bytes in (?P<seconds>\d+) s\.$"),
        *(
            (f"read_back_{code}", rf"^Damaged backup: (?P<file>\S+) \((?P<guest>\S+)\), {code}\.$")
            for code in ("archive_unreadable", "archive_invalid", "checksum_mismatch")
        ),
        ("read_back_error", r"^The disk could not read (?P<file>\S+) \((?P<guest>\S+)\) back: input/output error\.$"),
        *(
            (f"read_back_unknown_{code}", rf"^Warning: (?P<file>\S+) \((?P<guest>\S+)\) was not verified \({code}\), nothing is known about it\.$")
            for code in ("file_changed", "test_interrupted", "tool_failed", "tool_missing", "file_missing", "disk_gone", "host_agent_unreachable", "verify_busy")
        ),
        ("read_back_tool_missing", r"^Warning: the VMs or containers cannot be verified: `(?P<tool>[^`]+)` is missing\. On the Proxmox host, run: (?P<command>.+)$"),
        ("read_back_foreign", r"^(?P<count>\d+) backup\(s\) not made by PBO are on the disk: they are not verified\.$"),
        ("read_back_nothing", r"^There is no backup made by PBO to verify on this disk\.$"),
        ("read_back_result", r"^Verification completed: (?P<ok>\d+) good backup\(s\) out of (?P<total>\d+)\.$"),
        ("read_back_bad", r"^The verification found (?P<count>\d+) backup\(s\) that cannot be used: (?P<guests>.+)\.$"),
        ("retention_applying", r"^Applying the retention of the disk: (?P<options>.+)\.$"),
        *((f"retention_kept_{rule}", rf"^Kept (?P<file>\S+): rule keep-{rule}\.$") for rule in ("last", "weekly", "monthly")),
        ("retention_protected", r"^Kept (?P<file>\S+): protected in Proxmox\.$"),
        ("retention_deleted", r"^Deleted (?P<file>\S+): no retention rule keeps it\.$"),
        ("retention_untouched_not_copied", r"^Every backup of (?P<guest>\S+) is kept: not copied by this backup\.$"),
        ("retention_untouched_damaged", r"^Every backup of (?P<guest>\S+) is kept: its new copy is damaged\.$"),
        ("retention_untouched_unverified", r"^Every backup of (?P<guest>\S+) is kept: its new copy was not verified\.$"),
        ("retention_result", r"^Retention done: (?P<removed>\d+) backup\(s\) deleted, (?P<kept>\d+) kept\.$"),
        ("disk_pulled_during_verify", r"^Interrupted: the disk was pulled out during the verification\. Nothing is concluded about the backup being read\.$"),
        # Restore of one machine (guest_restores.py).
        ("run_created_restore", r"^Restore run created, starting shortly\.$"),
        ("run_starting_restore", r"^Starting the restore\.$"),
        ("restore_already_verified", r"^Backup already read back and good: it is not read again\.$"),
        ("restore_verified_by_pbs", r"^Backup already verified by PBS: it is not verified again\.$"),
        ("restore_verifying", r"^PBS verifies the backup of (?P<guest>\S+) before anything is replaced: (?P<file>\S+)$"),
        ("restore_pbs_damaged", r"^PBS found the backup of (?P<guest>\S+) damaged: nothing was restored\.$"),
        ("restore_pbs_unverified", r"^PBS could not verify the backup of (?P<guest>\S+): nothing was restored\.$"),
        ("restore_to_new", r"^Restoring (?P<guest>\S+) to the number (?P<vmid>\d+): (?P<file>\S+)$"),
        ("restore_to_replace", r"^Restoring (?P<guest>\S+) over the existing machine, whose current content is replaced: (?P<file>\S+)$"),
        *(
            (f"restore_leaves_out_{why}", rf"^Warning: (?P<volume>\S+) of (?P<guest>\S+) is not restored \({why}\): (?P<path>.+)$")
            for why in ("no_backup", "bind_mount", "device", "custom_setting")
        ),
        ("restore_task_started", r"^Proxmox restore task started: (?P<upid>\S+)$"),
        ("restore_followed_again", r"^The restore was started before PBO stopped: PBO follows it again\.$"),
        ("restore_done", r"^(?P<guest>\S+) is restored, in (?P<seconds>\d+) s\. It is not started\.$"),
        ("restore_refused", r"^The restore was not started \((?P<reason_code>[a-z_]+)\): (?P<reason>.+)$"),
        ("restore_copy_damaged", r"^The backup of (?P<guest>\S+) is damaged: nothing was restored\.$"),
        ("restore_copy_unverified", r"^The backup of (?P<guest>\S+) could not be read back: nothing was restored\.$"),
        ("restore_failed", r"^The restore of (?P<guest>\S+) failed: (?P<reason>.+)$"),
        ("restore_disk_unavailable", r"^The disk is no longer mounted on the Proxmox host: the restore stopped\.$"),
        ("restore_proxmox_unreachable", r"^Proxmox does not answer any more: PBO stopped following the restore\.$"),
        ("restore_host_restarted", r"^The Proxmox host restarted during the restore of (?P<guest>\S+)\.$"),
        ("restore_nothing_left", r"^Nothing is left of the unfinished machine (?P<guest>\S+)\.$"),
        ("restore_left", r"^The unfinished machine (?P<guest>\S+) is still in Proxmox\. On the Proxmox host, run: (?P<command>.+)$"),
        ("restore_unsure", r"^Something is left under the number (?P<guest>\S+), and PBO cannot be sure it comes from this restore: look at it in Proxmox\.$"),
        ("restore_intact", r"^(?P<guest>\S+) was not changed\.$"),
        ("restore_locked", r"^(?P<guest>\S+) was not changed, but Proxmox left it locked\. On the Proxmox host, run: (?P<command>.+)$"),
        ("restore_machine_lost", r"^(?P<guest>\S+) is no longer usable: its former content was already removed\. Restore it again from the same backup\.$"),
        ("restore_finish_command", r"^To tidy up (?P<guest>\S+), on the Proxmox host, run: (?P<command>.+)$"),
        ("restore_try_again", r"^PBO tries again by itself to remove what is left of (?P<guest>\S+)\.$"),
        ("restore_outcome_unknown", r"^PBO cannot say yet what is left of (?P<guest>\S+): it looks again as soon as Proxmox answers\.$"),
        ("disk_pulled_during_restore", r"^Interrupted: the disk was pulled out during the restore\. The backup on the disk is not modified\.$"),
        ("disk_pulled_after_restore", r"^The disk was pulled out before it was ejected\. The restored machine is complete\.$"),
        ("contents_failed", r"^Warning: the contents of the disk could not be read: (?P<reason>.+)$"),
        ("direct_kept_mounted", r"^The disk stays mounted on the Proxmox host, ready for another backup\.$"),
        ("disk_pulled_during_copy", r"^Interrupted: the disk was pulled out during the copy\. The machine being copied is not saved; its unfinished file is removed the next time the disk is mounted\.$"),
        ("disk_pulled_after_copy", r"^Interrupted: the disk was pulled out before it was ejected\. The last copies are not guaranteed: verify the disk once it is plugged back in\.$"),
    )
)


@dataclass
class LogEntry:
    text: str
    source: str  # "pbo" | "pbs" | "proxmox"
    level: str = "info"  # info | ok | warn | err
    at: str | None = None
    step: str | None = None
    code: str | None = None
    params: dict[str, str] = field(default_factory=dict)
    count: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "step": self.step,
            "source": self.source,
            "level": self.level,
            "code": self.code,
            "params": self.params,
            "text": self.text,
            "count": self.count,
        }


def is_progress_line(text: str | None) -> bool:
    """Lines that only report progress: shown as a bar, never as journal lines."""
    value = text or ""
    return bool(_PERCENT_DONE_RE.search(value) or _CHUNKSTORE_RE.search(value))


def _level(text: str, step: str | None, source: str) -> str:
    lowered = text.casefold()
    if step in FAILURE_STEPS or "task error" in lowered or re.search(r"\b(error|failed|failure)\b", lowered) and "retry" not in lowered:
        return "err"
    if "warn" in lowered or "retry" in lowered and "failed" in lowered or "no data changes" in lowered:
        return "warn"
    if "task ok" in lowered or re.search(r"\b(succeeded|completed|reused|ejected|removed|attached)\b", lowered):
        return "ok"
    return "info"


def _pbo_entry(text: str, *, at: str | None, step: str | None) -> LogEntry:
    if step == VZDUMP_STEP:
        prefix, separator, rest = text.partition(": ")
        level = _VZDUMP_LEVELS.get(prefix) if separator else None
        return LogEntry(text=rest if level else text, source="proxmox", at=at, step=step, level=level or "info")
    for code, pattern in PBO_MESSAGES:
        if match := pattern.search(text):
            params = {key: value for key, value in match.groupdict().items() if value is not None}
            return LogEntry(text=text, source="pbo", at=at, step=step, code=code, params=params, level=_level(text, step, "pbo"))
    return LogEntry(text=text, source="pbo", at=at, step=step, level=_level(text, step, "pbo"))


def _split_glued_pbs(text: str) -> tuple[str, list[str]]:
    """'Detaching USB disk from PBS VM. 2026-…+01:00: TASK OK' → PBO part + PBS lines."""
    parts = _PBS_INLINE_RE.split(text)
    return parts[0].strip(), [part.strip() for part in parts[1:] if part.strip()]


def build_entries(stdout_log: str | None, stderr_log: str | None = None) -> list[LogEntry]:
    entries: list[LogEntry] = []
    seen_pbs: set[tuple[str, str]] = set()

    def add(entry: LogEntry) -> None:
        if entry.source == "pbs":
            if is_progress_line(entry.text):
                return
            key = (entry.at or "", entry.text)
            if entry.at and key in seen_pbs:
                return
            seen_pbs.add(key)
        last = entries[-1] if entries else None
        if last and last.text == entry.text and last.source == entry.source:
            last.count += 1
            return
        entries.append(entry)

    def add_pbs_line(raw: str, step: str | None) -> None:
        match = _PBS_LINE_RE.match(raw)
        at, text = (match.group("at"), match.group("text")) if match else (None, raw)
        if text.strip() in {"", "----"}:
            return
        add(LogEntry(text=text.strip(), source="pbs", at=at, step=step, level=_level(text, step, "pbs")))

    seen_pbo: set[str] = set()
    starts: dict[str, int] = {}
    for stream, raw_log in (("stdout", stdout_log), ("stderr", stderr_log)):
        starts[stream] = len(entries)
        current_step: str | None = None
        current_at: str | None = None
        for raw in (raw_log or "").splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            if match := _PBO_ENTRY_RE.match(line):
                current_step = match.group("step")
                current_at = match.group("at")
                body = match.group("text").strip()
                if _PBS_LINE_RE.match(body):  # PBO entry carrying one PBS task line
                    add_pbs_line(body, current_step)
                    continue
                message, glued = _split_glued_pbs(body)
                if message:
                    seen_pbo.add(message)
                    entry = _pbo_entry(message, at=match.group("at"), step=current_step)
                    if stream == "stderr" and entry.level == "info":
                        entry.level = "err"
                    add(entry)
                for pbs_line in glued:
                    add_pbs_line(pbs_line, current_step)
            elif _PBS_LINE_RE.match(line.strip()):
                add_pbs_line(line.strip(), current_step)
            else:  # detail line of a merged block (PBO text without timestamp)
                text = line.strip()
                if text in seen_pbo:
                    continue  # already journalled with its timestamp (leftover of B22)
                seen_pbo.add(text)
                # Every line is timestamped: the one of the entry it belongs to.
                add(_pbo_entry(text, at=current_at, step=current_step))
    return _timeline(entries, starts.get("stderr", len(entries)))


def _instant(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _timeline(entries: list[LogEntry], stderr_start: int) -> list[LogEntry]:
    """One timeline: the error lines (stderr) are merged with the others by
    time instead of following them all (B44). Stable: same time = written order."""
    if stderr_start >= len(entries):
        return entries
    keyed = []
    last = datetime.min.replace(tzinfo=timezone.utc)
    for index, entry in enumerate(entries):
        if index == stderr_start:
            last = datetime.min.replace(tzinfo=timezone.utc)
        last = _instant(entry.at) or last
        keyed.append((last, 0 if index < stderr_start else 1, index, entry))
    keyed.sort(key=lambda item: (item[0], item[1], item[2]))  # same instant: the info lines first
    return [entry for *_, entry in keyed]


def _bytes(value: str, unit: str) -> int:
    return int(float(value) * _UNITS[unit])


_COPY_SUMMARY_RE = re.compile(r"Copied (?P<done>\d+) of (?P<total>\d+) machine\(s\): (?P<size>\d+) bytes in (?P<seconds>\d+) s\.")


def _copy_summary(stdout_log: str | None) -> dict[str, Any] | None:
    """Direct mode: PBO's own summary line."""
    found = list(_COPY_SUMMARY_RE.finditer(stdout_log or ""))
    if not found:
        return None
    done, total, size, seconds = (int(found[-1][name]) for name in ("done", "total", "size", "seconds"))
    return {
        "text": found[-1][0],
        "transferred_bytes": size,
        "rate_bytes_per_second": size // seconds if seconds else None,
        "no_new_data": False,
        "versions_copied": done,
        "machines": done,
        "machines_total": total,
        "seconds": seconds,
    }


def transfer_summary(stdout_log: str | None) -> dict[str, Any] | None:
    """Statistics from PBS's `Summary:` line (not from the last archive line)."""
    summary = None
    for line in (stdout_log or "").splitlines():
        if "Summary:" in line:
            summary = line.split("Summary:", 1)[1].strip()
    if summary is None:
        return _copy_summary(stdout_log)
    # B37: versions copied ("sync snapshot", not "re-sync snapshot" of the
    # newest one already there) are not the data transferred (new chunks).
    versions = sum(1 for line in (stdout_log or "").splitlines() if _SYNCED_VERSION_RE.search(line))
    if "no new data" in summary.casefold():
        return {"text": summary, "transferred_bytes": 0, "rate_bytes_per_second": None, "no_new_data": True, "versions_copied": versions}
    size = _SIZE_RE.search(_RATE_RE.sub("", summary))
    rate = _RATE_RE.search(summary)
    rate_bytes = _bytes(rate.group("n"), rate.group("unit")) if rate else None
    return {
        "text": summary,
        "transferred_bytes": _bytes(size.group("n"), size.group("unit")) if size else None,
        "rate_bytes_per_second": rate_bytes or None,
        "no_new_data": False,
        "versions_copied": versions,
    }


def datastore_pair(run: Any, disk: Any | None) -> dict[str, str | None]:
    """'main → pbo-pbotesta' instead of 'Datastore: main'."""
    target = getattr(disk, "pbs_datastore_name", None) if disk is not None else None
    if not target:
        target_path = (getattr(run, "target_path", None) or "").rstrip("/")
        target = target_path.rsplit("/", 1)[-1] or None
    source = getattr(run, "datastore_name", None) or None
    if source == target:  # eject runs only know the target
        source = None
    return {"source_datastore": source, "target_datastore": target}


def run_kind(run: Any, disk: Any | None) -> str:
    """"eject" for a manual eject run (it only knows the target datastore),
    "verify" for a verify-only run (Phase 5f), "backup" otherwise (a backup
    with auto-eject included, B24), "restore" (Phase 8.5)."""
    if getattr(run, "restore", False):
        return "restore"
    if getattr(run, "repair", False):
        return "repair"
    if getattr(run, "verify_only", False):
        return "verify"
    if getattr(run, "auto_eject_after_success", False):
        return "backup"
    return "eject" if datastore_pair(run, disk)["source_datastore"] is None else "backup"


def run_journal(run: Any, disk: Any | None) -> dict[str, Any]:
    return {
        "run_id": run.id,
        "entries": [entry.as_dict() for entry in build_entries(run.stdout_log, run.stderr_log)],
        "summary": transfer_summary(run.stdout_log),
        **datastore_pair(run, disk),
    }
