# Agent

Runs as root on the Proxmox host and does what the Proxmox API does not offer: sees the USB
disks, reads their health, prepares and mounts them, passes them to a PBS VM, ejects them.

PBO installs it with the two commands of its setup wizard, and updates it by itself. Do not
install it by hand. See `docs/INSTALLATION.md`, "Host agent".

- `src/agent/server.py`: the HTTPS routes. Each one needs the token of the agent, and
  `ROUTE_ROLES` says which role serves it.
- `src/agent/main.py`: the commands (`python -m agent.main --help`), the report of the disks,
  and the actions of the mode with PBS.
- `src/agent/direct_disk.py`, `dump_files.py`, `verify_dump.py`: the mode without PBS.
- `src/agent/self_update.py`: the update sent by PBO.

It listens on port 8090. Its configuration is `/etc/pbo-agent/agent.env`.

## On a PBS server (old installations only)

Installations made before PBO used the API of PBS run a second agent there, with
`AGENT_ROLE=pbs` and the units of `deploy/systemd`.

- `PBS_DATASTORE` is the exact name of the main datastore. After a rename, change it there
  and restart the agent.
- Before an eject, the agent writes what is still in memory to the disk, for
  `AGENT_EJECT_SYNC_TIMEOUT_SECONDS` at most (1800 by default). If this is not enough, the disk
  stays attached: do not unplug it, eject it again.
- It refuses to format a disk that holds a datastore, or when it cannot read the list of
  datastores.
