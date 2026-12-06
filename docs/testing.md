# Testing

This document describes how the service's tests are organised, the equivalence partitions and
boundary values chosen for every unit, which test covers which partition, and the bugs the tests
found. All tests named here run with `./mvnw test` and in CI.

The same tests also run against a real PostgreSQL in CI, together with tests that only make
sense on PostgreSQL; see [integration-testing.md](integration-testing.md).

## 1. Test levels

| Level | Tests | What is real | What is replaced |
|---|---|---|---|
| Unit | `detection/*Test`, `model/ParamsConverterTest`, `service/SummaryCalculatorTest`, `service/MetricLookupServiceTest`, `api/GlobalExceptionHandlerTest` | One class or static function | Repositories are Mockito mocks |
| Class | `detection/DetectionEngineTest`, `detection/DetectionContractTest`, `model/EntityModelTest`, `detection/ZscoreDetectorTest`, `detection/EwmaDetectorTest`, `detection/ThresholdDetectorTest` | All methods of one class used together (for example `update` feeding `evaluate`) | Nothing |
| Internal integration | `service/DataIngestionServiceTest`, `service/MetricRegistrationServiceTest`, `service/QueryServicesTest`, `service/RuleUpdateServiceTest` | Service + `MetricLookupService` + `RuleValidator` + `DetectionEngine` + entities | Repositories are Mockito mocks |
| Internal integration | `controller/MetricIngestionControllerTest`, `controller/MetricQueryControllerTest` | Controller + request mapping + bean validation + `GlobalExceptionHandler` | Services are Mockito mocks |
| Internal integration | `controller/IngestionApiIntegrationTest`, `controller/QueryApiIntegrationTest`, `PulseGuardApplicationTests` | The whole application: controllers, services, detection engine, repositories | Database is in-memory H2 |
| External integration | `repository/*RepositoryTest` (`@DataJpaTest`) | Our repository interfaces, entity mappings and queries, run by Hibernate against a SQL database | Database is in-memory H2 in PostgreSQL mode |
| API (over HTTP) | `postman/*.postman_collection.json`, run by Newman in CI; partitions in [api-testing.md](api-testing.md) | The packaged service started as a separate process | Nothing |

Test classes mirror the package of the class they test. Each test class builds its fixture in
one `@BeforeEach` method (the service under test and its mocks) and shares small helper methods
such as `givenOwnedMetric()`, `givenThresholdMetric()`, `givenHistory()` and `point()`, so that
every test only states what is special about its case.

Test doubles:

- Mockito mocks stand in for the four repositories in service tests and for the services in
  controller tests.
- `GlobalExceptionHandlerTest` uses its own small `ProbeController` whose endpoints throw the
  exceptions under test.
- The repository and API integration tests use an in-memory H2 database instead of PostgreSQL
  (`src/test/resources/application.properties`).

## 2. Unit tests: equivalence partitions and boundaries

"V" marks a valid partition and "I" an invalid one. Boundary values are listed as below / at /
above the limit. The last column names the test methods that cover the row.

### RuleValidator.normalizeParams(method, params) — `RuleValidatorTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| `method` | V: `ZSCORE`, `EWMA`, `THRESHOLD` | each value | `zscoreDefaultsAreApplied`, `ewmaKeepsGivenValuesAndFillsMissingOnes`, `thresholdAcceptsSingleBound` |
| `params` | V: `null` (defaults are used) | `null` | `zscoreDefaultsAreApplied` |
| `params` | V: some keys given, the rest filled in | `{alpha: 0.5}` | `ewmaKeepsGivenValuesAndFillsMissingOnes` |
| `params` | I: key that belongs to another method | `alpha` for `ZSCORE` | `rejectsUnknownKeyForMethod` |
| any value | I: `null`, NaN | `null`, `NaN` | `rejectsNullOrNonFiniteValues` |
| any value | I: infinite | `+Infinity`, `-Infinity` | `rejectsInfiniteValues` |
| `windowSize` (whole number, 2 to 10000) | I: below the minimum | 1, 1.999, 0, -30 | `rejectsInvalidWindowSizes`, `rejectsZeroNegativeAndAlmostTwoWindowSizes` |
| `windowSize` | V: at and just above the minimum | 2, 3 | `acceptsWindowSizeBoundaries`, `acceptsWindowSizesJustInsideTheRange` |
| `windowSize` | I: not a whole number | 2.5 | `rejectsInvalidWindowSizes` |
| `windowSize` | V: just below and at the maximum | 9999, 10000 | `acceptsWindowSizesJustInsideTheRange`, `acceptsWindowSizeBoundaries` |
| `windowSize` | I: above the maximum | 10001 | `rejectsInvalidWindowSizes` |
| `zThreshold` (greater than 0) | I: below and at 0 | -0.001, 0 | `zthresholdJustAboveZeroIsAcceptedAndJustBelowIsRejected`, `rejectsNonPositiveZthreshold` |
| `zThreshold` | V: just above 0, default | 0.001, 3 | `zthresholdJustAboveZeroIsAcceptedAndJustBelowIsRejected`, `zscoreDefaultsAreApplied` |
| `alpha` (between 0 and 1, exclusive) | I: at and outside the ends | 0, 1, -0.001, 1.001 | `rejectsAlphaOutsideOpenInterval`, `alphaJustInsideTheIntervalIsAcceptedAndJustOutsideIsRejected` |
| `alpha` | V: just inside the ends, typical | 0.001, 0.999, 0.5 | `alphaJustInsideTheIntervalIsAcceptedAndJustOutsideIsRejected`, `ewmaKeepsGivenValuesAndFillsMissingOnes` |
| `tolerance` (greater than 0) | I: below and at 0 | -1, 0 | `rejectsNonPositiveTolerance`, `toleranceJustAboveZeroIsAcceptedAndZeroIsRejected` |
| `tolerance` | V: just above 0 | 0.001 | `toleranceJustAboveZeroIsAcceptedAndZeroIsRejected` |
| `lowerBound`, `upperBound` | I: neither given | `{}` | `thresholdRequiresAtLeastOneBound` |
| `lowerBound`, `upperBound` | V: only one given | upper 80; lower -5 | `thresholdAcceptsSingleBound`, `thresholdAcceptsLowerBoundOnlyAndBoundsInOrder` |
| `lowerBound`, `upperBound` | V: lower just below upper | 9.999 and 10 | `thresholdAcceptsLowerBoundOnlyAndBoundsInOrder` |
| `lowerBound`, `upperBound` | I: lower equal to upper | 10 and 10 | `thresholdRejectsInvertedBounds` |
| `lowerBound`, `upperBound` | I: lower just above upper | 10.001 and 10 | `thresholdRejectsLowerBoundAboveUpperBound` |

### RuleValidator.normalizeWarmUp(method, warmUpSamples) — `RuleValidatorTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| `warmUpSamples` | V: `null` (default 0 for `THRESHOLD`, 10 otherwise) | `null` with each kind of method | `warmUpDefaultsDependOnMethod` |
| `warmUpSamples` (0 to 10000) | I: below the minimum | -1 | `warmUpOutOfRangeIsRejected` |
| `warmUpSamples` | V: at and just above the minimum | 0, 1 | `warmUpDefaultsDependOnMethod`, `warmUpBoundariesAreAccepted` |
| `warmUpSamples` | V: just below and at the maximum | 9999, 10000 | `warmUpBoundariesAreAccepted` |
| `warmUpSamples` | I: above the maximum | 10001 | `warmUpOutOfRangeIsRejected` |

### DetectionEngine.evaluate(rule, state, value) — `DetectionEngineTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| samples seen vs. warm-up (3) | still warming up: never flagged | 2 samples | `neverFlagsDuringWarmUp`, `warmUpOneSampleBelowAtAndAboveTheLimit` |
| samples seen vs. warm-up | warm-up reached or passed | 3, 4 samples | `flagsOnceWarmUpIsReached`, `warmUpOneSampleBelowAtAndAboveTheLimit` |
| `ZSCORE` window | fewer than 2 values: never flagged | 0 and 1 values | `fewerThanTwoValuesIsNeverAnomalous` |
| `ZSCORE` window | exactly 2 values: evaluated | 2 values | `zscoreWindowOfExactlyTwoValuesIsEvaluated` |
| `ZSCORE` value (mean 11, stddev 1, threshold 2) | normal: near the mean | 11 | `valueNearMeanIsNormal` |
| `ZSCORE` value | normal: just below and exactly at the threshold | 12.999, 13, 9.001 | `zscoreJustBelowAndJustAboveTheThreshold`, `valueExactlyAtThresholdIsNotAnomalous` |
| `ZSCORE` value | anomalous: just above the threshold, on both sides | 13.001, 8.999 | `zscoreJustBelowAndJustAboveTheThreshold` |
| `ZSCORE` value | anomalous: far above, far below | 20, 2 | `valueFarFromMeanIsAnomalous`, `lowSideDeviationIsAnomalous` |
| `ZSCORE` variance | zero: equal value is normal, any other value is flagged | 5 and 5.1 after 5, 5, 5 | `zeroVarianceSeriesFlagsAnyChange` |
| `zThreshold` parameter | missing: default 3 is used | 13.5 normal, 14.5 flagged | `usesDefaultThresholdWhenNotConfigured` |
| `EWMA` state | no earlier value: never flagged | first value | `firstValueIsNeverAnomalous` |
| `EWMA` state | variance missing or zero | `null`, 0 | `missingVarianceIsTreatedAsZero`, `zeroVarianceFlagsAnyChange` |
| `EWMA` value (mean 10, stddev 2, tolerance 2) | normal: just below and exactly at the tolerance | 13.999, 14 | `ewmaJustBelowAtAndJustAboveTheTolerance` |
| `EWMA` value | anomalous: just above the tolerance, on both sides | 14.001, 5.999 | `ewmaJustBelowAtAndJustAboveTheTolerance` |
| `EWMA` value | stable series, then a spike | series | `stableSeriesIsNormalAndSpikeIsAnomalous`, `expectedRangeIsCenteredOnEwma` |
| `THRESHOLD` value (bounds 0 and 10) | normal: inside, just inside, exactly on a bound | 5, 0.001, 9.999, 0, 10 | `valueInsideBoundsIsNormal`, `thresholdJustInsideAndJustOutsideTheBounds`, `boundariesAreInclusive` |
| `THRESHOLD` value | anomalous: just outside and far outside; score is the distance | -0.001, 10.001, -3, 12.5 | `thresholdJustInsideAndJustOutsideTheBounds`, `valuesOutsideBoundsScoreTheirDistance` |
| `THRESHOLD` bounds | one bound missing: that side is unbounded | upper only; lower only | `missingBoundIsUnbounded`, `thresholdWithLowerBoundOnlyIsUnboundedAbove` |

### DetectionEngine.update(rule, state, value) — `DetectionEngineTest`

| Input | Partition | Tests |
|---|---|---|
| state | no earlier value: EWMA starts at the value, variance 0 | `firstValueInitializesEwma` |
| state | earlier values: EWMA and variance follow the recurrence | `ewmaAndVarianceFollowRecurrence` |
| window | not full: value is appended; full: the oldest value is dropped | `windowKeepsMostRecentValues`, `outlierCannotHideAfterWindowFills` |
| `windowSize` parameter | missing: default 30 is used | `windowSizeFallsBackToDefault` |
| state object | never modified (a new state is returned) | `updateDoesNotModifyPreviousState` |

### ZscoreDetector, EwmaDetector, ThresholdDetector — `ZscoreDetectorTest`, `EwmaDetectorTest`, `ThresholdDetectorTest`

The three single-method detectors are tested with the same partitions as the engine.

| Input | Partition | Tests (Zscore / Ewma / Threshold) |
|---|---|---|
| value | normal | `normalValueIsNotFlagged` / `normalValueIsNotFlagged` / `valuesInsideRangeAreNormal` |
| value | exactly at the limit: normal | `exactZscoreBoundaryIsNormal` / `exactToleranceBoundaryIsNormal` / `exactBoundariesAreNormal` |
| value | beyond the limit: anomalous | `detectsOutlierUsingCorrectZscore` / `detectsOutlierUsingCorrectScore` / `valuesOutsideRangeAreAnomalies` |
| value | I: NaN or infinite | `rejectsNonFiniteMetricValues` / `rejectsNonFiniteValues` / `rejectsNonFiniteValues` |
| history | zero variance | `zeroVarianceHandlesDifferentValues` / `zeroVarianceHandlesIdenticalValues` / not applicable |
| history | too short to judge | `insufficientHistoryIsNotAnomalous` / `firstValueInitializesState` / not applicable |
| warm-up | not reached: never flagged | `warmUpSuppressesOutliers` / `warmUpSuppressesAnomalies` / `warmUpSuppressesAnomalies` |
| rule parameters | defaults | `defaultsAreSupported` / `defaultParametersAreSupported` / not applicable |
| rule parameters | I: out of range | `rejectsInvalidWindowSizes`, `rejectsInvalidThreshold` / `rejectsInvalidAlpha`, `rejectsInvalidTolerance` / `rejectsMissingBounds`, `rejectsReversedBounds` |
| rule method | I: rule of another method | `rejectsWrongDetectionMethod` (all three) |
| state | I: incomplete, negative variance or overflow | not applicable / `rejectsIncompleteState`, `rejectsNegativeVariance`, `rejectsOverflowingStatistics` / not applicable |
| state after `update` | window, count and statistics are updated, the old state is not modified | `updateMaintainsRollingWindow`, `updatePreservesOtherStatisticsAndOriginalState`, `evaluatesUsingOnlyMostRecentWindow`, `evaluateDoesNotModifyState` / `updatesMeanAndVarianceCorrectly`, `updatePreservesWindowAndOriginalState`, `evaluationDoesNotModifyState` / `updateIncrementsCountAndPreservesOtherState`, `evaluationDoesNotModifyState` |

### SummaryCalculator.summarize(points) — `SummaryCalculatorTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| number of points | none: only the counts are set | 0 | `emptyListOnlyHasCounts` |
| number of points | exactly one: no trend, stddev 0 | 1 | `singlePointHasNoTrend` |
| number of points | two or more | 2, 3, 4 | `computesBasicStatistics`, `trendIsSlopePerHour` |
| timestamps | all at the same instant: no trend | 2 points, same time | `pointsAtTheSameInstantHaveNoTrend` |
| timestamps | spread out: rising and falling slope | +2 and -2 per hour | `trendIsSlopePerHour`, `decreasingSeriesHasNegativeTrend` |
| anomalies | none, some, all | 0 of 2, 1 of 4, 2 of 2 | `handlesNegativeValuesAndNoAnomalies`, `computesBasicStatistics`, `pointsAtTheSameInstantHaveNoTrend` |
| values | positive, negative | 2 to 8; -4 and -2 | `computesBasicStatistics`, `handlesNegativeValuesAndNoAnomalies` |

### MetricLookupService — `MetricLookupServiceTest`

| Unit and input | Partition | Values tested | Tests |
|---|---|---|---|
| `requireClientId(clientId)` | I: missing (401) | `null`, `"   "`, `""` | `requireClientIdRejectsNullAndBlank`, `requireOwnedMetricRejectsMissingClientId` |
| `requireClientId(clientId)` | V: shortest, typical with spaces around it (trimmed), longest | 1 character, `"  client-a "`, 100 characters | `requireClientIdAcceptsShortestAndLongestAllowedId`, `requireClientIdTrimsValue` |
| `requireClientId(clientId)` | I: longer than the limit (400) | 101 characters | `requireClientIdRejectsIdOneCharacterTooLong` |
| `requireOwnedMetric(clientId, metricId)` | V: metric owned by the caller | | `requireOwnedMetricReturnsMetricOfCaller` |
| `requireOwnedMetric(clientId, metricId)` | I: metric of another client or unknown ID (404) | | `requireOwnedMetricReportsOtherClientsMetricAsNotFound` |

### MetricRegistrationService.register(clientId, request) — `MetricRegistrationServiceTest`

| Input | Partition | Tests |
|---|---|---|
| `name` | V: new for this client; spaces around it are trimmed | `registersMetricWithDefaultsAndCreatesStatistics` |
| `name` | I: already used by this client (409, nothing saved) | `duplicateNameIsConflict` |
| rule | V: no parameters (defaults); given parameters and warm-up | `registersMetricWithDefaultsAndCreatesStatistics`, `storesGivenWarmUpAndParams` |
| rule | I: invalid (400, nothing saved) | `invalidRuleIsRejectedBeforeSaving` |

The length limits of `name` and `unit` and the required fields are checked by bean validation
before the service is called; see the controller tests in section 3.

### DataIngestionService.submit(clientId, metricId, points) — `DataIngestionServiceTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| metric | I: owned by another client (404) | | `otherClientsMetricIsNotFound` |
| `value` | V: ordinary numbers; the limits ±1e100 | 35, -5; 1e100, -1e100 | `flagsAndStoresAnomaliesInTimestampOrder`, `acceptsValuesOnTheMagnitudeLimit` |
| `value` | I: finite but beyond ±1e100 (400, nothing stored) | next double above 1e100 and below -1e100; `±Double.MAX_VALUE` | `rejectsValuesJustBeyondTheMagnitudeLimitWithoutStoringAnything` |
| `value` | I: not finite (400, nothing stored) | `NaN`, `+Infinity`, `-Infinity` | `rejectsNonFiniteValuesWithoutStoringAnything` |
| timestamp vs. latest stored point | I: before it, equal to it (409) | 1 s before, equal | `rejectsTimestampBeforeLatestStoredPoint`, `rejectsTimestampNotAfterLatestStoredPoint` |
| timestamp vs. latest stored point | V: just after it; no point stored yet | 1 ms after | `acceptsTimestampOneMillisecondAfterLatestStoredPoint`, `updatesStatisticsWithLatestTimestamp` |
| timestamps inside the batch | V: distinct, in any order (processed oldest first) | 20 s, 10 s, 30 s | `flagsAndStoresAnomaliesInTimestampOrder` |
| timestamps inside the batch | I: repeated (409) | 10 s twice | `rejectsDuplicateTimestampsInBatch` |
| batch size | V: one point (smallest), several | 1, 2, 3 | `createsStatisticsWhenMissing`, `updatesStatisticsWithLatestTimestamp` |
| statistics row | exists; missing (it is created) | | `updatesStatisticsWithLatestTimestamp`, `createsStatisticsWhenMissing` |
| detection state | `ZSCORE` window is loaded from the stored points | 4 stored values | `loadsRecentWindowForZscore` |

The batch size limits (1 to 1000) are checked by bean validation; see section 3.

### AnomalyQueryService.query(clientId, metricId, from, to, minScore, limit) — `QueryServicesTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| metric | I: owned by another client (404) | | `queryOnOtherClientsMetricIsNotFound` |
| `from`, `to` | V: `from` before `to`; `from` equal to `to` | one day; equal | `queryReturnsAnomaliesAndTotal`, `queryAcceptsLimitScoreAndRangeBoundaries` |
| `from`, `to` | I: `from` after `to` | swapped | `queryRejectsInvertedRange` |
| `minScore` (0 or more) | I: below 0, not finite | -0.001, -1, `NaN`, `+Infinity` | `queryRejectsNegativeAndNonFiniteScore`, `queryRejectsBadLimitAndScore` |
| `minScore` | V: at 0, above 0 | 0, 3 | `queryAcceptsLimitScoreAndRangeBoundaries`, `queryReturnsAnomaliesAndTotal` |
| `limit` (1 to 1000) | I: below the minimum, above the maximum | 0, 1001 | `queryRejectsBadLimitAndScore` |
| `limit` | V: at the minimum, typical, at the maximum | 1, 10, 1000 | `queryAcceptsLimitScoreAndRangeBoundaries`, `queryReturnsAnomaliesAndTotal` |

### MetricSummaryService.summarize(clientId, metricId, from, to, bucket) — `QueryServicesTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| `bucket` | V: none | `null`, `""`, `"   "` | `summaryWithDayBucketAndNoBucket`, `summaryTreatsBlankBucketAsNoBucket` |
| `bucket` | V: hourly, in every accepted spelling | `hour`, `1h`, `HOUR`, `" 1H "` | `summaryAcceptsEverySpellingOfTheBuckets`, `summaryGroupsPointsIntoHourlyBuckets` |
| `bucket` | V: daily, in every accepted spelling | `day`, `1d`, `Day`, `DAY` | `summaryAcceptsEverySpellingOfTheBuckets`, `summaryWithDayBucketAndNoBucket` |
| `bucket` | I: anything else, including near misses | `week`, `h`, `2h`, `hours`, `month` | `summaryRejectsUnknownBucket`, `summaryRejectsBucketsThatOnlyLookValid` |
| `from`, `to` | V: `from` before or equal to `to`; I: `from` after `to` | equal; swapped | `summaryAcceptsEqualEndsAndRejectsInvertedRange` |
| points in range | none; one bucket; two buckets | 0, 1 and 3 points | `summaryAcceptsEqualEndsAndRejectsInvertedRange`, `summaryWithDayBucketAndNoBucket`, `summaryGroupsPointsIntoHourlyBuckets` |

### RuleUpdateService.update(clientId, metricId, request, dryRun) — `RuleUpdateServiceTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| `dryRun` | `true`: nothing is saved | | `dryRunReportsChangesWithoutSaving` |
| `dryRun` | `false`: rule, verdicts and anomalies are saved | | `applyingSavesRuleVerdictsAndAnomalies` |
| rule | V: same method with new parameters; another method with defaults | | `dryRunReportsChangesWithoutSaving`, `switchingMethodAppliesDefaults` |
| rule | I: invalid (400) | `THRESHOLD` without bounds | `invalidRuleIsRejected` |
| stored points | none | 0 | `emptyHistoryCanBeReplayedAndApplied` |
| stored points vs. points replayed | all replayed: not truncated | 3 of 3 | `dryRunReportsChangesWithoutSaving` |
| stored points vs. points replayed | one or many not replayed: truncated | 3 of 4; 3 of 10005 | `reportsTruncationWhenOnePointIsNotReplayed`, `reportsTruncationWhenHistoryExceedsReplayLimit` |
| changed points (list holds at most 100) | fewer than, exactly at, one above the limit | 1, 100, 101 | `dryRunReportsChangesWithoutSaving`, `changedPointsListHoldsExactlyTheLimit`, `changedPointsListIsCappedButTheCountIsNot` |

### MetricRule, DetectorState, DetectionResult — `DetectionContractTest`

| Unit and input | Partition | Tests |
|---|---|---|
| `MetricRule.fromMetric(metric)` | copies method, parameters and warm-up of the metric | `ruleFromMetricCopiesConfiguration` |
| `MetricRule.param(key, default)` | key present; key missing (the default is returned) | `ruleParamFallsBackToDefault` |
| `MetricRule` constructor | V: parameters are copied, so later changes to the source map have no effect | `ruleParamsCannotBeModifiedThroughSource` |
| `MetricRule` constructor | I: `null` method or parameters | `ruleRejectsMissingMethodOrParams` |
| `DetectorState.empty()` | no samples, no statistics, empty window | `emptyStateHasNoHistory` |
| `DetectorState` constructor | the window is copied | `stateWindowIsCopied` |
| `DetectionResult` | exposes verdict, score and expected range | `resultExposesVerdict` |

### Entities — `EntityModelTest`

| Unit | Partition | Tests |
|---|---|---|
| `Metric` constructor | sets every field; copies the parameters; the parameters cannot be changed from outside | `metricConstructorSetsFieldsAndCopiesParams`, `metricParamsAreReadOnly` |
| `Metric.updateRule` | replaces method, parameters and warm-up | `updateRuleReplacesMethodParamsAndWarmUp` |
| `DataPoint.setVerdict` | replaces verdict and score | `dataPointVerdictCanBeReplaced` |
| `Anomaly` constructor | keeps every field | `anomalyKeepsAllFields` |
| `MetricStatistics` | new statistics are empty and convert to an empty detector state; `apply` stores the state and timestamp | `newStatisticsStartEmptyAndConvertToState`, `applyStoresUpdatedState` |

### ParamsConverter — `ParamsConverterTest`

| Unit and input | Partition | Tests |
|---|---|---|
| `convertToDatabaseColumn(map)` | map with entries (keys are sorted); `null` map | `serializesWithSortedKeys`, `serializesNullAsEmptyObject` |
| `convertToEntityAttribute(text)` | valid JSON; `null` or blank text | `roundTripPreservesValues`, `parsesNullAndBlankAsEmptyMap` |
| `convertToEntityAttribute(text)` | I: text that is not JSON | `rejectsInvalidJson` |

### GlobalExceptionHandler — `GlobalExceptionHandlerTest`

| Input (what went wrong) | Expected status | Tests |
|---|---|---|
| nothing | 200 | `validRequestSucceeds` |
| `ApiException` thrown by a service | the status of the exception | `apiExceptionUsesItsStatus`, `badRequestExceptionReturns400`, `conflictExceptionReturns409` |
| `X-Client-Id` header missing | 401 | `missingClientIdReturns401` |
| another required header missing | 400 | `missingOtherHeaderReturns400` |
| required query parameter missing | 400 | `missingQueryParameterReturns400` |
| path variable of the wrong type | 400 | `wronglyTypedPathVariableReturns400` |
| body field fails validation | 400 | `invalidBodyFieldReturns400` |
| body is not JSON | 400 | `malformedJsonReturns400` |

## 3. Request validation at the controllers

These tests send HTTP requests through MockMvc to a controller with mocked services, so they
cover everything that is decided before a service is called: required headers, parameter types
and the bean validation limits of the request bodies.

### registerMetric — `MetricIngestionControllerTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| request | V: valid (201) | | `registerReturns201WithMetric` |
| `X-Client-Id` | I: missing (401) | | `registerWithoutClientIdReturns401` |
| `name` (1 to 100 characters, not blank) | I: missing, blank | no field, `"   "` | `registerWithoutNameReturns400`, `registerRejectsBlankNameMissingMethodAndWronglyTypedFields` |
| `name` | V: at the maximum; I: one above | 100, 101 characters | `registerAcceptsNameAndUnitAtTheirLengthLimits`, `registerRejectsNameOrUnitOneCharacterTooLong` |
| `unit` (at most 50 characters) | V: at the maximum; I: one above | 50, 51 characters | `registerAcceptsNameAndUnitAtTheirLengthLimits`, `registerRejectsNameOrUnitOneCharacterTooLong` |
| `method` | I: missing, unknown, wrong case | no field, `MAGIC`, `zscore` | `registerRejectsBlankNameMissingMethodAndWronglyTypedFields`, `registerWithUnknownMethodReturns400` |
| `params`, `warmUpSamples` | I: wrong type | `"wide"`, `"ten"` | `registerRejectsBlankNameMissingMethodAndWronglyTypedFields` |
| body | I: not JSON | `not json` | `registerRejectsBlankNameMissingMethodAndWronglyTypedFields` |
| service answer | name already used (409) | | `duplicateRegistrationReturns409` |

### submitDataPoints — `MetricIngestionControllerTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| `points` (1 to 1000) | I: missing, `null`, empty | `{}`, `null`, `[]` | `submitWithoutPointsOrWithNullPointReturns400`, `submitWithEmptyBatchReturns400` |
| `points` | V: at the minimum, at the maximum | 1, 1000 points | `submitReturnsVerdicts`, `submitAcceptsLargestAllowedBatch` |
| `points` | I: one above the maximum | 1001 points | `submitWithOnePointTooManyReturns400` |
| a point | I: `null`, without `value`, with a malformed `timestamp` | `[null]`, no `value`, `"yesterday"` | `submitWithoutPointsOrWithNullPointReturns400`, `submitWithMissingValueReturns400`, `submitWithBadTimestampReturns400` |
| `metricId` | I: not a number | `abc` | `submitWithNonNumericMetricIdReturns400` |

### queryAnomalies, getMetricSummary, updateDetectionRule — `MetricQueryControllerTest`

| Input | Partition | Values tested | Tests |
|---|---|---|---|
| `X-Client-Id` | I: missing (401) | | `missingClientIdReturns401` |
| `metricId` | I: not a number | `abc` | `nonNumericMetricIdReturns400` |
| `from`, `to` | V: both given; I: one missing; I: malformed | | `queryAnomaliesUsesDefaults`, `missingFromReturns400`, `missingToReturns400`, `malformedTimestampReturns400` |
| `minScore`, `limit` | V: left out (defaults 0 and 100); given | | `queryAnomaliesUsesDefaults`, `queryAnomaliesPassesFilters` |
| `limit` | I: not a number | | `nonNumericLimitReturns400` |
| `bucket` | V: given and passed on | | `summaryPassesBucket` |
| `dryRun` | V: left out (`true`), `false`; I: not a boolean | `maybe` | `ruleUpdateDefaultsToDryRun`, `ruleUpdateCanBeApplied`, `invalidDryRunValueReturns400` |
| rule body | I: without `method` | | `ruleUpdateWithoutMethodReturns400` |

## 4. Class and integration tests

### Class tests

| Test class | Units used together |
|---|---|
| `DetectionEngineTest` | `evaluate`, `update` and `windowSize` of `DetectionEngine`: tests such as `outlierCannotHideAfterWindowFills` build the state with `update` and then judge a value with `evaluate` |
| `ZscoreDetectorTest`, `EwmaDetectorTest`, `ThresholdDetectorTest` | `evaluate`, `update` and the private validation methods of each detector |
| `DetectionContractTest` | The records `MetricRule`, `DetectorState` and `DetectionResult` (construction, copying, defaults) |
| `EntityModelTest` | Constructors, rule update and state conversion of `Metric`, `DataPoint`, `Anomaly` and `MetricStatistics` |

### Internal integration tests

| Test class | What works together | Test doubles |
|---|---|---|
| `MetricRegistrationServiceTest` | `MetricRegistrationService` + `MetricLookupService` + `RuleValidator` + `Metric` | repositories |
| `DataIngestionServiceTest` | `DataIngestionService` + `MetricLookupService` + `DetectionEngine` + `MetricRule` + `MetricStatistics` | repositories |
| `QueryServicesTest` | `AnomalyQueryService` and `MetricSummaryService` + `MetricLookupService` + `RangeValidator` + `SummaryCalculator` | repositories |
| `RuleUpdateServiceTest` | `RuleUpdateService` + `MetricLookupService` + `RuleValidator` + `DetectionEngine` | repositories |
| `MetricIngestionControllerTest`, `MetricQueryControllerTest` | Controller + Spring request mapping + bean validation + `GlobalExceptionHandler` | services |
| `IngestionApiIntegrationTest`, `QueryApiIntegrationTest` | Everything from the controllers down to the repositories, sharing data through the database | none (in-memory H2 database) |
| `PulseGuardApplicationTests` | The Spring context: every bean can be created and wired (`contextLoadsWithSharedServices`) | none |

### External integration tests

The service's only external resource is its SQL database.

| Test class | What it checks against the database |
|---|---|
| `MetricRepositoryTest` | Ownership lookup, the unique (client, name) constraint, the JSON column written by `ParamsConverter` (`findByIdAndClientIdOnlyReturnsOwnersMetric`, `existsByClientIdAndNameIsScopedToClient`, `sameNameIsAllowedForDifferentClients`, `duplicateNameForSameClientViolatesUniqueConstraint`, `ruleParametersSurviveReload`) |
| `DataPointRepositoryTest` | Inclusive range query and ordering, newest-first paging, per-metric count (`rangeQueryIsInclusiveAndOrderedOldestFirst`, `recentPointsAreNewestFirstAndLimited`, `countIsPerMetric`) |
| `AnomalyRepositoryTest` | Score filter and ordering, page size vs. total count, the bulk delete (`filtersByMinScoreAndOrdersOldestFirst`, `pageSizeLimitsResultButNotCount`, `deleteByMetricIdOnlyRemovesThatMetric`) |
| `MetricStatisticsRepositoryTest` | The locking query and persistence of the detector state (`findByIdForUpdateLoadsStatistics`, `appliedStateIsPersisted`) |

The Postman collections are the second set of external tests: Newman calls the packaged service
over HTTP, as a client program would.

### Reuse of unit test scenarios in integration tests

The API integration tests repeat the scenarios of the service tests with the mocked repositories
replaced by the real repositories and database:

| Scenario | With mocks | With the real stack |
|---|---|---|
| Threshold violation is flagged and stored | `DataIngestionServiceTest.flagsAndStoresAnomaliesInTimestampOrder` | `IngestionApiIntegrationTest.registerThenSubmitFlagsThresholdViolations` |
| Defaults are applied at registration | `MetricRegistrationServiceTest.registersMetricWithDefaultsAndCreatesStatistics` | `IngestionApiIntegrationTest.registrationAppliesDefaults` |
| Duplicate name is a conflict | `MetricRegistrationServiceTest.duplicateNameIsConflict` | `IngestionApiIntegrationTest.duplicateNameIsConflictButOtherClientMayReuseIt` |
| Invalid rule is rejected | `MetricRegistrationServiceTest.invalidRuleIsRejectedBeforeSaving` | `IngestionApiIntegrationTest.invalidRuleIsBadRequest` |
| Another client's metric is not found | `DataIngestionServiceTest.otherClientsMetricIsNotFound` | `IngestionApiIntegrationTest.anotherClientCannotSubmitToMetric`, `QueryApiIntegrationTest.otherClientCannotQueryOrUpdate` |
| Timestamp not after the latest point | `DataIngestionServiceTest.rejectsTimestampNotAfterLatestStoredPoint` | `IngestionApiIntegrationTest.outOfOrderSubmissionIsConflict` |
| Value that is not finite | `DataIngestionServiceTest.rejectsNonFiniteValuesWithoutStoringAnything` | `IngestionApiIntegrationTest.nonFiniteValuesAreRejectedAndNothingIsStored` |
| Client ID over the length limit | `MetricLookupServiceTest.requireClientIdRejectsIdOneCharacterTooLong` | `IngestionApiIntegrationTest.clientIdLongerThan100CharactersIsBadRequest` |
| Anomalies are returned, filtered and limited | `QueryServicesTest.queryReturnsAnomaliesAndTotal` | `QueryApiIntegrationTest.queryAnomaliesReturnsStoredAnomalies`, `QueryApiIntegrationTest.queryAnomaliesFiltersByScoreAndLimit` |
| Inverted range is rejected | `QueryServicesTest.queryRejectsInvertedRange` | `QueryApiIntegrationTest.invertedRangeIsBadRequest` |
| Hourly summary | `QueryServicesTest.summaryGroupsPointsIntoHourlyBuckets` | `QueryApiIntegrationTest.summaryReturnsOverallAndHourlyStatistics` |
| Dry run changes nothing | `RuleUpdateServiceTest.dryRunReportsChangesWithoutSaving` | `QueryApiIntegrationTest.dryRunReportsEffectWithoutChangingAnything` |
| Applied rule replaces verdicts and anomalies | `RuleUpdateServiceTest.applyingSavesRuleVerdictsAndAnomalies` | `QueryApiIntegrationTest.applyingRuleRecomputesStoredAnomalies` |

## 5. Bugs found by these tests

The first two bugs were found in the second iteration while writing the boundary tests above.
The third was found in code review of those tests. All three are fixed.

| Bug | Found by | Before | Fix |
|---|---|---|---|
| A client ID longer than 100 characters was accepted until the database refused to store it. | Boundary test one above the length of the `metric.client_id` column (`requireClientIdRejectsIdOneCharacterTooLong`, `clientIdLongerThan100CharactersIsBadRequest`) | registerMetric failed with an unhandled database error (`500`) instead of a client error | `MetricLookupService.requireClientId` rejects IDs over 100 characters with `400` and a clear message; documented in the README |
| A data point value that is not a finite number was accepted. JSON has no literal for NaN, but the strings `"NaN"` and `"Infinity"` and a number too large for a double such as `1e309` are converted to non-finite doubles. | Invalid partition of `value` (`rejectsNonFiniteValuesWithoutStoringAnything`, `nonFiniteValuesAreRejectedAndNothingIsStored`) | The value was stored. The rolling mean and variance of the metric became NaN, so `ZSCORE` flagged nothing until the value left the window and `EWMA` never flagged anything again | `DataIngestionService.submit` rejects the whole batch with `400` before anything is stored; documented in the README |
| A finite value near the largest double (for example `1.7e308`) was accepted. | Review of the non-finite fix: the boundary test used `Double.MAX_VALUE` with a `THRESHOLD` metric only, where nothing is squared. Now `rejectsValuesJustBeyondTheMagnitudeLimitWithoutStoringAnything` and `nonFiniteValuesAreRejectedAndNothingIsStored` | With `ZSCORE` or `EWMA` the variance overflowed, the score and expected range became infinite, and later anomalies were not flagged; the summary returned infinite statistics | Values outside -1e100 to 1e100 are rejected with `400` before anything is stored; documented in the README |

## 6. Running the tests

```bash
./mvnw test             # all JUnit tests; coverage report in target/site/jacoco/index.html
./mvnw clean verify     # tests, then the style check
```

Branch coverage of the full suite is reported by JaCoCo; the report for the tagged release is in
`reports/jacoco/index.html`.
