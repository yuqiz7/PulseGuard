package edu.columbia.pulseguard.repository;

import edu.columbia.pulseguard.model.Metric;

// AI-generated: Claude (Anthropic)
/**
 * Extra operation of {@link MetricRepository} that Spring Data does not generate.
 */
public interface MetricReload {

  /**
   * Reads a metric's row again, replacing the copy loaded earlier in the current transaction.
   *
   * @param metric a metric loaded in the current transaction
   */
  void reload(Metric metric);
}
