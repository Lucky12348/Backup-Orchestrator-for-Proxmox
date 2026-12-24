"""B61: the host may boot before the PBO container. The report tries again for
about two minutes, then says so in one line (no traceback)."""
import unittest
from unittest.mock import patch

import httpx

from agent import main as agent_main
from agent.main import REPORT_RETRY_DELAYS, AgentSettings, post_json

REFUSED = httpx.ConnectError("[Errno 111] Connection refused")


def http_client(*answers):
    """httpx.Client answering in order: an exception, or a status code."""
    pending = list(answers)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        answer = pending.pop(0) if len(pending) > 1 else pending[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    real = httpx.Client
    return calls, patch("agent.main.httpx.Client", side_effect=lambda **_: real(transport=httpx.MockTransport(handler)))


class ReportRetryTests(unittest.TestCase):
    def setUp(self):
        self.settings = AgentSettings(hostname="pve", api_base_url="https://pbo/api/v1")
        patcher = patch("agent.main.time.sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_sent_as_soon_as_pbo_answers(self):
        calls, client = http_client(REFUSED, 502, 200)
        with client:
            post_json(self.settings, "/agent/heartbeat", {}, retry=True)
        self.assertEqual(len(calls), 3)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], list(REPORT_RETRY_DELAYS[:2]))

    def test_limited_number_of_tries(self):
        calls, client = http_client(REFUSED)
        with client, self.assertRaises(httpx.ConnectError):
            post_json(self.settings, "/agent/heartbeat", {}, retry=True)
        self.assertEqual(len(calls), len(REPORT_RETRY_DELAYS) + 1)
        self.assertLessEqual(sum(REPORT_RETRY_DELAYS), 120)

    def test_a_refusal_is_not_tried_again(self):
        calls, client = http_client(401)
        with client, self.assertRaises(httpx.HTTPStatusError):
            post_json(self.settings, "/agent/heartbeat", {}, retry=True)
        self.assertEqual(len(calls), 1)

    def test_no_retry_unless_asked(self):
        """/disk/rescan answers the app at once: it never waits for two minutes."""
        calls, client = http_client(REFUSED)
        with client, self.assertRaises(httpx.ConnectError):
            post_json(self.settings, "/agent/disks/report", {})
        self.assertEqual(len(calls), 1)

    def test_command_ends_with_one_line_and_no_traceback(self):
        _, client = http_client(REFUSED)
        with client, patch("sys.argv", ["agent", "sync-state"]), self.assertLogs("agent", "ERROR") as logs:
            with self.assertRaises(SystemExit) as stopped:
                agent_main.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(len(logs.records), 1)
        self.assertIsNone(logs.records[0].exc_info)
        self.assertIn("Connection refused", logs.output[0])


if __name__ == "__main__":
    unittest.main()
