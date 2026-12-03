# PulseGuard

COMS W4156 team project – a time-series anomaly detection service.

Client programs register numeric metrics, submit data points, and receive an anomaly verdict for
each point in real time. The service stores every metric's history, rolling statistics, detection
rule and detected anomalies. Detection methods: rolling z-score, EWMA and static thresholds.

**Team:** Rohit Biswas (rb3908), Jaxson Robinson (jnr2154), Sidharth Sharma (ss7202),
Yuqi Zhang (yz5072)

**Project board:** https://github.com/users/yuqiz7/projects/2 (one issue per task, assigned to its owner)

## Contents

1. [Tech stack](#tech-stack)
2. [Build, run and test](#build-run-and-test)
3. [API](#api)
4. [Client program](#client-program)
5. [End-to-end tests](#end-to-end-tests)
6. [Data model](#data-model)
7. [Tools and configuration files](#tools-and-configuration-files)
8. [Project structure](#project-structure)
9. [Third-party code](#third-party-code)
10. [AI usage](#ai-usage)

## Tech stack

- Java 17, Spring Boot 3.5 (Spring Web, Spring Data JPA, Bean Validation)
- PostgreSQL 16 (local: Docker; cloud: GCP Cloud SQL)
- Deployment: Docker image on GCP Cloud Run, connected to Cloud SQL through the Cloud SQL Java
  connector (`postgres-socket-factory`)
- Maven (via the included Maven Wrapper – no separate Maven installation needed)

## Build, run and test

### Prerequisites

- JDK 17 (`java -version` should print 17)
- Docker Desktop (only needed to run the service against PostgreSQL)

On Windows use `mvnw.cmd` instead of `./mvnw` in all commands below.

### Test

```bash
./mvnw test
```

Runs all unit and repository tests against an in-memory H2 database (no PostgreSQL needed) and
writes the branch coverage report to `target/site/jacoco/index.html`.

### Full check (tests + style)

```bash
./mvnw clean verify
```

Runs the tests, then Checkstyle; the build fails on any style violation. Run this before opening
a pull request.

### API tests (Postman)

The collection `postman/PulseGuard.postman_collection.json` exercises every endpoint, including
error cases. Start the service (see below), then either:

- **Postman:** Import the collection, open it, and click **Run** (run all requests in order), or
- **Newman (command line):** `npx newman run postman/PulseGuard.postman_collection.json`

Each run uses a new client ID, so it can be repeated against the same database. CI runs the
collection on every pull request.

`postman/PulseGuard-demo.postman_collection.json` is the demo walkthrough: three unrelated client
programs (an ops monitoring backend, a payment risk backend and an IoT cold-chain gateway), each
with its own `X-Client-Id`, plus client isolation and error cases. Set its `baseUrl` collection
variable to the service URL (for Newman: `--env-var baseUrl=<url>`). CI runs it too.

### Run locally with PostgreSQL

```bash
docker compose up -d        # starts PostgreSQL on localhost:5432 (see docker-compose.yml)
./mvnw spring-boot:run      # starts the service on http://localhost:8080
```

Stop the database with `docker compose down`. Tables are created automatically on startup.

Connection settings come from environment variables (defaults match `docker-compose.yml`):

| Variable      | Default                                       |
|---------------|-----------------------------------------------|
| `DB_URL`      | `jdbc:postgresql://localhost:5432/pulseguard` |
| `DB_USER`     | `pulseguard`                                  |
| `DB_PASSWORD` | `pulseguard`                                  |
| `PORT`        | `8080`                                        |

### Run locally without Docker

```bash
./mvnw spring-boot:run -Dspring-boot.run.profiles=h2
```

Uses a file-based H2 database in `./data` instead of PostgreSQL (for quick local demos only).

### Deploy to Google Cloud (Cloud Run + Cloud SQL)

The service runs on Cloud Run from the `Dockerfile` and stores its data in a Cloud SQL for
PostgreSQL 16 instance. The database password is kept in Secret Manager; the Cloud Run service
account has the roles `Cloud SQL Client` and `Secret Manager Secret Accessor`. From a clone of
this repository in Cloud Shell, with `PROJECT_ID`, `REGION`, `SQL_INSTANCE`, `DB_NAME`,
`DB_USER` and `SA` (service account e-mail) set:

```bash
gcloud run deploy pulseguard --source . --region=$REGION --service-account=$SA \
  --allow-unauthenticated --memory=1Gi --cpu=1 --min-instances=1 --max-instances=3 --cpu-boost \
  --set-env-vars="DB_URL=jdbc:postgresql:///$DB_NAME?cloudSqlInstance=$PROJECT_ID:$REGION:$SQL_INSTANCE&socketFactory=com.google.cloud.sql.postgres.SocketFactory,DB_USER=$DB_USER" \
  --set-secrets=DB_PASSWORD=pulseguard-db-password:latest
```

Tables are created on first startup. `--min-instances=1` keeps one instance warm, so requests
never wait for a cold start.

## API

All requests must include the header `X-Client-Id: <client program ID>`. Each client only sees its
own metrics; a metric that belongs to another client is reported as `404`.

All errors return a JSON body:

```json
{ "status": 404, "error": "Not Found", "message": "Metric 7 not found" }
```

| Status | Meaning                                                                 |
|--------|-------------------------------------------------------------------------|
| 200    | Success                                                                 |
| 201    | Metric created                                                          |
| 400    | Invalid parameters, invalid or malformed JSON body, wrongly typed value |
| 401    | `X-Client-Id` header missing or blank                                   |
| 404    | Metric not found or owned by another client                             |
| 409    | Duplicate metric name for this client, or out-of-order timestamp       |

| Operation           | Endpoint                                                   |
|---------------------|------------------------------------------------------------|
| registerMetric      | `POST /metrics`                                            |
| submitDataPoints    | `POST /metrics/{metricId}/datapoints`                      |
| queryAnomalies      | `GET /metrics/{metricId}/anomalies?from&to&minScore&limit` |
| getMetricSummary    | `GET /metrics/{metricId}/summary?from&to&bucket`           |
| updateDetectionRule | `PUT /metrics/{metricId}/rule?dryRun=true`                 |

### registerMetric

`POST /metrics` registers a metric and its detection rule.

**Body**

| Field           | Type   | Required | Description                                                        |
|-----------------|--------|----------|--------------------------------------------------------------------|
| `name`          | string | yes      | Unique per client, at most 100 characters                          |
| `unit`          | string | no       | Label only, at most 50 characters                                  |
| `method`        | string | yes      | `ZSCORE`, `EWMA` or `THRESHOLD`                                    |
| `params`        | object | no       | Method parameters (below); missing keys get defaults               |
| `warmUpSamples` | int    | no       | Points stored but never flagged at the start (default 10; 0 for `THRESHOLD`); 0–10000 |

| Method      | Parameters (default)                                    | Flags a value when                         |
|-------------|---------------------------------------------------------|--------------------------------------------|
| `ZSCORE`    | `windowSize` (30, whole number 2–10000), `zThreshold` (3) | it is more than `zThreshold` standard deviations from the mean of the last `windowSize` values |
| `EWMA`      | `alpha` (0.3, between 0 and 1), `tolerance` (3)         | it is more than `tolerance` standard deviations from the exponentially weighted moving average |
| `THRESHOLD` | `lowerBound`, `upperBound` (at least one required)      | it is below `lowerBound` or above `upperBound` |

**Response `201`**

```json
{ "metricId": 1, "name": "cpu", "unit": "%", "method": "ZSCORE",
  "params": { "windowSize": 30.0, "zThreshold": 3.0 }, "warmUpSamples": 10,
  "createdAt": "2026-10-26T14:00:00Z" }
```

**Side effects:** stores the metric and an empty statistics record.
**Errors:** `400` missing/invalid field, unknown method, unknown parameter for the method, or
invalid value; `401` missing `X-Client-Id`; `409` the client already has a metric with this name.

### submitDataPoints

`POST /metrics/{metricId}/datapoints` judges and stores a batch of values.

**Body:** `{ "points": [ { "timestamp": "2026-10-26T14:00:00Z", "value": 42.5 }, ... ] }` with
1–1000 points. Points may be in any order; they are processed oldest first.

**Response `200`**

```json
{ "metricId": 1, "accepted": 2, "anomalies": 1,
  "results": [
    { "timestamp": "2026-10-26T14:00:00Z", "value": 25.0, "anomaly": false, "score": 0.0,
      "expectedLow": -1.7976931348623157E308, "expectedHigh": 30.0 },
    { "timestamp": "2026-10-26T14:01:00Z", "value": 31.5, "anomaly": true, "score": 1.5,
      "expectedLow": -1.7976931348623157E308, "expectedHigh": 30.0 } ] }
```

`score` is the number of standard deviations from the expected level (`ZSCORE`, `EWMA`) or the
distance outside the bounds (`THRESHOLD`, 0 inside them). `expectedLow`/`expectedHigh` is the
range that would not have been flagged (for a `THRESHOLD` without one bound, that side is the
largest double). During warm-up every point is non-anomalous with score 0.

**Side effects:** stores every point and each anomaly, and updates the metric's statistics. The
whole batch is one transaction holding a lock on the metric's statistics, so concurrent batches
for the same metric are processed one after another.
**Errors:** `400` empty or oversized batch, missing timestamp/value, malformed timestamp;
`401` missing `X-Client-Id`; `404` metric not found or owned by another client;
`409` a timestamp is repeated or not after the latest stored timestamp (nothing is stored).

### queryAnomalies

`GET /metrics/{metricId}/anomalies?from=...&to=...&minScore=0&limit=100`

| Parameter  | Required | Description                                  |
|------------|----------|----------------------------------------------|
| `from`, `to` | yes    | ISO-8601 timestamps, inclusive; `from` ≤ `to` |
| `minScore` | no       | Only anomalies with at least this score (default 0, ≥ 0) |
| `limit`    | no       | Maximum anomalies returned, 1–1000 (default 100) |

**Response `200`:** `{ "metricId": 1, "total": 2, "anomalies": [ { "timestamp", "value",
"score", "expectedLow", "expectedHigh", "method" }, ... ] }`, oldest first; `total` ignores
`limit`.
**Side effects:** none.
**Errors:** `400` missing or malformed parameter, `from` after `to`, invalid `minScore` or
`limit`; `401`; `404`.

### getMetricSummary

`GET /metrics/{metricId}/summary?from=...&to=...&bucket=hour`

`bucket` is optional: `hour`/`1h` or `day`/`1d` (UTC).

**Response `200`**

```json
{ "metricId": 1, "from": "...", "to": "...", "bucket": "hour",
  "overall": { "count": 5, "anomalies": 2, "mean": 42.0, "stddev": 25.6, "min": 10.0,
               "max": 80.0, "anomalyRate": 0.4, "trendPerHour": 50.0 },
  "buckets": [ { "start": "2026-10-01T10:00:00Z", "stats": { "count": 4, ... } }, ... ] }
```

`stddev` is the population standard deviation; `trendPerHour` is the slope of a least-squares
line (value units per hour). For an empty range only the counts are set (others are `null`);
`trendPerHour` is `null` with fewer than two distinct timestamps.
**Side effects:** none.
**Errors:** `400` missing/malformed parameter, `from` after `to`, unknown `bucket`; `401`; `404`.

### updateDetectionRule

`PUT /metrics/{metricId}/rule?dryRun=true`

**Body:** same `method`, `params` and `warmUpSamples` fields as registerMetric.

The new rule is replayed over the metric's **most recent 10,000 points** (older points keep their
verdicts). With `dryRun=true` (default) nothing changes; with `dryRun=false` the rule is saved,
the replayed points' verdicts are replaced, and their anomalies are recomputed.

**Response `200`**

```json
{ "metricId": 1, "applied": false, "method": "THRESHOLD", "params": { "upperBound": 30.0 },
  "warmUpSamples": 0, "replayedPoints": 5, "totalPoints": 5, "truncated": false,
  "previousAnomalyCount": 2, "newAnomalyCount": 3, "changedPointCount": 1,
  "changedPoints": [ { "timestamp": "2026-10-01T10:03:00Z", "value": 40.0,
                       "previousAnomaly": false, "newAnomaly": true, "newScore": 10.0 } ] }
```

`changedPoints` lists at most 100 points; `truncated` is true when older points were not replayed.
**Side effects:** none for a dry run; otherwise updates the rule, point verdicts, anomalies and
statistics in one transaction under the metric's lock.
**Errors:** `400` invalid rule; `401`; `404`.

### Call-order constraints

- `registerMetric` must be called first; every other operation needs the returned `metricId` and
  the same `X-Client-Id`.
- For each metric, points must arrive in strictly increasing timestamp order across calls.
- Points submitted after a rule change are judged with the new rule.

### Example usage scenarios

**Server monitoring agent**

1. `POST /metrics` with `{"name":"p95-latency","unit":"ms","method":"ZSCORE"}` → `metricId` 1.
2. Every 10 seconds, `POST /metrics/1/datapoints` with the latest readings; alert when any
   result has `"anomaly": true`.
3. After an incident, `GET /metrics/1/anomalies?from=...&to=...` to reconstruct the timeline.

**Tuning a rule**

1. `PUT /metrics/1/rule` with a candidate rule (dry run) and compare `previousAnomalyCount` with
   `newAnomalyCount`.
2. When satisfied, repeat with `?dryRun=false` to apply it.
3. `GET /metrics/1/summary?from=...&to=...&bucket=day` to check the daily anomaly rate.

### Bad-usage examples

| What the client does                                   | Result | Why |
|--------------------------------------------------------|--------|-----|
| Omits the `X-Client-Id` header                         | `401`  | Every metric belongs to a client; without the ID the service cannot tell whose data it is |
| Uses another client's `metricId`                       | `404`  | Clients are isolated; the service does not reveal that the metric exists |
| Registers `"cpu"` twice for the same client            | `409`  | Names are unique per client (another client may use the same name) |
| Sends `{"method":"EWMA","params":{"alpha":2}}`         | `400`  | `alpha` must be between 0 and 1 |
| Sends `windowSize` to an `EWMA` metric                 | `400`  | Each method only accepts its own parameters |
| Re-sends points it already submitted                   | `409`  | Timestamps must be strictly increasing; nothing from the batch is stored |
| Sends an empty `points` array or more than 1000 points | `400`  | Batches must contain 1–1000 points |
| Queries with `from` after `to`                         | `400`  | Empty, inverted ranges are rejected rather than silently returning nothing |

## Client program

`client/health_agent.py` is the server health monitoring agent from our proposal (Client 1).
One agent runs on each server. It:

- registers the server's metrics (`cpu_percent`, `mem_percent`) with **registerMetric** the
  first time it starts;
- takes a reading every few seconds and sends it with **submitDataPoints**; when the service
  flags a reading it prints an `ALERT` line and appends it to a local alert log, which is where
  a paging system would hook in;
- prints the incident timeline with **queryAnomalies** (`timeline`) and statistics with
  **getMetricSummary** (`summary`);
- replays another detection rule over the stored readings with **updateDetectionRule** (`tune`),
  as a dry run or applied with `--apply`.

The agent is a separate program, not a front end for the service. It has its own job (sampling
the machine, alerting, keeping readings while the service is unreachable and sending them
later), shares no code with the service and only uses the HTTP API documented above. Any other
service that implements these five operations would work: the agent's unit tests run against
`client/tests/fake_service.py`, a second, in-memory implementation of the same API.

### Build and run the client

There is nothing to build. The agent needs Python 3.8 or later and no extra packages. On
Windows type `python` (or `py -3`) instead of `python3`.

```bash
cd client
python3 health_agent.py run --server web-01          # monitor this machine until Ctrl+C
python3 health_agent.py timeline --server web-01     # anomalies of the last 24 hours
python3 health_agent.py summary --server web-01 --bucket hour
python3 health_agent.py tune --server web-01 --metric cpu_percent --method THRESHOLD --param upperBound=90
python3 health_agent.py info --server web-01         # this installation's client ID and metric IDs
```

`run` reads the machine's real CPU and memory utilisation by default. With
`--source file:samples/web-01.csv` it replays recorded readings instead (one row per reading),
which is what the tests and the demo use because the outcome is known in advance.
`--interval` sets the seconds between readings. All options and exit codes are in
[`client/README.md`](client/README.md).

### Connect the client to the service in the cloud

The deployed service is at `https://pulseguard-clp4cuzikq-uk.a.run.app`. Pass it with
`--base-url` or set it once per terminal:

```bash
export PULSEGUARD_URL=https://pulseguard-clp4cuzikq-uk.a.run.app
python3 health_agent.py run --server web-01 --source file:samples/web-01.csv --interval 2
```

Without either, the agent talks to a local service at `http://localhost:8080`.

To try the client without installing anything, open [Google Cloud Shell](https://shell.cloud.google.com)
(Python is preinstalled) and run:

```bash
git clone https://github.com/yuqiz7/PulseGuard.git && cd PulseGuard/client
export PULSEGUARD_URL=https://pulseguard-clp4cuzikq-uk.a.run.app
python3 health_agent.py run --server my-server --source file:samples/web-01.csv --interval 1
python3 health_agent.py timeline --server my-server
```

### Multiple client instances

Any number of agents can use the service at the same time from different machines. The service
tells them apart by the `X-Client-Id` header:

- Every request must carry `X-Client-Id`; a request without it is rejected with `401`.
- registerMetric stores the caller's ID with the metric (`metric.client_id`). Every data point
  and anomaly belongs to exactly one metric, so everything the service stores can be traced
  back to the instance that sent it.
- Every other operation looks the metric up by metric ID **and** client ID. An instance that
  uses another instance's metric ID gets `404`, so instances cannot read or change each other's
  data. Two instances may use the same metric name; each gets its own metric.

The agent creates its ID the first time it starts: `health-agent-<server name>-<6 random hex
digits>`, for example `health-agent-web-01-3f9a2c`. It keeps the ID, together with the metric
IDs returned by registerMetric, in `~/.pulseguard-agent/<server name>.json`. So:

- two machines get two different IDs, even if both use the same `--server` name;
- an instance keeps its ID and its metrics when it is restarted;
- two instances on one machine need different `--server` names (or different `--state-dir`
  folders);
- `--client-id` sets the ID by hand for a new installation.

The service has no operation to look up a metric by name, which is why the agent keeps the
metric IDs in that file. Concurrent requests are safe because each batch runs in one
transaction that locks the metric's statistics row (see [Data model](#data-model)).

### Client unit tests

```bash
python3 -m unittest discover -s client/tests -v
```

48 tests, run in CI. They replace the service with the in-memory test double
`client/tests/fake_service.py`, so they need neither a running service nor a network.

## End-to-end tests

The end-to-end tests run the real client against a running service and check both what the
client prints and what the service stored.

**Automated:** `client/e2e/run_e2e.py` starts the agent as separate processes, exactly as an
operator would. Inputs are the recorded readings in `client/samples/`, so every expected value
is fixed. Each run creates new client IDs, so it can be repeated against the same database.

```bash
./mvnw spring-boot:run -Dspring-boot.run.profiles=h2            # terminal 1: start the service
python3 client/e2e/run_e2e.py --base-url http://localhost:8080  # terminal 2
python3 client/e2e/run_e2e.py --base-url https://pulseguard-clp4cuzikq-uk.a.run.app --report e2e-report.txt
```

CI runs it on every pull request after the Postman collections.

| Test | Input | Expected outcome |
|---|---|---|
| Run registers metrics and alerts | `run` with `web-01.csv` (24 readings, CPU reading 18 is 97) | 2 metrics registered, 48 values delivered, exactly one `ANOMALY` (CPU 97), one line in the alert log |
| Timeline | `timeline` | 1 CPU anomaly with value 97, method `ZSCORE`, score above 3; 0 memory anomalies |
| Summary | `summary --bucket hour` | count 24, 1 anomaly, min 27, max 97, mean 35.67; bucket counts add up to 24 |
| Rule dry run | `tune --method THRESHOLD --param upperBound=35` | `applied` false, anomalies would go from 1 to 8, 7 readings change, stored anomalies still 1 |
| Rule applied | same with `--apply` | stored anomalies are the 8 readings above 35, all `THRESHOLD` |
| Restart | `run` with `web-01-later.csv` (5 readings) | no new registration, 0 anomalies (35 is not above 35), summary count 29 |
| Invalid rule | `tune --method EWMA --param alpha=2` | service answers `400`; client exits with code 1 and shows the message |
| Two instances at the same time | `web-01.csv` and `web-02.csv` started together from two state folders | different client IDs; web-01 has 1 CPU anomaly, web-02 has 1 memory anomaly (94); web-02 gets `404` for web-01's metric ID in `timeline`, `summary` and `tune` |
| Same server name on two machines | both called `web-01` | two client IDs, separate metric IDs, each summary counts only its own 24 readings |
| Service unreachable | `run` against a closed port | exit code 3, `Cannot reach the service` |

**By hand:** [`client/e2e/CHECKLIST.md`](client/e2e/CHECKLIST.md) is the same session as a
17-step checklist for two machines against the deployed service, with the exact command and the
expected result for every step.

## Data model

| Table               | Columns                                                                                              |
|---------------------|------------------------------------------------------------------------------------------------------|
| `metric`            | id, client_id, name, unit, method, params (JSON), warm_up_samples, created_at; unique (client_id, name) |
| `data_point`        | id, metric_id, ts, point_value, is_anomaly, score; index (metric_id, ts)                            |
| `metric_statistics` | metric_id (PK), sample_count, ewma, ewma_variance, last_ts                                           |
| `anomaly`           | id, metric_id, ts, point_value, score, expected_low, expected_high, method; index (metric_id, ts)   |

Detection parameter keys and defaults are defined in
`src/main/java/edu/columbia/pulseguard/detection/RuleParams.java`.

**Concurrency:** ingestion and rule updates lock the metric's `metric_statistics` row
(`MetricStatisticsRepository.findByIdForUpdate`, JPA `PESSIMISTIC_WRITE`) inside one transaction,
so concurrent batches for the same metric are processed one at a time.

## Tools and configuration files

| Purpose                     | Tool                                           | Configuration                              |
|-----------------------------|------------------------------------------------|--------------------------------------------|
| Build / dependencies        | Maven (Maven Wrapper)                          | `pom.xml`, `.mvn/wrapper/`                 |
| Unit test runner            | JUnit 5                                        | `pom.xml` (spring-boot-starter-test)       |
| Mocking                     | Mockito                                        | `pom.xml` (spring-boot-starter-test)       |
| Repository tests            | Spring `@DataJpaTest` with in-memory H2        | `src/test/resources/application.properties` |
| API tests                   | Postman (run headless with Newman)             | `postman/PulseGuard.postman_collection.json` |
| Client program              | Python 3 (standard library only)               | `client/health_agent.py`                   |
| Client unit tests           | Python `unittest` with an in-memory test double of the API | `client/tests/`                |
| End-to-end tests            | Python `unittest` driving the client against a running service; manual checklist | `client/e2e/run_e2e.py`, `client/e2e/CHECKLIST.md` |
| Branch coverage             | JaCoCo                                         | `pom.xml`; report: `reports/jacoco/index.html` |
| Style checker               | Checkstyle, Google Java Style (`google_checks.xml`) | `pom.xml`; report: `reports/checkstyle-result.xml` |
| Continuous integration      | GitHub Actions: `./mvnw verify` and the client unit tests, then the Postman collections and the end-to-end tests against a running service | `.github/workflows/ci.yml` |
| Local database              | PostgreSQL 16 in Docker                        | `docker-compose.yml`                       |
| Container image             | Docker (multi-stage: Maven Wrapper build, JRE runtime) | `Dockerfile`, `.dockerignore`      |
| Hosting                     | GCP Cloud Run + Cloud SQL for PostgreSQL       | see [Deploy to Google Cloud](#deploy-to-google-cloud-cloud-run--cloud-sql) |
| Project management          | GitHub Projects + Issues                       | link at the top of this README             |

## Project structure

```
src/main/java/edu/columbia/pulseguard/
  PulseGuardApplication.java   Spring Boot entry point
  api/                         Error types, error JSON body, global exception handler, header names
  controller/                  REST controllers (ingestion: registerMetric, submitDataPoints;
                               queries: queryAnomalies, getMetricSummary, updateDetectionRule)
  dto/                         Request and response bodies
  detection/                   Detection engine (DetectionEngine: z-score, EWMA, threshold), its
                               contract types, parameter keys and rule validation
  model/                       JPA entities: Metric, DataPoint, MetricStatistics, Anomaly
  repository/                  Spring Data repositories
  service/                     One service per operation; MetricLookupService performs the shared
                               client/ownership checks
src/test/java/...              Tests, mirroring the main package structure
postman/                       API test collection (CI) and demo collection
client/                        Client program (server health agent)
  health_agent.py              The agent
  samples/                     Recorded readings used by the tests and the demo
  tests/                       Unit tests and the in-memory test double of the API
  e2e/                         End-to-end tests (run_e2e.py) and the manual checklist
Dockerfile                     Container image used by Cloud Run
```

## Third-party code

No third-party source code is included in this repository. All libraries are downloaded by Maven
as declared in `pom.xml`. The Maven Wrapper scripts (`mvnw`, `mvnw.cmd`,
`.mvn/wrapper/maven-wrapper.properties`) are the standard Apache Maven Wrapper 3.3.4
(https://maven.apache.org/wrapper/), copied from the course template repository.

## AI usage

Code generated or debugged with AI, including test code, is marked with a comment directly above
the class (Java) or at the top of the file (Python, Dockerfile):

```java
// AI-generated: <tool>
```

```python
# AI-generated: <tool>
```

| Member     | Tool               | Purpose | Representative prompts | Tokens |
|------------|--------------------|---------|------------------------|--------|
| Yuqi Zhang | Claude (claude.ai) | Iteration 2: generated the client program (`client/health_agent.py`), its unit tests and test double, the end-to-end tests and checklist, and the CI steps that run them; reviewed and run through CI (unit and end-to-end tests) before merging | "Check our repo against the second iteration rubric and build the missing client: the server health agent from our proposal, with unit tests and end-to-end tests" | Counted at the iteration-2 tag |
| Yuqi Zhang | Claude (claude.ai) | T3: Cloud Run deployment (`Dockerfile`, Cloud SQL connector, deployment steps) and the demo Postman collection; reviewed and verified against the deployed service | "Deploy PulseGuard to Cloud Run with Cloud SQL and write a demo that shows it serving several unrelated client backends" | Counted at Iteration 2 |
| Yuqi Zhang | Claude (claude.ai) | Generated the initial code from our T2 plan (build setup, entities, repositories, detection engine, endpoints, tests, CI, Postman collection, API docs); reviewed, ran through CI and fixed failing tests before merging | "Implement Area N of our T2 plan following Google Java Style, with unit, repository and API tests" | ≈111M total (≈0.4M output; most of the rest is the conversation context re-read on each turn) |
