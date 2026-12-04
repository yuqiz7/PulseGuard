package edu.columbia.pulseguard.integration;

import static java.util.concurrent.TimeUnit.SECONDS;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.awaitility.Awaitility.await;

import edu.columbia.pulseguard.api.ConflictException;
import edu.columbia.pulseguard.detection.RuleParams;
import edu.columbia.pulseguard.dto.DataPointInput;
import edu.columbia.pulseguard.dto.RegisterMetricRequest;
import edu.columbia.pulseguard.dto.RuleUpdateResponse;
import edu.columbia.pulseguard.dto.SubmitDataPointsResponse;
import edu.columbia.pulseguard.dto.UpdateRuleRequest;
import edu.columbia.pulseguard.model.DetectionMethod;
import edu.columbia.pulseguard.model.Metric;
import edu.columbia.pulseguard.repository.MetricRepository;
import edu.columbia.pulseguard.repository.MetricStatisticsRepository;
import edu.columbia.pulseguard.service.DataIngestionService;
import edu.columbia.pulseguard.service.MetricRegistrationService;
import edu.columbia.pulseguard.service.RuleUpdateService;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

// AI-generated: Claude (Anthropic)
/**
 * Concurrency tests against PostgreSQL: each test holds a metric's row lock in one transaction
 * and checks what other threads can do until it is released.
 */
@SpringBootTest
@EnabledIfEnvironmentVariable(named = "SPRING_PROFILES_ACTIVE", matches = "postgres")
class PostgresConcurrencyTest {

  private static final Instant T0 = Instant.parse("2026-10-01T00:00:00Z");

  /** Kept below the connection pool size, so that every thread can reach the database. */
  private static final int WRITERS = 3;

  private final String client = "pg-" + UUID.randomUUID();
  private final ExecutorService executor = Executors.newFixedThreadPool(WRITERS);

  @Autowired
  private MetricRegistrationService registrationService;

  @Autowired
  private DataIngestionService ingestionService;

  @Autowired
  private RuleUpdateService ruleUpdateService;

  @Autowired
  private MetricRepository metricRepository;

  @Autowired
  private MetricStatisticsRepository statisticsRepository;

  @Autowired
  private TransactionTemplate transaction;

  @Autowired
  private JdbcTemplate jdbc;

  /** Stops the threads, then removes this test's rows from the shared database. */
  @AfterEach
  void stopThreadsAndDeleteTestData() throws InterruptedException {
    executor.shutdownNow();
    assertThat(executor.awaitTermination(10, SECONDS)).isTrue();
    for (String table : List.of("anomaly", "data_point", "metric_statistics")) {
      jdbc.update("delete from " + table
          + " where metric_id in (select id from metric where client_id = ?)", client);
    }
    jdbc.update("delete from metric where client_id = ?", client);
  }

  @Test
  void batchWaitsUntilTheMetricLockIsReleased() throws Exception {
    long metricId = registerThreshold("cpu");

    Future<SubmitDataPointsResponse> batch = transaction.execute(status -> {
      lock(metricId);
      Future<SubmitDataPointsResponse> waiting = executor.submit(() -> submit(metricId, 25));
      awaitBlockedThreads(1);
      assertThat(waiting.isDone()).isFalse();
      return waiting;
    });

    assertThat(batch.get(10, SECONDS).accepted()).isEqualTo(1);
    assertThat(storedPoints(metricId)).isEqualTo(1);
  }

  @Test
  void lockOnOneMetricDoesNotBlockAnotherMetric() {
    long lockedId = registerThreshold("cpu");
    long otherId = registerThreshold("memory");

    transaction.executeWithoutResult(status -> {
      lock(lockedId);
      Future<SubmitDataPointsResponse> batch = executor.submit(() -> submit(otherId, 25));
      await().atMost(10, SECONDS).until(batch::isDone);
    });

    assertThat(storedPoints(otherId)).isEqualTo(1);
  }

  @Test
  void identicalConcurrentBatchesAreStoredOnlyOnce() throws Exception {
    long metricId = registerThreshold("cpu");

    List<Future<SubmitDataPointsResponse>> batches = transaction.execute(status -> {
      lock(metricId);
      List<Future<SubmitDataPointsResponse>> waiting = new ArrayList<>();
      for (int i = 0; i < WRITERS; i++) {
        waiting.add(executor.submit(() -> submit(metricId, 35)));
      }
      awaitBlockedThreads(WRITERS);
      return waiting;
    });

    int accepted = 0;
    List<Throwable> rejections = new ArrayList<>();
    for (Future<SubmitDataPointsResponse> batch : batches) {
      try {
        accepted += batch.get(10, SECONDS).accepted();
      } catch (ExecutionException e) {
        rejections.add(e.getCause());
      }
    }
    assertThat(accepted).isEqualTo(1);
    assertThat(rejections).hasSize(WRITERS - 1)
        .allSatisfy(error -> assertThat(error).isInstanceOf(ConflictException.class));
    assertThat(storedPoints(metricId)).isEqualTo(1);
    assertThat(sampleCount(metricId)).isEqualTo(1);
  }

  @Test
  void ruleUpdateWaitsUntilTheMetricLockIsReleased() throws Exception {
    long metricId = registerThreshold("cpu");
    submit(metricId, 25);
    UpdateRuleRequest stricter = new UpdateRuleRequest(
        DetectionMethod.THRESHOLD, Map.of(RuleParams.UPPER_BOUND, 20.0), null);

    Future<RuleUpdateResponse> update = transaction.execute(status -> {
      lock(metricId);
      Future<RuleUpdateResponse> waiting =
          executor.submit(() -> ruleUpdateService.update(client, metricId, stricter, false));
      awaitBlockedThreads(1);
      assertThat(waiting.isDone()).isFalse();
      return waiting;
    });

    assertThat(update.get(10, SECONDS).newAnomalyCount()).isEqualTo(1);
  }

  @Test
  void registeringNameTakenByUncommittedRequestIsConflict() {
    Future<Long> second = transaction.execute(status -> {
      metricRepository.saveAndFlush(new Metric(client, "cpu", null, DetectionMethod.THRESHOLD,
          Map.of(RuleParams.UPPER_BOUND, 30.0), 0));
      Future<Long> waiting = executor.submit(() -> registerThreshold("cpu"));
      awaitBlockedThreads(1);
      return waiting;
    });

    assertThatThrownBy(() -> second.get(10, SECONDS))
        .hasCauseInstanceOf(ConflictException.class);
  }

  @Test
  void batchThatWaitedForRuleUpdateIsJudgedByTheNewRule() throws Exception {
    long metricId = registerThreshold("cpu");

    Future<SubmitDataPointsResponse> batch = transaction.execute(status -> {
      lock(metricId);
      Future<SubmitDataPointsResponse> waiting = executor.submit(() -> submit(metricId, 25));
      awaitBlockedThreads(1);
      applyUpperBound(metricId, 20);
      return waiting;
    });

    assertThat(batch.get(10, SECONDS).anomalies()).isEqualTo(1);
  }

  @Test
  void ruleUpdateThatWaitedForAnotherIsStillSaved() throws Exception {
    long metricId = registerThreshold("cpu");

    Future<RuleUpdateResponse> second = transaction.execute(status -> {
      lock(metricId);
      Future<RuleUpdateResponse> waiting = executor.submit(() -> applyUpperBound(metricId, 30));
      awaitBlockedThreads(1);
      applyUpperBound(metricId, 20);
      return waiting;
    });

    second.get(10, SECONDS);
    assertThat(jdbc.queryForObject("select params from metric where id = ?", String.class,
        metricId)).isEqualTo("{\"upperBound\":30.0}");
  }

  private RuleUpdateResponse applyUpperBound(long metricId, double upperBound) {
    return ruleUpdateService.update(client, metricId, new UpdateRuleRequest(
        DetectionMethod.THRESHOLD, Map.of(RuleParams.UPPER_BOUND, upperBound), null), false);
  }

  private long registerThreshold(String name) {
    return registrationService.register(client, new RegisterMetricRequest(
        name, null, DetectionMethod.THRESHOLD, Map.of(RuleParams.UPPER_BOUND, 30.0), null))
        .getId();
  }

  private SubmitDataPointsResponse submit(long metricId, double value) {
    return ingestionService.submit(client, metricId, List.of(new DataPointInput(T0, value)));
  }

  /** Takes the lock that ingestion and rule updates take; call inside a transaction. */
  private void lock(long metricId) {
    assertThat(statisticsRepository.findByIdForUpdate(metricId)).isPresent();
  }

  /** Waits until PostgreSQL reports that this many lock requests are waiting. */
  private void awaitBlockedThreads(int expected) {
    await().atMost(10, SECONDS).pollInSameThread().until(() -> jdbc.queryForObject(
        "select count(*) from pg_locks where not granted", Integer.class) == expected);
  }

  private long storedPoints(long metricId) {
    return jdbc.queryForObject(
        "select count(*) from data_point where metric_id = ?", Long.class, metricId);
  }

  private long sampleCount(long metricId) {
    return jdbc.queryForObject(
        "select sample_count from metric_statistics where metric_id = ?", Long.class, metricId);
  }
}
