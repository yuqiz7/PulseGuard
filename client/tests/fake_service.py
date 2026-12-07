# AI-generated: Claude (Anthropic)
"""In-memory stand-in for the PulseGuard API, used as a test double by the client's unit tests.

It implements the five documented operations (README "API" section) with the same status codes
and the same detection rules, so the client can be tested without a running service. It keeps
everything in memory and is not a replacement for the real service.

Start it from the command line for manual experiments:

    python3 client/tests/fake_service.py 8099

To check that it still behaves like the real service, run the API test collections against it;
both pass:

    npx newman run postman/PulseGuard.postman_collection.json \\
        --env-var baseUrl=http://127.0.0.1:8099
    npx newman run postman/PulseGuard-demo.postman_collection.json \\
        --env-var baseUrl=http://127.0.0.1:8099
"""

import json
import math
import re
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CLIENT_ID_HEADER = "X-Client-Id"
MAX_BATCH = 1000
MAX_LIMIT = 1000
MAX_WINDOW_SIZE = 10000
MAX_WARM_UP = 10000
REPLAY_LIMIT = 10000
MAX_CHANGED_POINTS = 100
MIN_STDDEV = 1e-9
MAX_DOUBLE = 1.7976931348623157e308

ALLOWED_PARAMS = {
    "ZSCORE": {"windowSize", "zThreshold"},
    "EWMA": {"alpha", "tolerance"},
    "THRESHOLD": {"lowerBound", "upperBound"},
}

REASONS = {400: "Bad Request", 401: "Unauthorized", 404: "Not Found", 409: "Conflict"}

_TIMESTAMP = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?Z$")


class ApiError(Exception):
    """An error the service reports to the client."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def parse_instant(text):
    """Parses an ISO-8601 UTC timestamp such as 2026-12-01T10:00:00.250Z."""
    match = _TIMESTAMP.match(text) if isinstance(text, str) else None
    if not match:
        raise ValueError("not an ISO-8601 UTC timestamp: %r" % (text,))
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    micros = int((match.group(7) or "0").ljust(9, "0")[:6])
    return datetime(year, month, day, hour, minute, second, micros, tzinfo=timezone.utc)


def format_instant(moment):
    """Formats a timestamp the way the service does (no fraction when it is zero)."""
    text = moment.strftime("%Y-%m-%dT%H:%M:%S")
    if moment.microsecond:
        fraction = "%06d" % moment.microsecond
        text += "." + (fraction[:3] if fraction.endswith("000") else fraction)
    return text + "Z"


def normalize_rule(method, params, warm_up):
    """Validates a detection rule and fills in defaults, like the service's RuleValidator."""
    if method not in ALLOWED_PARAMS:
        raise ApiError(400, "Malformed JSON request body")
    result = {}
    for key, value in (params or {}).items():
        if key not in ALLOWED_PARAMS[method]:
            raise ApiError(400, "Unknown parameter '%s' for %s; allowed: %s"
                           % (key, method, sorted(ALLOWED_PARAMS[method])))
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value):
            raise ApiError(400, "Parameter '%s' must be a number" % key)
        result[key] = float(value)
    if method == "ZSCORE":
        window = result.get("windowSize", 30.0)
        if window != round(window) or window < 2 or window > MAX_WINDOW_SIZE:
            raise ApiError(400, "windowSize must be a whole number between 2 and %d"
                           % MAX_WINDOW_SIZE)
        threshold = result.get("zThreshold", 3.0)
        if threshold <= 0:
            raise ApiError(400, "zThreshold must be greater than 0")
        result["windowSize"], result["zThreshold"] = window, threshold
    elif method == "EWMA":
        alpha = result.get("alpha", 0.3)
        if alpha <= 0 or alpha >= 1:
            raise ApiError(400, "alpha must be between 0 and 1 (exclusive)")
        tolerance = result.get("tolerance", 3.0)
        if tolerance <= 0:
            raise ApiError(400, "tolerance must be greater than 0")
        result["alpha"], result["tolerance"] = alpha, tolerance
    else:
        lower, upper = result.get("lowerBound"), result.get("upperBound")
        if lower is None and upper is None:
            raise ApiError(400, "THRESHOLD requires lowerBound and/or upperBound")
        if lower is not None and upper is not None and lower >= upper:
            raise ApiError(400, "lowerBound must be less than upperBound")
    if warm_up is None:
        warm_up = 0 if method == "THRESHOLD" else 10
    elif isinstance(warm_up, bool) or not isinstance(warm_up, int):
        raise ApiError(400, "Malformed JSON request body")
    elif warm_up < 0 or warm_up > MAX_WARM_UP:
        raise ApiError(400, "warmUpSamples must be between 0 and %d" % MAX_WARM_UP)
    return result, warm_up


class DetectorState:
    """Rolling statistics of one metric (sample count, EWMA and the z-score window)."""

    def __init__(self):
        self.sample_count = 0
        self.ewma = None
        self.ewma_variance = None
        self.window = []


def evaluate(method, params, warm_up, state, value):
    """Returns (anomaly, score, expected_low, expected_high) for a value; see DetectionEngine."""
    if state.sample_count < warm_up:
        return False, 0.0, value, value
    if method == "THRESHOLD":
        lower = params.get("lowerBound", -MAX_DOUBLE)
        upper = params.get("upperBound", MAX_DOUBLE)
        distance = 0.0
        if value < lower:
            distance = lower - value
        elif value > upper:
            distance = value - upper
        return distance > 0, distance, lower, upper
    if method == "ZSCORE":
        if len(state.window) < 2:
            return False, 0.0, value, value
        mean = sum(state.window) / len(state.window)
        variance = sum((v - mean) ** 2 for v in state.window) / len(state.window)
        return _deviation(value, mean, math.sqrt(variance), params["zThreshold"])
    if state.ewma is None:
        return False, 0.0, value, value
    return _deviation(value, state.ewma, math.sqrt(state.ewma_variance or 0.0),
                      params["tolerance"])


def _deviation(value, expected, stddev, limit):
    score = abs(value - expected) / max(stddev, MIN_STDDEV)
    half_width = limit * stddev
    return score > limit, score, expected - half_width, expected + half_width


def update(method, params, state, value):
    """Folds a value into the rolling statistics; see DetectionEngine.update."""
    if state.ewma is None:
        state.ewma, state.ewma_variance = value, 0.0
    else:
        alpha = params.get("alpha", 0.3)
        diff = value - state.ewma
        increment = alpha * diff
        state.ewma_variance = (1 - alpha) * ((state.ewma_variance or 0.0) + diff * increment)
        state.ewma += increment
    window_size = int(params.get("windowSize", 30))
    state.window.append(value)
    del state.window[:-window_size]
    state.sample_count += 1


def summarize(points):
    """Statistics of a list of stored points, like the service's SummaryCalculator."""
    if not points:
        return {"count": 0, "anomalies": 0, "mean": None, "stddev": None, "min": None,
                "max": None, "anomalyRate": None, "trendPerHour": None}
    count = len(points)
    values = [p["value"] for p in points]
    anomalies = sum(1 for p in points if p["anomaly"])
    mean = sum(values) / count
    stddev = math.sqrt(sum((v - mean) ** 2 for v in values) / count)
    origin = points[0]["ts"]
    hours = [(p["ts"] - origin).total_seconds() / 3600.0 for p in points]
    mean_hours = sum(hours) / count
    covariance = sum((h - mean_hours) * (v - mean) for h, v in zip(hours, values))
    time_variance = sum((h - mean_hours) ** 2 for h in hours)
    trend = None if time_variance == 0 else covariance / time_variance
    return {"count": count, "anomalies": anomalies, "mean": mean, "stddev": stddev,
            "min": min(values), "max": max(values), "anomalyRate": anomalies / count,
            "trendPerHour": trend}


class FakePulseGuard:
    """The service's state and operations, independent of HTTP."""

    def __init__(self):
        self.lock = threading.Lock()
        self.metrics = {}
        self.next_id = 1
        self.requests = []

    @staticmethod
    def _owner(client_id):
        if client_id is None or not client_id.strip():
            raise ApiError(401, "Missing %s header" % CLIENT_ID_HEADER)
        if len(client_id.strip()) > 100:
            raise ApiError(400, "X-Client-Id must be at most 100 characters")
        return client_id.strip()

    def _owned(self, client_id, metric_id):
        owner = self._owner(client_id)
        metric = self.metrics.get(metric_id)
        if metric is None or metric["clientId"] != owner:
            raise ApiError(404, "Metric %s not found" % metric_id)
        return metric

    @staticmethod
    def _metric_view(metric):
        return {"metricId": metric["id"], "name": metric["name"], "unit": metric["unit"],
                "method": metric["method"], "params": dict(sorted(metric["params"].items())),
                "warmUpSamples": metric["warmUp"], "createdAt": metric["createdAt"]}

    def register(self, client_id, body):
        owner = self._owner(client_id)
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ApiError(400, "Invalid request body: name: must not be blank")
        if len(name) > 100:
            raise ApiError(400, "Invalid request body: name: size must be between 0 and 100")
        unit = body.get("unit")
        if unit is not None and len(unit) > 50:
            raise ApiError(400, "Invalid request body: unit: size must be between 0 and 50")
        if body.get("method") is None:
            raise ApiError(400, "Invalid request body: method: must not be null")
        params, warm_up = normalize_rule(body["method"], body.get("params"),
                                         body.get("warmUpSamples"))
        name = name.strip()
        for metric in self.metrics.values():
            if metric["clientId"] == owner and metric["name"] == name:
                raise ApiError(409, "Metric '%s' already exists for this client" % name)
        metric = {"id": self.next_id, "clientId": owner, "name": name, "unit": unit,
                  "method": body["method"], "params": params, "warmUp": warm_up,
                  "createdAt": format_instant(datetime.now(timezone.utc)),
                  "points": [], "state": DetectorState(), "lastTs": None}
        self.next_id += 1
        self.metrics[metric["id"]] = metric
        return 201, self._metric_view(metric)

    def submit(self, client_id, metric_id, body):
        points = body.get("points")
        if not isinstance(points, list) or not 1 <= len(points) <= MAX_BATCH:
            raise ApiError(400, "Invalid request body: points: size must be between 1 and 1000")
        parsed = []
        for point in points:
            if not isinstance(point, dict) or point.get("timestamp") is None \
                    or point.get("value") is None:
                raise ApiError(400, "Invalid request body: points: must not be null")
            try:
                parsed.append((parse_instant(point["timestamp"]), float(point["value"])))
            except (TypeError, ValueError):
                raise ApiError(400, "Malformed JSON request body")
        metric = self._owned(client_id, metric_id)
        for moment, value in parsed:
            if not math.isfinite(value):
                raise ApiError(400, "value must be a finite number (point at %s)"
                               % format_instant(moment))
            if abs(value) > 1e100:
                raise ApiError(400, "value must be between -1e100 and 1e100 (point at %s)"
                               % format_instant(moment))
        parsed.sort(key=lambda item: item[0])
        previous = metric["lastTs"]
        for moment, _ in parsed:
            if previous is not None and moment <= previous:
                raise ApiError(409, "Timestamp %s must be after the latest stored or submitted "
                               "timestamp %s" % (format_instant(moment),
                                                 format_instant(previous)))
            previous = moment
        results = []
        for moment, value in parsed:
            anomaly, score, low, high = evaluate(metric["method"], metric["params"],
                                                 metric["warmUp"], metric["state"], value)
            update(metric["method"], metric["params"], metric["state"], value)
            metric["points"].append({"ts": moment, "value": value, "anomaly": anomaly,
                                     "score": score, "low": low, "high": high,
                                     "method": metric["method"]})
            results.append({"timestamp": format_instant(moment), "value": value,
                            "anomaly": anomaly, "score": score, "expectedLow": low,
                            "expectedHigh": high})
        metric["lastTs"] = previous
        return 200, {"metricId": metric_id, "accepted": len(results),
                     "anomalies": sum(1 for r in results if r["anomaly"]), "results": results}

    @staticmethod
    def _range(query):
        for name in ("from", "to"):
            if name not in query:
                raise ApiError(400, "Missing query parameter: %s" % name)
        try:
            start, end = parse_instant(query["from"]), parse_instant(query["to"])
        except ValueError:
            raise ApiError(400, "Invalid value for parameter: from")
        return start, end

    def anomalies(self, client_id, metric_id, query):
        start, end = self._range(query)
        try:
            min_score = float(query.get("minScore", "0"))
            limit = int(query.get("limit", "100"))
        except ValueError:
            raise ApiError(400, "Invalid value for parameter: limit")
        metric = self._owned(client_id, metric_id)
        if start > end:
            raise ApiError(400, "from must not be after to")
        if not math.isfinite(min_score) or min_score < 0:
            raise ApiError(400, "minScore must be a number greater than or equal to 0")
        if limit < 1 or limit > MAX_LIMIT:
            raise ApiError(400, "limit must be between 1 and %d" % MAX_LIMIT)
        matching = [p for p in metric["points"]
                    if p["anomaly"] and start <= p["ts"] <= end and p["score"] >= min_score]
        views = [{"timestamp": format_instant(p["ts"]), "value": p["value"], "score": p["score"],
                  "expectedLow": p["low"], "expectedHigh": p["high"], "method": p["method"]}
                 for p in matching[:limit]]
        return 200, {"metricId": metric_id, "total": len(matching), "anomalies": views}

    def summary(self, client_id, metric_id, query):
        start, end = self._range(query)
        metric = self._owned(client_id, metric_id)
        if start > end:
            raise ApiError(400, "from must not be after to")
        bucket = (query.get("bucket") or "").strip().lower()
        if bucket in ("hour", "1h"):
            bucket = "hour"
        elif bucket in ("day", "1d"):
            bucket = "day"
        elif bucket:
            raise ApiError(400, "bucket must be one of: hour, 1h, day, 1d")
        points = [p for p in metric["points"] if start <= p["ts"] <= end]
        buckets = []
        if bucket:
            grouped = {}
            for point in points:
                key = point["ts"].replace(minute=0, second=0, microsecond=0)
                if bucket == "day":
                    key = key.replace(hour=0)
                grouped.setdefault(key, []).append(point)
            buckets = [{"start": format_instant(key), "stats": summarize(group)}
                       for key, group in grouped.items()]
        return 200, {"metricId": metric_id, "from": format_instant(start),
                     "to": format_instant(end), "overall": summarize(points),
                     "bucket": bucket or None, "buckets": buckets}

    def update_rule(self, client_id, metric_id, query, body):
        dry_run = query.get("dryRun", "true").lower() != "false"
        if body.get("method") is None:
            raise ApiError(400, "Invalid request body: method: must not be null")
        metric = self._owned(client_id, metric_id)
        params, warm_up = normalize_rule(body["method"], body.get("params"),
                                         body.get("warmUpSamples"))
        history = metric["points"][-REPLAY_LIMIT:]
        state = DetectorState()
        verdicts, changed = [], []
        for point in history:
            verdict = evaluate(body["method"], params, warm_up, state, point["value"])
            update(body["method"], params, state, point["value"])
            verdicts.append(verdict)
            if verdict[0] != point["anomaly"]:
                changed.append({"timestamp": format_instant(point["ts"]),
                                "value": point["value"], "previousAnomaly": point["anomaly"],
                                "newAnomaly": verdict[0], "newScore": verdict[1]})
        response = {"metricId": metric_id, "applied": not dry_run, "method": body["method"],
                    "params": dict(sorted(params.items())), "warmUpSamples": warm_up,
                    "replayedPoints": len(history), "totalPoints": len(metric["points"]),
                    "truncated": len(metric["points"]) > len(history),
                    "previousAnomalyCount": sum(1 for p in history if p["anomaly"]),
                    "newAnomalyCount": sum(1 for v in verdicts if v[0]),
                    "changedPointCount": len(changed),
                    "changedPoints": changed[:MAX_CHANGED_POINTS]}
        if not dry_run:
            metric.update(method=body["method"], params=params, warmUp=warm_up, state=state)
            for point, verdict in zip(history, verdicts):
                point.update(anomaly=verdict[0], score=verdict[1], low=verdict[2],
                             high=verdict[3], method=body["method"])
        return 200, response

    def handle(self, verb, path, query, headers, body):
        """Routes one request; returns (status, JSON-serializable body)."""
        client_id = headers.get(CLIENT_ID_HEADER)
        with self.lock:
            self.requests.append((client_id, verb, path))
            try:
                if client_id is None:
                    raise ApiError(401, "Missing %s header" % CLIENT_ID_HEADER)
                if verb in ("POST", "PUT") and not isinstance(body, dict):
                    raise ApiError(400, "Malformed JSON request body")
                if verb == "POST" and path == "/metrics":
                    return self.register(client_id, body)
                match = re.match(r"^/metrics/([^/]+)/(datapoints|anomalies|summary|rule)$", path)
                if not match:
                    raise ApiError(404, "No endpoint %s %s" % (verb, path))
                if not match.group(1).isdigit():
                    raise ApiError(400, "Invalid value for parameter: metricId")
                metric_id, operation = int(match.group(1)), match.group(2)
                if verb == "POST" and operation == "datapoints":
                    return self.submit(client_id, metric_id, body)
                if verb == "GET" and operation == "anomalies":
                    return self.anomalies(client_id, metric_id, query)
                if verb == "GET" and operation == "summary":
                    return self.summary(client_id, metric_id, query)
                if verb == "PUT" and operation == "rule":
                    return self.update_rule(client_id, metric_id, query, body)
                raise ApiError(404, "No endpoint %s %s" % (verb, path))
            except ApiError as error:
                return error.status, {"status": error.status,
                                      "error": REASONS.get(error.status, "Error"),
                                      "message": error.message}


class _Handler(BaseHTTPRequestHandler):
    """Translates HTTP requests into FakePulseGuard calls."""

    protocol_version = "HTTP/1.1"

    def _serve(self):
        url = urlparse(self.path)
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        body = None
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except ValueError:
                body = None
        status, payload = self.server.fake.handle(self.command, url.path, query, self.headers,
                                                  body)
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _serve
    do_POST = _serve
    do_PUT = _serve

    def log_message(self, format, *args):  # pylint: disable=redefined-builtin
        """Keeps test output quiet."""


class FakeServiceServer:
    """Runs a FakePulseGuard on a local port in a background thread."""

    def __init__(self, port=0):
        self.fake = FakePulseGuard()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.fake = self.fake
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self):
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


if __name__ == "__main__":
    server = FakeServiceServer(int(sys.argv[1]) if len(sys.argv) > 1 else 8099)
    print("Fake PulseGuard API on %s (Ctrl+C to stop)" % server.base_url)
    try:
        server.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
