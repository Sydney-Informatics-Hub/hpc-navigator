"""The dashboard server (WP1.7): a JSON API over ``hpcnav.queries`` and the built web pages."""

from hpcnav.server.app import API_VERSION, ApiError, create_app

__all__ = ["API_VERSION", "ApiError", "create_app"]
