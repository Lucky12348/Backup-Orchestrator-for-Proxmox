# Scheduled External Backups

PBO planning schedules external PBS exports against one exact removable disk serial number. The scheduler runs in the API process and is controlled by:

```env
PLANNING_SCHEDULER_ENABLED=true
PLANNING_SCHEDULER_INTERVAL_SECONDS=60
DISK_DETECTION_NOTIFY_COOLDOWN_SECONDS=1800
```

All planning endpoints require the normal admin authentication.

## Events

A scheduled backup event defines:

- title and enabled state
- exact `disk_serial`
- PBS datastore
- recurrence: `once`, `daily`, `weekly`, or `monthly`
- timezone label
- window start and duration
- reminder lead time, default 60 minutes
- start mode: `auto_on_disk_detected` or `manual_confirmation`
- optional auto-eject after successful backup

With a rotation, the event also returns `next_disk_serial`, the disk expected at
`next_occurrence_at`, and `upcoming_disks`, the next date of each disk.
`disk_serial` is always the first disk of the rotation.

The scheduler creates one run per due occurrence. Runs are idempotent: the same event and scheduled time are not created twice.

## Run States

Runs move through these states:

- `pending`
- `waiting_for_disk`
- `waiting_for_confirmation`
- `running`
- `success`
- `failure`
- `missed`
- `cancelled`

PBO will not start a scheduled backup outside its planned window unless an admin clicks `Run now`.

## Planning Page

### Menu of a planning

Right click, long press (touch screens), Shift+F10 or the Menu key on an event
opens its menu, in Day, Week and Month views, in the "+N" list of a crowded hour,
and on each line of **My plannings**, which also has a visible "…" button.

- **Start now**: needs the disk plugged in and no other backup running.
- **Edit**, **Duplicate**
- **Skip the next occurrence**: see below.
- **See the last run**: opens the run of the last backup.
- **Disable** / **Enable**
- **Delete**: refused while a backup of this planning is running.

An action that is not possible is greyed out, with the reason under its name.

### Skipping one occurrence

Only the date shown in the menu is cancelled: the one waiting for its disk or
your confirmation, otherwise the next one. The following dates stay planned and,
with a rotation, keep their disks. The skipped date stays in the calendar as
cancelled and is left out of the iCal feed. A skip cannot be undone; use
**Start now** or a one-off planning to back up anyway.

API: `POST /api/v1/planning/events/{id}/skip` with `{"scheduled_for": "…"}`, the
`skip_occurrence_at` value of the event. It answers 409
`planning_nothing_to_skip` when nothing is left to skip, and
`planning_occurrence_changed` when that date is no longer the next one.

### Adding a planning from the calendar

Click an empty slot, or right click it and choose **Add a planning here**: the
date and time are filled in (09:00 in Month view). A click on the day number
still opens that day. From the keyboard in Day and Week views, focus a day,
choose the hour with the arrows, then press Enter.

### My plannings

The left column lists every planning with its name, next date, disk and state. A
click opens it for editing.

## Disk Matching

Scheduled backups match disks by exact serial only. Display names and models are shown for operators, but they are not used to start a backup.

When the agent reports a disk changing from absent to present, PBO checks active planning windows for that serial. If the disk is expected:

- automatic mode starts the external backup immediately if no other external backup is running
- manual mode sends a confirmation notification and waits for the admin to confirm in PBO

PBO does not start more than one external backup at the same time.

## Notifications

Planning notifications include:

- reminder before the window starts
- expected disk detected
- automatic backup started
- manual confirmation required
- missed window

External backup success and failure reuse the normal backup notifications and include the planned event context when startup fails.

## Auto-Eject

If `auto_eject_after_success=true`, the scheduler attempts the same safe eject workflow after the linked external backup succeeds. The existing disk-ready notification is sent by the eject workflow.

If auto-eject is disabled, PBO only reports backup success; the operator should eject manually from the Disks page.

## Troubleshooting

If a disk is detected but a backup does not start:

- confirm the event uses the exact serial from the Disks page
- confirm the event is enabled
- confirm the current time is inside the planned window
- check whether the run is waiting for manual confirmation
- check whether another external backup is already pending or running
- inspect API logs for `notification event=planned_disk_detected` and scheduler warnings

If reminders do not appear, verify `PLANNING_SCHEDULER_ENABLED=true` and that the env var is visible inside the API container.
