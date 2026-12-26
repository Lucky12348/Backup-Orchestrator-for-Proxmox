"""Unit tests of the bench (scripts/e2e/pbo_e2e.py): no host, no PBO.

    python -m unittest discover -s scripts/e2e/tests

They prove the guards, the protocol, the cleanup, the report and the hiding of
secrets. The bench itself only runs on its test machine (docs/E2E.md)."""

import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1] / "pbo_e2e.py"
spec = importlib.util.spec_from_file_location("pbo_e2e", SOURCE)
e2e = importlib.util.module_from_spec(spec)
sys.modules["pbo_e2e"] = e2e
spec.loader.exec_module(e2e)

PASSWORD = 'p@ss "w+rd/é'
ENV = {
    "PBO_URL": "https://10.0.0.7",
    "PBO_FINGERPRINT": ":".join(["ab"] * 32),
    "PBO_USERNAME": "operator",
    "PBO_PASSWORD": PASSWORD,
    "PBO_CTID": "105",
    "E2E_HOSTNAME": "test-host",
    "DISK_SERIAL": "PBOTEST-b",
    "USB_DISK": "b",
    "REPO": "someone/project",
}
COPY = "vzdump-qemu-990-2026_01_02-03_04_05.vma.zst"
FOREIGN = "vzdump-qemu-100-2026_01_02-03_04_05.vma.zst"


class FakeApi:
    """Answers by path; keeps what was asked."""

    def __init__(self, **answers):
        self.answers = {
            "/system/version": {"backup_mode": "direct"},
            "/disks": [disk()],
            "/external-backups/runs": [],
            "/planning/events": [],
            "/disks/3/contents": {"items": []},
        } | answers.pop("answers", {})
        self.calls = []

    def call(self, method, path, body=None, *, timeout=60):
        self.calls.append((method, path))
        answer = self.answers.get(path, {})
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None, *, timeout=60):
        return self.call("POST", path, body)


def disk(**changes):
    direct = {"state": "locked", "storage_id": "pbo-test", "operation": None}
    return {"id": 3, "serial_number": "PBOTESTB", "reported_serial_number": "PBOTEST-b", "connected": True, "status": "known", "direct_disk": direct} | changes


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.out = io.StringIO()
        self.console = e2e.Console(e2e.Redactor([PASSWORD, "https://10.0.0.7", "10.0.0.7"], ["operator"]), None, self.out)

    def bench(self, api=None, command=None):
        self.commands = []

        def run(*args, timeout=0, check=True):
            self.commands.append(args)
            return (command or (lambda *_: subprocess.CompletedProcess(args, 0, "")))(*args)

        state = e2e.State(self.folder / "state.json")
        bench = e2e.Scenarios(dict(ENV), api or FakeApi(), state, self.console, SimpleNamespace(closed=True), threading.Event(), run)
        bench.disk_id, bench.storage, bench.mount_point = 3, "pbo-test", self.folder
        bench.mounted = lambda: "/dev/mapper/pbo-test"
        (self.folder / "dump").mkdir(exist_ok=True)
        return bench


class Protocol(Case):
    def test_only_an_order_starts_with_the_mark(self):
        for text in ("@@USB plug b", "x\n@@USB unplug b", "a\r@@USB plug b", "a\x0b@@USB plug b", "a\u2028@@USB plug b", "\x00@@USB plug b", "@@"):
            self.console.say(text)
        self.assertFalse([line for line in self.out.getvalue().splitlines() if line.startswith("@@")])
        self.console.order("plug", "b")
        self.assertEqual(self.out.getvalue().splitlines()[-1], "@@USB plug b")

    def test_an_order_is_checked(self):
        for action, name in (("format", "b"), ("plug", "b c"), ("plug", "b\n@@USB unplug a"), ("plug", ""), ("plug", "../b"), ("plug", "b\n")):
            with self.subTest(action=action, name=name), self.assertRaises(ValueError):
                self.console.order(action, name)
        self.assertEqual(self.out.getvalue(), "")

    def bridge(self, text):
        read, write = os.pipe()
        with os.fdopen(write, "w") as file:
            file.write(text)
        source = os.fdopen(read)
        self.addCleanup(source.close)
        stop = threading.Event()
        return e2e.Bridge(self.console, stop, source), stop

    def test_answers_and_end_of_input(self):
        bridge, stop = self.bridge("ok\n")
        with contextlib.suppress(RuntimeError):  # closed at once or answered: both end below
            bridge.usb("plug", "b")
        self.assertTrue(stop.wait(5))  # nobody reads us any more: stop
        with self.assertRaises(RuntimeError):
            bridge.usb("plug", "b")

    def test_an_error_is_not_ok_and_stop_is_not_an_answer(self):
        read, write = os.pipe()
        source, answers = os.fdopen(read), os.fdopen(write, "w", buffering=1)
        self.addCleanup(source.close)
        self.addCleanup(answers.close)
        stop = threading.Event()
        bridge = e2e.Bridge(self.console, stop, source)
        answers.write("error: disk not allowed\n")
        with self.assertRaisesRegex(RuntimeError, "not allowed"):
            bridge.usb("plug", "b")
        answers.write("stop\n")
        self.assertTrue(stop.wait(5))
        answers.write("ok\n")
        bridge.usb("unplug", "b")
        with self.assertRaisesRegex(RuntimeError, "no answer"):
            bridge.usb("plug", "b", timeout=0.05)

    def test_a_reader_that_left_does_not_stop_the_cleanup(self):
        self.out.close()
        self.console.say("hello")
        self.assertTrue(self.console.broken)


class Arguments(Case):
    def text(self, **changes):
        return "\n".join(f"{key}={value}" for key, value in (ENV | changes).items())

    def test_configuration(self):
        values = e2e.parse_env("# comment\n\n" + self.text(PBO_USERNAME="'operator'"))
        self.assertEqual(values, ENV)
        e2e.validate_env(values)

    def test_a_bad_configuration_is_refused_without_its_value(self):
        bad = {
            "PBO_URL": ["http://10.0.0.7", "https://user:pw@10.0.0.7", "https://10.0.0.7/x"],
            "PBO_FINGERPRINT": ["ab", "zz" * 32, ""],
            "PBO_CTID": ["990", "1; reboot", "0100"],
            "DISK_SERIAL": ["WD-123", "PBOTEST-", "xPBOTEST-b"],
            "USB_DISK": ["b c", "-b", "../b"],
            "REPO": ["someone", "a/b/c", "a/b?x", "../b"],
            "STORAGE": ["-x", "a b"],
            "CT_TEMPLATE": ["/etc/passwd", "local:iso/x.iso"],
        }
        for key, values in bad.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(e2e.Refused) as caught:
                    e2e.validate_env(e2e.parse_env(self.text(**{key: value})))
                self.assertIn(key, str(caught.exception))
                if value:
                    self.assertNotIn(value, str(caught.exception).replace(key, ""))
        for text in ("PBO_PASSWORD hunter2", "EVIL=hunter2"):
            with self.assertRaises(e2e.Refused) as caught:
                e2e.parse_env(text)
            self.assertNotIn("hunter2", str(caught.exception))

    @unittest.skipUnless(os.name == "posix", "owner and mode of a file")
    def test_the_file_of_secrets_belongs_to_root_alone(self):
        path = self.folder / "env"
        path.write_text(self.text(), encoding="utf-8")
        real = path.lstat()

        def load(mode, uid):
            info = SimpleNamespace(st_mode=(real.st_mode & ~0o777) | mode, st_uid=uid)
            with mock.patch.object(Path, "lstat", return_value=info):
                return e2e.load_env(path)

        self.assertEqual(load(0o600, 0), ENV)
        for mode, uid in ((0o640, 0), (0o604, 0), (0o600, 1000)):
            with self.subTest(mode=mode, uid=uid), self.assertRaises(e2e.Refused):
                load(mode, uid)
        link = self.folder / "link"
        link.symlink_to(path)
        for wrong in (link, self.folder / "absent"):
            with self.assertRaises(e2e.Refused):
                e2e.load_env(wrong)

    def test_only(self):
        self.assertEqual(e2e.parse_only(None, [2, 1]), [1, 2])
        self.assertEqual(e2e.parse_only("4,3,3", range(1, 15)), [3, 4])
        for text in ("", "3,", "3 4", "a", "99", "-1", "3;4", "3\n"):
            with self.subTest(text=text), self.assertRaises(e2e.Refused):
                e2e.parse_only(text, range(1, 15))

    def test_the_scenarios_of_the_request_are_there(self):
        self.assertEqual(sorted(e2e.SCENARIOS), list(range(1, 28)))
        with self.assertRaises(ValueError):
            e2e.scenario(3, "again")(lambda bench: None)


class Guards(Case):
    def refused(self, reason, api=None, hostname="test-host", **env):
        bench = self.bench_for(api)
        bench.env.update(env)
        with mock.patch.object(socket, "gethostname", return_value=hostname), self.assertRaisesRegex(e2e.Refused, reason):
            bench.guard()
        self.assertEqual([call for call in bench.api.calls if call[0] != "GET"], [])
        self.assertEqual(self.commands, [])

    def bench_for(self, api):
        shutil.rmtree(self.folder / "dump", ignore_errors=True)
        return self.bench(api)

    def test_accepted(self):
        bench = self.bench_for(None)
        with mock.patch.object(socket, "gethostname", return_value="test-host.lan"):
            bench.guard()
        self.assertEqual((bench.disk_id, bench.storage), (3, "pbo-test"))
        self.assertEqual(bench.mount_point, Path("/mnt/pbo/test"))

    def test_refused(self):
        def answers(path, value):
            return FakeApi(answers={path: value})

        self.refused("host named", hostname="production")
        self.refused("direct mode", answers("/system/version", {"backup_mode": "pbs"}))
        self.refused("direct mode", answers("/system/version", {}))
        self.refused("asked for its mode", answers("/system/version", e2e.ApiDown("x")))
        self.refused("must start with", DISK_SERIAL="WD-1234")
        self.refused("0 disks", answers("/disks", [disk(serial_number="WD1", reported_serial_number=None)]))
        self.refused("2 disks", answers("/disks", [disk(), disk(id=4)]))
        for direct in (None, {"state": "preparing", "storage_id": "pbo-test"}, {"state": "ready", "storage_id": "local"}, {"state": "ready", "storage_id": "pbo-../etc"}):
            self.refused("not prepared", answers("/disks", [disk(direct_disk=direct)]))
        self.refused("in progress", answers("/external-backups/runs", [{"id": 1, "status": "running"}]))
        soon = e2e.datetime.now(e2e.timezone.utc).isoformat()
        self.refused("planning", answers("/planning/events", [{"id": 1, "enabled": True, "next_occurrence_at": soon}]))

    @unittest.skipUnless(os.name == "posix", "root")
    def test_the_command_refuses_without_its_configuration(self):
        for argv, euid in ((["--sha", "main"], 0), (["--only", "77"], 0), ([], 1000), ([], 0)):
            with mock.patch.object(os, "geteuid", return_value=euid), mock.patch.object(e2e, "ENV_FILE", self.folder / "absent"):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(e2e.main(argv), 3)
                self.assertIn("NOT RUN", out.getvalue())


class Cleanup(Case):
    def filled(self, command=None):
        bench = self.bench(command=command)
        bench.state.add("ids", 990)
        bench.state.add("ids", 991)
        return bench

    def test_only_the_files_written_down_go(self):
        bench = self.filled()
        unknown = COPY.replace("03_04_05", "03_04_06")  # our number, a name nobody wrote down
        for name in (COPY, unknown, FOREIGN):
            (bench.dump / name).write_text("x")
        bench.state.data["files"] = [COPY, FOREIGN]  # a state file that lies is not obeyed either
        for name in (unknown, FOREIGN, f"../dump/{COPY}", ""):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                bench.remove_copy(name)
        self.assertEqual(self.commands, [])
        bench.remove_copy(COPY)
        self.assertEqual(self.commands, [("pvesm", "free", f"pbo-test:backup/{COPY}")])
        self.assertEqual(bench.state["files"], [FOREIGN])

    def test_a_name_is_only_adopted_for_our_numbers(self):
        bench = self.filled()
        for name in (FOREIGN, "x", f"{COPY}.notes", COPY.replace("990", "992")):
            bench.own(name)
        self.assertEqual(bench.state["files"], [])
        bench.own(COPY)
        self.assertEqual(bench.state["files"], [COPY])

    def test_a_log_of_someone_else_or_older_than_the_bench_stays(self):
        bench = self.filled()
        bench.state.add("runs", 7)
        bench.api.answers["/external-backups/runs/7"] = {"started_at": "2026-06-01T00:00:00Z", "created_at": "2026-06-01T00:00:00Z"}
        ours = "vzdump-qemu-990-2026_07_01-00_00_00.log"
        for name in (ours, ours.replace("2026_07", "2026_01"), ours.replace("990", "100")):
            (bench.dump / name).write_text("x")
        bench.own_logs()
        self.assertEqual(bench.state["files"], [ours])
        bench.remove_copy(ours)
        self.assertEqual(len(list(bench.dump.iterdir())), 2)

    def test_a_machine_goes_only_if_it_is_still_the_same(self):
        shown = {"text": "name: pbo-e2e-vm"}
        bench = self.filled(lambda *args: subprocess.CompletedProcess(args, 0, shown["text"]))
        bench.state.set("guests", {"990": {"kind": "vm", "name": "pbo-e2e-vm"}, "100": {"kind": "vm", "name": "pbo-e2e-vm"}})
        for vmid, text in ((991, shown["text"]), (100, shown["text"]), (990, "name: customer"), (990, "")):
            shown["text"] = text
            with self.subTest(vmid=vmid, text=text), self.assertRaises(RuntimeError):
                bench.destroy_guest(vmid)
        self.assertFalse([args for args in self.commands if args[1] != "config"])
        shown["text"] = "name: pbo-e2e-vm"
        bench.destroy_guest(990)
        self.assertEqual(self.commands[-1][:3], ("qm", "destroy", "990"))
        self.assertNotIn("990", bench.state["guests"])

    def test_an_unfinished_restore_has_no_name_yet_and_goes(self):
        bench = self.filled(lambda *args: subprocess.CompletedProcess(args, 0, "memory: 128\nlock: create"))
        for kind, last in (("vm", ("qm", "destroy", "995")), ("ct", ("pct", "destroy", "995"))):
            known = {"995": {"kind": kind, "name": "pbo-e2e-vm"}}
            bench.state.set("guests", dict(known))
            bench.state.set("restoring", None)
            with self.assertRaises(RuntimeError):  # not the number of a restore
                bench.destroy_guest(995)
            bench.state.set("restoring", 995)
            bench.destroy_guest(995)
            self.assertEqual(self.commands[-1][:3], last)
            self.assertEqual((bench.state["guests"], bench.state["restoring"]), ({}, None))
        self.assertIn(("pct", "unlock", "995"), self.commands)

    def test_a_machine_already_gone_is_forgotten(self):
        bench = self.filled(lambda *args: subprocess.CompletedProcess(args, 2, ""))
        bench.state.set("guests", {"990": {"kind": "ct", "name": "pbo-e2e-a"}})
        bench.destroy_guest(990)
        self.assertEqual((bench.state["guests"], len(self.commands)), ({}, 1))

    def test_a_new_machine_takes_a_number_nobody_uses(self):
        used = json.dumps([{"vmid": 990}, {"vmid": 100}])
        bench = self.bench(FakeApi(answers={"/disks/3/contents": {"items": [{"id": "991"}]}}), lambda *args: subprocess.CompletedProcess(args, 0, used))
        self.assertEqual(bench.new_guest("a", "ct"), 992)
        saved = json.loads((self.folder / "state.json").read_text())
        self.assertEqual((saved["ids"], saved["guests"]), ([992], {"992": {"kind": "ct", "name": "pbo-e2e-a"}}))
        used = json.dumps([{"vmid": number} for number in e2e.IDS])
        with self.assertRaisesRegex(RuntimeError, "no free"):
            bench.new_guest("b", "ct")

    def test_what_could_not_be_removed_stays_written_down(self):
        def command(*args):
            if args[:2] == ("pvesm", "free"):
                raise RuntimeError("busy")
            return subprocess.CompletedProcess(args, 1, "")

        bench = self.filled(command)
        (bench.dump / COPY).write_text("x")
        bench.own(COPY)
        bench.state.set("guests", {"990": {"kind": "vm", "name": "pbo-e2e-vm"}})
        with mock.patch.multiple(bench, mount=lambda: None, close_disk=lambda: None, sync=lambda: None):
            problems = bench.cleanup()
        self.assertEqual(len(problems), 1)
        again = e2e.State(self.folder / "state.json")
        self.assertEqual((again["files"], again["guests"], again["ids"]), ([COPY], {}, [990, 991]))
        self.assertEqual(again.leftovers(), ["files"])


class Tree(Case):
    def test_only_the_folder_vzdump_adds_is_ignored(self):
        root = self.folder / "root"
        kept = ["etc/vzdump.conf", "etc/vzdump-other/x", "etc/vz/dump", "srv/etc/vzdump/pct.fw"]
        for name in (*kept, "etc/vzdump/pct.conf", "etc/vzdump/pct.fw", "etc/vzdump/below/x"):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("before")
        before = e2e.tree(root)
        self.assertEqual({name for name in before if (root / name).is_file()}, set(kept))
        self.assertFalse([name for name in before if name == "etc/vzdump" or name.startswith("etc/vzdump/")])
        (root / "etc/vzdump/pct.fw").write_text("after")
        self.assertEqual(e2e.tree(root), before)
        (root / "etc/vzdump.conf").write_text("after")
        self.assertEqual({name for name, info in e2e.tree(root).items() if info != before[name]}, {"etc/vzdump.conf"})


class Playing(Case):
    def play(self, *methods):
        table = {number: (f"scenario {number}", method) for number, method in enumerate(methods, 1)}
        with mock.patch.object(e2e, "SCENARIOS", table), mock.patch.object(e2e, "journals", return_value=[("pbo", f"ERROR login {PASSWORD}")]):
            return e2e.play(self.bench(), list(table))

    def test_one_failure_does_not_stop_the_others(self):
        def wrong(bench):
            e2e.check_equal("copies", 1, 2)

        def broken(bench):
            raise OSError("no")

        def skipped(bench):
            raise e2e.Skip("too fast")

        results = self.play(wrong, broken, skipped, lambda bench: None)
        self.assertEqual([item.status for item in results], ["FAIL", "FAIL", "SKIP", "PASS"])
        self.assertEqual((results[0].expected, results[0].observed), ("copies: 2", "1"))
        self.assertEqual((results[1].observed, results[2].reason), ("OSError: no", "too fast"))
        self.assertNotIn(PASSWORD, str(results[0].logs))

    def test_a_blocking_failure_skips_the_rest(self):
        def blocking(bench):
            raise e2e.Blocking("updated", "not updated")

        self.assertEqual([(item.status, item.reason) for item in self.play(blocking, lambda bench: None)], [("FAIL", ""), ("SKIP", "scenario 1 failed")])

    def test_stop(self):
        def stopped(bench):
            bench.stop.set()
            bench.wait("nothing", lambda: False, 60)

        self.assertEqual([(item.status, item.reason) for item in self.play(stopped, lambda bench: None)], [("SKIP", "stopped")] * 2)

    def test_waiting_has_an_end(self):
        bench = self.bench()

        def down():
            raise e2e.ApiDown("refused")

        with self.assertRaisesRegex(e2e.CheckFailed, "the disk within 0s.*does not answer"):
            bench.wait("the disk", down, 0.02, every=0.01)


class Restarts(Case):
    """Scenarios 9 and 19: PBO is restarted while Proxmox works. `ends` are the ends
    of the tasks, one for each try; PBO always stops at 1000."""

    def play(self, number, ends, *, status="success", left=()):
        bench, followed = self.bench(), []
        ends = iter(ends)
        lines = {9: "PBO restarted: the copy goes on", 19: "PBO follows it again"}
        restoration = {"status": "done", "commands": list(left), "clean_pending": False}
        run = {"status": status, "current_step": "x", "machines": [{"status": "done"}], "restoration": restoration}
        copies = [["old"]]
        removed = []

        def tasks(*_args):
            end = next(ends)
            followed.append(end > 1000)
            return [{"status": "OK", "endtime": end}]

        def started(*_args, **_options):
            copies[0] = [*copies[0], "new"]
            return 7

        def remove(name):
            removed.append(name)
            copies[0].remove(name)

        fakes = dict(
            machine=lambda: "vm/990", mount=lambda: None, copies=lambda guest=None: list(copies[0]), verified=lambda guest=None: ["old"], need_copies=lambda guests: None,
            interruptible=started, interruptible_restore=lambda copy, vmid, written: 7, restart_pbo=lambda: 1000, follow=lambda run_id, timeout=0: run, tasks=tasks,
            check_no_debris=lambda: None, lock_of=lambda guest: None, remove_copy=remove, refresh_contents=lambda: None, content=lambda guest: "sum",
            spare=lambda name, kind: 995, check_stopped=lambda guest: None, volumes=lambda vmid: ["one"], _forget_restore=removed.append, settle=lambda: None,
            journal=lambda run_id: [lines[number]] if followed[-1] else [],
        )  # fmt: skip
        with mock.patch.multiple(bench, **fakes), mock.patch.object(e2e, "journals", return_value=[]):
            return e2e.play(bench, [number])[0], removed

    def test_the_task_outlives_pbo(self):
        for number, tidied in ((9, []), (19, [995])):
            with self.subTest(number):
                result, removed = self.play(number, [1001])
                self.assertEqual((result.status, result.observed, removed), ("PASS", "", tidied))

    def test_the_task_ends_first_then_the_next_one_does_not(self):
        """Also within the same second: nobody knows which came first."""
        for number, tidied in ((9, ["new", "new"]), (19, [995] * 3)):
            with self.subTest(number):
                result, removed = self.play(number, [998, 1000, 1060])
                self.assertEqual((result.status, result.observed, removed), ("PASS", "", tidied))

    def test_three_tries_that_prove_nothing_are_a_skip(self):
        for number, tidied in ((9, "new"), (19, 995)):
            with self.subTest(number):
                result, removed = self.play(number, [998] * 3)
                self.assertEqual((result.status, removed), ("SKIP", [tidied] * 3))
                self.assertIn("ended before PBO had stopped", result.reason)

    def test_a_wrong_result_fails_even_when_there_was_nothing_to_take_over(self):
        self.assertEqual(self.play(9, [998], status="failed")[0].status, "FAIL")
        self.assertEqual(self.play(19, [998], status="failed")[0].status, "FAIL")
        result, removed = self.play(19, [998], left=["qm destroy 995"])
        self.assertEqual((result.status, removed), ("FAIL", [995]))

    def test_the_moment_pbo_stopped_is_the_one_of_systemd(self):
        shown = {"text": ""}
        bench = self.bench(FakeApi(answers={"/system/about": {"version": "x"}}), lambda *args: subprocess.CompletedProcess(args, 0, shown["text"] if "show" in args else ""))
        shown["text"] = f"@{int(e2e.time.time())}\n"
        self.assertEqual(f"@{bench.restart_pbo()}\n", shown["text"])
        for text in ("", "@12\n", "n/a"):  # nothing, or another stop: never guessed
            shown["text"] = text
            with self.subTest(text), self.assertRaises(e2e.CheckFailed):
                bench.restart_pbo()


class PbsMode(Case):
    """Scenarios 26 and 27: what they add to Proxmox goes, and nothing else."""

    def proxmox(self, **present):
        """`present`: what exists, by the names of ACCESS."""
        known, removed = dict.fromkeys(e2e.ACCESS, False) | present, []
        gone = {("pvesm", "remove"): "storage", ("pveum", "user", "token", "remove"): "token", ("pveum", "user", "delete"): "user", ("pveum", "role", "delete"): "role"}

        def command(*args):
            text = ""
            for words, what in gone.items():
                if args[: len(words)] == words:
                    known[what] = False
                    removed.append(what)
            if args[:2] == ("pct", "config"):
                return subprocess.CompletedProcess(args, 0, f"hostname: {self.names[args[2]]}") if args[2] in self.names else subprocess.CompletedProcess(args, 2, "")
            if args[:2] == ("pct", "destroy"):
                removed.append(self.names.pop(args[2]))
            if args[:2] == ("pvesh", "get"):
                if args[2] == f"/storage/{e2e.PBS_STORAGE}":
                    text = json.dumps(self.stored)
                elif args[2].endswith("/tasks"):
                    text = json.dumps(self.active)
                else:
                    text = json.dumps([{key: name} for what, (path, key, name) in e2e.ACCESS.items() if path == args[2] and known[what]] + [{"storage": "pbs-test", "userid": "root@pam", "roleid": "PBO", "tokenid": "other"}])
            if args[:2] == ("pvesh", "delete"):
                self.active = [task for task in self.active if not args[2].endswith(task["upid"])]
                removed.append(args[2].rpartition("/")[2])
            return subprocess.CompletedProcess(args, 0, text)

        self.names, self.active, self.stored = {}, [], {"type": "pbs", "datastore": e2e.PBS_DATASTORE}
        return self.bench(command=command), removed

    def test_everything_goes_in_order_and_only_our_tasks_are_stopped(self):
        bench, removed = self.proxmox(storage=True, token=True, user=True, role=True)
        self.names = {"994": "pbo-e2e-pbs", "995": "pbo-e2e-install"}
        bench.state.set("guests", {"994": {"kind": "ct", "name": "pbo-e2e-pbs"}, "995": {"kind": "ct", "name": "pbo-e2e-install"}})
        bench.state.set("access", ["role", "user", "token", "storage"])
        self.active = [{"upid": "UPID:ours", "user": f"{e2e.PVE_USER}!pbo"}, {"upid": "UPID:theirs", "user": "root@pam"}]
        with mock.patch.multiple(bench, mounted=lambda: None):
            self.assertEqual(bench.cleanup(), [])
        self.assertEqual(removed, ["pbo-e2e-install", "UPID:ours", "storage", "token", "user", "role", "pbo-e2e-pbs"])
        self.assertEqual(e2e.State(self.folder / "state.json").leftovers(), [])
        # Neither the PBO under test nor its disk was used: they are not touched.
        self.assertEqual(bench.api.calls, [])

    def test_storages_of_others_are_compared_whatever_the_order_of_their_lists(self):
        local = {"storage": "local", "type": "dir", "content": "iso,backup,vztmpl", "nodes": "a,b", "digest": "1"}
        found = []

        def others(**change):
            answer = json.dumps([local | change])
            bench = self.bench(command=lambda *args: subprocess.CompletedProcess(args, 0, answer))
            with mock.patch.object(Path, "read_text", return_value="user:root@pam:1:0:::\n"):
                found.append(e2e.Scenarios.others(bench)["storages"])
            return found[-1]

        same = others()
        self.assertEqual(others(content="vztmpl,iso,backup", nodes="b,a", digest="2"), same)
        self.assertNotEqual(others(content="iso,backup"), same)
        self.assertNotEqual(others(disable=1), same)

    def test_the_list_pbs_adds_to_a_container_is_not_a_difference(self):
        (self.folder / "etc").mkdir()
        before = e2e.tree(self.folder)
        (self.folder / ".pxarexclude-cli").write_text("/tmp/?*\n")
        self.assertEqual(e2e.tree(self.folder), before)
        (self.folder / "etc" / ".pxarexclude-cli").write_text("elsewhere, it is a file like another\n")
        self.assertNotEqual(e2e.tree(self.folder), before)

    def test_a_name_already_there_is_never_taken_nor_removed(self):
        for what in e2e.ACCESS:
            bench, removed = self.proxmox(**dict.fromkeys(e2e.ACCESS, True))
            with self.subTest(what):
                with self.assertRaisesRegex(RuntimeError, "already exists"):
                    bench.add_access(what, "pveum", "create")
                with self.assertRaisesRegex(RuntimeError, "left alone"):
                    bench.remove_access(what)
                self.assertEqual((bench.state["access"], removed, bench.pbs_steps()), ([], [], []))

    def test_written_down_before_it_is_created(self):
        seen = []

        def command(*args):
            if args[0] == "create":
                seen.append(json.loads((self.folder / "state.json").read_text())["access"])
                raise RuntimeError("cut")
            return subprocess.CompletedProcess(args, 0, "[]")

        bench = self.bench(command=command)
        with self.assertRaisesRegex(RuntimeError, "cut"):
            bench.add_access("role", "create")
        self.assertEqual((seen, bench.state["access"], bench.state.leftovers()), ([["role"]], ["role"], ["access"]))
        bench.remove_access("role")  # it was never created: only forgotten
        self.assertEqual(bench.state["access"], [])

    def test_a_storage_that_became_another_one_stays_and_the_report_says_it(self):
        bench, removed = self.proxmox(storage=True)
        bench.state.set("access", ["storage"])
        self.stored["datastore"] = "customers"
        with mock.patch.multiple(bench, mounted=lambda: None):
            problems = bench.cleanup()
        self.assertEqual((len(problems), removed, bench.state["access"]), (1, [], ["storage"]))
        self.assertIn("left alone", problems[0])

    def test_the_documented_privileges(self):
        text = (SOURCE.parents[2] / "docs" / "PERMISSIONS.md").read_text(encoding="utf-8")
        found = e2e.documented_privileges(text)
        self.assertEqual(len(found.split(",")), 9)
        with self.assertRaises(e2e.CheckFailed):  # two lists that differ: which one is right?
            e2e.documented_privileges(text.replace(f'role add PBO --privs "{found}"', 'role add PBO --privs "Sys.Audit"'))

    def test_one_chunk_is_damaged(self):
        store, backup = self.folder / "store", "ct/990/2026-01-02T03:04:05Z".replace(":", "-")
        digests = [hashlib.sha256(bytes([number])).digest() for number in range(3)]
        for number, digest in enumerate(digests):
            path = store / ".chunks" / digest.hex()[:4] / digest.hex()
            path.parent.mkdir(parents=True)
            path.write_bytes(bytes([number]) * (100 + number))
        (store / backup).mkdir(parents=True)
        (store / backup / "root.pxar.didx").write_bytes(bytes(4096) + b"".join(bytes(8) + digest for digest in digests))
        (store / backup / "catalog.pcat1.didx").write_bytes(bytes(4096))
        done = subprocess.run([sys.executable, "-I", "-c", e2e.DAMAGE, str(store), backup], check=True, capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), digests[2].hex())
        contents = [(store / ".chunks" / digest.hex()[:4] / digest.hex()).read_bytes() for digest in digests]
        self.assertEqual(contents[:2], [bytes([0]) * 100, bytes([1]) * 101])
        self.assertEqual((len(contents[2]), contents[2].count(253)), (102, 16))

    def test_a_secret_made_on_the_way_is_hidden(self):
        made = self.bench().new_secret()
        self.console.say(f"--password {made}")
        self.assertNotIn(made, self.out.getvalue())
        self.assertNotIn(made, repr(e2e.NewPbs(994, "192.0.2.7", "ab", made, "e2e@pbs!pve", made)))

    def test_a_pbs_mode_that_cannot_be_built_is_not_tried_twice(self):
        bench, tries = self.bench(), []

        def small():
            tries.append(1)
            raise e2e.Skip("not enough memory")

        with mock.patch.multiple(bench, _build_pbs_mode=small, others=dict), mock.patch.object(e2e, "journals", return_value=[]):
            results = e2e.play(bench, [26, 27])
        self.assertEqual([(item.status, item.reason) for item in results], [("SKIP", "not enough memory")] * 2)
        self.assertEqual(len(tries), 1)


class NewInstallation(Case):
    """Scenario 24: what decides whether a new PBO can be installed here."""

    def room(self, memory, free, templates, arch="amd64", use=lambda bench: bench._need_room()):
        def command(*args):
            if args == ("dpkg", "--print-architecture"):
                return subprocess.CompletedProcess(args, 0, f"{arch}\n")
            rows = {"--storage": f"head\nlocal-lvm lvmthin active 1 1 {free * 1024**2} 0%", "--content": "head\nlocal dir active 1 1 1 0%"}
            text = "head\n" + "\n".join(f"local:vztmpl/{name} tzst vztmpl 100" for name in templates) if args[1] == "list" else rows[args[2]]
            return subprocess.CompletedProcess(args, 0, text)

        meminfo = self.folder / "meminfo"
        meminfo.write_text(f"MemTotal: 1 kB\nMemAvailable:   {memory * 1024} kB\n")
        bench = self.bench(command=command)
        bench.env["STORAGE"] = "local-lvm"
        with mock.patch.object(e2e, "MEMINFO", meminfo):
            return use(bench)

    def test_the_newest_debian_13_is_used(self):
        names = ["alpine-3.22.tar.xz", "debian-13-standard_13.1-1_amd64.tar.zst", "debian-13-standard_13.1-2_amd64.tar.zst"]
        self.assertEqual(self.room(4096, 20, names), f"local:vztmpl/{names[2]}")

    def test_versions_are_compared_as_versions(self):
        for older, newer in (("13.9-1", "13.10-1"), ("13.10-2", "13.10-10")):
            names = [f"debian-13-standard_{version}_amd64.tar.zst" for version in (newer, older)]
            with self.subTest(newer):
                self.assertEqual(self.room(4096, 20, names), f"local:vztmpl/{names[0]}")

    def test_only_the_architecture_of_the_host_counts(self):
        """Bench 24: an arm64 container cannot start on an amd64 host."""
        amd, arm = "debian-13-standard_13.1-2_amd64.tar.zst", "debian-13-standard_13.6-1_arm64.tar.zst"
        for use in (lambda bench: bench._need_room(), lambda bench: bench.template()):
            for names in ([amd, arm], [arm, amd]):
                self.assertEqual(self.room(4096, 20, names, use=use), f"local:vztmpl/{amd}")
                self.assertEqual(self.room(4096, 20, names, "arm64", use), f"local:vztmpl/{arm}")
            with self.assertRaises(e2e.Skip) as skipped:
                self.room(4096, 20, [arm], use=use)
            command = "pveam update; pveam download local $(pveam available --section system | awk '/debian-13-standard_.*_amd64[.]/ {print $2}' | sort -V | tail -n1)"
            self.assertIn(command, str(skipped.exception))
            self.assertLess(len(str(skipped.exception)), e2e.REPORT_WIDTH - 20)  # whole in the report

    def test_a_host_too_small_is_a_skip_with_its_reason(self):
        debian = ["debian-13-standard_13.1-2_amd64.tar.zst"]
        for reason, values in (("memory: 1000 MiB", (1000, 20, debian)), ("room on local-lvm: 4 GiB", (4096, 4, debian)), ("no template of Debian 13 for amd64", (4096, 20, ["alpine-3.22-default_20250617_amd64.tar.xz"]))):
            with self.subTest(reason), self.assertRaisesRegex(e2e.Skip, reason):
                self.room(*values)

    def test_the_pbs_mode_needs_room_for_both_containers(self):
        debian = ["debian-13-standard_13.1-2_amd64.tar.zst"]
        for memory, free, reason in ((3000, 40, "memory: 3000 MiB available, 3328 needed"), (4096, 20, "room on local-lvm: 20 GiB free, 23 needed")):
            with self.subTest(reason), self.assertRaisesRegex(e2e.Skip, reason):
                self.room(memory, free, debian, use=lambda bench: bench._build_pbs_mode())


class FakeReleases(Case):
    """Scenario 25: the releases are made by the real script, from a small PBO."""

    def make(self, tag, kind):
        code, served = self.folder / "pbo", self.folder / "served"
        for path, text in {"apps/api/app/main.py": "app = 1\n", "VERSION": "v0.0.1\n", ".venv/bin/python": "x", "apps/api/__pycache__/a.pyc": "x"}.items():
            (code / path).parent.mkdir(parents=True, exist_ok=True)
            (code / path).write_text(text)
        script = e2e.MAKE_RELEASE.replace('"/opt/pbo"', repr(str(code)))
        self.assertIn(repr(str(code)), script)
        subprocess.run([sys.executable, "-I", "-c", script, str(served), tag, kind, "0022_app_updates"], check=True)
        release = json.loads((served / "releases").read_text())[0]
        folder = served / "download" / tag
        archive = folder / f"pbo-{tag[1:]}.tar.gz"
        sums = Path(f"{archive}.sha256")
        with tarfile.open(archive) as opened:
            opened.extractall(folder, filter="data")
        found = sums.read_text().split() if sums.exists() else None
        return release, folder / f"pbo-{tag[1:]}", hashlib.sha256(archive.read_bytes()).hexdigest(), found

    def test_a_good_release(self):
        release, code, total, found = self.make("v0.0.2", "good")
        self.assertEqual((release["tag_name"], release["prerelease"], release["draft"]), ("v0.0.2", False, False))
        self.assertEqual(found, [total, "pbo-0.0.2.tar.gz"])
        self.assertEqual([path.relative_to(code).as_posix() for path in code.rglob("*") if path.is_file()], ["apps/api/app/main.py"])

    def test_the_broken_one_loses_data_then_does_not_start(self):
        _, code, total, found = self.make("v0.0.3", "broken")
        self.assertEqual(found[0], total)  # refused by its start only
        with self.assertRaisesRegex(RuntimeError, "this release is broken"):
            exec(compile((code / "apps/api/app/main.py").read_text(), "main", "exec"), {})
        migration = (code / "apps/api/app/db/migrations/versions/9999_e2e_broken.py").read_text()
        compile(migration, "migration", "exec")
        self.assertIn("down_revision = '0022_app_updates'", migration)
        self.assertIn("DELETE FROM app_settings", migration)

    def test_a_wrong_checksum_and_none(self):
        _, _, total, found = self.make("v0.0.4", "wrong-sum")
        self.assertRegex(found[0], "^[0-9a-f]{64}$")
        self.assertNotEqual(found[0], total)
        self.assertIsNone(self.make("v0.0.5", "no-sum")[3])


class Report(Case):
    def results(self, status, count=27):
        return [e2e.Result(number, "A title " * 5, status, 61, "a reason", "e" * 500, "o\n@@USB plug b" * 90, [f"line {i} " + "x" * 400 for i in range(10)]) for number in range(1, count + 1)]

    def test_never_more_than_forty_lines(self):
        for failed in range(17):
            results = [*self.results("FAIL", failed), *self.results("PASS", 16 - failed)]
            lines = e2e.build_report(["head", "commit"], results, ["tail"])
            with self.subTest(failed=failed):
                self.assertLessEqual(len(lines), 40)
                self.assertTrue(all(len(line) <= e2e.REPORT_WIDTH and "\n" not in line for line in lines))
                self.assertEqual(lines[-1], "tail")
                self.assertEqual(sum(line.startswith("FAIL") and "expected" in line for line in lines), failed)

    def test_one_failure_shows_everything(self):
        lines = e2e.build_report(["head"], self.results("FAIL", 1), ["tail"])
        self.assertEqual(len([line for line in lines if "line " in line]), 10)
        self.assertTrue(any("expected:" in line for line in lines) and any("observed:" in line for line in lines))

    def test_a_skip_is_never_a_pass(self):
        lines = e2e.build_report([], self.results("SKIP", 3), [])
        self.assertTrue(all(line.startswith("SKIP") and line.endswith("a reason") for line in lines))
        self.assertNotIn("PASS", "\n".join(lines))

    def test_the_lines_that_help(self):
        lines = [f"quiet {number}" for number in range(50)]
        lines[3] = "ERROR: the reason"
        chosen = e2e.useful_lines(lines)
        self.assertEqual((len(chosen), chosen[0], chosen[-1]), (10, "ERROR: the reason", "quiet 49"))
        self.assertEqual(e2e.useful_lines([]), [])

    def session(self, *statuses, stop=False, problems=()):
        def method(status):
            def play(bench):
                if stop:
                    bench.stop.set()
                if status == "FAIL":
                    raise e2e.CheckFailed("a", "b")
                if status == "SKIP":
                    raise e2e.Skip("why")

            return play

        shutil.rmtree(self.folder / "dump", ignore_errors=True)
        bench = self.bench()
        bench.sha = "a" * 40
        log = self.folder / "bench.log"
        log.write_text("x")
        table = {number: ("t", method(status)) for number, status in enumerate(statuses, 1)}
        with (
            mock.patch.object(e2e, "SCENARIOS", table), mock.patch.object(e2e, "WORK", self.folder), mock.patch.object(e2e, "journals", return_value=[]),
            mock.patch.multiple(bench, guard=lambda: None, cleanup=lambda keep=False: list(problems)),
        ):  # fmt: skip
            code = e2e.session(bench, list(table), False, log)
        return code, self.out.getvalue().rpartition(e2e.REPORT_MARK)[2].strip().splitlines()

    def test_the_exit_code(self):
        self.assertEqual(self.session("PASS", "PASS")[0], 0)
        code, lines = self.session("PASS", "SKIP")
        self.assertEqual(code, 0)
        self.assertIn("1 passed, 0 failed, 1 skipped", lines[0])
        self.assertIn("a" * 40, lines[1])
        self.assertEqual(self.session("PASS", "FAIL")[0], 1)
        self.assertEqual(self.session("PASS", problems=["machine 990: busy"])[0], 1)
        self.assertEqual(self.session("PASS", "PASS", stop=True)[0], 2)


class Secrets(Case):
    SAMPLES = (
        PASSWORD, json.dumps(PASSWORD), "p%40ss+%22w%2Brd%2F%C3%A9", "p%40ss%20%22w%2Brd/%C3%A9", "https://10.0.0.7/api", "from 10.0.0.7:443", "user operator failed",
        "Cookie: pbo_session=eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl", '"token": "abcdef123456"', "PBSAPIToken=pbo@pbs!pbo:11111111-2222-3333-4444-555555555555",
        "PVEAPIToken=pbo@pve!pbo=11111111-2222-3333-4444-555555555555", "-".join(["ABCDE"] * 8),
    )  # fmt: skip
    HIDDEN = (PASSWORD, "w+rd", "w%2Brd", "10.0.0.7", "operator", "eyJ", "abcdef123456", "ABCDE-ABCDE")

    def check_hidden(self, text):
        for secret in self.HIDDEN:
            self.assertNotIn(secret, text)

    def test_the_output(self):
        for sample in self.SAMPLES:
            self.console.say(sample)
        self.check_hidden(self.out.getvalue())
        self.check_hidden("\n".join(self.console.recent))
        self.assertEqual(self.console.redact("the cooperator reads pbo-e2e-operator-x"), "the cooperator reads pbo-e2e-operator-x")

    def test_the_archive(self):
        bench = self.bench()
        bench.state.add("runs", 7)
        dirty = " ".join(self.SAMPLES)
        bench.api.answers |= {path: {"message": dirty} for path in ("/system/about", "/agents/updates", "/external-backups/runs/7", "/external-backups/runs/7/log")}
        log = self.folder / "log"
        log.write_text(dirty, encoding="utf-8")
        with mock.patch.object(e2e, "journals", return_value=[("pbo", dirty), ("pbo-agent", dirty)]):
            e2e.write_archive(bench, self.folder / "a.tar.gz", [e2e.Result(1, "t", "FAIL", observed=dirty)], 0, log)
        with tarfile.open(self.folder / "a.tar.gz") as archive:
            names = archive.getnames()
            for name in names:
                self.check_hidden(archive.extractfile(name).read().decode())
        self.assertLessEqual({"results.json", "bench.log", "pbo.journal", "pbo-agent.journal", "disk.json", "runs/7.json", "runs/7.log.json"}, set(names))
        if os.name == "posix":
            self.assertEqual((self.folder / "a.tar.gz").stat().st_mode & 0o777, 0o600)


@unittest.skipUnless(shutil.which("openssl"), "openssl makes the certificate")
class Tls(Case):
    def serve(self):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "key.pem", "-out", "cert.pem", "-days", "2", "-subj", "/CN=pbo"],
            cwd=self.folder, check=True, capture_output=True, env=os.environ | {"MSYS_NO_PATHCONV": "1"},
        )  # fmt: skip
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.folder / "cert.pem", self.folder / "key.pem")
        received: list[bytes] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.send_header("Set-Cookie", "pbo_session=abc; HttpOnly")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def do_GET(self):
                received.append((self.headers["Cookie"] or "").encode())
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"[]")

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.handle_error = lambda *_: None
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        der = ssl.PEM_cert_to_DER_cert((self.folder / "cert.pem").read_text())
        return f"https://127.0.0.1:{server.server_port}", hashlib.sha256(der).hexdigest(), received

    def test_nothing_is_sent_to_another_certificate(self):
        url, fingerprint, received = self.serve()
        with self.assertRaisesRegex(e2e.Refused, "certificate"):
            e2e.Api(url, "0" * 64, "operator", PASSWORD).get("/disks")
        self.assertEqual(received, [])
        pretty = ":".join(fingerprint[i : i + 2] for i in range(0, 64, 2)).upper()
        self.assertEqual(e2e.Api(url, pretty, "operator", PASSWORD).get("/disks"), [])
        self.assertEqual(received[-1], b"pbo_session=abc")


if __name__ == "__main__":
    unittest.main()
