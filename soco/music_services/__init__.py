"""This package provides the MusicService class and related functionality,
which allows access to the various third party music services which can be used
with Sonos."""

from .accounts import Account
from .music_service import MusicService

__all__ = ["MusicService", "Account"]
