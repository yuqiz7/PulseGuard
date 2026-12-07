# PulseGuard health agent

A server health monitoring agent that uses the PulseGuard API. One agent runs on each server:
it sends the server's CPU and memory readings to the service, raises an alert when the service
flags a reading, and shows the incident timeline, statistics and rule changes afterwards.

The main README explains how the agent fits into the project, how the service tells several
agents apart, and how the end-to-end tests work. This page is the command reference.

## Requirements

Python 3.8 or later. No packages to install. On Windows, type `python` (or `py -3`) instead of
`python3`.

## Commands

Run them from this folder. Every command accepts `--base-url`, `--server` and `--state-dir`;
`python3 health_agent.py <command> --help` lists all options.

| Command | What it does | Service operation |
|---|---|---|
| `run` | Registers this server's metrics on first start, then takes a reading every `--interval` seconds, sends it and prints an `ALERT` line for every flagged reading | registerMetric, submitDataPoints |
| `timeline` | Lists the anomalies recorded for this server (`--since 24h`, or `--from`/`--to`) | queryAnomalies |
| `summary` | Prints count, anomalies, mean, min, max and trend, optionally per `--bucket hour` or `day` | getMetricSummary |
| `tune` | Replays another detection rule over the stored readings; `--apply` saves it | updateDetectionRule |
| `info` | Shows this installation's client ID and metric IDs (does not call the service) | none |

```bash
export PULSEGUARD_URL=https://pulseguard-clp4cuzikq-uk.a.run.app

python3 health_agent.py run --server web-01                     # this machine, until Ctrl+C
python3 health_agent.py run --server web-01 --source file:samples/web-01.csv --interval 2
python3 health_agent.py timeline --server web-01
python3 health_agent.py summary --server web-01 --metric cpu_percent --bucket hour
python3 health_agent.py tune --server web-01 --metric cpu_percent --method THRESHOLD --param upperBound=90
python3 health_agent.py tune --server web-01 --metric cpu_percent --method THRESHOLD --param upperBound=90 --apply
python3 health_agent.py info --server web-01
```

## Where the readings come from

- `--source system` (default): CPU and memory utilisation of the machine the agent runs on
  (Linux and WSL read `/proc`, macOS uses the load average and `vm_stat`, Windows uses the
  Windows API).
- `--source file:<readings.csv>`: replays recorded readings, one row per reading. The header
  row names the metrics. `samples/` has three files with known contents, used by the tests and
  the demo: `web-01.csv` (CPU spike at reading 18), `web-02.csv` (memory spike at reading 16)
  and `web-01-later.csv` (five steady readings).

New metrics are registered with the service defaults (`ZSCORE`, window 30, threshold 3, warm-up
10). `--method`, `--param name=number` and `--warm-up` change that for metrics registered by
this run.

## Files the agent writes

Both are in `~/.pulseguard-agent/` (on Windows `C:\Users\<name>\.pulseguard-agent\`); set
`--state-dir` or `PULSEGUARD_AGENT_HOME` to use another folder.

- `<server>.json`: this installation's client ID and the metric IDs the service returned.
  Delete it to start over as a new instance.
- `<server>-alerts.log`: one line per alert (`--alert-log` changes the location).

The state file also keeps the time of the last reading sent to each service, so a restarted agent
never stamps a reading at or before one it already sent.

A server name with characters other than letters, digits, `.`, `_` and `-` (or longer than 40
characters) is stored under a cleaned-up name plus a short hash of the original, so two different
names never share a state file or client ID.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | The service rejected a request (the message shows its status and explanation) |
| 2 | Wrong command line, missing state or unreadable readings file; nothing was sent |
| 3 | The service could not be reached |

During `run`, readings taken while the service is unreachable are kept (up to 1000 per metric)
and sent together once it answers again.

## Tests

```bash
python3 -m unittest discover -s client/tests -v          # from the repository root
python3 client/e2e/run_e2e.py --base-url http://localhost:8080
```

The unit tests use `tests/fake_service.py`, an in-memory stand-in for the service, so they need
no running service. The end-to-end tests need a running service; see the main README.

## Troubleshooting

- `CERTIFICATE_VERIFY_FAILED` on macOS with Python from python.org: run
  `Install Certificates.command` from the Python folder in Applications, or use
  `/usr/bin/python3`.
- `Cannot read system metrics on this machine`: use a readings file with `--source file:...`.
