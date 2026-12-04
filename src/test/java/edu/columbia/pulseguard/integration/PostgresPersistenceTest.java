package edu.columbia.pulseguard.integration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import edu.columbia.pulseguard.api.ApiHeaders;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

// AI-generated: Claude (Anthropic)
/**
 * Integration tests that send requests through the whole application and then read the
 * PostgreSQL tables directly, to check what was really stored.
 */
@SpringBootTest
@AutoConfigureMockMvc
@EnabledIfEnvironmentVariable(named = "SPRING_PROFILES_ACTIVE", matches = "postgres")
class PostgresPersistenceTest {

  private final String client = "pg-" + UUID.randomUUID();

  @Autowired
  private MockMvc mockMvc;

  @Autowired
  private ObjectMapper objectMapper;

  @Autowired
  private JdbcTemplate jdbc;

  /** Removes this test's rows, because other test classes share the database. */
  @AfterEach
  void deleteTestData() {
    for (String table : List.of("anomaly", "data_point", "metric_statistics")) {
      jdbc.update("delete from " + table
          + " where metric_id in (select id from metric where client_id = ?)", client);
    }
    jdbc.update("delete from metric where client_id = ?", client);
  }

  @Test
  void schemaHasUniqueConstraintAndIndexes() {
    List<String> indexes = jdbc.queryForList(
        "select indexname from pg_indexes where schemaname = current_schema()", String.class);

    assertThat(indexes)
        .contains("uk_metric_client_name", "idx_data_point_metric_ts", "idx_anomaly_metric_ts");
  }

  @Test
  void ruleParametersAreStoredAsJsonText() throws Exception {
    long metricId = register("{\"name\":\"cpu\",\"method\":\"ZSCORE\"}");

    String params =
        jdbc.queryForObject("select params from metric where id = ?", String.class, metricId);

    assertThat(params).isEqualTo("{\"windowSize\":30.0,\"zThreshold\":3.0}");
  }

  @Test
  void acceptedBatchStoresPointsAnomaliesAndStatistics() throws Exception {
    long metricId = registerThreshold(30);

    submit(metricId, point("2026-10-01T00:00:00Z", 25), point("2026-10-01T00:01:00Z", 35))
        .andExpect(status().isOk());

    assertThat(count("data_point", metricId)).isEqualTo(2);
    assertThat(count("anomaly", metricId)).isEqualTo(1);
    assertThat(sampleCount(metricId)).isEqualTo(2);
    assertThat(lastTimestamp(metricId)).isEqualTo(Instant.parse("2026-10-01T00:01:00Z"));
  }

  @Test
  void rejectedBatchStoresNothing() throws Exception {
    long metricId = registerThreshold(30);
    submit(metricId, point("2026-10-01T00:01:00Z", 25)).andExpect(status().isOk());

    submit(metricId, point("2026-10-01T00:02:00Z", 99), point("2026-10-01T00:00:00Z", 99))
        .andExpect(status().isConflict());

    assertThat(count("data_point", metricId)).isEqualTo(1);
    assertThat(count("anomaly", metricId)).isZero();
    assertThat(sampleCount(metricId)).isEqualTo(1);
    assertThat(lastTimestamp(metricId)).isEqualTo(Instant.parse("2026-10-01T00:01:00Z"));
  }

  @Test
  void microsecondTimestampsSurviveTheRoundTrip() throws Exception {
    String timestamp = "2026-10-01T00:00:00.123456Z";
    long metricId = registerThreshold(30);
    submit(metricId, point(timestamp, 35)).andExpect(status().isOk());

    mockMvc.perform(get("/metrics/" + metricId + "/anomalies")
            .header(ApiHeaders.CLIENT_ID, client)
            .param("from", timestamp)
            .param("to", timestamp))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.total").value(1))
        .andExpect(jsonPath("$.anomalies[0].timestamp").value(timestamp));
    submit(metricId, point(timestamp, 35)).andExpect(status().isConflict());
  }

  @Test
  void timestampsThatDifferBelowOneMicrosecondCannotBeStoredTwice() throws Exception {
    long metricId = registerThreshold(30);
    String timestamp = "2026-10-01T00:00:00.123456100Z";

    submit(metricId, point(timestamp, 25))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.results[0].timestamp").value("2026-10-01T00:00:00.123456Z"));
    submit(metricId, point(timestamp, 25)).andExpect(status().isConflict());

    assertThat(count("data_point", metricId)).isEqualTo(1);
  }

  @Test
  void applyingNewRuleReplacesStoredAnomalies() throws Exception {
    long metricId = registerThreshold(30);
    submit(metricId, point("2026-10-01T00:00:00Z", 25), point("2026-10-01T00:01:00Z", 35))
        .andExpect(status().isOk());

    applyThreshold(metricId, 20);
    assertThat(count("anomaly", metricId)).isEqualTo(2);
    assertThat(flaggedPoints(metricId)).isEqualTo(2);

    applyThreshold(metricId, 100);
    assertThat(count("anomaly", metricId)).isZero();
    assertThat(flaggedPoints(metricId)).isZero();
  }

  @Test
  void nulCharacterInNameOrUnitIsBadRequest() throws Exception {
    for (String fields : List.of(
        "\"name\":\"a\\u0000b\"", "\"name\":\"cpu\",\"unit\":\"\\u0000\"")) {
      mockMvc.perform(post("/metrics").header(ApiHeaders.CLIENT_ID, client)
              .contentType(MediaType.APPLICATION_JSON)
              .content("{" + fields + ",\"method\":\"EWMA\"}"))
          .andExpect(status().isBadRequest());
    }
  }

  private long register(String body) throws Exception {
    String response = mockMvc.perform(post("/metrics").header(ApiHeaders.CLIENT_ID, client)
            .contentType(MediaType.APPLICATION_JSON).content(body))
        .andExpect(status().isCreated())
        .andReturn().getResponse().getContentAsString();
    return objectMapper.readTree(response).get("metricId").asLong();
  }

  private long registerThreshold(double upperBound) throws Exception {
    return register("{\"name\":\"temp\",\"method\":\"THRESHOLD\",\"params\":{\"upperBound\":"
        + upperBound + "}}");
  }

  private static String point(String timestamp, double value) {
    return "{\"timestamp\":\"" + timestamp + "\",\"value\":" + value + "}";
  }

  private ResultActions submit(long metricId, String... points) throws Exception {
    return mockMvc.perform(post("/metrics/" + metricId + "/datapoints")
        .header(ApiHeaders.CLIENT_ID, client)
        .contentType(MediaType.APPLICATION_JSON)
        .content("{\"points\":[" + String.join(",", points) + "]}"));
  }

  private void applyThreshold(long metricId, double upperBound) throws Exception {
    mockMvc.perform(put("/metrics/" + metricId + "/rule")
            .header(ApiHeaders.CLIENT_ID, client)
            .param("dryRun", "false")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"method\":\"THRESHOLD\",\"params\":{\"upperBound\":" + upperBound + "}}"))
        .andExpect(status().isOk());
  }

  private long count(String table, long metricId) {
    return jdbc.queryForObject(
        "select count(*) from " + table + " where metric_id = ?", Long.class, metricId);
  }

  private long flaggedPoints(long metricId) {
    return jdbc.queryForObject(
        "select count(*) from data_point where metric_id = ? and is_anomaly", Long.class,
        metricId);
  }

  private long sampleCount(long metricId) {
    return jdbc.queryForObject(
        "select sample_count from metric_statistics where metric_id = ?", Long.class, metricId);
  }

  private Instant lastTimestamp(long metricId) {
    return jdbc.queryForObject(
        "select last_ts from metric_statistics where metric_id = ?", OffsetDateTime.class,
        metricId).toInstant();
  }
}
