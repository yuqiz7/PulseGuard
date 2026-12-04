package edu.columbia.pulseguard;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

// AI-generated: Claude (Anthropic)
/**
 * Entry point of the PulseGuard time-series anomaly detection service.
 */
@SpringBootApplication
@SuppressWarnings("PMD.UseUtilityClass") // Spring instantiates this class as a configuration bean.
public class PulseGuardApplication {

  /**
   * Starts the Spring Boot application.
   *
   * @param args command-line arguments passed to Spring Boot
   */
  public static void main(String[] args) {
    SpringApplication.run(PulseGuardApplication.class, args);
  }
}
