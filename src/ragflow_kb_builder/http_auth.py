"""Keep explicit platform API credentials while honoring Requests' proxy/TLS settings."""

from requests import PreparedRequest


def explicit_headers(request: PreparedRequest) -> PreparedRequest:
    """Use the supplied auth headers; a configured auth handler disables netrc lookup."""
    return request
