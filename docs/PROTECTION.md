# Protection Management

PBO can centralize two routine protection tasks:

- mark assets as ignored for coverage calculations
- manage the Proxmox backup jobs (Datacenter › Backup): create, edit, run, delete, and
  choose their machines

## Ignored Assets

Ignored assets remain visible in the Resources page with an `Ignore` badge. They are muted visually, but last backup and runtime state stay visible.

Ignored assets are excluded from backup coverage:

```text
coverage = protected non-ignored assets / total non-ignored assets
```

Ignored assets do not count as unprotected.

### Infrastructure (ignored by default)

The PBS VM (the configured USB passthrough target, `PBS_EXECUTION_VM_ID`, once it
is set) and the PBO container itself (the LXC named like the PBO host) are not
workloads to protect: PBO ignores them once, with the reason `infrastructure`.
The dashboard shows "N resources ignored" with a link to re-include them; a
resource you re-include is never ignored again automatically.

Use this for infrastructure VMs or containers that should be visible in inventory but should not affect backup coverage targets.

## Proxmox Backup Jobs

The Resources page shows the backup jobs of Proxmox (Datacenter › Backup). From there
you can create a job, change its machines, storage, schedule and retention, run it now
or delete it. The notifications of a job stay managed in Proxmox.

Only the jobs that list their machines one by one can have them changed here. Those
that take all the machines, a pool or an exclude list are changed in Proxmox.

When it changes the machines of a job, PBO reads the job again first and keeps
everything else as it is.

## Troubleshooting

If a job is read-only in PBO, check its Proxmox selection mode. PBO currently supports only jobs that explicitly include selected VMIDs.

If a VM appears ignored but still shows as protected or unprotected, that is expected: ignored assets remain visible with their raw backup state. They are excluded only from coverage totals and low-coverage alerts.

If Proxmox rejects the selection update, review the error from the API response and verify the API token can modify Datacenter backup jobs.
