# Changelog

What changes for the person who runs PBO. The newest first.

## Unreleased

### Added

- Two interface styles, in Settings › Appearance, in the user menu and with Ctrl K:
  - **Matrix**: a table of the machines and the disks. Each cell says how old the
    copies are and how many there are. A click opens them, with Restore.
  - **Phrase**: one sentence says the state, and the colour says the same.
  An installation keeps the style it has. A new one still starts with Bay.

### Changed

- Bay, calendar: the edge of an event has the colour of its disk. A failure stays red.
- Calendar without PBS: the filter of the monthly backups is only there when a
  planning is repeated every month.

### Fixed

- Host agent: a disk plugged in or out while a report was being sent could stay
  unseen for up to 5 minutes. The agent now looks again after the send. An event is
  no longer lost when the send fails.
- A restore that failed just as the disk was unplugged stayed "in progress" for ever,
  and the unfinished machine stayed in Proxmox without a word. PBO now ends it, tidies
  up and says what is left. Restores already stuck this way are taken over too.
- A copy that ended just as the disk was unplugged: a machine left locked by Proxmox
  is now shown, with the command that unlocks it.
- Keyboard: when a window is closed, the focus goes back to the button that opened it.
