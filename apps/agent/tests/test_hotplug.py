import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import httpx
from agent import hotplug
from agent.main import AgentSettings, sync_state


def disk(serial, model="Samsung T7", candidate_type="usb"):
    return {"serial_number": serial, "model_name": model, "candidate_type": candidate_type, "capacity_gb": 1000}


def report(disks, path=None):
    """What a report PBO received does with the state."""
    events = hotplug.pending_events(disks, path)
    hotplug.store(disks, path)
    return events


class HotplugDiffTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state" / "usb-disks.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_report_is_a_baseline(self):
        self.assertEqual(report([disk("A")], self.state), [])
        self.assertTrue(self.state.is_file())

    def test_added_then_removed(self):
        report([disk("A")], self.state)
        added = report([disk("A"), disk("B", "WD Elements")], self.state)
        self.assertEqual(added, [{"action": "added", "serial": "B", "model": "WD Elements"}])
        removed = report([disk("B", "WD Elements")], self.state)
        self.assertEqual(removed, [{"action": "removed", "serial": "A", "model": "Samsung T7"}])
        self.assertEqual(report([disk("B", "WD Elements")], self.state), [])

    def test_only_usb_or_removable_disks_count(self):
        report([], self.state)
        events = report([disk("S", candidate_type="standalone"), disk("R", candidate_type="removable")], self.state)
        self.assertEqual([event["serial"] for event in events], ["R"])

    def test_corrupt_state_is_a_new_baseline(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text("{not json")
        self.assertEqual(report([disk("A")], self.state), [])

    def test_state_dir_from_systemd(self):
        with patch.dict("os.environ", {"STATE_DIRECTORY": "/var/lib/pbo-agent", "AGENT_STATE_DIR": ""}):
            self.assertEqual(hotplug.state_file().as_posix(), "/var/lib/pbo-agent/usb-disks.json")


class SettleTests(TestCase):
    def test_settle_waits_then_runs_udevadm(self):
        calls = []
        with patch("agent.hotplug.shutil.which", return_value="/usr/bin/udevadm"):
            hotplug.settle(2.0, sleep=lambda s: calls.append(("sleep", s)), run=lambda cmd, **kw: calls.append(("run", cmd)))
        self.assertEqual(calls[0], ("sleep", 2.0))
        self.assertEqual(calls[1][1][:2], ["udevadm", "settle"])

    def test_burst_of_events_gives_one_report(self):
        """Debounce: the unit is started by every udev event, but systemd merges
        the starts that arrive while it is settling; one run = one report with
        every change of the burst."""
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"AGENT_STATE_DIR": tmp}):
            report([], None)  # baseline before the burst
            posted = []
            # Three disks plugged together (one burst): discovered in one pass.
            with patch("agent.main.discover_real_disks", return_value=[disk("A"), disk("B"), disk("C")]), patch(
                "agent.main.post_json", side_effect=lambda settings, path, payload, **_: posted.append((path, payload))
            ), patch("agent.hotplug.settle") as settle:
                sync_state(AgentSettings(hostname="pve"), settle_seconds=2.0)
            settle.assert_called_once_with(2.0)
            reports = [payload for path, payload in posted if path == "/agent/disks/report"]
            self.assertEqual(len(reports), 1)
            self.assertEqual([event["serial"] for event in reports[0]["hotplug"]], ["A", "B", "C"])
            self.assertEqual(reports[0]["trigger"], "udev")

    def test_timer_report_without_change(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"AGENT_STATE_DIR": tmp}):
            report([disk("A")], None)
            posted = []
            with patch("agent.main.discover_real_disks", return_value=[disk("A")]), patch(
                "agent.main.post_json", side_effect=lambda settings, path, payload, **_: posted.append((path, payload))
            ):
                sync_state(AgentSettings(hostname="pve"))
            sent = next(payload for path, payload in posted if path == "/agent/disks/report")
            self.assertEqual((sent["hotplug"], sent["trigger"]), ([], "timer"))


class ChangeDuringTheReportTests(TestCase):
    """The unit is still running: systemd merges the start asked by udev into it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict("os.environ", {"AGENT_STATE_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        report([disk("A")])
        self.plugged = {"A": 1}  # serial → devnum
        self.reports = []
        self.while_sending = lambda count: None

    def plug(self, serial, devnum):
        self.plugged[serial] = devnum

    def run_service(self, fingerprint=None):
        def post(settings, path, payload, **_):
            if path == "/agent/disks/report":
                self.while_sending(len(self.reports))
                self.reports.append(payload)

        fingerprint = fingerprint or (lambda: frozenset(self.plugged.items()))
        with (
            patch("agent.main.discover_real_disks", side_effect=lambda _: [disk(serial) for serial in sorted(self.plugged)]),
            patch("agent.main.smart.annotate"),
            patch("agent.main.post_json", side_effect=post),
            patch("agent.hotplug.usb_fingerprint", side_effect=fingerprint),
            patch("agent.hotplug.settle") as settle,
        ):
            sync_state(AgentSettings(hostname="pve"), settle_seconds=2.0)
        return settle

    def serials(self):
        return [[item["serial_number"] for item in payload["disks"]] for payload in self.reports]

    def test_disk_plugged_while_sending_is_in_a_second_report(self):
        self.while_sending = lambda count: self.plug("B", 2) if count == 0 else None
        with self.assertLogs("agent", "INFO") as logs:
            settle = self.run_service()
        self.assertEqual(self.serials(), [["A"], ["A", "B"]])
        self.assertEqual(self.reports[1]["hotplug"], [{"action": "added", "serial": "B", "model": "Samsung T7"}])
        self.assertEqual(settle.call_count, 2)
        self.assertEqual(sum("sending it again" in line for line in logs.output), 1)

    def test_disk_pulled_and_plugged_back_while_sending(self):
        self.while_sending = lambda count: self.plug("A", 9) if count == 0 else None
        self.run_service()
        self.assertEqual(self.serials(), [["A"], ["A"]])

    def test_nothing_changed_is_one_report(self):
        settle = self.run_service()
        self.assertEqual(len(self.reports), 1)
        self.assertEqual(settle.call_count, 1)

    def test_endless_changes_stop_at_the_limit(self):
        self.while_sending = lambda count: self.plug("A", 100 + count)
        with self.assertLogs("agent", "INFO") as logs:
            self.run_service()
        self.assertEqual(len(self.reports), hotplug.MAX_EXTRA_REPORTS + 1)
        self.assertEqual(sum("sending it again" in line for line in logs.output), hotplug.MAX_EXTRA_REPORTS)
        self.assertEqual(sum("left to the timer" in line for line in logs.output), 1)

    def test_unreadable_devices_never_prevent_the_report(self):
        self.while_sending = lambda count: self.plug("B", 2)
        self.run_service(fingerprint=lambda: None)
        self.assertEqual(len(self.reports), 1)

    def test_failed_report_keeps_its_event_for_the_next_one(self):
        self.plug("B", 2)

        def fail(_count):
            raise httpx.ConnectError("refused")

        self.while_sending = fail
        with self.assertRaises(httpx.ConnectError):
            self.run_service()
        self.assertEqual(self.reports, [])
        self.while_sending = lambda count: None
        self.run_service()
        self.assertEqual([event["serial"] for event in self.reports[0]["hotplug"]], ["B"])


class FingerprintTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.device = self.root / "bus" / "usb" / "devices" / "2-3"
        self.block = self.root / "block" / "sda"
        for path, values in (
            (self.device, {"devnum": "4", "serial": "S1"}),
            (self.block, {"diskseq": "7", "size": "1000"}),
        ):
            path.mkdir(parents=True)
            for name, value in values.items():
                (path / name).write_text(value)

    def fingerprint(self, behind_usb=True):
        with patch("agent.usb_location.usb_location", return_value={"port_id": "2-3"} if behind_usb else None):
            return hotplug.usb_fingerprint(sys_root=self.root)

    def test_same_devices_same_fingerprint(self):
        self.assertIsNotNone(self.fingerprint())
        self.assertEqual(self.fingerprint(), self.fingerprint())

    def test_a_new_plug_of_the_same_disk_is_a_change(self):
        before = self.fingerprint()
        (self.device / "devnum").write_text("5")
        self.assertNotEqual(self.fingerprint(), before)

    def test_the_block_device_counts(self):
        self.assertNotEqual(self.fingerprint(), self.fingerprint(behind_usb=False))
        before = self.fingerprint()
        (self.block / "diskseq").write_text("8")
        self.assertNotEqual(self.fingerprint(), before)

    def test_unreadable_sysfs_is_none(self):
        self.assertIsNone(hotplug.usb_fingerprint(sys_root=self.root / "absent"))
