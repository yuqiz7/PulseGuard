package edu.columbia.pulseguard.detection;

import edu.columbia.pulseguard.model.DetectionMethod;
import java.util.ArrayList;
import java.util.List;

/**
 * Detects anomalies using the mean and population standard deviation
 * of the most recent observations.
 *
 * <p>The incoming point is evaluated before being incorporated into
 * the rolling window.
 */
public final class ZscoreDetector implements AnomalyDetector {

  /** A standard deviation needs at least this many observations. */
  private static final int MIN_WINDOW_SAMPLES = 2;

  @Override
  public DetectionResult evaluate(MetricRule rule, DetectorState state, double value) {
    int windowSize = validateRule(rule);
    validateValue(value);
    List<Double> history = state.window();
    int start = Math.max(0, history.size() - windowSize);
    List<Double> window = history.subList(start, history.size());

    if (window.size() < MIN_WINDOW_SAMPLES) {
      double expected = window.isEmpty() ? value : window.get(0);
      return new DetectionResult(false, 0.0, expected, expected);
    }

    double mean = mean(window);
    double stddev = populationStddev(window, mean);

    double threshold = rule.param(RuleParams.Z_THRESHOLD, RuleParams.DEFAULT_Z_THRESHOLD);
    double margin = threshold * stddev;
    double expectedLow = mean - margin;
    double expectedHigh = mean + margin;
    if (!Double.isFinite(expectedLow) || !Double.isFinite(expectedHigh)) {
      throw new IllegalArgumentException("Z-score expected range overflow");
    }

    double rawScore = rawScore(Math.abs(value - mean), stddev);
    double score = Double.isFinite(rawScore) ? rawScore : Double.MAX_VALUE;
    boolean warmedUp = state.sampleCount() >= rule.warmUpSamples();
    boolean anomaly = warmedUp && rawScore > threshold;
    return new DetectionResult(anomaly, score, expectedLow, expectedHigh);
  }

  private static double mean(List<Double> window) {
    double mean = 0.0;
    for (int i = 0; i < window.size(); i++) {
      mean += (window.get(i) - mean) / (i + 1);
    }
    return mean;
  }

  private static double populationStddev(List<Double> window, double mean) {
    double sumSquaredDifferences = 0.0;
    for (double previous : window) {
      double difference = previous - mean;
      sumSquaredDifferences += difference * difference;
    }
    double stddev = Math.sqrt(sumSquaredDifferences / window.size());
    if (!Double.isFinite(stddev)) {
      throw new IllegalArgumentException("Z-score variance overflow");
    }
    return stddev;
  }

  /**
   * Returns the distance from the mean in standard deviations. When the window has no spread,
   * any distance at all is infinitely many standard deviations away.
   */
  private static double rawScore(double difference, double stddev) {
    if (stddev == 0.0) {
      return difference > 0.0 ? Double.POSITIVE_INFINITY : 0.0;
    }
    return difference / stddev;
  }

  @Override
  public DetectorState update(MetricRule rule, DetectorState state, double value) {
    int windowSize = validateRule(rule);
    validateValue(value);
    List<Double> newWindow = new ArrayList<>(state.window());
    newWindow.add(value);

    if (newWindow.size() > windowSize) {
      newWindow = new ArrayList<>(
          newWindow.subList(newWindow.size() - windowSize, newWindow.size()));
    }

    return new DetectorState(
        state.sampleCount() + 1, state.ewma(), state.ewmaVariance(), newWindow);
  }

  private int validateRule(MetricRule rule) {
    if (rule.method() != DetectionMethod.ZSCORE) {
      throw new IllegalArgumentException("Expected ZSCORE detection method");
    }

    double windowSize = rule.param(RuleParams.WINDOW_SIZE, RuleParams.DEFAULT_WINDOW_SIZE);
    double threshold = rule.param(RuleParams.Z_THRESHOLD, RuleParams.DEFAULT_Z_THRESHOLD);

    if (!isValidWindowSize(windowSize)) {
      throw new IllegalArgumentException("Window size must be an integer of at least 2");
    }
    if (!isPositiveFinite(threshold)) {
      throw new IllegalArgumentException("Z-score threshold must be positive and finite");
    }
    if (rule.warmUpSamples() < 0) {
      throw new IllegalArgumentException("Warm-up samples cannot be negative");
    }

    return (int) windowSize;
  }

  private static boolean isValidWindowSize(double windowSize) {
    return Double.isFinite(windowSize)
        && windowSize >= MIN_WINDOW_SAMPLES
        && windowSize <= Integer.MAX_VALUE
        && windowSize == Math.rint(windowSize);
  }

  private static boolean isPositiveFinite(double number) {
    return Double.isFinite(number) && number > 0.0;
  }

  private void validateValue(double value) {
    if (!Double.isFinite(value)) {
      throw new IllegalArgumentException("Metric value must be finite");
    }
  }
}
