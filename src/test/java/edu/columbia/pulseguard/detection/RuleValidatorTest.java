package edu.columbia.pulseguard.detection;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import edu.columbia.pulseguard.api.BadRequestException;
import edu.columbia.pulseguard.model.DetectionMethod;
import java.util.HashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;

// AI-generated: Claude (Anthropic)
/**
 * Unit tests for {@link RuleValidator}.
 */
class RuleValidatorTest {

  @Test
  void zscoreDefaultsAreApplied() {
    Map<String, Double> params = RuleValidator.normalizeParams(DetectionMethod.ZSCORE, null);

    assertThat(params)
        .containsEntry(RuleParams.WINDOW_SIZE, RuleParams.DEFAULT_WINDOW_SIZE)
        .containsEntry(RuleParams.Z_THRESHOLD, RuleParams.DEFAULT_Z_THRESHOLD);
  }

  @Test
  void ewmaKeepsGivenValuesAndFillsMissingOnes() {
    Map<String, Double> params =
        RuleValidator.normalizeParams(DetectionMethod.EWMA, Map.of(RuleParams.ALPHA, 0.5));

    assertThat(params)
        .containsEntry(RuleParams.ALPHA, 0.5)
        .containsEntry(RuleParams.TOLERANCE, RuleParams.DEFAULT_TOLERANCE);
  }

  @Test
  void thresholdAcceptsSingleBound() {
    Map<String, Double> params = RuleValidator.normalizeParams(DetectionMethod.THRESHOLD,
        Map.of(RuleParams.UPPER_BOUND, 80.0));

    assertThat(params).containsOnlyKeys(RuleParams.UPPER_BOUND);
  }

  @Test
  void rejectsUnknownKeyForMethod() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
        Map.of(RuleParams.ALPHA, 0.5)))
        .isInstanceOf(BadRequestException.class)
        .hasMessageContaining("Unknown parameter 'alpha'");
  }

  @Test
  void rejectsNullOrNonFiniteValues() {
    Map<String, Double> withNull = new HashMap<>();
    withNull.put(RuleParams.ALPHA, null);

    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA, withNull))
        .isInstanceOf(BadRequestException.class);
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA,
        Map.of(RuleParams.ALPHA, Double.NaN)))
        .isInstanceOf(BadRequestException.class);
  }

  @Test
  void rejectsInvalidWindowSizes() {
    for (double windowSize : new double[] {1.0, 2.5, 10_001.0}) {
      assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
          Map.of(RuleParams.WINDOW_SIZE, windowSize)))
          .isInstanceOf(BadRequestException.class)
          .hasMessageContaining("windowSize");
    }
  }

  @Test
  void acceptsWindowSizeBoundaries() {
    assertThat(RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
        Map.of(RuleParams.WINDOW_SIZE, 2.0))).containsEntry(RuleParams.WINDOW_SIZE, 2.0);
    assertThat(RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
        Map.of(RuleParams.WINDOW_SIZE, 10_000.0)))
        .containsEntry(RuleParams.WINDOW_SIZE, 10_000.0);
  }

  @Test
  void rejectsNonPositiveZthreshold() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
        Map.of(RuleParams.Z_THRESHOLD, 0.0)))
        .hasMessageContaining("zThreshold");
  }

  @Test
  void rejectsAlphaOutsideOpenInterval() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA,
        Map.of(RuleParams.ALPHA, 0.0))).hasMessageContaining("alpha");
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA,
        Map.of(RuleParams.ALPHA, 1.0))).hasMessageContaining("alpha");
  }

  @Test
  void rejectsNonPositiveTolerance() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA,
        Map.of(RuleParams.TOLERANCE, -1.0))).hasMessageContaining("tolerance");
  }

  @Test
  void thresholdRequiresAtLeastOneBound() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.THRESHOLD, Map.of()))
        .hasMessageContaining("lowerBound and/or upperBound");
  }

  @Test
  void thresholdRejectsInvertedBounds() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.THRESHOLD,
        Map.of(RuleParams.LOWER_BOUND, 10.0, RuleParams.UPPER_BOUND, 10.0)))
        .hasMessageContaining("lowerBound must be less than upperBound");
  }

  @Test
  void warmUpDefaultsDependOnMethod() {
    assertThat(RuleValidator.normalizeWarmUp(DetectionMethod.THRESHOLD, null)).isZero();
    assertThat(RuleValidator.normalizeWarmUp(DetectionMethod.ZSCORE, null))
        .isEqualTo(RuleParams.DEFAULT_WARM_UP_SAMPLES);
    assertThat(RuleValidator.normalizeWarmUp(DetectionMethod.EWMA, 0)).isZero();
  }

  @Test
  void warmUpOutOfRangeIsRejected() {
    assertThatThrownBy(() -> RuleValidator.normalizeWarmUp(DetectionMethod.EWMA, -1))
        .isInstanceOf(BadRequestException.class);
    assertThatThrownBy(() -> RuleValidator.normalizeWarmUp(DetectionMethod.EWMA, 10_001))
        .isInstanceOf(BadRequestException.class);
  }

  @Test
  void acceptsWindowSizesJustInsideTheRange() {
    for (double windowSize : new double[] {3.0, 9_999.0}) {
      assertThat(RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
          Map.of(RuleParams.WINDOW_SIZE, windowSize)))
          .containsEntry(RuleParams.WINDOW_SIZE, windowSize);
    }
  }

  @Test
  void rejectsZeroNegativeAndAlmostTwoWindowSizes() {
    for (double windowSize : new double[] {0.0, -30.0, 1.999}) {
      assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
          Map.of(RuleParams.WINDOW_SIZE, windowSize)))
          .isInstanceOf(BadRequestException.class)
          .hasMessageContaining("windowSize");
    }
  }

  @Test
  void zthresholdJustAboveZeroIsAcceptedAndJustBelowIsRejected() {
    assertThat(RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
        Map.of(RuleParams.Z_THRESHOLD, 0.001))).containsEntry(RuleParams.Z_THRESHOLD, 0.001);
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.ZSCORE,
        Map.of(RuleParams.Z_THRESHOLD, -0.001)))
        .isInstanceOf(BadRequestException.class)
        .hasMessageContaining("zThreshold");
  }

  @Test
  void alphaJustInsideTheIntervalIsAcceptedAndJustOutsideIsRejected() {
    for (double alpha : new double[] {0.001, 0.999}) {
      assertThat(RuleValidator.normalizeParams(DetectionMethod.EWMA,
          Map.of(RuleParams.ALPHA, alpha))).containsEntry(RuleParams.ALPHA, alpha);
    }
    for (double alpha : new double[] {-0.001, 1.001}) {
      assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA,
          Map.of(RuleParams.ALPHA, alpha)))
          .isInstanceOf(BadRequestException.class)
          .hasMessageContaining("alpha");
    }
  }

  @Test
  void toleranceJustAboveZeroIsAcceptedAndZeroIsRejected() {
    assertThat(RuleValidator.normalizeParams(DetectionMethod.EWMA,
        Map.of(RuleParams.TOLERANCE, 0.001))).containsEntry(RuleParams.TOLERANCE, 0.001);
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.EWMA,
        Map.of(RuleParams.TOLERANCE, 0.0)))
        .isInstanceOf(BadRequestException.class)
        .hasMessageContaining("tolerance");
  }

  @Test
  void rejectsInfiniteValues() {
    for (double value : new double[] {Double.POSITIVE_INFINITY, Double.NEGATIVE_INFINITY}) {
      assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.THRESHOLD,
          Map.of(RuleParams.UPPER_BOUND, value)))
          .isInstanceOf(BadRequestException.class)
          .hasMessageContaining("must be a number");
    }
  }

  @Test
  void thresholdAcceptsLowerBoundOnlyAndBoundsInOrder() {
    assertThat(RuleValidator.normalizeParams(DetectionMethod.THRESHOLD,
        Map.of(RuleParams.LOWER_BOUND, -5.0))).containsOnlyKeys(RuleParams.LOWER_BOUND);
    assertThat(RuleValidator.normalizeParams(DetectionMethod.THRESHOLD,
        Map.of(RuleParams.LOWER_BOUND, 9.999, RuleParams.UPPER_BOUND, 10.0)))
        .containsEntry(RuleParams.LOWER_BOUND, 9.999)
        .containsEntry(RuleParams.UPPER_BOUND, 10.0);
  }

  @Test
  void thresholdRejectsLowerBoundAboveUpperBound() {
    assertThatThrownBy(() -> RuleValidator.normalizeParams(DetectionMethod.THRESHOLD,
        Map.of(RuleParams.LOWER_BOUND, 10.001, RuleParams.UPPER_BOUND, 10.0)))
        .isInstanceOf(BadRequestException.class)
        .hasMessageContaining("lowerBound must be less than upperBound");
  }

  @Test
  void warmUpBoundariesAreAccepted() {
    assertThat(RuleValidator.normalizeWarmUp(DetectionMethod.ZSCORE, 1)).isEqualTo(1);
    assertThat(RuleValidator.normalizeWarmUp(DetectionMethod.ZSCORE, 9_999)).isEqualTo(9_999);
    assertThat(RuleValidator.normalizeWarmUp(DetectionMethod.THRESHOLD,
        RuleValidator.MAX_WARM_UP_SAMPLES)).isEqualTo(RuleValidator.MAX_WARM_UP_SAMPLES);
  }
}
