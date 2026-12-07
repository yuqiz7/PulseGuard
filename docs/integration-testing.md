# PostgreSQL integration tests

The service runs on PostgreSQL (Cloud SQL), but `./mvnw test` uses an in-memory H2 database.
These tests run the code against a real PostgreSQL 16, to check what H2 cannot show us.
The partitions and boundaries of the tests that run on both databases are listed in
[testing.md](testing.md).

## How they run

- **CI:** the `postgres-tests` job in `.github/workflows/ci.yml` starts a PostgreSQL 16 service
  container and runs the whole test suite against it, on every pull request and push to `main`.
- **Locally:** see "Integration tests against PostgreSQL" in the [README](../README.md).
- **Profile:** `SPRING_PROFILES_ACTIVE=postgres` loads
  `src/test/resources/application-postgres.properties`. It also stops `@DataJpaTest` from
  replacing the database with H2, and `PostgresDatabaseGuardTest` fails if that ever happens.
- **PostgreSQL-only tests** are in `src/test/java/edu/columbia/pulseguard/integration/`. Without
  the profile they are skipped.
- **Shared database:** all test classes use one database. Tests that commit rows delete them
  afterwards, and the repository tests clear their table inside a transaction that is rolled
  back, so no test depends on the order the classes run in.

## What they cover

The existing repository and whole-application tests run unchanged against PostgreSQL. The tests
below are in addition to them.

### Persistence (`PostgresPersistenceTest`)

Requests go through the whole application; the tests then read the tables directly.

| Test | Checks |
|---|---|
| `schemaHasUniqueConstraintAndIndexes` | The unique (client, name) constraint and both (metric, timestamp) indexes exist |
| `ruleParametersAreStoredAsJsonText` | Default rule parameters are stored as JSON |
| `acceptedBatchStoresPointsAnomaliesAndStatistics` | A batch updates the points, anomalies and statistics tables |
| `rejectedBatchStoresNothing` | A batch rejected with `409` changes nothing |
| `microsecondTimestampsSurviveTheRoundTrip` | Microsecond timestamps are returned as sent, and sending one again is rejected |
| `timestampsThatDifferBelowOneMicrosecondCannotBeStoredTwice` | Digits finer than a microsecond cannot be used to store a timestamp twice |
| `applyingNewRuleReplacesStoredAnomalies` | Applying a rule replaces stored anomalies and point verdicts |
| `nulCharacterInNameOrUnitIsBadRequest` | A NUL character in `name` or `unit` is rejected with `400` |

### Concurrency (`PostgresConcurrencyTest`)

Each test keeps a transaction open that holds a lock and starts the competing work on other
threads. Tests of blocked work wait until PostgreSQL's `pg_locks` view shows the threads waiting,
so the order of events is fixed without sleeping for a guessed time.

| Test | Checks |
|---|---|
| `batchWaitsUntilTheMetricLockIsReleased` | Ingestion waits for the metric's lock |
| `lockOnOneMetricDoesNotBlockAnotherMetric` | Other metrics are not blocked |
| `identicalConcurrentBatchesAreStoredOnlyOnce` | Of three identical batches one is stored, two get a conflict, and the statistics count one point |
| `ruleUpdateWaitsUntilTheMetricLockIsReleased` | Rule updates use the same lock |
| `registeringNameTakenByUncommittedRequestIsConflict` | Losing a registration race is a conflict |
| `batchThatWaitedForRuleUpdateIsJudgedByTheNewRule` | A batch that waited for a rule change is judged with the new rule |
| `ruleUpdateThatWaitedForAnotherIsStillSaved` | A rule update that waited for another one is not lost |

## Bugs found

Writing these tests exposed four bugs. Each test named below failed before its fix.

| Bug | Found by | Before | Fix |
|---|---|---|---|
| NUL character in a metric name or unit | `nulCharacterInNameOrUnitIsBadRequest` | PostgreSQL refused the byte and the request failed with an unhandled database error (`500`) | `RegisterMetricRequest` rejects it with `400` |
| Timestamps finer than a microsecond | `timestampsThatDifferBelowOneMicrosecondCannotBeStoredTwice` | The database dropped the extra digits, so the same timestamp could be sent and stored twice | `DataPointInput` drops them before the order check |
| Two registrations of the same name at once | `registeringNameTakenByUncommittedRequestIsConflict`, `MetricRegistrationServiceTest.nameTakenByConcurrentRequestIsConflict` | Both passed the duplicate check and the second failed on the unique constraint (`500`) | `MetricRegistrationService` reports that violation as `409` |
| Metric not re-read after waiting for the lock | `batchThatWaitedForRuleUpdateIsJudgedByTheNewRule`, `ruleUpdateThatWaitedForAnotherIsStillSaved` | A waiting batch was judged with the old rule, and a waiting rule update could be silently lost | Ingestion and rule updates read the metric again after taking the lock |
