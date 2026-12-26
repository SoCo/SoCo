"""Wimp's provider-specific search identifiers and session header."""

import locale

import requests

from ..data_structures import DidlMusicTrack
from ..exceptions import DIDLMetadataError, SoCoUPnPException
from ..music_services.models import (
    MusicServiceBrowseItem,
    MusicServiceBrowseResult,
    smapi_item,
)
from ..music_services.resources import ServiceContainer
from ..music_services.smapi import media_page
from ..music_services.util import SMAPI_NS
from ..soap import SoapFault, SoapMessage
from ..xml import XML
from . import SoCoPlugin

__all__ = ["Wimp"]

_PREFIXES = {
    "track": "00030020",
    "album": "0004002c",
    "artist": "10050024",
    "albumList": "000d006c",
    "playlist": "0006006c",
    "artistTrackList": "100f006c",
}

_CONTAINER_CLASSES = {
    "album": "object.container.album.musicAlbum",
    "albumList": "object.container.albumlist",
    "playlist": "object.container.albumlist",
    "artistTrackList": "object.container.playlistContainer.sameArtist",
}


class _WimpItem(MusicServiceBrowseItem):
    """Use the same browse model with Wimp's service-specific URI rules."""

    @property
    def extended_id(self):
        """Provider ID with its Sonos item prefix."""
        prefix = _PREFIXES.get(self.item_type)
        return prefix + self.item_id if prefix else ""

    def belongs_to(self, service):
        """Check the account that returned this item."""
        return self._browser is service

    def to_didl(self, *, purpose="metadata", start_index=None, shuffle=None):
        if self.can_play is not True or not self.extended_id:
            raise DIDLMetadataError("This Wimp item is not playable")
        if self.item_type == "track":
            if self.mime_type != "audio/aac":
                raise DIDLMetadataError("Unsupported Wimp track format")
            result = DidlMusicTrack(
                self.title,
                self.section,
                self.extended_id,
                desc=self._browser.description,
                artist=self.artist,
                album=self.album,
                album_art_uri=self.album_art_uri or None,
            )
            result.set_uri(
                f"x-sonos-http:{self.item_id}.mp4?sid=20&flags=32",
                protocol_info="sonos.com-http:*:audio/mp4:*",
            )
            return result
        if self.item_type not in _CONTAINER_CLASSES:
            raise DIDLMetadataError("Unsupported Wimp container")
        result = ServiceContainer(
            self.title, self.section, self.extended_id, desc=self._browser.description
        )
        result.item_class = _CONTAINER_CLASSES[self.item_type]
        result.set_uri("x-rincon-cpcontainer:" + self.extended_id)
        return result


class Wimp(SoCoPlugin):
    """Browse and search with the Wimp session supplied by the speaker."""

    service_id = 20
    _url = "http://client.wimpmusic.com/sonos/services/Sonos"

    def __init__(self, soco, username, retries=3, timeout=3.0):
        super().__init__(soco)
        if retries < 1:
            raise ValueError("retries must be positive")
        self.username = username
        self.retries = retries
        self.timeout = timeout
        self._serial_number = soco.get_speaker_info()["serial_number"]
        self._session_id = soco.musicServices.GetSessionId(
            [("ServiceId", self.service_id), ("Username", username)]
        )["SessionId"]

    @property
    def name(self):
        """Human-readable plugin name."""
        return f"Wimp Plugin for {self.username}"

    @property
    def description(self):
        """Account-specific DIDL descriptor."""
        return f"SA_RINCON5127_{self.username}"

    def get_tracks(self, search, start=0, max_items=100):
        """Search for tracks.

        See get_music_service_information for details on the arguments
        """
        return self.get_music_service_information("tracks", search, start, max_items)

    def get_albums(self, search, start=0, max_items=100):
        """Search for albums.

        See get_music_service_information for details on the arguments
        """
        return self.get_music_service_information("albums", search, start, max_items)

    def get_artists(self, search, start=0, max_items=100):
        """Search for artists.

        See get_music_service_information for details on the arguments
        """
        return self.get_music_service_information("artists", search, start, max_items)

    def get_playlists(self, search, start=0, max_items=100):
        """Search for playlists.

        See get_music_service_information for details on the arguments.

        Note:

            Un-intuitively this method returns MSAlbumList items. See
            note in class doc string for details.
        """
        return self.get_music_service_information("playlists", search, start, max_items)

    def get_music_service_information(
        self, search_type, search, start=0, max_items=100
    ):
        """Search one category, preserving provider order and pagination."""
        if search_type not in ("artists", "albums", "tracks", "playlists"):
            raise ValueError(f"Unknown Wimp category {search_type}")
        route = search_type[:-1] + "search"
        return self._page(
            "search",
            {"id": route, "term": search, "index": start, "count": max_items},
            f"00020064{route}:{search}",
            search_type,
        )

    def browse(self, ms_item=None):
        """Browse the root or an item from this account."""
        if ms_item is not None and not ms_item.belongs_to(self):
            raise ValueError("Select an item from this Wimp account")
        return self._page(
            "getMetadata",
            {"id": ms_item.item_id if ms_item else "root", "index": 0, "count": 100},
            ms_item.extended_id if ms_item else "0",
            "browse",
        )

    def _page(self, method, fields, parent, search_type):
        credentials = XML.Element("credentials", {"xmlns": SMAPI_NS})
        XML.SubElement(credentials, "sessionId").text = self._session_id
        XML.SubElement(credentials, "deviceId").text = self._serial_number
        XML.SubElement(credentials, "deviceProvider").text = "Sonos"
        language = locale.getlocale()[0]
        headers = {
            "Connection": "close",
            "Accept-Encoding": "gzip",
            "Accept-Language": language.replace("_", "-") if language else "en-US",
        }
        message = SoapMessage(
            self._url,
            method,
            fields.items(),
            http_headers=headers,
            soap_action=f"{SMAPI_NS}#{method}",
            namespace=SMAPI_NS,
            encoding_style=False,
            soap_header=XML.tostring(credentials, encoding="unicode"),
            timeout=self.timeout,
        )
        for attempt in range(self.retries):
            try:
                response = message.call()
                break
            except requests.Timeout:
                if attempt + 1 == self.retries:
                    raise
            except SoapFault as fault:
                code = 20001 if fault.faultstring == "ItemNotFound" else 20000
                raise SoCoUPnPException(
                    str(fault), str(code), fault.detail_string, fault.faultstring
                ) from fault
        page = media_page(response, method, fields["index"])
        items = [
            smapi_item(record, self, item_class=_WimpItem) for record in page["items"]
        ]
        for item in items:
            item.section = parent
        return MusicServiceBrowseResult(
            items,
            index=page["index"],
            total=page["total"],
            search_type=search_type,
            provider_count=page["count"],
            raw=page,
        )
