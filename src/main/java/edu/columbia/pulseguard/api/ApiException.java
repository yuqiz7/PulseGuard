package edu.columbia.pulseguard.api;

import org.springframework.http.HttpStatus;

// AI-generated: Claude (Anthropic)
/**
 * Base class of errors that map to a specific HTTP status; handled by
 * {@link GlobalExceptionHandler}.
 */
public abstract class ApiException extends RuntimeException {

  private static final long serialVersionUID = 1L;

  private final HttpStatus status;

  /**
   * Creates an API error.
   *
   * @param status the HTTP status returned to the client
   * @param message the error message returned to the client
   */
  protected ApiException(HttpStatus status, String message) {
    super(message);
    this.status = status;
  }

  public HttpStatus getStatus() {
    return status;
  }
}
