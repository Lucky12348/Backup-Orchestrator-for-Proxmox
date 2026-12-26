# End-to-end bench

One command plays 27 scenarios against a real Proxmox, a real PBO and a real
(simulated USB) disk, then prints a report of 40 lines at most. It replaces the
checks done by hand before each release: the [direct mode](DIRECT_MODE.md)
(scenarios 1 to 25), and the mode with PBS (26 and 27), in a second PBO made for it.

It is a tool for the developers of PBO, for a **test** machine. Never point it at a
Proxmox host you care about.

## How it works

```text
outer Proxmox host                            test Proxmox (a VM)
  /usr/local/sbin/pbo-e2e  ---- ssh ---->       pbo_e2e.py (of the exact commit)
    obeys two lines:                              drives PBO through its HTTP API
    @@USB plug <name>                             checks files, pct, qm, pvesm,
    @@USB unplug <name>                           vzdump tasks, sha256sum
        |
        v
  USB script of the operator                    LXC with PBO in direct mode
```

- **`scripts/e2e/pbo-e2e-host.sh`** is installed once, by hand, on the outer host.
  Nothing from the repository runs there afterwards: it reads the output of the test
  program and obeys the two lines above, with the names of its configuration. Any
  other line is only written to the log.
- **`scripts/e2e/pbo_e2e.py`** is downloaded inside the test VM at each run, from the
  exact commit under test. Python standard library only.

## What you need

- An outer Proxmox host, with a script that plugs and unplugs a virtual USB disk of
  the VM: `<script> plug <name>` and `<script> unplug <name>`. Exit code 0 **only** if
  the disk was really plugged in or out; any other code when nothing was done (disk
  already in, already out, unknown name). See [the powered-off port](#the-powered-off-port).
- A VM with Proxmox VE. **Its name in the outer host and its own host name are the
  same**: both are checked before anything is done.
- In this VM: PBO in direct mode in a container, the host agent paired, and the test
  disk prepared in PBO. Its serial number starts with `PBOTEST-`.
- A container template in the VM (`pveam update`, then
  `pveam download local <template>`), made for its architecture (`_amd64` in the
  name on a usual host): Proxmox also offers arm64 ones, which cannot start there.
- About 13 GiB free for the test machines (11 GiB of storage that keeps raw disks,
  such as LVM-thin or ZFS, 2 GiB in `/root`) and
  12 GiB free on the test disk.
- A network bridge in the VM. The test machines have a card on it and never start,
  except the containers of scenarios 24 to 27.
- For scenarios 24 and 25 only: 2.3 GiB of memory and 9 GiB of storage free, a Debian 13
  template (`debian-13-standard`), and DHCP on the network of the PBO container.
  Otherwise it is a `SKIP` with the reason.
- For scenarios 26 and 27: the same, with 3.3 GiB of memory and 19 to 23 GiB of storage
  free (two containers run at the same time), and access to `download.proxmox.com` and
  `enterprise.proxmox.com`. Five free numbers between 990 and 999.
- The token of PBO with the [rights for the restores](PERMISSIONS.md). An installation
  older than Phase 8.5 needs the `pveum role modify` command once: without it,
  scenarios 15 to 23 fail with `pve_permission_missing`.
- No planning of PBO due within 90 minutes and no run in progress: the bench refuses
  to start otherwise.

The examples below use VM 200 named `pve-test` at 192.168.1.200, the USB script
`/root/pbo-usb.sh`, and the disk `b` with the serial number `PBOTEST-b`.

### The powered-off port

An eject of PBO also powers the USB port off (`udisksctl power-off`), as for a real
disk. The test VM no longer sees the disk and PBO shows it as ejected, but on the outer
host it is **still attached** to the VM. The agent then sends no report when the disk
is pulled out: PBO recognises a new plug by its date. The bench plugs the disk back at
once, with no detection asked to PBO, and scenario 14 proves that this is enough.
 `plug` alone then changes nothing: the disk has
to be unplugged first. So the bench always sends `unplug`, then `plug`. It accepts a
failed `unplug` when the disk is already out.

After each `plug`, the test VM itself must show the serial number (`lsblk`) within 20
seconds. Otherwise the run fails at once and the report names the USB script: a script
that returns 0 without plugging anything looks like a fault of PBO.

## Installation

### 1. In the test VM

```bash
pct list                                                     # number of the PBO container
pct exec <ctid> -- openssl x509 -in /etc/pbo/tls/cert.pem -noout -fingerprint -sha256
install -m 600 /dev/null /root/.pbo-e2e.env
nano /root/.pbo-e2e.env
```

```ini
PBO_URL=https://<address of the PBO container>
PBO_FINGERPRINT=AB:CD:...
PBO_USERNAME=<account of PBO>
PBO_PASSWORD=<its password>
PBO_CTID=<ctid>
E2E_HOSTNAME=pve-test
DISK_SERIAL=PBOTEST-b
USB_DISK=b
REPO=<owner>/<repository>
```

`PBO_FINGERPRINT` is what `openssl` printed after the `=`. Nothing may follow a value
on its line, not even a comment. Two optional keys: `STORAGE` (storage of the test machines; by default the active one with the
most room that takes containers and VM disks) and `CT_TEMPLATE` (for example
`local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst`; by default the smallest one).

### 2. On the outer host

Download the script, **read it**, then install it:

```bash
cd /root
curl -fsSLO https://raw.githubusercontent.com/<owner>/<repository>/<commit>/scripts/e2e/pbo-e2e-host.sh
less pbo-e2e-host.sh
install -o root -g root -m 700 pbo-e2e-host.sh /usr/local/sbin/pbo-e2e
chown root:root /root/pbo-usb.sh && chmod 700 /root/pbo-usb.sh
ssh-keygen -t ed25519 -N '' -C pbo-e2e -f /root/.ssh/pbo-e2e
ssh-keyscan -t ed25519 192.168.1.200 > /etc/pbo-e2e.known_hosts
ssh-keygen -lf /etc/pbo-e2e.known_hosts
cat /root/.ssh/pbo-e2e.pub
```

In the test VM, from its console, compare the host key and allow the new key, only
from the outer host:

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub             # same fingerprint as above
echo 'restrict,from="<address of the outer host>" <content of pbo-e2e.pub>' >> /root/.ssh/authorized_keys
```

Back on the outer host:

```bash
install -m 600 /dev/null /etc/pbo-e2e.conf
nano /etc/pbo-e2e.conf
```

```ini
REPO=<owner>/<repository>
DEFAULT_REF=main
VM_ID=200
VM_NAME=pve-test
SSH_ADDRESS=192.168.1.200
SSH_KEY=/root/.ssh/pbo-e2e
SSH_KNOWN_HOSTS=/etc/pbo-e2e.known_hosts
USB_SCRIPT=/root/pbo-usb.sh
USB_DISKS=b
TIMEOUT_MINUTES=170
```

With `TIMEOUT_MINUTES=110` or less from an earlier version, the run may be stopped before
its end: raise it. 170 is an estimate: 110 for scenarios 1 to 25, one hour for 26 and 27,
which install PBS and PBO, then restore a VM of 2 GiB up to six times. The report gives
the real duration; on a slow machine, take more.

`NOTIFY_COMMAND=/path/of/a/script` is optional. It receives three arguments: the
result (`PASS`, `FAIL`, `STOPPED` or `ERROR`), the commit and the duration in seconds.

The file is read as text, never executed. The key, the USB script and the
notification script must belong to root and not be writable by anyone else.

## Use

```bash
pbo-e2e start                 # DEFAULT_REF; or a branch, a tag, a commit
pbo-e2e start main --only 3,4
pbo-e2e status
pbo-e2e report                # to paste
pbo-e2e stop                  # the cleanup still runs, a few minutes
```

`start` returns at once: the run goes on in the systemd unit `pbo-e2e`. There is one
run at a time. The commit must be on GitHub.

- `PASS`: checked. `FAIL`: not as expected. `SKIP`: **not proven**, with the reason
  (for example a copy that ended before it could be interrupted).
- With `--only` and without 1, PBO is not updated: the installed version is tested,
  and the report says so.
- `--keep` keeps the test machines and their backups. The next start removes them.
- The full archive stays in the test VM, in `/root/.pbo-e2e/archives` (the last ten).
  The password, the account, the address and anything shaped like a token or a
  recovery key are hidden. Read it before you publish it all the same.

After scenario 1, Settings › About shows a version `local-...`: PBO is installed from
the archive of the commit (`update` itself only takes a branch or a tag). The bench
compares the installed files with those of the commit.

### Scenario 24: a new installation

A new container, PBO installed in it from the exact commit with its own installer, then
its wizard through the API: account, `PBO_BACKUP_MODE`, choice of the mode, back and
forth without a restart, checks, refusal to finish, restart. The container is removed
at the end. It takes about ten minutes.

**It stops before the pairing of the agent.** A host has one agent, and an agent serves
one PBO: its address, its tokens and the certificate it trusts are in one file, and
connecting Proxmox makes the token `pbo@pve!pbo` again. Going further would take the
agent and the token away from the PBO under test. The scenario checks that this file and
the users, roles and tokens of Proxmox did not change. The rest of the wizard (checks all
green, end, mode that cannot be changed any more) is only proven by the unit tests:
`apps/api/tests/test_backup_mode_choice.py`.

### Scenario 25: updates asked from PBO

The same kind of container as scenario 24, made for it and removed at the end. **The PBO
under test is never updated by this scenario.** The container serves releases to itself
on `127.0.0.1:8099`, and its `/etc/pbo/update.conf` points there. They are made out of
the installed code, and called `v0.0.2` to `v0.0.5`:

| Release | Expected |
| --- | --- |
| good | asked through the API, installed; same database, same settings |
| broken: its migration empties the settings, then it does not start | the previous version runs again, code, database and settings as before, with the reason |
| wrong checksum, then no checksum | refused; PBO is not even stopped, no file changed |

It takes about twenty minutes, most of it the installation and the Python environment of
each version. The releases, the server and the configuration are only in the container.

### Scenarios 9 and 19: PBO restarted while Proxmox works

When it stops, PBO finishes what it can for a few seconds. A task that ends in that
time leaves nothing to take over. So the bench compares the end of the task in Proxmox
with the moment systemd saw PBO stopped:

- the task ended **after**: PBO must have followed it again, with one single task;
- it ended before, or within the same second: the result must be right all the same (run
  succeeded, machine or copy there, nothing left), but it proves nothing about the
  restart. The bench tidies up and starts again, three times at most, then says `SKIP`.

### Scenario 26: installation with PBS

Two disposable containers: a new **PBS** (Debian 13, repository `pbs-no-subscription`
of Proxmox, its key checked against the checksum of their documentation, a small
datastore on the disk of the container), and a new **PBO** installed from the exact
commit. Then:

1. the wizard to its end through the API, in PBS mode, with the real APIs of Proxmox and
   of this PBS: fingerprints compared with the certificates, account and token made by
   PBO on PBS, last checks all green, end, mode that cannot change any more;
2. a Proxmox storage `pbo-e2e-pbs` to this datastore;
3. a container and a VM of the bench backed up into it. PBO must show them in its
   inventory and its resources, with the dates of the backups.

The user `pbo-e2e@pve`, its token and the role `PBO-E2E` get exactly the privileges of
the `pveum role add PBO` command of [PERMISSIONS.md](PERMISSIONS.md), read from the
commit under test: a right missing in the documentation makes the scenario fail.

**The agent of this new PBO is a second one, inside its own container.** The wizard only
ends with an agent that answers, and the agent of the host serves the PBO under test. It
is the agent of the commit, registered with a pairing code, but it drives no disk. This
proves the wizard, not an agent on a host.

### Scenario 27: restores from PBS

In this order, with the PBS and the PBO of scenario 26, or new ones with `--only 27`:

1. the container and the VM to a new number: same content, new MAC address, stopped;
2. replaced: refused with a wrong name, then verified by PBS (the task is looked for in
   PBS itself) and accepted, same content;
3. cancelled: nothing left;
4. a backup damaged in the datastore: refused before anything is destroyed;
5. PBO restarted during a restore, with the rule above. Last, because only this part can
   end in `SKIP`: everything before it has then passed.

The two containers, the storage, the token, the user and the role are removed at the
end. The bench also compares, before and after, the configuration of the agent of the
host, and the accounts and storages it did not create.

**What scenarios 26 and 27 do not cover:**

- the copy of the datastore to a USB disk given to a PBS **VM**, which is what the PBS
  mode is for: passthrough, removable datastore, sync, eject. It is only tested against
  simulated servers, and by hand;
- the installation of the agent on a host in this mode, and the access to Proxmox it
  creates by itself: the bench makes the user and the token;
- a backup PBS verified earlier, then damaged: it stays "verified" until PBS reads it
  again;
- an encrypted backup, a namespace, a PBS of another version.

### A run for each new commit

Disabled by default. The timer looks at `DEFAULT_REF` every 15 minutes and starts
one run per new commit:

```bash
curl -fsSL -o /etc/systemd/system/pbo-e2e-watch.service https://raw.githubusercontent.com/<owner>/<repository>/<commit>/scripts/e2e/pbo-e2e-watch.service
curl -fsSL -o /etc/systemd/system/pbo-e2e-watch.timer https://raw.githubusercontent.com/<owner>/<repository>/<commit>/scripts/e2e/pbo-e2e-watch.timer
systemctl daemon-reload
systemctl enable --now pbo-e2e-watch.timer
```

Whoever can push to this branch then runs code as root **in the test VM**. That is
the reason for the border: the VM is disposable, the outer host is not.

## What it may touch

| Where | What |
| --- | --- |
| Outer host | the USB script, with the names of `USB_DISKS`; `/var/lib/pbo-e2e`; the unit `pbo-e2e` |
| Test VM | machines 990 to 999 it created, named `pbo-e2e-*`; `/root/.pbo-e2e`; the PBO container (update, restart) |
| Test disk | the backups of these machines, by their exact names |
| Proxmox of the test VM | storage `pbo-e2e-pbs`, user `pbo-e2e@pve`, its token `pbo`, role `PBO-E2E`; the tasks of this user |
| PBO | runs, plannings and history entries it created; the retention of the test disk, restored at the end |

- Every number, name and file is written to `/root/.pbo-e2e/state.json`, and the
  cleanup removes nothing else. A machine that no longer has the name written down is
  left alone; the one exception is the machine of an interrupted restore, which has no
  name yet and a number the bench had just taken. A storage, a user or a role that was
  there before under one of these names is never used nor removed: the scenario fails. What could not be removed stays in the file, and the next start tries
  again before anything else.
- Backups are always limited to these machines. The backups that were already on the
  disk are compared before and after (last line of the report).
- However a run ends, the outer host leaves the USB disk plugged in and unmounted.
- The retention is written back as an explicit value: a disk that followed the default
  of the settings has its own retention afterwards, with the same numbers.
- The failures are real: if PBO has notification channels, it sends its messages.

## Removal

```bash
# outer host
systemctl disable --now pbo-e2e-watch.timer
rm -f /etc/systemd/system/pbo-e2e-watch.* /usr/local/sbin/pbo-e2e /etc/pbo-e2e.conf /etc/pbo-e2e.known_hosts
rm -rf /var/lib/pbo-e2e /root/.ssh/pbo-e2e /root/.ssh/pbo-e2e.pub
systemctl daemon-reload
# test VM: first remove what a run may have left, then the files
python3 /root/.pbo-e2e/pbo_e2e.py --cleanup
rm -rf /root/.pbo-e2e /root/.pbo-e2e.env
nano /root/.ssh/authorized_keys      # the line that ends with pbo-e2e
```

## Adding a scenario

A method of `Scenarios` in `pbo_e2e.py`:

```python
@scenario(28, "What it proves")
def my_scenario(self) -> None:
    guest = self.container("a")          # created if it is not there
    self.need_copies([guest])            # at least one verified copy
    ...
    check_equal("lock of the container", self.lock_of(guest), None)
```

- It prepares what it needs, so that `--only 28` works.
- `check` and `check_equal` give the expected and observed values of the report.
  `raise Skip("reason")` when nothing can be proven, `Blocking` when the next
  scenarios would prove nothing.
- Wait with `self.wait(what, probe, timeout)`, never with a fixed sleep.
- Look at the result outside PBO.
- Create machines with `self.new_guest`, start runs with `self.start_backup` or
  `self._started(run_id)`: they are then in the state file.

## Tests of the bench itself

**CI cannot run the bench**: it has no Proxmox host. It runs:

- `scripts/e2e/tests/test_pbo_e2e.py`: protocol, configuration, guards, cleanup,
  report, secrets, pinned certificate (`python -m unittest discover -s scripts/e2e/tests`);
- `scripts/ci/test-e2e-host.sh`: the script of the outer host with simulated
  commands, hostile lines included (`sudo bash scripts/ci/test-e2e-host.sh`);
- `apps/api/tests/test_e2e_contract.py`: scenarios 3, 4, 5, 8, 12, 14 to
  17 and 20 to 27 against the real API of PBO and a simulated host (24 and 25 without
  their container: `update` itself is tested by `scripts/ci/test-update.sh`; 26 and 27
  with simulated Proxmox, PBS and agent, and without the installations).

Scenarios 1, 2, 6, 7, 9, 10, 11, 13, 18 and 19, and the installation of PBS, are only
proven on the test machine.
