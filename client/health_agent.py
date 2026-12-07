#!/usr/bin/env python3
# AI-generated: Claude (Anthropic)
"""PulseGuard health agent: a server health monitoring client for the PulseGuard API.

One agent runs on each server. It samples the server's CPU and memory utilisation (or replays
recorded readings from a CSV file), sends every reading to a PulseGuard-compatible service and
raises a local alert whenever the service flags a reading as an anomaly. After an incident the
same program prints the anomaly timeline and summary statistics, and lets an operator try out a
different detection rule before applying it.

The agent only uses the documented HTTP API (see the repository README), so it works with any
service that implements those five operations. It needs Python 3.8+ and no third-party packages.

    python3 health_agent.py run --server web-01 --base-url https://<service>
    python3 health_agent.py timeline --server web-01
    python3 health_agent.py summary --server web-01 --bucket hour
    python3 health_agent.py tune --server web-01 --metric cpu_percent --method THRESHOLD \
        --param upperBound=90
    python3 health_agent.py info --server web-01
"""

import argparse
import csv
import hashlib
import http.client
import json
import os
import platform
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_BASE_URL = "http://localhost:8080"
ENV_BASE_URL = "PULSEGUARD_URL"
ENV_STATE_DIR = "PULSEGUARD_AGENT_HOME"
CLIENT_ID_HEADER = "X-Client-Id"
MAX_CLIENT_ID_LENGTH = 100
MAX_BATCH = 1000  # the service accepts at most 1000 points per call
UNBOUNDED = 1e300  # the service reports a missing threshold bound as +/- the largest double

EXIT_OK = 0
EXIT_REJECTED = 1
EXIT_USAGE = 2
EXIT_UNREACHABLE = 3


class UsageError(Exception):
    """The command line or local files are wrong; nothing was sent to the service."""


class ServiceRejected(Exception):
    """The service answered with an error status."""

    def __init__(self, status, reason, message):
        super().__init__("%d %s: %s" % (status, reason, message))
        self.status = status
        self.reason = reason
        self.message = message


class ServiceUnreachable(Exception):
    """No answer from the service (network error or timeout)."""


# --------------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------------

def utc_now():
    """Current time in UTC."""
    return datetime.now(timezone.utc)


def format_instant(moment):
    """Formats a time as an ISO-8601 UTC timestamp with milliseconds."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000)


def parse_duration(text):
    """Parses a look-back period such as 30s, 15m, 24h or 7d."""
    match = re.match(r"^(\d+)([smhd])$", text.strip())
    if not match or int(match.group(1)) == 0:
        raise UsageError("Invalid period '%s': use a positive number followed by s, m, h or d "
                         "(for example 15m or 24h)" % text)
    unit = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[match.group(2)]
    return timedelta(**{unit: int(match.group(1))})


def parse_params(pairs):
    """Turns ['zThreshold=2.5', ...] into {'zThreshold': 2.5, ...}."""
    params = {}
    for pair in pairs or []:
        key, separator, value = pair.partition("=")
        try:
            if not separator or not key.strip():
                raise ValueError(pair)
            params[key.strip()] = float(value)
        except ValueError:
            raise UsageError("Invalid --param '%s': use name=number, for example "
                             "zThreshold=2.5" % pair)
    return params


def format_number(value):
    """Formats a number with at most two decimals; None becomes '-'."""
    if value is None:
        return "-"
    text = "%.2f" % value
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_range(low, high):
    """Formats the range of values that would not have been flagged."""
    if low <= -UNBOUNDED and high >= UNBOUNDED:
        return "any"
    if low <= -UNBOUNDED:
        return "<= " + format_number(high)
    if high >= UNBOUNDED:
        return ">= " + format_number(low)
    return "%s..%s" % (format_number(low), format_number(high))


def safe_name(text):
    """Keeps letters, digits, dot, dash and underscore; used for file names and client IDs."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "-", text.strip())[:40]
    return cleaned or "server"


def instance_name(server):
    """The name used in a server's state file, alert log and generated client ID.

    A server name that safe_name would change gets a short hash of the original name appended,
    so that two different names (say "web 01" and "web/01") never share one identity.
    """
    exact = server.strip()
    cleaned = safe_name(exact)
    if cleaned == exact:
        return cleaned
    digest = hashlib.sha256(exact.encode("utf-8")).hexdigest()[:8]
    return "%s-%s" % (cleaned[:31], digest)


# --------------------------------------------------------------------------------------------
# The service API
# --------------------------------------------------------------------------------------------

class PulseGuardApi:
    """Calls the five PulseGuard operations over HTTP."""

    def __init__(self, base_url, client_id, timeout=10.0):
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.timeout = timeout

    def register_metric(self, name, unit=None, method="ZSCORE", params=None, warm_up=None):
        """registerMetric: POST /metrics."""
        body = {"name": name, "method": method}
        if unit:
            body["unit"] = unit
        if params:
            body["params"] = params
        if warm_up is not None:
            body["warmUpSamples"] = warm_up
        return self._call("POST", "/metrics", body=body)

    def submit_points(self, metric_id, points):
        """submitDataPoints: POST /metrics/{metricId}/datapoints."""
        return self._call("POST", "/metrics/%s/datapoints" % metric_id, body={"points": points})

    def query_anomalies(self, metric_id, start, end, min_score=None, limit=None):
        """queryAnomalies: GET /metrics/{metricId}/anomalies."""
        query = {"from": start, "to": end}
        if min_score is not None:
            query["minScore"] = min_score
        if limit is not None:
            query["limit"] = limit
        return self._call("GET", "/metrics/%s/anomalies" % metric_id, query=query)

    def get_summary(self, metric_id, start, end, bucket=None):
        """getMetricSummary: GET /metrics/{metricId}/summary."""
        query = {"from": start, "to": end}
        if bucket:
            query["bucket"] = bucket
        return self._call("GET", "/metrics/%s/summary" % metric_id, query=query)

    def update_rule(self, metric_id, method, params=None, warm_up=None, dry_run=True):
        """updateDetectionRule: PUT /metrics/{metricId}/rule."""
        body = {"method": method}
        if params:
            body["params"] = params
        if warm_up is not None:
            body["warmUpSamples"] = warm_up
        query = {"dryRun": "true" if dry_run else "false"}
        return self._call("PUT", "/metrics/%s/rule" % metric_id, query=query, body=body)

    def _call(self, verb, path, query=None, body=None):
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=verb)
        request.add_header(CLIENT_ID_HEADER, self.client_id)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise self._rejection(error)
        except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
            raise ServiceUnreachable(str(getattr(error, "reason", error)))
        except ValueError:
            raise ServiceRejected(200, "OK", "The response was not valid JSON")

    @staticmethod
    def _rejection(error):
        reason = http.client.responses.get(error.code, "Error")
        message = ""
        try:
            payload = json.loads(error.read().decode("utf-8"))
            reason = payload.get("error") or reason
            message = payload.get("message") or ""
        except (ValueError, AttributeError, OSError):
            pass
        return ServiceRejected(error.code, reason, message or "no details given")


# --------------------------------------------------------------------------------------------
# Local state: this installation's identity and the metric IDs it was given
# --------------------------------------------------------------------------------------------

class AgentState:
    """What one agent installation remembers between runs.

    The service identifies a client instance by its X-Client-Id header and has no operation to
    look up a metric by name, so each installation keeps its own client ID and the metric IDs
    returned by registerMetric in a small JSON file.
    """

    def __init__(self, path, server, client_id, services=None):
        self.path = Path(path)
        self.server = server
        self.client_id = client_id
        self.services = services or {}

    @staticmethod
    def default_dir():
        """Directory for state files: $PULSEGUARD_AGENT_HOME or ~/.pulseguard-agent."""
        return Path(os.environ.get(ENV_STATE_DIR) or Path.home() / ".pulseguard-agent")

    @classmethod
    def file_for(cls, state_dir, server):
        return Path(state_dir or cls.default_dir()) / (instance_name(server) + ".json")

    @classmethod
    def load(cls, state_dir, server):
        """Returns the stored state for a server name, or None if the agent never ran."""
        path = cls.file_for(state_dir, server)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(path, data["server"], data["clientId"], data.get("services"))
        except (ValueError, KeyError, TypeError, OSError):
            raise UsageError("The state file %s is damaged; delete it or use another "
                             "--state-dir" % path)

    @classmethod
    def load_or_create(cls, state_dir, server, client_id=None):
        """Loads the state for a server name; the first run creates it with a new client ID."""
        state = cls.load(state_dir, server)
        if client_id is not None:
            client_id = client_id.strip()
            if not client_id or len(client_id) > MAX_CLIENT_ID_LENGTH:
                raise UsageError("--client-id must be 1 to %d characters" % MAX_CLIENT_ID_LENGTH)
        if state is not None:
            if client_id is not None and client_id != state.client_id:
                raise UsageError(
                    "Server name '%s' already runs as client ID '%s' on this machine; use a "
                    "different --server name or --state-dir for another instance"
                    % (server, state.client_id))
            return state
        if client_id is None:
            client_id = "health-agent-%s-%s" % (instance_name(server), secrets.token_hex(3))
        state = cls(cls.file_for(state_dir, server), server, client_id)
        state.save()
        return state

    def metrics(self, base_url):
        """Metric name -> metric ID for the given service."""
        return self.services.setdefault(base_url, {}).setdefault("metrics", {})

    def remember(self, base_url, name, metric_id):
        self.metrics(base_url)[name] = metric_id
        self.save()

    def forget(self, base_url, name):
        self.metrics(base_url).pop(name, None)
        self.save()

    def last_timestamp(self, base_url):
        """Time of the last reading stamped for the given service, or None."""
        text = self.services.get(base_url, {}).get("lastTimestamp")
        try:
            moment = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ")
        except (TypeError, ValueError):
            return None
        return moment.replace(tzinfo=timezone.utc)

    def remember_timestamp(self, base_url, moment):
        self.services.setdefault(base_url, {})["lastTimestamp"] = format_instant(moment)
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"server": self.server, "clientId": self.client_id, "services": self.services}
        self.path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------------------------
# Reading sources
# --------------------------------------------------------------------------------------------

class FileSource:
    """Replays readings recorded in a CSV file: a header row of metric names, then numbers."""

    def __init__(self, path):
        self.path = Path(path)
        self.rows = []
        try:
            with self.path.open(newline="", encoding="utf-8") as handle:
                lines = [row for row in csv.reader(handle) if any(cell.strip() for cell in row)]
        except OSError as error:
            raise UsageError("Cannot read readings file %s: %s" % (path, error.strerror))
        if len(lines) < 2:
            raise UsageError("Readings file %s needs a header row and at least one reading"
                             % path)
        self.names = [cell.strip() for cell in lines[0]]
        if not all(self.names) or len(set(self.names)) != len(self.names):
            raise UsageError("Readings file %s: the header must list distinct metric names"
                             % path)
        for number, row in enumerate(lines[1:], start=2):
            try:
                if len(row) != len(self.names):
                    raise ValueError(row)
                self.rows.append([float(cell) for cell in row])
            except ValueError:
                raise UsageError("Readings file %s, row %d: expected %d numbers"
                                 % (path, number, len(self.names)))
        self.position = 0

    def describe(self):
        return "recorded readings from %s" % self.path.name

    def read(self):
        """Next reading as {metric name: value}, or None when the file is finished."""
        if self.position >= len(self.rows):
            return None
        row = self.rows[self.position]
        self.position += 1
        return dict(zip(self.names, row))


def cpu_percent_from_counters(previous, current):
    """CPU utilisation between two (idle, total) counter readings, in percent."""
    idle = current[0] - previous[0]
    total = current[1] - previous[1]
    if total <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * (1.0 - idle / total)))


class LinuxProbe:
    """Reads CPU and memory utilisation from /proc (Linux, WSL, Cloud Shell)."""

    names = ["cpu_percent", "mem_percent"]

    def __init__(self, proc_dir="/proc"):
        self.proc_dir = Path(proc_dir)
        self.previous = self._cpu_counters()

    def _cpu_counters(self):
        fields = (self.proc_dir / "stat").read_text(encoding="ascii").splitlines()[0].split()
        numbers = [int(field) for field in fields[1:9]]
        idle = numbers[3] + (numbers[4] if len(numbers) > 4 else 0)
        return idle, sum(numbers)

    def _mem_percent(self):
        values = {}
        for line in (self.proc_dir / "meminfo").read_text(encoding="ascii").splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(rest.split()[0])
        return 100.0 * (1.0 - values["MemAvailable"] / values["MemTotal"])

    def read(self):
        current = self._cpu_counters()
        cpu = cpu_percent_from_counters(self.previous, current)
        self.previous = current
        return {"cpu_percent": cpu, "mem_percent": self._mem_percent()}


def mem_percent_from_vm_stat(vm_stat_output, total_bytes):
    """Memory utilisation from the output of macOS `vm_stat` and the machine's memory size."""
    page_size = int(re.search(r"page size of (\d+) bytes", vm_stat_output).group(1))
    pages = {}
    for line in vm_stat_output.splitlines():
        key, _, value = line.partition(":")
        value = value.strip().rstrip(".")
        if value.isdigit():
            pages[key.strip()] = int(value)
    available = (pages.get("Pages free", 0) + pages.get("Pages inactive", 0)
                 + pages.get("Pages speculative", 0)) * page_size
    return max(0.0, min(100.0, 100.0 * (1.0 - available / total_bytes)))


class MacProbe:
    """Reads CPU load (1-minute load average per core) and memory utilisation on macOS."""

    names = ["cpu_percent", "mem_percent"]

    def read(self):
        cpu = min(100.0, 100.0 * os.getloadavg()[0] / (os.cpu_count() or 1))
        total = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True))
        vm_stat = subprocess.check_output(["vm_stat"], text=True)
        return {"cpu_percent": cpu, "mem_percent": mem_percent_from_vm_stat(vm_stat, total)}


class WindowsProbe:
    """Reads CPU and memory utilisation through the Windows API (no extra packages)."""

    names = ["cpu_percent", "mem_percent"]

    def __init__(self):
        import ctypes  # pylint: disable=import-outside-toplevel
        from ctypes import wintypes  # pylint: disable=import-outside-toplevel

        class MemoryStatus(ctypes.Structure):
            """MEMORYSTATUSEX from the Windows API."""

            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        self._ctypes = ctypes
        self._filetime = wintypes.FILETIME
        self._memory_status = MemoryStatus
        self._kernel32 = ctypes.windll.kernel32
        self.previous = self._cpu_counters()

    def _cpu_counters(self):
        idle, kernel, user = self._filetime(), self._filetime(), self._filetime()
        if not self._kernel32.GetSystemTimes(self._ctypes.byref(idle),
                                             self._ctypes.byref(kernel),
                                             self._ctypes.byref(user)):
            raise OSError("GetSystemTimes failed")

        def ticks(filetime):
            return (filetime.dwHighDateTime << 32) | filetime.dwLowDateTime

        # Kernel time includes idle time.
        return ticks(idle), ticks(kernel) + ticks(user)

    def read(self):
        current = self._cpu_counters()
        cpu = cpu_percent_from_counters(self.previous, current)
        self.previous = current
        status = self._memory_status()
        status.dwLength = self._ctypes.sizeof(status)
        if not self._kernel32.GlobalMemoryStatusEx(self._ctypes.byref(status)):
            raise OSError("GlobalMemoryStatusEx failed")
        memory = 100.0 * (1.0 - status.ullAvailPhys / status.ullTotalPhys)
        return {"cpu_percent": cpu, "mem_percent": memory}


class SystemSource:
    """Samples this machine's CPU and memory utilisation."""

    PROBES = {"Linux": LinuxProbe, "Darwin": MacProbe, "Windows": WindowsProbe}

    def __init__(self, system=None):
        system = system or platform.system()
        if system not in self.PROBES:
            raise UsageError("Reading system metrics is not supported on %s; use "
                             "--source file:<readings.csv>" % system)
        try:
            self.probe = self.PROBES[system]()
            self.probe.read()
        except Exception as error:  # pylint: disable=broad-except
            raise UsageError("Cannot read system metrics on this machine (%s); use "
                             "--source file:<readings.csv>" % error)
        self.names = list(self.probe.names)

    def describe(self):
        return "this machine's CPU and memory utilisation"

    def read(self):
        return {name: round(value, 2) for name, value in self.probe.read().items()}


def make_source(spec):
    """Builds the reading source named on the command line: 'system' or 'file:<path>'."""
    if spec == "system":
        return SystemSource()
    if spec.startswith("file:") and len(spec) > len("file:"):
        return FileSource(spec[len("file:"):])
    raise UsageError("Unknown --source '%s': use 'system' or 'file:<readings.csv>'" % spec)


# --------------------------------------------------------------------------------------------
# The monitoring loop
# --------------------------------------------------------------------------------------------

class Monitor:
    """Registers this server's metrics, submits readings and raises alerts."""

    def __init__(self, api, state, source, rule, alert_log, out):
        self.api = api
        self.state = state
        self.source = source
        self.rule = rule
        self.alert_log = Path(alert_log)
        self.out = out
        self.pending = {name: [] for name in source.names}
        self.sent = 0
        self.anomalies = 0
        # Kept in the state file, so a restarted agent never stamps a reading at or before one
        # it already sent (the service would reject it).
        self.last_timestamp = state.last_timestamp(api.base_url)

    def metric_ids(self):
        return self.state.metrics(self.api.base_url)

    def register_missing(self):
        """Calls registerMetric for every metric this installation has not registered yet."""
        for name in self.source.names:
            known = self.metric_ids().get(name)
            if known is not None:
                self.out.write("Using metric %s for %s\n" % (known, name))
                continue
            self._register(name)

    def _register(self, name):
        unit = "%" if name.endswith("_percent") else None
        try:
            metric = self.api.register_metric(name, unit, self.rule["method"],
                                              self.rule["params"], self.rule["warm_up"])
        except ServiceRejected as error:
            if error.status == 409:
                raise UsageError(
                    "The service already has a metric '%s' for client ID '%s', but its ID is "
                    "not in %s. Start this instance under another --server name or "
                    "--client-id." % (name, self.api.client_id, self.state.path))
            raise
        self.state.remember(self.api.base_url, name, metric["metricId"])
        params = " ".join("%s=%s" % (key, format_number(value))
                          for key, value in sorted(metric.get("params", {}).items()))
        self.out.write("Registered %s as metric %s (%s %s, warm-up %s)\n"
                       % (name, metric["metricId"], metric["method"], params,
                          metric["warmUpSamples"]))

    def _next_timestamp(self, now):
        # The service needs strictly increasing timestamps per metric; readings are stamped
        # with millisecond precision, so two readings in the same millisecond are spread out.
        moment = now()
        moment = moment.replace(microsecond=(moment.microsecond // 1000) * 1000)
        if self.last_timestamp is not None and moment <= self.last_timestamp:
            moment = self.last_timestamp + timedelta(milliseconds=1)
        self.last_timestamp = moment
        self.state.remember_timestamp(self.api.base_url, moment)
        return moment

    def tick(self, now=utc_now):
        """Takes one reading and delivers it; returns False when the source is finished."""
        reading = self.source.read()
        if reading is None:
            return False
        moment = self._next_timestamp(now)
        timestamp = format_instant(moment)
        parts = []
        alerts = []
        for name in self.source.names:
            queue = self.pending[name]
            queue.append({"timestamp": timestamp, "value": reading[name]})
            del queue[:-MAX_BATCH]
            status = self._deliver(name, alerts)
            parts.append("%s=%s %s" % (name, format_number(reading[name]), status))
        self.out.write("[%s] %s\n" % (moment.strftime("%H:%M:%SZ"), " | ".join(parts)))
        for alert in alerts:
            self._raise_alert(alert)
        self.out.flush()
        return True

    def _deliver(self, name, alerts, retry=True):
        """Submits the queued readings of one metric; returns the status shown for it."""
        queue = self.pending[name]
        try:
            if name not in self.metric_ids():
                self._register(name)
            response = self.api.submit_points(self.metric_ids()[name], queue)
        except ServiceUnreachable:
            return "queued (service unreachable, %d waiting)" % len(queue)
        except ServiceRejected as error:
            if error.status == 404 and retry:
                # The service no longer knows this metric ID (for example its database was
                # recreated): forget the ID, register the metric again and resend.
                self.state.forget(self.api.base_url, name)
                return self._deliver(name, alerts, retry=False)
            del queue[:]
            return "REJECTED (%d %s: %s)" % (error.status, error.reason, error.message)
        del queue[:]
        results = response.get("results", [])
        self.sent += len(results)
        flagged = [result for result in results if result.get("anomaly")]
        self.anomalies += len(flagged)
        for result in flagged:
            alerts.append((name, result))
        latest = results[-1] if results else {}
        if latest.get("anomaly"):
            return "ANOMALY (score %s, expected %s)" % (
                format_number(latest["score"]),
                format_range(latest["expectedLow"], latest["expectedHigh"]))
        return "ok"

    def _raise_alert(self, alert):
        name, result = alert
        line = "%s %s %s value=%s score=%s expected=%s" % (
            result["timestamp"], self.state.server, name, format_number(result["value"]),
            format_number(result["score"]),
            format_range(result["expectedLow"], result["expectedHigh"]))
        self.out.write("ALERT %s\n" % line)
        self.alert_log.parent.mkdir(parents=True, exist_ok=True)
        with self.alert_log.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def undelivered(self):
        return sum(len(queue) for queue in self.pending.values())


def cmd_run(args, out, sleep=time.sleep, now=utc_now):
    """run: monitor this server until interrupted (or until --count readings were taken)."""
    if args.interval < 0 or args.count < 0:
        raise UsageError("--interval and --count must not be negative")
    rule = {"method": args.method, "params": parse_params(args.param), "warm_up": args.warm_up}
    source = make_source(args.source)
    state = AgentState.load_or_create(args.state_dir, args.server, args.client_id)
    api = PulseGuardApi(args.base_url, state.client_id)
    alert_log = args.alert_log or state.path.with_name(instance_name(args.server) + "-alerts.log")
    monitor = Monitor(api, state, source, rule, alert_log, out)
    out.write("PulseGuard health agent: server %s, client ID %s, service %s\n"
              % (state.server, state.client_id, api.base_url))
    out.write("Source: %s; one reading every %s s\n"
              % (source.describe(), format_number(args.interval)))
    monitor.register_missing()
    out.flush()
    taken = 0
    try:
        while monitor.tick(now):
            taken += 1
            if args.count and taken >= args.count:
                break
            sleep(args.interval)
    except KeyboardInterrupt:
        out.write("Interrupted.\n")
    out.write("Stopped: %d readings taken, %d values delivered, %d flagged as anomalies, %d "
              "not delivered. Alert log: %s\n" % (taken, monitor.sent, monitor.anomalies,
                                                  monitor.undelivered(), alert_log))
    return EXIT_UNREACHABLE if monitor.undelivered() else EXIT_OK


# --------------------------------------------------------------------------------------------
# Commands used after the fact: timeline, summary, tune, info
# --------------------------------------------------------------------------------------------

def existing_state(args):
    state = AgentState.load(args.state_dir, args.server)
    if state is None:
        raise UsageError("No agent state for server '%s' in %s; start it first with: "
                         "health_agent.py run --server %s"
                         % (args.server, AgentState.file_for(args.state_dir, args.server).parent,
                            args.server))
    return state


def select_metrics(args, state, base_url, single=False):
    """Returns [(label, metric ID)] chosen with --metric / --metric-id (default: all)."""
    known = state.metrics(base_url)
    if getattr(args, "metric_id", None) is not None:
        return [("metric-%s" % args.metric_id, args.metric_id)]
    if args.metric:
        if args.metric not in known:
            raise UsageError("Server '%s' has no metric '%s' on %s (registered: %s)"
                             % (state.server, args.metric, base_url,
                                ", ".join(sorted(known)) or "none"))
        return [(args.metric, known[args.metric])]
    if not known:
        raise UsageError("Server '%s' has not registered any metric on %s yet"
                         % (state.server, base_url))
    if single and len(known) > 1:
        raise UsageError("Choose one metric with --metric (%s)" % ", ".join(sorted(known)))
    return sorted(known.items())


def time_range(args, now=utc_now):
    """The [from, to] range selected with --from/--to or --since."""
    end = args.end or format_instant(now())
    if args.start:
        return args.start, end
    return format_instant(now() - parse_duration(args.since)), end


def cmd_timeline(args, out, now=utc_now):
    """timeline: list the anomalies the service recorded for this server."""
    state = existing_state(args)
    api = PulseGuardApi(args.base_url, state.client_id)
    start, end = time_range(args, now)
    report = {}
    for label, metric_id in select_metrics(args, state, api.base_url):
        report[label] = api.query_anomalies(metric_id, start, end, args.min_score, args.limit)
    if args.json:
        out.write(json.dumps(report, indent=2) + "\n")
        return EXIT_OK
    for label, response in report.items():
        out.write("Anomalies for %s / %s (metric %s), %s to %s: %d\n"
                  % (state.server, label, response["metricId"], start, end, response["total"]))
        for anomaly in response["anomalies"]:
            out.write("  %s  value=%s  score=%s  expected=%s  method=%s\n" % (
                anomaly["timestamp"], format_number(anomaly["value"]),
                format_number(anomaly["score"]),
                format_range(anomaly["expectedLow"], anomaly["expectedHigh"]),
                anomaly["method"]))
        if response["total"] > len(response["anomalies"]):
            out.write("  (%d more; raise --limit to see them)\n"
                      % (response["total"] - len(response["anomalies"])))
    return EXIT_OK


def format_stats(stats):
    return ("count=%d anomalies=%d mean=%s stddev=%s min=%s max=%s anomalyRate=%s "
            "trendPerHour=%s" % (
                stats["count"], stats["anomalies"], format_number(stats["mean"]),
                format_number(stats["stddev"]), format_number(stats["min"]),
                format_number(stats["max"]), format_number(stats["anomalyRate"]),
                format_number(stats["trendPerHour"])))


def cmd_summary(args, out, now=utc_now):
    """summary: print statistics of the readings the service stored for this server."""
    state = existing_state(args)
    api = PulseGuardApi(args.base_url, state.client_id)
    start, end = time_range(args, now)
    report = {}
    for label, metric_id in select_metrics(args, state, api.base_url):
        report[label] = api.get_summary(metric_id, start, end, args.bucket)
    if args.json:
        out.write(json.dumps(report, indent=2) + "\n")
        return EXIT_OK
    for label, response in report.items():
        out.write("Summary for %s / %s (metric %s), %s to %s\n"
                  % (state.server, label, response["metricId"], start, end))
        out.write("  overall: %s\n" % format_stats(response["overall"]))
        for bucket in response.get("buckets") or []:
            out.write("  %s: %s\n" % (bucket["start"], format_stats(bucket["stats"])))
    return EXIT_OK


def cmd_tune(args, out):
    """tune: try a detection rule on the stored readings; --apply saves it."""
    state = existing_state(args)
    api = PulseGuardApi(args.base_url, state.client_id)
    label, metric_id = select_metrics(args, state, api.base_url, single=True)[0]
    response = api.update_rule(metric_id, args.method, parse_params(args.param), args.warm_up,
                               dry_run=not args.apply)
    if args.json:
        out.write(json.dumps(response, indent=2) + "\n")
        return EXIT_OK
    params = " ".join("%s=%s" % (key, format_number(value))
                      for key, value in sorted(response["params"].items()))
    out.write("%s for %s / %s (metric %s): %s %s, warm-up %d\n" % (
        "Applied rule" if response["applied"] else "Dry run", state.server, label,
        response["metricId"], response["method"], params, response["warmUpSamples"]))
    out.write("  replayed %d of %d stored readings; anomalies %d -> %d; %d readings change\n" % (
        response["replayedPoints"], response["totalPoints"], response["previousAnomalyCount"],
        response["newAnomalyCount"], response["changedPointCount"]))
    for point in response["changedPoints"]:
        out.write("  %s  value=%s  %s -> %s\n" % (
            point["timestamp"], format_number(point["value"]),
            "anomaly" if point["previousAnomaly"] else "ok",
            "anomaly" if point["newAnomaly"] else "ok"))
    if not response["applied"]:
        out.write("Nothing was changed. Add --apply to save this rule.\n")
    return EXIT_OK


def cmd_info(args, out):
    """info: show this installation's identity and metric IDs (no call to the service)."""
    state = existing_state(args)
    if args.json:
        out.write(json.dumps({"server": state.server, "clientId": state.client_id,
                              "stateFile": str(state.path), "services": state.services},
                             indent=2) + "\n")
        return EXIT_OK
    out.write("Server: %s\nClient ID: %s\nState file: %s\n"
              % (state.server, state.client_id, state.path))
    for base_url, service in sorted(state.services.items()):
        metrics = ", ".join("%s = metric %s" % item
                            for item in sorted(service.get("metrics", {}).items()))
        out.write("Service %s: %s\n" % (base_url, metrics or "no metrics"))
    return EXIT_OK


# --------------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------------

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base-url", default=os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL,
                        help="service URL (default: $%s or %s)" % (ENV_BASE_URL,
                                                                   DEFAULT_BASE_URL))
    common.add_argument("--server", default=socket.gethostname() or "server",
                        help="name of the server this agent monitors (default: host name)")
    common.add_argument("--state-dir", default=None,
                        help="directory for the agent's state files (default: $%s or "
                             "~/.pulseguard-agent)" % ENV_STATE_DIR)

    rule = argparse.ArgumentParser(add_help=False)
    rule.add_argument("--param", action="append", metavar="NAME=NUMBER",
                      help="detection parameter, e.g. zThreshold=2.5 (repeatable)")
    rule.add_argument("--warm-up", type=int, default=None, metavar="N",
                      help="readings stored but never flagged at the start")

    choose = argparse.ArgumentParser(add_help=False)
    choose.add_argument("--metric", help="metric name, e.g. cpu_percent (default: all)")
    choose.add_argument("--metric-id", type=int, help="use this metric ID directly")
    choose.add_argument("--json", action="store_true", help="print the service's JSON answer")

    period = argparse.ArgumentParser(add_help=False)
    period.add_argument("--since", default="24h", help="look-back period: 30s, 15m, 24h, 7d "
                                                       "(default 24h)")
    period.add_argument("--from", dest="start", help="start time (ISO-8601 UTC), instead of "
                                                     "--since")
    period.add_argument("--to", dest="end", help="end time (ISO-8601 UTC, default now)")

    parser = argparse.ArgumentParser(
        prog="health_agent.py",
        description="Server health monitoring agent for a PulseGuard-compatible service.")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.required = True

    run = commands.add_parser("run", parents=[common, rule],
                              help="monitor this server and alert on anomalies")
    run.add_argument("--source", default="system",
                     help="'system' (CPU and memory of this machine) or 'file:<readings.csv>'")
    run.add_argument("--interval", type=float, default=10.0, help="seconds between readings")
    run.add_argument("--count", type=int, default=0,
                     help="stop after this many readings (default: run until Ctrl+C)")
    run.add_argument("--method", default="ZSCORE", choices=["ZSCORE", "EWMA", "THRESHOLD"],
                     help="detection method for metrics registered by this run")
    run.add_argument("--client-id", help="client ID for a new installation (default: generated)")
    run.add_argument("--alert-log", help="file that receives one line per alert")
    run.set_defaults(handler=cmd_run)

    timeline = commands.add_parser("timeline", parents=[common, choose, period],
                                   help="list recorded anomalies")
    timeline.add_argument("--min-score", type=float, help="only anomalies with this score or "
                                                          "more")
    timeline.add_argument("--limit", type=int, help="maximum anomalies listed per metric")
    timeline.set_defaults(handler=cmd_timeline)

    summary = commands.add_parser("summary", parents=[common, choose, period],
                                  help="statistics of the stored readings")
    summary.add_argument("--bucket", choices=["hour", "day"], help="also show hourly or daily "
                                                                   "statistics")
    summary.set_defaults(handler=cmd_summary)

    tune = commands.add_parser("tune", parents=[common, choose, rule],
                               help="try (and optionally apply) another detection rule")
    tune.add_argument("--method", required=True, choices=["ZSCORE", "EWMA", "THRESHOLD"])
    tune.add_argument("--apply", action="store_true", help="save the rule (default: dry run)")
    tune.set_defaults(handler=cmd_tune)

    info = commands.add_parser("info", parents=[common],
                               help="show this installation's client ID and metric IDs")
    info.add_argument("--json", action="store_true", help="print JSON")
    info.set_defaults(handler=cmd_info)
    return parser


def main(argv=None, out=None):
    """Runs one command; returns the process exit code."""
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args, out)
    except UsageError as error:
        out.write("Error: %s\n" % error)
        return EXIT_USAGE
    except ServiceRejected as error:
        out.write("The service rejected the request (%d %s): %s\n"
                  % (error.status, error.reason, error.message))
        return EXIT_REJECTED
    except ServiceUnreachable as error:
        out.write("Cannot reach the service at %s: %s\n" % (args.base_url, error))
        return EXIT_UNREACHABLE


if __name__ == "__main__":
    sys.exit(main())
