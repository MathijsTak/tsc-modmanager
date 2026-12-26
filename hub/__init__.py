"""TSC Mod Manager central mod hub.

The hub is a standalone Python standard-library application. It owns its own
SQLite database and package directory and never opens the local manager
database. Only the localisation parser is shared with the manager.
"""
from __future__ import annotations

HUB_VERSION = "0.7.0"

DEFAULT_DATA_DIR = "/data"
DEFAULT_MAX_UPLOAD_MB = 2048
MIN_TOKEN_LENGTH = 16

__all__ = [
    "HUB_VERSION",
    "DEFAULT_DATA_DIR",
    "DEFAULT_MAX_UPLOAD_MB",
    "MIN_TOKEN_LENGTH",
]
