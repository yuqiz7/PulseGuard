# End-to-end checklist: two client instances against the deployed service

`run_e2e.py` in this folder runs the end-to-end tests automatically (CI runs it on every pull
request). This checklist is the same session done by hand from two different machines against
the service in the cloud. It uses the recorded readings in `client/samples/`, so the inputs and
the expected results are the same every time.

## Before each pass

1. Two machines, **A** and **B**, each with Python 3.8+ and a clone of this repository. (Google
   Cloud Shell works as one of them.) On Windows type `python` instead of `python3`.
2. On both machines open a terminal in the `client` folder and set the service URL:
   - macOS, Linux, Cloud Shell, Git Bash: `export PULSEGUARD_URL=https://pulseguard-clp4cuzikq-uk.a.run.app`
   - Windows PowerShell: `$env:PULSEGUARD_URL = "https://pulseguard-clp4cuzikq-uk.a.run.app"`
3. On both machines delete the agent's state folder so that both start as new instances:
   `~/.pulseguard-agent` (on Windows `C:\Users\<name>\.pulseguard-agent`). Skip this if the
   folder does not exist.

## Steps

Start step 2 while step 1 is still running, so that both instances talk to the service at the
same time.

| # | Machine | Command | Expected result |
|---|---|---|---|
| 1 | A | `python3 health_agent.py run --server web-01 --source file:samples/web-01.csv --interval 2` | Two lines starting with `Registered`. Reading 18 shows `cpu_percent=97 ANOMALY`, followed by one line starting with `ALERT`. No other reading shows `ANOMALY`. Last line: `24 readings taken, 48 values delivered, 1 flagged as anomalies, 0 not delivered`. |
| 2 | B | `python3 health_agent.py run --server web-02 --source file:samples/web-02.csv --interval 2` | Two lines starting with `Registered`. Reading 16 shows `mem_percent=94 ANOMALY`, followed by one `ALERT` line. Last line: `24 readings taken, 48 values delivered, 1 flagged as anomalies, 0 not delivered`. |
| 3 | A | `python3 health_agent.py info --server web-01` | `Client ID: health-agent-web-01-` followed by 6 characters. Write down the metric number shown for `cpu_percent`. |
| 4 | B | `python3 health_agent.py info --server web-02` | `Client ID: health-agent-web-02-` followed by 6 characters, different metric numbers than on A. |
| 5 | A | `python3 health_agent.py timeline --server web-01` | `cpu_percent`: 1 anomaly, `value=97 ... method=ZSCORE`. `mem_percent`: 0. |
| 6 | B | `python3 health_agent.py timeline --server web-02` | `cpu_percent`: 0. `mem_percent`: 1 anomaly, `value=94 ... method=ZSCORE`. |
| 7 | B | `python3 health_agent.py timeline --server web-02 --metric-id <cpu_percent number from step 3>` | `The service rejected the request (404 Not Found): Metric <number> not found`. B cannot read A's data. |
| 8 | A | `python3 health_agent.py summary --server web-01 --metric cpu_percent --bucket hour` | `overall: count=24 anomalies=1 mean=35.67 stddev=13.24 min=27 max=97`, then one line per hour (one or two lines) whose counts add up to 24. |
| 9 | A | `python3 health_agent.py tune --server web-01 --metric cpu_percent --method THRESHOLD --param upperBound=35` | `Dry run for web-01 / cpu_percent`, `anomalies 1 -> 8; 7 readings change`, seven lines with `ok -> anomaly`, last line `Nothing was changed. Add --apply to save this rule.` |
| 10 | A | `python3 health_agent.py timeline --server web-01 --metric cpu_percent` | Still 1 anomaly (the dry run changed nothing). |
| 11 | A | `python3 health_agent.py tune --server web-01 --metric cpu_percent --method THRESHOLD --param upperBound=35 --apply` | `Applied rule for web-01 / cpu_percent`, `anomalies 1 -> 8; 7 readings change`. |
| 12 | A | `python3 health_agent.py timeline --server web-01 --metric cpu_percent` | 8 anomalies with values 36, 39, 38, 37, 36, 97, 38, 36, each with `expected=<= 35  method=THRESHOLD`. |
| 13 | A | `python3 health_agent.py run --server web-01 --source file:samples/web-01-later.csv --interval 1` | Two lines starting with `Using metric`, none starting with `Registered`. No `ANOMALY`. Last line: `5 readings taken, 10 values delivered, 0 flagged as anomalies, 0 not delivered`. |
| 14 | A | `python3 health_agent.py summary --server web-01 --metric cpu_percent` | `overall: count=29 anomalies=8`: the service kept the 24 earlier readings and added 5. |
| 15 | A | `python3 health_agent.py tune --server web-01 --metric mem_percent --method EWMA --param alpha=2` | `The service rejected the request (400 Bad Request): alpha must be between 0 and 1 (exclusive)`. |
| 16 | B | `python3 health_agent.py timeline --server web-02` | Same as step 6: nothing A did in steps 9 to 15 changed B's data. |
| 17 | A | `python3 health_agent.py run --server web-01 --source file:samples/web-01.csv --base-url http://localhost:9` | `Cannot reach the service at http://localhost:9: ...`; nothing is sent. |

## What each step covers

| Service operation | Steps |
|---|---|
| registerMetric | 1, 2 (and 13: not called again for an installation that already registered) |
| submitDataPoints | 1, 2, 13 |
| queryAnomalies | 5, 6, 7, 10, 12, 16 |
| getMetricSummary | 8, 14 |
| updateDetectionRule | 9 (dry run), 11 (apply), 15 (invalid rule) |
| Several instances at the same time, kept apart | 1 with 2, 3 with 4, 7, 16 |
| Data kept by the service between client runs | 13, 14 |
| Service not reachable | 17 |
