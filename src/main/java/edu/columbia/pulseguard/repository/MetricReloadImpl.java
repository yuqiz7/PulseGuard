package edu.columbia.pulseguard.repository;

import edu.columbia.pulseguard.model.Metric;
import jakarta.persistence.EntityManager;
import jakarta.persistence.PersistenceContext;

// AI-generated: Claude (Anthropic)
/**
 * Implements {@link MetricReload}; Spring Data finds this class by its name.
 */
public class MetricReloadImpl implements MetricReload {

  @PersistenceContext
  private EntityManager entityManager;

  @Override
  public void reload(Metric metric) {
    entityManager.refresh(metric);
  }
}
