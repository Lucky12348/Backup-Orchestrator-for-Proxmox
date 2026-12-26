# Changelog

What changes for the person who runs PBO. The newest first.

## Unreleased

### Added

- Two interface styles, in Settings › Appearance, in the user menu and with Ctrl K:
  - **Matrix**: a table of the machines and the disks. Each cell says how old the
    copies are and how many there are. A click opens them, with Restore.
  - **Phrase**: one sentence says the state, and the colour says the same.
  An installation keeps the style it has. A new one still starts with Bay.

- Updates from PBO. The inbox says that a new version is there; Settings › About shows
  what changes and installs it with a button. A running backup is never cut: the update
  can wait for its end. If the new version does not start, the previous one comes back
  with its data, and PBO says why.
  An existing installation needs `update` by hand once more to get the button.
- Automatic updates, off by default: Settings › Updates, with a day, a time and a channel
  (`stable` or `beta`). Never a major version, never close to a planned backup.
- Installation of a preview: `bash pbo-install.sh --channel beta` (or `PBO_CHANNEL=beta`).
  PBO then follows the beta channel. While there is no stable version, the installer
  without this option shows the exact command, instead of "no GitHub release found".
- `update`: `--allow-downgrade`, `--even-if-busy` and `--recover`.

### Changed

- `update` refuses to start while a backup, a verification, a restore, an eject or a disk
  preparation runs, when room is missing, and for an older version.
- Matrix: the machines are sorted by number in the dashboard, as in Resources. In the
  timeline, a missed backup is a cross, no longer the red frame of a failure.
- Bay, calendar: the edge of an event has the colour of its disk. A failure stays red.
- Calendar without PBS: the filter of the monthly backups is only there when a
  planning is repeated every month.

### Fixed

- `update`: a release without its checksum was installed without a check. It is refused.
- `update`: what PBO wrote between the database backup and its stop was lost when the
  previous version came back. The backup is now made after the stop.
- `update`: some failures left PBO stopped. Every failure now puts the previous version
  back, and an update cut by a power failure is finished or undone at the next start.
- `update`: the database is no longer deleted before its backup is known to be good.
- `update` keeps the port chosen at the installation.
- Phrase: the day chosen in the small calendar is a real disc, and the name of a machine
  is not cut at its hyphen.
- Disk sheet on a phone: the time of the next rotation is whole, and the headers of the
  contents no longer touch.
- Host agent: a disk plugged in or out while a report was being sent could stay
  unseen for up to 5 minutes. The agent now looks again after the send. An event is
  no longer lost when the send fails.
- A restore that failed just as the disk was unplugged stayed "in progress" for ever,
  and the unfinished machine stayed in Proxmox without a word. PBO now ends it, tidies
  up and says what is left. Restores already stuck this way are taken over too.
- A copy that ended just as the disk was unplugged: a machine left locked by Proxmox
  is now shown, with the command that unlocks it.
- Keyboard: when a window is closed, the focus goes back to the button that opened it.
