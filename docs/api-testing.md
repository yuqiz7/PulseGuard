# API tests

The API tests call the running service over HTTP, the way a client program does. They are Postman
collections in `postman/`, run headless by Newman in CI against the packaged service.

| Collection | Purpose | Requests |
|---|---|---|
| `PulseGuard-partitions.postman_collection.json` | One request per equivalence partition or boundary value of every input of every endpoint, listed in the tables below | 156 |
| `PulseGuard.postman_collection.json` | The main use of each endpoint in the order a client calls them | 22 |
| `PulseGuard-demo.postman_collection.json` | Three unrelated client programs using the service, as shown in the demo | 15 |

## How the partitions were chosen

For each endpoint we listed its inputs: the `X-Client-Id` header, the `metricId` path variable,
the query parameters, and each field of the JSON body. Each input was split into valid and invalid
partitions from the API documentation in the README. Where a partition is a range we test the
values on both sides of each boundary (for example a batch of 0, 1, 1000 and 1001 points). Each
row below is one partition and names the request that covers it. A request changes one input and
keeps the others valid, so a failure points at one partition.

Requests named `setup:` create the data a folder needs, and requests named `check:` read the state
back after a rejected or dry-run request to confirm that nothing was stored. The last folder,
`multiple clients`, runs two client IDs against the same service and checks that neither can see
or change the other's metrics.

Every run creates two new client IDs, so the collection can be repeated against the same database,
including the deployed service.

## Running

```bash
# service on localhost:8080
npx newman run postman/PulseGuard-partitions.postman_collection.json

# any other instance, for example the Cloud Run deployment
npx newman run postman/PulseGuard-partitions.postman_collection.json --env-var baseUrl=<service URL>
```

In Postman: import the collection, set the `baseUrl` collection variable if needed, and run the
whole collection in order. CI runs all three collections on every pull request and uploads the
Newman result of this collection as the `api-partition-report` artifact.

## Partitions and the requests that cover them

### registerMetric

`POST /metrics`

| Input | Partition | Kind | Expected | Request in the collection |
|---|---|---|---|---|
| name | length 1 | valid, lower boundary | 201 | name: 1 character (lower boundary) |
| name | length 100 | valid, upper boundary | 201 | name: 100 characters (upper boundary) |
| name | length 101 | invalid, just above boundary | 400 | name: 101 characters |
| name | empty | invalid, just below boundary | 400 | name: empty string |
| name | blank | invalid | 400 | name: only spaces |
| name | missing | invalid | 400 | name: missing |
| name | padded with spaces | valid, stored trimmed | 201 | name: surrounding spaces are trimmed |
| name | already used by this client | invalid | 409 | name: duplicate for the same client |
| name | used by a different client | valid | 201 | name: same name for another client |
| unit | length 50 | valid, upper boundary | 201 | unit: 50 characters (upper boundary) |
| unit | length 51 | invalid, just above boundary | 400 | unit: 51 characters |
| unit | absent | valid | 201 | name: 1 character (lower boundary) |
| method | ZSCORE, no params | valid | 201, defaults 30 / 3 / warm-up 10 | method: ZSCORE with defaults |
| method | EWMA, no params | valid | 201, defaults 0.3 / 3 / warm-up 10 | method: EWMA with defaults |
| method | THRESHOLD, lowerBound only | valid | 201, warm-up 0 | method: THRESHOLD with one bound |
| method | not one of the three | invalid | 400 | method: unknown value |
| method | missing | invalid | 400 | method: missing |
| ZSCORE windowSize | 2 | valid, lower boundary | 201 | ZSCORE windowSize: 2 (lower boundary) |
| ZSCORE windowSize | 1 | invalid, just below boundary | 400 | ZSCORE windowSize: 1 |
| ZSCORE windowSize | 10000 | valid, upper boundary | 201 | ZSCORE windowSize: 10000 (upper boundary) |
| ZSCORE windowSize | 10001 | invalid, just above boundary | 400 | ZSCORE windowSize: 10001 |
| ZSCORE windowSize | 2.5 | invalid | 400 | ZSCORE windowSize: not a whole number |
| ZSCORE zThreshold | 0.1 | valid, near boundary | 201 | ZSCORE zThreshold: small positive |
| ZSCORE zThreshold | 0 | invalid, boundary | 400 | ZSCORE zThreshold: 0 |
| params keys | key not allowed for the method | invalid | 400 | ZSCORE: parameter of another method |
| params values | null | invalid | 400 | params: null value |
| params values | not a number | invalid | 400 | params: text value |
| EWMA alpha | 0.01 | valid, near lower boundary | 201 | EWMA alpha: 0.01 (inside, near 0) |
| EWMA alpha | 0.99 | valid, near upper boundary | 201 | EWMA alpha: 0.99 (inside, near 1) |
| EWMA alpha | 0 | invalid, lower boundary (exclusive) | 400 | EWMA alpha: 0 |
| EWMA alpha | 1 | invalid, upper boundary (exclusive) | 400 | EWMA alpha: 1 |
| EWMA tolerance | 0 | invalid, boundary | 400 | EWMA tolerance: 0 |
| EWMA tolerance | -1 | invalid | 400 | EWMA tolerance: negative |
| THRESHOLD bounds | lower < upper | valid | 201 | THRESHOLD: both bounds, lower < upper |
| THRESHOLD bounds | lower = upper | invalid, boundary | 400 | THRESHOLD: lower equals upper |
| THRESHOLD bounds | lower > upper | invalid | 400 | THRESHOLD: lower above upper |
| THRESHOLD bounds | neither given | invalid | 400 | THRESHOLD: no bounds |
| THRESHOLD bounds | only one given | valid | 201 | method: THRESHOLD with one bound |
| warmUpSamples | 0 | valid, lower boundary | 201 | warmUpSamples: 0 (lower boundary) |
| warmUpSamples | -1 | invalid, just below boundary | 400 | warmUpSamples: -1 |
| warmUpSamples | 10000 | valid, upper boundary | 201 | warmUpSamples: 10000 (upper boundary) |
| warmUpSamples | 10001 | invalid, just above boundary | 400 | warmUpSamples: 10001 |
| warmUpSamples | absent | valid, default per method | 201 | method: ZSCORE with defaults |
| X-Client-Id | header missing | invalid | 401 | X-Client-Id: missing |
| X-Client-Id | blank | invalid | 401 | X-Client-Id: blank |
| X-Client-Id | length 100 | valid, upper boundary | 201 | X-Client-Id: 100 characters (upper boundary) |
| X-Client-Id | length 101 | invalid, just above boundary | 400 | X-Client-Id: 101 characters |
| body | not valid JSON | invalid | 400 | body: malformed JSON |
| body | empty | invalid | 400 | body: empty |
| body | Content-Type text/plain | invalid | 415 | body: not JSON content type |

### submitDataPoints

`POST /metrics/{metricId}/datapoints`

| Input | Partition | Kind | Expected | Request in the collection |
|---|---|---|---|---|
| points | 1 point | valid, lower boundary | 200 | batch: 1 point (lower boundary), value inside the bounds |
| value (THRESHOLD) | = upper bound, = lower bound, above, below | valid; boundary values normal, outside flagged | 200 | value: on the bounds and just outside them |
| points | 0 points | invalid, just below boundary | 400 | batch: 0 points |
| points | field missing | invalid | 400 | batch: points missing |
| points | contains null | invalid | 400 | batch: null entry |
| value | missing | invalid | 400 | value: missing |
| value | null | invalid | 400 | value: null |
| value | not a number | invalid | 400 | value: text |
| value | NaN | invalid | 400 | value: NaN |
| value | infinite | invalid | 400 | value: Infinity |
| value | just above 1e100 | invalid, just above boundary | 400 | value: just above 1e100 |
| value | just below -1e100 | invalid, just below boundary | 400 | value: just below -1e100 |
| value | largest finite double | invalid | 400 | value: largest finite double |
| timestamp | missing | invalid | 400 | timestamp: missing |
| timestamp | not a timestamp | invalid | 400 | timestamp: not ISO-8601 |
| timestamp | = latest stored | invalid, boundary | 409 | timestamp: equal to the latest stored one |
| timestamp | < latest stored | invalid | 409 | timestamp: earlier than the latest stored one |
| timestamp | duplicate in the batch | invalid | 409 | timestamp: repeated inside one batch |
| timestamp | one valid point, one stale point | invalid, nothing stored | 409 | timestamp: one stale point rejects the whole batch |
| timestamp | > latest stored, unordered in the batch | valid, sorted first | 200 | timestamp: unordered batch after the latest stored one |
| value | 1e100, -1e100 | valid, boundaries | 200 | value: 1e100 and -1e100 (boundaries) |
| points | 1001 points | invalid, just above boundary | 400 | batch: 1001 points |
| points | 1000 points | valid, upper boundary | 200 | batch: 1000 points (upper boundary) |
| value (ZSCORE) | during warm-up; after warm-up above and below the z limit | valid; three detection outcomes | 200 | ZSCORE: warm-up, spike and normal value |
| value (EWMA) | during warm-up; after warm-up inside and outside the tolerance | valid; three detection outcomes | 200 | EWMA: warm-up, normal values and spike |
| metricId | another client's metric | invalid | 404 | metricId: belongs to another client |
| metricId | unknown ID | invalid | 404 | metricId: does not exist |
| metricId | 0 | invalid, boundary | 404 | metricId: 0 |
| metricId | not a number | invalid | 400 | metricId: not a number |
| X-Client-Id | header missing | invalid | 401 | X-Client-Id: missing |
| X-Client-Id | length 101 | invalid, just above boundary | 400 | X-Client-Id: 101 characters |
| body | not valid JSON | invalid | 400 | body: malformed JSON |

### queryAnomalies

`GET /metrics/{metricId}/anomalies`

| Input | Partition | Kind | Expected | Request in the collection |
|---|---|---|---|---|
| from / to | from < to, range contains anomalies | valid | 200 | range: covers all data, defaults for minScore and limit |
| from / to | range contains part of the data | valid | 200 | range: first day only |
| from / to | from = to | valid, boundary (inclusive) | 200 | range: from equals to, on an anomaly |
| from / to | range contains no data | valid | 200, empty list | range: before any data |
| from / to | from > to | invalid | 400 | range: from after to |
| from / to | from missing | invalid | 400 | range: from missing |
| from / to | to missing | invalid | 400 | range: to missing |
| from / to | not a timestamp | invalid | 400 | range: from is not a timestamp |
| minScore | 0 | valid, lower boundary | 200 | minScore: 0 (lower boundary) |
| minScore | = a stored score | valid, boundary (inclusive) | 200 | minScore: equal to an anomaly's score |
| minScore | between stored scores | valid | 200 | minScore: just above an anomaly's score |
| minScore | > every stored score | valid | 200, empty list | minScore: above every score |
| minScore | -0.1 | invalid, just below boundary | 400 | minScore: negative |
| minScore | not a number | invalid | 400 | minScore: text |
| limit | 1 | valid, lower boundary | 200 | limit: 1 (lower boundary) |
| limit | 0 | invalid, just below boundary | 400 | limit: 0 |
| limit | 1000 | valid, upper boundary | 200 | limit: 1000 (upper boundary) |
| limit | 1001 | invalid, just above boundary | 400 | limit: 1001 |
| limit | not a number | invalid | 400 | limit: text |
| metricId | another client's metric | invalid | 404 | metricId: belongs to another client |
| metricId | unknown ID | invalid | 404 | metricId: does not exist |
| metricId | not a number | invalid | 400 | metricId: not a number |
| X-Client-Id | header missing | invalid | 401 | X-Client-Id: missing |

### getMetricSummary

`GET /metrics/{metricId}/summary`

| Input | Partition | Kind | Expected | Request in the collection |
|---|---|---|---|---|
| bucket | absent | valid | 200, overall only | bucket: absent |
| bucket | hour | valid | 200 | bucket: hour |
| bucket | 1h | valid, alias | 200 | bucket: 1h |
| bucket | day | valid | 200 | bucket: day |
| bucket | 1d | valid, alias | 200 | bucket: 1d |
| bucket | HOUR | valid, case-insensitive | 200 | bucket: upper case |
| bucket | week | invalid | 400 | bucket: unsupported value |
| from / to | from = to, one point | valid, boundary | 200 | range: single point |
| from / to | range contains no data | valid | 200, count 0 | range: before any data |
| from / to | from > to | invalid | 400 | range: from after to |
| from / to | to missing | invalid | 400 | range: to missing |
| from / to | not a timestamp | invalid | 400 | range: to is not a timestamp |
| metricId | another client's metric | invalid | 404 | metricId: belongs to another client |
| metricId | unknown ID | invalid | 404 | metricId: does not exist |
| X-Client-Id | header missing | invalid | 401 | X-Client-Id: missing |

### updateDetectionRule

`PUT /metrics/{metricId}/rule`

| Input | Partition | Kind | Expected | Request in the collection |
|---|---|---|---|---|
| dryRun | absent | valid, default | 200, applied false | dryRun: absent (defaults to a dry run) |
| dryRun | true | valid | 200, applied false | dryRun: true |
| dryRun | not a boolean | invalid | 400 | dryRun: not a boolean |
| method | missing | invalid | 400 | rule: method missing |
| method | not one of the three | invalid | 400 | rule: unknown method |
| params | THRESHOLD, no bounds | invalid | 400 | rule: THRESHOLD without bounds |
| params | ZSCORE windowSize 1 | invalid, just below boundary | 400 | rule: ZSCORE windowSize below the minimum |
| params | EWMA alpha 1 | invalid, boundary (exclusive) | 400 | rule: EWMA alpha on the boundary |
| params | key not allowed for the method | invalid | 400 | rule: parameter of another method |
| warmUpSamples | -1 | invalid, just below boundary | 400 | rule: negative warmUpSamples |
| body | empty | invalid | 400 | rule: body empty |
| dryRun | false | valid | 200, applied true | dryRun: false applies the rule |
| rule | identical to the current rule | valid | 200, no changed points | rule: same rule again |
| rule | different method | valid | 200, old params dropped | rule: switch to another method |
| history | no stored points | valid, boundary | 200 | rule: metric has no data points |
| metricId | another client's metric | invalid | 404 | metricId: belongs to another client |
| metricId | unknown ID | invalid | 404 | metricId: does not exist |
| metricId | not a number | invalid | 400 | metricId: not a number |
| X-Client-Id | header missing | invalid | 401 | X-Client-Id: missing |
