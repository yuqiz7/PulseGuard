# AI-generated: Claude (Anthropic)
"""Unit tests for the health agent client.

The service is replaced by the in-memory test double in fake_service.py, so these tests need
neither a running service nor a network. Run from the repository root:

    python3 -m unittest discover -s client/tests -v
"""

import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

CLIENT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLIENT_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import health_agent  # noqa: E402  pylint: disable=wrong-import-position
from fake_service import FakeServiceServer  # noqa: E402  pylint: disable=wrong-import-position

SAMPLES = CLIENT_DIR / "samples"
WEB_01 = "file:%s" % (SAMPLES / "web-01.csv")
WEB_02 = "file:%s" % (SAMPLES / "web-02.csv")


def unused_url():
    """A local URL on which nothing is listening."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return "http://127.0.0.1:%d" % probe.getsockname()[1]


FAR_FUTURE = "2100-01-01T00:00:00Z"


class AgentTestCase(unittest.TestCase):
    """Shared fixture: a fresh test double of the service and an empty state directory."""

    def setUp(self):
        self.server = FakeServiceServer().start()
        self.addCleanup(self.server.stop)
        self.fake = self.server.fake
        self.url = self.server.base_url
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_dir = folder.name

    def cli(self, *argv, url=None, state_dir=None):
        """Runs one agent command in-process; returns (exit code, printed text)."""
        out = io.StringIO()
        full = list(argv) + ["--base-url", url or self.url,
                             "--state-dir", state_dir or self.state_dir]
        if argv[0] in ("timeline", "summary") and "--to" not in argv:
            # run_agent sends readings faster than one per millisecond, so the last ones are
            # stamped slightly ahead of the clock. A fixed end keeps them inside the range.
            full += ["--to", FAR_FUTURE]
        return health_agent.main(full, out=out), out.getvalue()

    def run_agent(self, server, source, *extra, **kwargs):
        return self.cli("run", "--server", server, "--source", source, "--interval", "0",
                        *extra, **kwargs)

    def client_id(self, server):
        return health_agent.AgentState.load(self.state_dir, server).client_id

    def registrations(self):
        return [request for request in self.fake.requests
                if request[1] == "POST" and request[2] == "/metrics"]


class HelperTests(unittest.TestCase):
    """Formatting and parsing helpers."""

    def test_parse_duration_accepts_each_unit(self):
        self.assertEqual(health_agent.parse_duration("30s").total_seconds(), 30)
        self.assertEqual(health_agent.parse_duration("15m").total_seconds(), 900)
        self.assertEqual(health_agent.parse_duration("24h").total_seconds(), 86400)
        self.assertEqual(health_agent.parse_duration("7d").days, 7)
        self.assertEqual(health_agent.parse_duration("1s").total_seconds(), 1)

    def test_parse_duration_rejects_zero_missing_unit_and_unknown_unit(self):
        for text in ("0h", "10", "h", "10w", "-5m", "", "1.5h"):
            with self.subTest(text=text):
                with self.assertRaises(health_agent.UsageError):
                    health_agent.parse_duration(text)

    def test_parse_params(self):
        self.assertEqual(health_agent.parse_params(None), {})
        self.assertEqual(health_agent.parse_params(["zThreshold=2.5", "windowSize=20"]),
                         {"zThreshold": 2.5, "windowSize": 20.0})
        self.assertEqual(health_agent.parse_params(["lowerBound=-3"]), {"lowerBound": -3.0})

    def test_parse_params_rejects_malformed_pairs(self):
        for pair in ("zThreshold", "=3", "zThreshold=abc", "zThreshold="):
            with self.subTest(pair=pair):
                with self.assertRaises(health_agent.UsageError):
                    health_agent.parse_params([pair])

    def test_format_number(self):
        self.assertEqual(health_agent.format_number(None), "-")
        self.assertEqual(health_agent.format_number(97.0), "97")
        self.assertEqual(health_agent.format_number(17.649), "17.65")
        self.assertEqual(health_agent.format_number(-0.5), "-0.5")
        self.assertEqual(health_agent.format_number(0.0), "0")

    def test_format_range_handles_missing_bounds(self):
        largest = 1.7976931348623157e308
        self.assertEqual(health_agent.format_range(20.0, 44.25), "20..44.25")
        self.assertEqual(health_agent.format_range(-largest, 35.0), "<= 35")
        self.assertEqual(health_agent.format_range(10.0, largest), ">= 10")
        self.assertEqual(health_agent.format_range(-largest, largest), "any")

    def test_safe_name(self):
        self.assertEqual(health_agent.safe_name("web 01/eu"), "web-01-eu")
        self.assertEqual(health_agent.safe_name("  "), "server")
        self.assertEqual(len(health_agent.safe_name("x" * 41)), 40)
        self.assertEqual(health_agent.safe_name("x" * 40), "x" * 40)

    def test_instance_name_keeps_plain_names_and_separates_altered_ones(self):
        self.assertEqual(health_agent.instance_name("web-01"), "web-01")
        self.assertEqual(health_agent.instance_name(" web-01 "), "web-01")
        spaced = health_agent.instance_name("web 01")
        slashed = health_agent.instance_name("web/01")
        self.assertRegex(spaced, r"^web-01-[0-9a-f]{8}$")
        self.assertRegex(slashed, r"^web-01-[0-9a-f]{8}$")
        self.assertNotEqual(spaced, slashed)
        self.assertEqual(spaced, health_agent.instance_name("web 01"))
        self.assertEqual(len(health_agent.instance_name("x" * 41)), 40)
        self.assertRegex(health_agent.instance_name("../../etc"), r"^[A-Za-z0-9._-]+$")

    def test_format_instant_always_has_milliseconds(self):
        moment = datetime(2026, 12, 1, 10, 0, 0, 250000, tzinfo=timezone.utc)
        self.assertEqual(health_agent.format_instant(moment), "2026-12-01T10:00:00.250Z")
        self.assertEqual(health_agent.format_instant(moment.replace(microsecond=0)),
                         "2026-12-01T10:00:00.000Z")

    def test_cpu_percent_from_counters(self):
        compute = health_agent.cpu_percent_from_counters
        self.assertEqual(compute((100, 1000), (100, 1100)), 100.0)
        self.assertEqual(compute((100, 1000), (200, 1100)), 0.0)
        self.assertEqual(compute((100, 1000), (150, 1100)), 50.0)
        self.assertEqual(compute((100, 1000), (100, 1000)), 0.0)
        self.assertEqual(compute((100, 1000), (300, 1100)), 0.0)


class SourceTests(unittest.TestCase):
    """Reading sources: recorded files and system probes."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, text, name="readings.csv"):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_file_source_replays_rows_in_order_then_ends(self):
        source = health_agent.FileSource(self.write("cpu_percent,latency_ms\n10,200\n\n20,210\n"))
        self.assertEqual(source.names, ["cpu_percent", "latency_ms"])
        self.assertEqual(source.read(), {"cpu_percent": 10.0, "latency_ms": 200.0})
        self.assertEqual(source.read(), {"cpu_percent": 20.0, "latency_ms": 210.0})
        self.assertIsNone(source.read())
        self.assertIsNone(source.read())

    def test_file_source_rejects_bad_files(self):
        bad_files = {
            "header only": "cpu_percent\n",
            "empty": "",
            "not a number": "cpu_percent\n10\nhigh\n",
            "too few columns": "cpu_percent,mem_percent\n10\n",
            "too many columns": "cpu_percent\n10,20\n",
            "duplicate names": "cpu_percent,cpu_percent\n1,2\n",
            "blank name": "cpu_percent,\n1,2\n",
        }
        for label, text in bad_files.items():
            with self.subTest(label=label):
                with self.assertRaises(health_agent.UsageError):
                    health_agent.FileSource(self.write(text))

    def test_file_source_reports_the_bad_row_number(self):
        with self.assertRaises(health_agent.UsageError) as caught:
            health_agent.FileSource(self.write("cpu_percent\n10\nhigh\n"))
        self.assertIn("row 3", str(caught.exception))

    def test_file_source_missing_file(self):
        with self.assertRaises(health_agent.UsageError):
            health_agent.FileSource(self.folder / "missing.csv")

    def test_make_source(self):
        path = self.write("cpu_percent\n1\n")
        self.assertIsInstance(health_agent.make_source("file:%s" % path),
                              health_agent.FileSource)
        for spec in ("file:", "simulated", ""):
            with self.subTest(spec=spec):
                with self.assertRaises(health_agent.UsageError):
                    health_agent.make_source(spec)

    def test_linux_probe_reads_proc_files(self):
        proc = self.folder / "proc"
        proc.mkdir()
        (proc / "stat").write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 1 1 1\n")
        (proc / "meminfo").write_text(
            "MemTotal:       8000000 kB\nMemFree:  100 kB\nMemAvailable:   2000000 kB\n")
        probe = health_agent.LinuxProbe(proc)
        # 200 more ticks in total, of which 50 idle and 50 iowait: half of the time busy.
        (proc / "stat").write_text("cpu  150 0 150 750 150 0 0 0 0 0\n")
        reading = probe.read()
        self.assertAlmostEqual(reading["cpu_percent"], 50.0)
        self.assertAlmostEqual(reading["mem_percent"], 75.0)

    def test_mem_percent_from_vm_stat(self):
        output = ("Mach Virtual Memory Statistics: (page size of 4096 bytes)\n"
                  "Pages free:                               1000.\n"
                  "Pages active:                             5000.\n"
                  "Pages inactive:                           2000.\n"
                  "Pages speculative:                        1000.\n")
        total = 16000 * 4096
        self.assertAlmostEqual(health_agent.mem_percent_from_vm_stat(output, total), 75.0)

    def test_system_source_reports_unsupported_systems(self):
        with self.assertRaises(health_agent.UsageError) as caught:
            health_agent.SystemSource(system="Plan9")
        self.assertIn("file:", str(caught.exception))


class StateTests(unittest.TestCase):
    """The agent's local identity and metric IDs."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_dir = folder.name

    def test_first_run_generates_an_id_and_later_runs_reuse_it(self):
        self.assertIsNone(health_agent.AgentState.load(self.state_dir, "web-01"))
        first = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        self.assertRegex(first.client_id, r"^health-agent-web-01-[0-9a-f]{6}$")
        again = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        self.assertEqual(again.client_id, first.client_id)

    def test_each_server_name_gets_its_own_id(self):
        one = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        two = health_agent.AgentState.load_or_create(self.state_dir, "web-02")
        self.assertNotEqual(one.client_id, two.client_id)
        self.assertNotEqual(one.path, two.path)

    def test_server_names_that_differ_only_in_unsupported_characters_stay_apart(self):
        one = health_agent.AgentState.load_or_create(self.state_dir, "web 01")
        two = health_agent.AgentState.load_or_create(self.state_dir, "web/01")
        self.assertNotEqual(one.path, two.path)
        self.assertNotEqual(one.client_id, two.client_id)
        self.assertEqual(one.path.parent, Path(self.state_dir))
        again = health_agent.AgentState.load_or_create(self.state_dir, "web 01")
        self.assertEqual(again.client_id, one.client_id)

    def test_two_installations_with_the_same_server_name_get_different_ids(self):
        with tempfile.TemporaryDirectory() as other_dir:
            one = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
            two = health_agent.AgentState.load_or_create(other_dir, "web-01")
            self.assertNotEqual(one.client_id, two.client_id)

    def test_explicit_client_id(self):
        state = health_agent.AgentState.load_or_create(self.state_dir, "web-01", " ops-7 ")
        self.assertEqual(state.client_id, "ops-7")
        same = health_agent.AgentState.load_or_create(self.state_dir, "web-01", "ops-7")
        self.assertEqual(same.client_id, "ops-7")
        with self.assertRaises(health_agent.UsageError):
            health_agent.AgentState.load_or_create(self.state_dir, "web-01", "ops-8")

    def test_client_id_length_limits(self):
        longest = "c" * health_agent.MAX_CLIENT_ID_LENGTH
        state = health_agent.AgentState.load_or_create(self.state_dir, "a", longest)
        self.assertEqual(state.client_id, longest)
        for bad in ("", "   ", longest + "c"):
            with self.subTest(length=len(bad)):
                with self.assertRaises(health_agent.UsageError):
                    health_agent.AgentState.load_or_create(self.state_dir, "b", bad)

    def test_metric_ids_are_kept_per_service(self):
        state = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        state.remember("http://one", "cpu_percent", 5)
        state.remember("http://two", "cpu_percent", 9)
        loaded = health_agent.AgentState.load(self.state_dir, "web-01")
        self.assertEqual(loaded.metrics("http://one"), {"cpu_percent": 5})
        self.assertEqual(loaded.metrics("http://two"), {"cpu_percent": 9})
        loaded.forget("http://one", "cpu_percent")
        self.assertEqual(health_agent.AgentState.load(self.state_dir, "web-01")
                         .metrics("http://one"), {})

    def test_damaged_state_file_is_reported(self):
        health_agent.AgentState.file_for(self.state_dir, "web-01").write_text("{not json")
        with self.assertRaises(health_agent.UsageError):
            health_agent.AgentState.load(self.state_dir, "web-01")


class ApiTests(AgentTestCase):
    """PulseGuardApi: one test per operation, plus the error mapping."""

    def setUp(self):
        super().setUp()
        self.api = health_agent.PulseGuardApi(self.url + "/", "client-a")

    def points(self, *values):
        return [{"timestamp": "2026-12-01T10:%02d:00.000Z" % minute, "value": value}
                for minute, value in enumerate(values)]

    def test_register_metric_sends_the_client_id_and_returns_the_metric(self):
        metric = self.api.register_metric("cpu_percent", "%", "ZSCORE", {"zThreshold": 2.5}, 5)
        self.assertEqual(metric["name"], "cpu_percent")
        self.assertEqual(metric["params"], {"windowSize": 30.0, "zThreshold": 2.5})
        self.assertEqual(metric["warmUpSamples"], 5)
        self.assertEqual(self.fake.requests[-1], ("client-a", "POST", "/metrics"))

    def test_submit_query_summary_and_rule_update(self):
        metric_id = self.api.register_metric("temp", None, "THRESHOLD",
                                             {"upperBound": 30})["metricId"]
        response = self.api.submit_points(metric_id, self.points(25, 31.5, 28))
        self.assertEqual((response["accepted"], response["anomalies"]), (3, 1))
        self.assertEqual([result["anomaly"] for result in response["results"]],
                         [False, True, False])

        start, end = "2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z"
        anomalies = self.api.query_anomalies(metric_id, start, end)
        self.assertEqual(anomalies["total"], 1)
        self.assertEqual(anomalies["anomalies"][0]["value"], 31.5)
        self.assertEqual(self.api.query_anomalies(metric_id, start, end, min_score=5)["total"], 0)

        summary = self.api.get_summary(metric_id, start, end, "hour")
        self.assertEqual(summary["overall"]["count"], 3)
        self.assertEqual(summary["overall"]["max"], 31.5)
        self.assertEqual(len(summary["buckets"]), 1)

        dry = self.api.update_rule(metric_id, "THRESHOLD", {"upperBound": 26})
        self.assertFalse(dry["applied"])
        self.assertEqual((dry["previousAnomalyCount"], dry["newAnomalyCount"]), (1, 2))
        self.assertEqual(self.api.query_anomalies(metric_id, start, end)["total"], 1)
        applied = self.api.update_rule(metric_id, "THRESHOLD", {"upperBound": 26}, dry_run=False)
        self.assertTrue(applied["applied"])
        self.assertEqual(self.api.query_anomalies(metric_id, start, end)["total"], 2)

    def test_service_errors_become_service_rejected(self):
        metric_id = self.api.register_metric("cpu_percent")["metricId"]
        other = health_agent.PulseGuardApi(self.url, "client-b")
        cases = {
            409: lambda: self.api.register_metric("cpu_percent"),
            400: lambda: self.api.register_metric("x", method="EWMA", params={"alpha": 2}),
            404: lambda: other.submit_points(metric_id, self.points(1)),
        }
        for status, call in cases.items():
            with self.subTest(status=status):
                with self.assertRaises(health_agent.ServiceRejected) as caught:
                    call()
                self.assertEqual(caught.exception.status, status)
                self.assertTrue(caught.exception.message)

    def test_no_answer_becomes_service_unreachable(self):
        api = health_agent.PulseGuardApi(unused_url(), "client-a", timeout=2)
        with self.assertRaises(health_agent.ServiceUnreachable):
            api.register_metric("cpu_percent")


class RunTests(AgentTestCase):
    """The monitoring loop."""

    def test_run_registers_submits_and_alerts(self):
        code, text = self.run_agent("web-01", WEB_01)
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertEqual(text.count("Registered "), 2)
        self.assertEqual(text.count("ANOMALY"), 1)
        self.assertIn("cpu_percent=97 ANOMALY", text)
        self.assertIn("24 readings taken, 48 values delivered", text)
        alerts = (Path(self.state_dir) / "web-01-alerts.log").read_text().splitlines()
        self.assertEqual(len(alerts), 1)
        self.assertIn("web-01 cpu_percent value=97 ", alerts[0])
        owner = self.client_id("web-01")
        metrics = [m for m in self.fake.metrics.values() if m["clientId"] == owner]
        self.assertEqual(sorted(m["name"] for m in metrics), ["cpu_percent", "mem_percent"])
        self.assertEqual([len(m["points"]) for m in metrics], [24, 24])
        self.assertEqual([m["unit"] for m in metrics], ["%", "%"])

    def test_second_run_reuses_the_registered_metrics(self):
        self.run_agent("web-01", WEB_01)
        code, text = self.run_agent("web-01", "file:%s" % (SAMPLES / "web-01-later.csv"))
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertEqual(text.count("Using metric"), 2)
        self.assertNotIn("Registered", text)
        self.assertEqual(len(self.registrations()), 2)
        self.assertEqual([len(m["points"]) for m in self.fake.metrics.values()], [29, 29])

    def test_restarted_agent_continues_after_its_last_timestamp(self):
        self.run_agent("web-01", WEB_01, "--count", "1")
        # Pretend the previous run stamped its last reading an hour ahead of the clock.
        path = health_agent.AgentState.file_for(self.state_dir, "web-01")
        data = json.loads(path.read_text(encoding="utf-8"))
        ahead = health_agent.utc_now().replace(microsecond=0) + timedelta(hours=1)
        data["services"][self.url]["lastTimestamp"] = health_agent.format_instant(ahead)
        path.write_text(json.dumps(data), encoding="utf-8")

        code, text = self.run_agent("web-01", WEB_01, "--count", "2")

        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertNotIn("REJECTED", text)
        state = health_agent.AgentState.load(self.state_dir, "web-01")
        self.assertEqual(state.last_timestamp(self.url), ahead + timedelta(milliseconds=2))
        self.assertEqual([len(m["points"]) for m in self.fake.metrics.values()], [3, 3])

    def test_unreadable_last_timestamp_is_ignored(self):
        state = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        state.services[self.url] = {"lastTimestamp": "yesterday"}
        self.assertIsNone(state.last_timestamp(self.url))
        self.assertIsNone(state.last_timestamp("http://other.example"))

    def test_count_limits_the_number_of_readings(self):
        code, text = self.run_agent("web-01", WEB_01, "--count", "5")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn("5 readings taken, 10 values delivered", text)

    def test_rule_options_are_used_for_registration(self):
        code, text = self.run_agent("web-01", WEB_01, "--method", "THRESHOLD",
                                    "--param", "upperBound=90")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn("THRESHOLD upperBound=90, warm-up 0", text)
        self.assertIn("cpu_percent=97 ANOMALY (score 7, expected <= 90)", text)

    def test_unreachable_service_at_start(self):
        code, text = self.run_agent("web-01", WEB_01, url=unused_url())
        self.assertEqual(code, health_agent.EXIT_UNREACHABLE)
        self.assertIn("Cannot reach the service", text)

    def test_usage_errors_do_not_call_the_service(self):
        for extra in (["--interval", "-1"], ["--count", "-1"], ["--param", "broken"],
                      ["--client-id", " "]):
            with self.subTest(extra=extra):
                code, _ = self.cli("run", "--server", "web-01", "--source", WEB_01, *extra)
                self.assertEqual(code, health_agent.EXIT_USAGE)
        code, _ = self.cli("run", "--server", "web-01", "--source", "file:/no/such/file.csv")
        self.assertEqual(code, health_agent.EXIT_USAGE)
        self.assertEqual(self.fake.requests, [])

    def test_readings_are_queued_during_an_outage_and_delivered_afterwards(self):
        state = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        api = health_agent.PulseGuardApi(self.url, state.client_id)
        out = io.StringIO()
        monitor = health_agent.Monitor(
            api, state, health_agent.FileSource(SAMPLES / "web-01.csv"),
            {"method": "THRESHOLD", "params": {"upperBound": 90}, "warm_up": None},
            Path(self.state_dir) / "alerts.log", out)
        monitor.register_missing()
        real_submit = api.submit_points
        outage = {"calls": 0}

        def flaky_submit(metric_id, points):
            outage["calls"] += 1
            if 3 <= outage["calls"] <= 40:
                raise health_agent.ServiceUnreachable("connection refused")
            return real_submit(metric_id, points)

        api.submit_points = flaky_submit
        while monitor.tick():
            pass
        text = out.getvalue()
        self.assertIn("queued (service unreachable, 1 waiting)", text)
        self.assertEqual(monitor.undelivered(), 0)
        self.assertEqual(monitor.sent, 48)
        self.assertEqual([len(m["points"]) for m in self.fake.metrics.values()], [24, 24])
        # The spike (reading 18) was sent late in a batch but still raised its alert.
        self.assertEqual(text.count("ALERT "), 1)

    def test_undelivered_readings_are_reported(self):
        state = health_agent.AgentState.load_or_create(self.state_dir, "web-01")
        api = health_agent.PulseGuardApi(self.url, state.client_id)
        out = io.StringIO()
        monitor = health_agent.Monitor(
            api, state, health_agent.FileSource(SAMPLES / "web-01-later.csv"),
            {"method": "ZSCORE", "params": {}, "warm_up": None},
            Path(self.state_dir) / "alerts.log", out)
        monitor.register_missing()

        def down(metric_id, points):
            raise health_agent.ServiceUnreachable("timed out")

        api.submit_points = down
        while monitor.tick():
            pass
        self.assertEqual(monitor.undelivered(), 10)
        self.assertEqual(monitor.sent, 0)

    def test_agent_registers_again_when_the_service_lost_its_metrics(self):
        self.run_agent("web-01", WEB_01, "--count", "3")
        replacement = FakeServiceServer().start()
        self.addCleanup(replacement.stop)
        # Same state, but the stored metric IDs belong to nobody on the new service.
        state = health_agent.AgentState.load(self.state_dir, "web-01")
        state.services[replacement.base_url] = state.services[self.url]
        state.save()
        code, text = self.run_agent("web-01", WEB_01, "--count", "3", url=replacement.base_url)
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertEqual(text.count("Registered "), 2)
        self.assertIn("3 readings taken, 6 values delivered", text)

    def test_name_taken_under_the_same_client_id_is_explained(self):
        self.run_agent("web-01", WEB_01, "--count", "1", "--client-id", "shared-id")
        with tempfile.TemporaryDirectory() as other_dir:
            code, text = self.run_agent("web-01", WEB_01, "--count", "1", "--client-id",
                                        "shared-id", state_dir=other_dir)
        self.assertEqual(code, health_agent.EXIT_USAGE)
        self.assertIn("already has a metric 'cpu_percent' for client ID 'shared-id'", text)

    def test_two_instances_running_at_the_same_time_are_kept_apart(self):
        results = {}

        def start(server, source):
            results[server] = self.run_agent(server, source)

        threads = [threading.Thread(target=start, args=("web-01", WEB_01)),
                   threading.Thread(target=start, args=("web-02", WEB_02))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual([results[name][0] for name in ("web-01", "web-02")], [0, 0])
        self.assertNotEqual(self.client_id("web-01"), self.client_id("web-02"))
        self.assertEqual(len(self.fake.metrics), 4)

        _, first = self.cli("timeline", "--server", "web-01", "--json")
        _, second = self.cli("timeline", "--server", "web-02", "--json")
        first, second = json.loads(first), json.loads(second)
        self.assertEqual((first["cpu_percent"]["total"], first["mem_percent"]["total"]), (1, 0))
        self.assertEqual((second["cpu_percent"]["total"], second["mem_percent"]["total"]), (0, 1))

        foreign_id = first["cpu_percent"]["metricId"]
        code, text = self.cli("timeline", "--server", "web-02", "--metric-id", str(foreign_id))
        self.assertEqual(code, health_agent.EXIT_REJECTED)
        self.assertIn("404 Not Found", text)


class CommandTests(AgentTestCase):
    """timeline, summary, tune and info."""

    def setUp(self):
        super().setUp()
        self.run_agent("web-01", WEB_01)

    def test_timeline_lists_the_anomaly(self):
        code, text = self.cli("timeline", "--server", "web-01")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertRegex(text, r"Anomalies for web-01 / cpu_percent \(metric \d+\), .*: 1\n")
        self.assertIn("value=97  score=17.65  expected=21.85..43.68  method=ZSCORE", text)
        self.assertRegex(text, r"Anomalies for web-01 / mem_percent \(metric \d+\), .*: 0\n")

    def test_timeline_filters(self):
        code, text = self.cli("timeline", "--server", "web-01", "--metric", "cpu_percent",
                              "--min-score", "50", "--json")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertEqual(json.loads(text)["cpu_percent"]["total"], 0)
        code, text = self.cli("timeline", "--server", "web-01", "--metric", "cpu_percent",
                              "--from", "2000-01-01T00:00:00Z", "--to", "2000-01-02T00:00:00Z",
                              "--json")
        self.assertEqual(json.loads(text)["cpu_percent"]["total"], 0)

    def test_timeline_limit_shows_how_many_were_left_out(self):
        self.cli("tune", "--server", "web-01", "--metric", "cpu_percent", "--method",
                 "THRESHOLD", "--param", "upperBound=35", "--apply")
        code, text = self.cli("timeline", "--server", "web-01", "--metric", "cpu_percent",
                              "--limit", "3")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn(": 8\n", text)
        self.assertEqual(text.count("value="), 3)
        self.assertIn("(5 more; raise --limit to see them)", text)

    def test_commands_need_an_earlier_run_and_a_known_metric(self):
        code, text = self.cli("timeline", "--server", "never-started")
        self.assertEqual(code, health_agent.EXIT_USAGE)
        self.assertIn("No agent state for server 'never-started'", text)
        code, text = self.cli("summary", "--server", "web-01", "--metric", "disk_percent")
        self.assertEqual(code, health_agent.EXIT_USAGE)
        self.assertIn("registered: cpu_percent, mem_percent", text)
        code, _ = self.cli("timeline", "--server", "web-01", "--since", "soon")
        self.assertEqual(code, health_agent.EXIT_USAGE)

    def test_summary(self):
        code, text = self.cli("summary", "--server", "web-01", "--metric", "cpu_percent",
                              "--bucket", "hour")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn("overall: count=24 anomalies=1 mean=35.67 stddev=13.24 min=27 max=97", text)
        self.assertRegex(text, r"\n  \d{4}-\d\d-\d\dT\d\d:00:00Z: count=")
        code, text = self.cli("summary", "--server", "web-01", "--json")
        report = json.loads(text)
        self.assertEqual(report["mem_percent"]["overall"]["anomalies"], 0)
        self.assertEqual(report["mem_percent"]["buckets"], [])

    def test_tune_dry_run_changes_nothing_and_apply_saves(self):
        base = ("tune", "--server", "web-01", "--metric", "cpu_percent", "--method",
                "THRESHOLD", "--param", "upperBound=35")
        code, text = self.cli(*base)
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn("Dry run for web-01 / cpu_percent", text)
        self.assertIn("anomalies 1 -> 8; 7 readings change", text)
        self.assertIn("Nothing was changed", text)
        _, timeline = self.cli("timeline", "--server", "web-01", "--json")
        self.assertEqual(json.loads(timeline)["cpu_percent"]["total"], 1)

        code, text = self.cli(*base, "--apply")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn("Applied rule for web-01 / cpu_percent", text)
        self.assertNotIn("Nothing was changed", text)
        _, timeline = self.cli("timeline", "--server", "web-01", "--json")
        self.assertEqual(json.loads(timeline)["cpu_percent"]["total"], 8)

    def test_tune_errors(self):
        code, text = self.cli("tune", "--server", "web-01", "--method", "EWMA")
        self.assertEqual(code, health_agent.EXIT_USAGE)
        self.assertIn("Choose one metric", text)
        code, text = self.cli("tune", "--server", "web-01", "--metric", "cpu_percent",
                              "--method", "EWMA", "--param", "alpha=2")
        self.assertEqual(code, health_agent.EXIT_REJECTED)
        self.assertIn("400 Bad Request", text)
        self.assertIn("alpha", text)

    def test_unreachable_service_is_reported_by_query_commands(self):
        state = health_agent.AgentState.load(self.state_dir, "web-01")
        dead = unused_url()
        state.services[dead] = state.services[self.url]
        state.save()
        code, text = self.cli("timeline", "--server", "web-01", url=dead)
        self.assertEqual(code, health_agent.EXIT_UNREACHABLE)
        self.assertIn("Cannot reach the service at %s" % dead, text)

    def test_info(self):
        code, text = self.cli("info", "--server", "web-01")
        self.assertEqual(code, health_agent.EXIT_OK)
        self.assertIn("Client ID: %s" % self.client_id("web-01"), text)
        self.assertIn("cpu_percent = metric", text)
        _, text = self.cli("info", "--server", "web-01", "--json")
        self.assertEqual(json.loads(text)["clientId"], self.client_id("web-01"))


if __name__ == "__main__":
    unittest.main()
