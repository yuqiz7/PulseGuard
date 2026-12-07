package edu.columbia.pulseguard.api;

import org.springframework.http.HttpStatus;

// AI-generated: Claude (Anthropic)
/**
 * 400 Bad Request: the request parameters or body are invalid.
 */
public class BadRequestException extends ApiException {

  private static final long serialVersionUID = 1L;

  /**
   * Creates the error.
   *
   * @param message the error message returned to the client
   */
  public BadRequestException(String message) {
    super(HttpStatus.BAD_REQUEST, message);
  }
}
