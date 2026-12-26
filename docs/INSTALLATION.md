# Installation

The documented layout:

```text
Proxmox VE host
├── LXC "pbo" (Debian 13, unprivileged)      ← web UI + API + PostgreSQL, https://<lxc-ip>
├── host agent (/opt/pbo-agent, root)         ← USB disks (kept here, or passed to PBS), https://<vmbr0-ip>:8090
└── PBS VM (PBS ≥ 3.3), only "with PBS"       ← driven through its REST API, no agent needed
```

- **App**: one native LXC, no Docker. Code in `/opt/pbo`, configuration in
  `/etc/pbo` (`pbo.env`, `tls/`), PostgreSQL listening on localhost only,
  `pbo.service` = uvicorn serving HTTPS on port 443 as the unprivileged `pbo`
  user.
- **Host agent**: installed on the Proxmox VE host with two commands shown by
  the setup wizard; it registers itself with a single-use pairing code, then
  creates the Proxmox VE API access for the app.
- **PBS**: only if you choose to back up with it. No agent with `PBS_MODE=api` (default for new installs, see
  [PBS_API.md](PBS_API.md)).

The previous Docker Compose layout is still supported for existing deployments:
[INSTALLATION_DOCKER_LEGACY.md](INSTALLATION_DOCKER_LEGACY.md).

## With or without PBS

The wizard asks for it right after the account.

| | Without PBS ("direct") | With PBS |
| --- | --- | --- |
| Needs | nothing else | PBS **3.3 or later**, already installed in a VM of the same host, with a main datastore |
| What is copied | the machines themselves, one `vzdump` task each | the backups already in the main datastore of PBS |
| Each backup | a complete copy: long for large machines | only what changed since the last one |
| Room on the disk | about the compressed size of every machine, **for each version kept** | identical data is kept once: many versions fit |
| The disk | stays on the Proxmox host; ext4, encrypted with LUKS2 unless you refuse, with a recovery key | is passed to the PBS VM; a removable datastore, not encrypted by PBO |
| Reading it without PBO | any Proxmox host, with the recovery key if it is encrypted | a PBS server |
| Verification | each file is read back completely | by PBS |
| A damaged copy | is deleted, and the machine copied again | PBO copies it again from the main datastore |
| Restoring from PBO | whole machines, from the USB disk | whole machines, from the main datastore; from a USB disk, by hand |
| Single files | not in PBO | with the file restore of Proxmox, from the main datastore |
| A second copy at home | no: only the USB disks | yes, the main datastore |
| To maintain | PBO | PBO and a PBS server |

How to choose:

- no PBS, a few machines, a disk several times larger than them: **without PBS**;
- PBS already runs, or you want many versions of large machines, or a copy that
  stays at home as well: **with PBS**;
- not sure: start without PBS. It asks for nothing more, and any Proxmox reads the
  result.

**The choice is final once the wizard is finished.** Until then you can go back and
change it, as long as no disk was prepared. To change later, install PBO in a new
container; the disks are prepared again, which erases them.

Changing from "with PBS" to "without PBS" in the wizard makes PBO forget the address,
the token and the datastore of PBS. The user it had created stays on PBS; to remove
it, on PBS: `proxmox-backup-manager user remove pbo@pbs`.

## 1. Prerequisites

- Proxmox VE 8 or 9. The external USB disk is plugged into this host.
- With PBS only: a PBS **3.3 or newer** VM on the same node (removable datastores).
- Internet access from the LXC (Debian packages, PyPI, GitHub) and from the
  Proxmox host (Debian packages, PyPI) during installation.
- Network: LXC → PVE API `8006`, LXC → PBS API `8007` (with PBS), LXC → host agent `8090`,
  host agent → LXC `443` (heartbeat and disk reports).

## 2. Install the app (LXC)

### Option A — community-scripts (once published)

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/pbo.sh)"
```

Drafts live in [`scripts/community/`](../scripts/community/README.md) until they
are accepted.

This script only looks for a stable version. For a preview, give its exact tag on the
Proxmox host, for example `var_appversion=v1.0.0-beta.1` before `bash -c`: PBO then
starts on the `beta` channel.

### Option B — any Debian 13 LXC

Create an **unprivileged** Debian 13 container with the **nesting** feature
(`pbo.service` uses systemd sandboxing, which needs it), 2 vCPU, 2 GiB RAM,
8 GiB disk, then inside it, as root:

```bash
curl -fsSLO https://github.com/Lucky12348/Backup-Orchestrator-for-Proxmox/releases/download/v1.0.0-beta.1/pbo-install.sh
bash pbo-install.sh --channel beta
```

This is the first preview: there is no stable version yet. Once there is one, this
installs the newest stable version:

```bash
curl -fsSLO https://github.com/Lucky12348/Backup-Orchestrator-for-Proxmox/releases/latest/download/pbo-install.sh
bash pbo-install.sh
```

`bash pbo-install.sh --ref <branch or tag>` installs a version from the source code
instead; the web UI is then built in the container with a temporary Node.js.

The script installs the packages, creates the `pbo` system user, fetches the
code into `/opt/pbo` (release archive with a pre-built UI, or a `git clone`
of `--ref`), creates the Python environment, the PostgreSQL database and user
(random password), `/etc/pbo/pbo.env` (mode 0600: `AUTH_SECRET_KEY`,
`DATABASE_URL`…), a self-signed certificate in `/etc/pbo/tls`, and
`pbo.service`. It ends with:

```text
 ok Proxmox Backup Orchestrator v1.0.0 is running.

  Open https://192.168.1.60 to start the setup wizard.
```

**Beta channel.** `--channel beta`, or `PBO_CHANNEL=beta` in the environment, chooses the
version as `update` does on this channel: the newest one, preview or not. The installed
PBO starts on the same channel (Settings › Updates), where it can be changed. As long as
only a preview exists, the installer without this option stops and shows the exact
command to install it.

**Unattended installation.** `PBO_BACKUP_MODE=direct` (or `pbs`) in the environment of
the installer preselects the choice in the wizard, nothing more:

```bash
PBO_BACKUP_MODE=direct bash pbo-install.sh
```

It is written to `/etc/pbo/pbo.env` and read only while nothing is chosen: an
installation in use never changes. `PBO_EXPERIMENTAL_DIRECT`, used before, has no
effect any more; an installation it already put in direct mode stays in it.

### Option C — test container from the Proxmox host (development)

```bash
# On the PVE host, from a checkout (or a copy of scripts/):
scripts/dev/create-test-lxc.sh --ref public-release                   # DHCP
scripts/dev/create-test-lxc.sh --ref main --ip 192.168.1.60/24 --gw 192.168.1.1
```

It creates the CT (2 vCPU, 2 GiB, 8 GiB, unprivileged, nesting), pushes
`pbo-install.sh` and runs it with `--ref`. `--ref` must exist on GitHub; to
test unpushed code, build an archive and pass `--tarball`:

```bash
git archive --prefix=pbo/ -o /tmp/pbo-src.tar.gz HEAD      # on the dev machine
scripts/dev/create-test-lxc.sh --tarball /tmp/pbo-src.tar.gz  # on the PVE host
```

## 3. First run: the setup wizard

Installing is three things: **install the LXC, open its URL, follow the
wizard**. No API token is created or copied by hand.

Open `https://<lxc-ip>` (accept the self-signed certificate; its SHA-256
fingerprint is printed at the end of the install and shown by
`openssl x509 -in /etc/pbo/tls/cert.pem -noout -fingerprint -sha256`).
Until the wizard is finished, every page leads to `/setup`. Its state is kept
server-side: a reload resumes on the same step.

The UI is in **English by default**; French is available from the language
selector shown on every wizard screen (and later in the top bar). The choice
is kept in the browser before login and saved on the account afterwards. The
browser language is only used on the very first load, when nothing was chosen
yet.

1. **Administrator account** — the only account of the app (password ≥ 12
   characters), and the **time zone** of the plannings, detected from the
   browser and editable. Existing plannings keep their own zone; the setting
   is `TIMEZONE` (`PATCH /api/v1/settings`) afterwards.
2. **Mode** — with or without PBS ([how to choose](#with-or-without-pbs)). Nothing
   is selected for you. PBO works in the chosen mode at once, without a restart. An
   installation made before this step existed never sees it and keeps its mode.
3. **Host agent** — a single-use pairing code is generated automatically and
   the screen shows two commands to run as root in the Proxmox VE host shell
   (*Datacenter › node › Shell*), plus the app certificate fingerprint:

   ```bash
   curl -fskSL -o pbo-agent-install.sh https://192.168.1.60/agent/install.sh
   bash pbo-agent-install.sh --code K7QF-3MZP
   ```

   The screen waits for the agent and turns green on its first heartbeat
   (about ten seconds after the script ends). An expired code (15 minutes) is
   regenerated with one click. Details of what the script does:
   [section 4](#4-host-agent-what-the-install-command-does).
4. **Proxmox VE** — *Connect automatically*: the agent creates the
   `pbo@pve` user, a `PBO` role with the minimum privileges, the ACL and the
   `pbo@pve!pbo` token, and returns the API URL (`https://<vmbr0-ip>:8006`)
   and the PVE certificate fingerprint read locally — no trust-on-first-use,
   the app ↔ agent channel is already pinned. The screen shows the node, the
   PVE version and the number of VMs/CTs.
5. **Proxmox Backup Server** (only with PBS) — pick the PBS VM in the list (the wizard
   proposes the VM whose guest-agent address answers on port 8007, or whose
   name contains "pbs"). The address is then looked up by the host agent
   **without needing the QEMU guest agent**: the MAC addresses of the VM's
   `net0..netN` (`qm config`) are matched in the host neighbour table
   (`ip neigh`, after one ping per address of the bridge's /24 if the VM is
   not there yet); the guest agent is used first when it answers. The app
   keeps the address only if `https://<ip>:8007` answers like PBS: the field
   is then pre-filled with a *Detected automatically* badge (still editable),
   otherwise it stays empty with a hint.
   *Verify* shows the PBS certificate fingerprint: compare it with
   *PBS › Dashboard › Show Fingerprint* and tick "the fingerprint matches".
   Then type the **root@pam password once**: the app opens a PBS session
   pinned on that fingerprint, creates `pbo@pbs` and the `pbo@pbs!pbo` token,
   sets the ACLs (user and token), checks the version (≥ 3.3) and lists the
   datastores. The password is neither stored nor logged. Choose the source
   datastore.
6. **Notifications** — a first channel, or *Later*.
7. **Checks** — everything PBO needs, read again now: Proxmox VE answers and its
   version is supported, each privilege, the agent (reachable, paired, up to date),
   the clocks of PBO and of the host; without PBS, the tools the host needs; with
   PBS, its version and the privileges there. A red point says what to do, with the
   command to run; *Check again* reads everything once more. The wizard ends only
   when everything is green, and the server checks it again itself.
8. **Done** — summary, first inventory sync (Proxmox VE guests, then PBS
   backups if there is a PBS) with progress, then *Plug a USB disk to get started* and a link to
   the dashboard.

Privileges and the reason for each one: [PERMISSIONS.md](PERMISSIONS.md).

### Manual configuration (advanced)

The Proxmox VE and PBS steps have a **Manual configuration (advanced)** section: it prints
the exact `pveum` / `proxmox-backup-manager` commands (names pre-filled) and
takes the URL, token and certificate fingerprint. The same can be done with
the API and the session cookie, e.g. from the LXC:

```bash
B=https://127.0.0.1; C=/root/pbo.cookies
curl -sk -c $C -X POST $B/api/v1/auth/token --data-urlencode username=admin --data-urlencode 'password=…'
curl -sk -b $C -H 'Content-Type: application/json' -X POST $B/api/v1/setup/mode -d '{"mode":"direct"}'   # or "pbs"
curl -sk -b $C $B/api/v1/setup/manual-commands          # the pveum / proxmox-backup-manager commands
# Probe first: without a fingerprint the answer only contains the certificate fingerprint (trust on first use).
curl -sk -b $C -H 'Content-Type: application/json' -X POST $B/api/v1/setup/proxmox/test \
  -d '{"api_url":"https://192.168.1.10:8006","token_id":"pbo@pve!pbo","token_secret":"…"}'
curl -sk -b $C -H 'Content-Type: application/json' -X PUT $B/api/v1/setup/proxmox \
  -d '{"api_url":"https://192.168.1.10:8006","token_id":"pbo@pve!pbo","token_secret":"…","fingerprint":"AB:CD:…","node_name":"pve"}'
# With PBS only:
curl -sk -b $C -H 'Content-Type: application/json' -X PUT $B/api/v1/setup/pbs \
  -d '{"api_url":"https://192.168.1.20:8007","token_id":"pbo@pbs!pbo","token_secret":"…","fingerprint":"12:34:…","datastore":"main","mode":"api","pbs_vm_id":110}'
curl -sk -b $C $B/api/v1/setup/checks                   # every "status" must be "ok"
curl -sk -b $C -X POST $B/api/v1/setup/complete         # leaves the wizard
```

An install configured before the wizard existed (Proxmox VE connection already
stored) is considered finished and never sent to `/setup`.

## 4. Host agent: what the install command does

The agent runs on the **Proxmox VE host** (root: it drives `qm set` for USB
passthrough, prepares and mounts the disks kept on the host, and runs `pveum` for
the Proxmox VE step). The two commands come from the wizard or, later, from **Integrations → Agent
installation**. The block is selected as a whole on click; there is
deliberately no "Copy" button and no `bash -c "$(curl …)"` one-liner: content
blockers such as uBlock Origin flag that pattern written to the clipboard as a
"ClickFix" attack, and downloading first lets you read the script before
running it.

The script:

- checks it runs on a PVE host (`pveversion`);
- prints the fingerprint of the app certificate it sees and asks you to
  compare it with the one shown in the app (`-k` is only used for this first
  download; `--app-fingerprint <fp>` skips the prompt, `--yes` accepts
  blindly);
- downloads the agent **from the app** (same version) over a pinned
  connection and installs it in `/opt/pbo-agent/releases/<build>` behind the
  `/opt/pbo-agent/current` symlink (dependencies in the Python venv
  `/opt/pbo-agent/venv`; units and udev rule written by `agent/deploy.py`);
- generates a self-signed certificate (`/etc/pbo-agent/tls`) and listens
  **only on the IPv4 address of `vmbr0`** (`--bridge`/`--listen-ip` to
  change), port 8090 (`--port`);
- registers with the pairing code: the app records the agent URL and
  certificate fingerprint and returns two tokens, written to
  `/etc/pbo-agent/agent.env` (0600):
  - `AGENT_SERVER_TOKEN`: app → agent (the app stores it encrypted);
  - `AGENT_CALLBACK_TOKEN`: agent → app (the app stores only its hash);
- installs `pbo-agent.service`, `pbo-agent-report.service` (heartbeat + disk
  report) and the udev rule `/etc/udev/rules.d/90-pbo-agent.rules`, then sends
  a first report.

A host already paired with another PBO can be paired again: the installer stops
the former agent's report and its timer before it changes anything, sends a new
report to the new PBO, then starts the timer. If the installation stops on the
way, the timer is started again. If the first report fails, the installer prints
why; the agent tries again every 5 minutes, and the wizard goes on as soon as a
report arrives.

**Instant disk detection.** Plugging or unplugging a USB disk fires the udev
rule, which only asks systemd to start `pbo-agent-report.service` (nothing slow
runs in udev):

```text
ACTION=="add",    SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", ENV{ID_BUS}=="usb" → ENV{SYSTEMD_WANTS}+="pbo-agent-report.service"
ACTION=="remove", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", ENV{ID_BUS}=="usb" → RUN+="systemctl --no-block start pbo-agent-report.service"
```

(`SYSTEMD_WANTS` only acts when a device appears, hence the non-blocking
`systemctl start` for `remove`.) The service waits ~2 s and runs
`udevadm settle` so the partitions are ready; start requests arriving
meanwhile are merged by systemd, so a burst of events (disk + partitions,
several disks) gives **one** report. The report also lists the USB disks added
or removed since the previous one (serial, model) for the activity history.
A disk plugged in or out while a report is being sent is not lost: the service
compares the USB devices before and after, and sends another report (5 more at
most, then the timer takes over).
The app receives it within a few seconds and pushes it live to every open
page (`GET /api/v1/events`, Server-Sent Events): toast "New disk detected",
the Disks page updates without reload, the last step of the wizard shows the
disk card. `pbo-agent-report.timer` (every **5 minutes**) remains as a
fallback for a missed event.

From then on, every app → agent call pins the agent certificate fingerprint,
and every agent → app call pins the app certificate.

Re-running the command with a new code re-registers the agent (new tokens, the
previous registration is revoked). **Revoke** in the same card disables an
agent; the app then falls back to the static `HOST_AGENT_*` settings if any.

To remove the agent (e.g. to test again from scratch), on the PVE host:

```bash
bash pbo-agent-install.sh --uninstall                      # services, udev rule, /opt/pbo-agent, /etc/pbo-agent, /var/lib/pbo-agent
bash pbo-agent-install.sh --uninstall --purge-pve-access   # + token pbo@pve!pbo, user pbo@pve, role PBO
```

Phase 5f: the host agent reads the disks' SMART health with `smartctl`; the
installer adds the `smartmontools` package on the Proxmox host when it is
missing (without it, disks show "health unknown"). Disk photos uploaded in the
web UI are stored by the app in `/var/lib/pbo/disk-photos` (LXC, systemd
`StateDirectory=pbo`; override with `PBO_DATA_DIR`).

**Firewall.** The installer offers (answer *yes* by default, `--firewall` to
skip the question, `--no-firewall` to refuse) to limit port 8090 to the app:
two rules tagged `# pbo-agent` are inserted at the top of `[RULES]` in
`/etc/pve/nodes/<node>/host.fw` — `IN ACCEPT -source <app-ip> -p tcp -dport 8090`
then `IN DROP -p tcp -dport 8090`. A re-install replaces them, `--uninstall`
removes them. The datacenter firewall is never switched on by the installer
(it changes the default policy of the whole cluster): if it is off, the
installer says the rule is not active yet. Details:
[SECURITY.md](SECURITY.md#proxmox-firewall-hostfw-for-port-8090).

## 5. Updates

### From PBO

When a new version is published, the inbox says so. **Settings › About** shows what
changes, with an **Update** button. PBO stops for a few minutes, a screen follows the
steps, then the page reloads. If the new version does not start, the previous one and
its database come back, and the screen says why.

- A backup, a verification, a restore, an eject or a disk preparation is never cut. If
  one runs, choose "Install as soon as it is over": nothing else starts meanwhile, the
  update waits, and it can be cancelled until it starts.
- A planned backup that falls during the update starts right after it.
- **Settings › Updates** can install the new versions alone, at a chosen day and time
  (off by default): only when nothing runs and no backup is planned within two hours.
  A major version (1.x to 2.x) is only announced, and a version that failed is not
  tried again alone.
- Channel: `stable`, or `beta` to also get the previews. Going back from a preview to an
  older stable version is not possible: PBO waits for a newer one.

**An installation older than this feature shows a command instead of the button**: run
`update` once inside the container. It installs what the button needs.

### By hand

Inside the LXC:

```bash
update                    # latest release of the channel
update --ref v1.2.0       # a given tag (or a branch: the web UI is built there)
update --recover          # finish or undo an update that was cut
```

`update` (= `/usr/local/bin/pbo-update`, from `scripts/install/pbo-update.sh`):

1. checks the version, the room on the disk and that nothing runs;
2. downloads the release into `/opt/pbo.new` and checks its SHA-256. A release without
   its checksum is refused;
3. closes PBO to new operations, checks again that nothing runs, then stops it;
4. dumps the database to `/var/backups/pbo/` (5 kept);
5. swaps the directories (previous code in `/opt/pbo.previous`), rebuilds the Python
   environment, runs the migrations, writes the systemd units;
6. starts PBO and waits for `/health`.

Before step 3 a failure changes nothing. From step 3 on, any failure puts back the
previous code, and the database once the migrations have begun: it is restored beside
the present one, which is replaced only by a complete copy.

It refuses, with the reason:

| Refusal | To accept it all the same |
|---|---|
| an operation is running | `--even-if-busy`: **the operation is cut** (`--force` does not do this) |
| the version is older, or older than the database | `--allow-downgrade`: PBO may not start, the migrations do not go back |
| already on this version | `--force` |
| not enough room | nothing: free some room |
| another update is running | nothing: wait for it |

**Power cut in the middle**: at the next start, `pbo-update-recover.service` finishes or
undoes the update, and PBO starts after it. `update` by hand does the same first.

Where the releases come from is in `/etc/pbo/update.conf`, for root only: `REPO`
(GitHub `owner/name`) and `RELEASES_URL` (another server, for tests).

The host agent then updates itself to the agent shipped with the new version
(see below). The output of `update` ends with what happened to each agent.

## Automatic agent update (Phase 5g)

An agent installed with the one-line command updates itself to the version
shipped with the running app. It announces its build (`BUILD_ID`, a hash of the
agent sources) on every heartbeat and on `/version`; when it is older and
**Settings › Agents and disks › Update the agents automatically** is on (the
default), PBO tells it to update:

1. the agent downloads `agent.tar.gz` **only from its own app URL**, over the
   pinned TLS connection, and checks the SHA-256 PBO announced (mismatch =
   nothing installed);
2. it extracts it to `/opt/pbo-agent/releases/<build>/`, installs new Python
   dependencies only if the list changed, then a transient unit
   (`pbo-agent-update`) writes the systemd units and the udev rule, switches
   `/opt/pbo-agent/current` atomically and restarts `pbo-agent.service`;
3. the restarted agent must answer `/version` with the new build within 60 s,
   otherwise the previous release, units and udev rule are put back and the
   previous agent restarted (**automatic rollback**), and PBO raises an alert
   (activity + notification "update result").

`/etc/pbo-agent/agent.env` is never touched: same tokens, no new pairing, no
revocation. Never while a backup, verification or repair runs (postponed).
**Integrations › Agents** shows each agent's version and state, an **Update
now** button and the update history. At the end of `update` (LXC), the agents
are updated too when the option is on (`python -m app.agent_update_cli`,
never fails the app update).

**Agent too old to update itself** (installed before this version: no
`self-update` capability): Integrations says so; run its install command
**one last time** (Integrations › Agents › Reinstall the agent, new pairing
code). Its next versions install automatically.

Manual rollback (should never be needed): `ls /opt/pbo-agent/releases`, then
`ln -sfn /opt/pbo-agent/releases/<previous> /opt/pbo-agent/current && systemctl restart pbo-agent.service`.

## 6. Checks and troubleshooting

```bash
systemctl status pbo.service                   # LXC
journalctl -u pbo.service -n 100
curl -sk https://127.0.0.1/health

systemctl status pbo-agent.service             # Proxmox host
journalctl -u pbo-agent-report.service -n 50
```

- **`pbo.service` fails with `226/NAMESPACE`**: enable nesting on the CT
  (`pct set <ctid> --features nesting=1`, then restart it).
- **`pbo.service` refuses to start: "database 'pbo' uses encoding SQL_ASCII"**:
  PostgreSQL was initialised under a locale missing from the container (SSH
  forwarding e.g. `LANG=en_US.UTF-8`). The installers now force
  `LANG=C.UTF-8` and create the database with `-E UTF8 --locale=C.UTF-8 -T
  template0`; re-running `pbo-install.sh` recreates an **empty** SQL_ASCII
  database in UTF8. A database that already holds data is not touched: the
  error message (also printed by `python -m app.db.preflight`, the unit's
  `ExecStartPre`) gives the dump / recreate / restore commands.
- **Install script: "this is not a Proxmox VE host"**: it must run on the PVE
  host itself, not in a VM or CT.
- **Wizard, Proxmox VE step: "The installed agent is too old"**: the agent predates
  `/pve/provision-access`. Re-run its install command (the agent step generates a new
  code) to update it.
- **Wizard, PBS step: "PBS refused the password"**: five failures within 15
  minutes block that step for 15 minutes (per client address).
- **Wizard, PBS step: "This PBS version is too old"**: the API mode needs PBS ≥ 3.3
  (removable datastores). Upgrade PBS first.
- **"Invalid or expired pairing code"**: codes are single use and last 15
  minutes; generate a new one. Ten failures within 15 minutes from one address
  block registration for 15 minutes.
- **"TLS fingerprint mismatch"** (agent side): the app certificate changed
  (e.g. `/etc/pbo/tls` regenerated). Re-run the install command.
- **"PBO met an internal error"**: try again; if it comes back, its cause is in
  the journal of the container: `journalctl -u pbo.service -n 50`.
- **Agent shown offline**: `journalctl -u pbo-agent-report.service` on the host;
  the host must reach `https://<lxc-ip>:443`.
- **A plugged disk does not show up at once**: on the PVE host,
  `cat /etc/udev/rules.d/90-pbo-agent.rules`, `udevadm monitor --udev --subsystem-match=block`
  while plugging (an `add` for the disk, with `ID_BUS=usb` in
  `udevadm info /dev/sdX`), then `journalctl -u pbo-agent-report.service -n 30`
  ("USB disk added: …"). An agent installed before this version has no rule:
  re-run its install command. Without the rule the 5-minute timer still
  reports the disk.
- **Test VM/CT rollbacks fail ("snapshot … is not the most recent") on a
  host running sanoid or zfs-auto-snapshot**: these tools snapshot every zvol
  on a schedule, including the disks of throw-away test machines, and a ZFS
  rollback can only go back to the most recent snapshot. Exclude the test
  datasets (`zfs set com.sun:auto-snapshot=false rpool/data/vm-<id>-disk-0`
  for zfs-auto-snapshot; drop them from `/etc/sanoid/sanoid.conf`, or set
  `autosnap = no` on their template, for sanoid), or destroy the extra
  snapshots first (`zfs list -t snapshot -o name rpool/data/vm-<id>-disk-0`).
  Nothing in PBO creates ZFS snapshots.
- **Backup run fails at the USB handoff ("Several USB candidates", "USB disk
  not found")**: the Proxmox USB list often has no USB serial (QEMU disks,
  many enclosures). Recent host agents report the exact USB port of each disk
  (read in sysfs) and the app passes that port through; re-run the agent
  install command if the agent predates it. Check what the agent sees with
  `journalctl -u pbo-agent-report.service` and the port in
  `readlink -f /sys/block/sdX/device` (the `N-M` component).
- **Agent port 8090 reachable from other machines**: the installer adds a
  Proxmox firewall rule (see section 4); it is only active when the datacenter
  firewall is enabled.
- **Live updates do not arrive behind a reverse proxy**: `/api/v1/events` is a
  Server-Sent Events stream; disable response buffering for it (nginx:
  `proxy_buffering off;` — the app also sends `X-Accel-Buffering: no`) and
  keep read timeouts above 15 s (heartbeat interval). Without the stream the UI
  falls back to polling.
- **PBO does not come back after an update**: in the container,
  `journalctl -u pbo-update.service -u pbo.service -n 100 --no-pager` and
  `/var/lib/pbo-update/update.log`, then `update --recover`.
- **Login loops back to the login page**: the session cookie is `Secure`; use
  `https://`.

## Files

| Path | Content |
|---|---|
| `/opt/pbo` | code (`VERSION`, `apps/`, `scripts/`), Python env `.venv` |
| `/etc/pbo/pbo.env` | bootstrap settings (0600). **Never change `AUTH_SECRET_KEY`**: it encrypts the secrets stored in the database. |
| `/etc/pbo/tls/` | app certificate and key |
| `/etc/pbo/update.conf` | where the updates come from; root only |
| `/var/lib/pbo-update/` | state and journal of the updates; written by root, read by PBO |
| `/var/backups/pbo/` | database dumps made by `update` |
| `/opt/pbo-agent`, `/etc/pbo-agent/` | host agent code, venv, `agent.env`, certificate |

Everything else (Proxmox/PBS connections, notifications, agents) is stored in
the database and edited from the UI/API.
