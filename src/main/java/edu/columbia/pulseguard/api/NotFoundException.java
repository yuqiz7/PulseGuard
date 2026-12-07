package edu.columbia.pulseguard.api;

import org.springframework.http.HttpStatus;

// AI-generated: Claude (Anthropic)
/**
 * 404 Not Found: the metric does not exist or belongs to another client.
 */
public class NotFoundException extends ApiException {

  private static final long serialVersionUID = 1L;

  /**
   * Creates the error.
   *
   * @param message the error message returned to the client
   */
  public NotFoundException(String message) {
    super(HttpStatus.NOT_FOUND, message);
  }
}
