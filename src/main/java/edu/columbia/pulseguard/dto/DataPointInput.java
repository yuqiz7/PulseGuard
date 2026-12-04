package edu.columbia.pulseguard.dto;

import jakarta.validation.constraints.NotNull;
import java.time.Instant;
import java.time.temporal.ChronoUnit;

// AI-generated: Claude (Anthropic)
/**
 * One data point sent by a client.
 *
 * @param timestamp ISO-8601 timestamp, e.g. 2026-10-26T14:00:00Z
 * @param value the numeric value
 */
public record DataPointInput(@NotNull Instant timestamp, @NotNull Double value) {

  /**
   * Drops digits finer than a microsecond, which the database cannot store, so that the order
   * check compares the same timestamp that is saved.
   *
   * @param timestamp the timestamp sent by the client
   * @param value the numeric value
   */
  public DataPointInput {
    if (timestamp != null) {
      timestamp = timestamp.truncatedTo(ChronoUnit.MICROS);
    }
  }
}
