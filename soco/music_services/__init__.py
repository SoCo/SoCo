"""This package provides the MusicService class and related functionality,
which allows access to the various third party music services which can be used
with Sonos."""

from .music_service import MusicService
from .descriptor import ServiceDescriptor
from .catalog import PresentationMap, StringTables
from .credentials import AccountTier, ConfiguredMusicServiceAccount
from .models import (
    MusicServiceBrowseItem,
    MusicServiceBrowseResult,
    MusicServiceBrowseSection,
    ProviderAction,
)

__all__ = [
    "MusicService",
    "ProviderAction",
    "AccountTier",
    "ConfiguredMusicServiceAccount",
    "MusicServiceBrowseItem",
    "MusicServiceBrowseResult",
    "MusicServiceBrowseSection",
    "ServiceDescriptor",
    "PresentationMap",
    "StringTables",
]
