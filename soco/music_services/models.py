"""Normalized browse models for configured music-service browsing."""

from collections.abc import Mapping
from dataclasses import InitVar, dataclass, field
from typing import Optional, Union

import requests

from ..data_structures import DidlConvertible, SearchResult
from ..exceptions import MusicServiceException
from .resources import resolve_didl
from .smapi import _artwork_uri, _explicit_bool


def _explicit_from_tags(tags):
    """Return an explicit flag from a provider tags mapping or list."""
    if isinstance(tags, Mapping):
        for key in ("explicit", "TAG_EXPLICIT", "isExplicit"):
            if key in tags:
                return _explicit_bool(tags[key])
        return None
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str) and tag.lower() in ("explicit", "tag_explicit"):
                return True
            if isinstance(tag, Mapping):
                value = _explicit_from_tags(tag)
                if value is not None:
                    return value
        return False
    return None


@dataclass(frozen=True)
class ProviderAction:
    """A link or HTTP action provided by a music service."""

    title: str
    url: str = field(repr=False)
    method: str = ""
    headers: dict = field(default_factory=dict, repr=False)
    success_message: str = ""
    failure_message: str = ""
    refresh_on_success: bool = False

    def execute(self):
        """Execute the action and return whether it succeeded."""
        response = requests.request(
            self.method,
            self.url,
            headers=self.headers,
            timeout=15,
        )
        return 200 <= response.status_code < 300


@dataclass(eq=False, repr=False)
class MusicServiceBrowseItem(DidlConvertible):
    """One normalized read-only item returned by a configured service."""

    item_id: str
    title: str
    kind: str
    item_type: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    artist_id: str = ""
    album_id: str = ""
    track_number: Optional[Union[str, int]] = None
    summary: str = ""
    album_art_uri: str = ""
    source_transport: str = "smapi"
    section: str = ""
    display_type: str = ""
    variant: str = ""
    can_play: Optional[bool] = None
    can_enumerate: Optional[bool] = None
    can_resume: Optional[bool] = None
    can_add_to_favorites: Optional[bool] = None
    is_ephemeral: Optional[bool] = None
    duration: Optional[Union[int, float, str]] = None
    is_favorite: Optional[bool] = None
    is_explicit: Optional[bool] = None
    can_seek: Optional[bool] = None
    can_skip: Optional[bool] = None
    can_scroll: Optional[bool] = None
    can_cache: Optional[bool] = None
    release_date: str = ""
    mime_type: str = ""
    layout: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    current_show: str = ""
    description: str = ""
    semantic_type: str = ""
    author: str = ""
    narrator: str = ""
    producer: str = ""
    podcast_id: str = ""
    podcast: str = ""
    duration_ms: Optional[int] = None
    position_ms: Optional[int] = None
    is_completed: Optional[bool] = None
    read_only: Optional[bool] = None
    renameable: Optional[bool] = None
    is_user_content: Optional[bool] = None
    can_shuffle: Optional[bool] = None
    dynamic: Optional[Union[str, bool]] = None
    total: Union[int, str] = ""
    has_out_of_band_metadata: Optional[bool] = None
    browser: InitVar[object] = None

    def __post_init__(self, browser):
        self._browser = browser
        if self.duration is None and self.duration_ms is not None:
            self.duration = self.duration_ms / 1000

    def presentation_values(self):
        """Return only fields that a provider may use in a layout template."""
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "albumArtist": self.album_artist,
            "trackNumber": self.track_number if self.track_number is not None else "",
            "author": self.author,
            "narrator": self.narrator,
            "producer": self.producer,
            "podcast": self.podcast,
            "currentShow": self.current_show,
            "description": self.description,
            "summary": self.summary,
            "total": self.total,
            "duration": self.duration if self.duration is not None else "",
            "release_date": self.release_date,
            "releaseDate": self.release_date,
            "item_type": self.item_type,
            "kind": self.kind,
        }

    def to_didl(self):
        """Resolve through the account that supplied this item, only on demand."""
        if self._browser is None:
            raise MusicServiceException("This item has no configured music service")
        return resolve_didl(self._browser, self)

    def __getstate__(self):
        """Never serialize the originating session with an item."""
        return {**vars(self), "_browser": None}

    @property
    def resource_type(self):
        """Describe the browsed resource without changing its playback type."""
        for value in (self.item_type, self.semantic_type):
            label = value.lower()
            if label in ("episode.podcast", "episode.show", "episode"):
                return "episode"
            if label == "podcast":
                return "podcast"
        label = self.item_type.lower()
        if label.startswith("station."):
            return "stream"
        return {"tracklist.program": "program", "collection": "container"}.get(
            label, label
        )

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} {self.title!r} "
            f"({self.item_id}) at {hex(id(self))}>"
        )

    @property
    def can_browse(self):
        """Whether this item supports browsing, including implicit collections.

        The original provider flag remains available as can_enumerate.
        """
        if self.can_enumerate is not None:
            return self.can_enumerate
        # Providers often wrap a station in a collection for display.
        # Opening its detail is independent of enumerating children.
        if self.resource_type in ("station", "stream", "program"):
            return False
        if (
            self.source_transport == "content"
            and self.item_type == "unknown"
            and not self.title
        ):
            return False
        return self.kind == "mediaCollection"


class MusicServiceBrowseSection(MusicServiceBrowseItem):
    """A home view with an ordered preview and a separate provider total."""

    def __init__(self, item_id, title, items, total, **kwargs):
        super().__init__(
            item_id,
            title,
            "mediaCollection",
            "section",
            source_transport="content-section",
            **kwargs,
        )
        self.items = items
        self.total = total


class MusicServiceBrowseResult(SearchResult):
    """A page of items returned by :class:`MusicService`.

    ``number_returned`` counts normalized items. ``provider_count`` is the
    consumed SOAP page size for advancing the provider index, or ``None``
    for a modern root preview or a merged multi-route search. Merged searches
    carry individual offsets/counts in ``variant_pages``.

    Pass ``next_variant_indices`` to search as ``variant_indices`` for the
    next page. A None offset skips that route. Stop when every offset is
    None. Each route reports its own provider index, count and total.
    """

    def __init__(
        self,
        items,
        index=0,
        total=None,
        transport="smapi",
        requested_id="root",
        endpoint="",
        layout=None,
        presentation=None,
        presentation_error="",
        search_type="browse",
        variant_pages=None,
        raw=None,
        provider_count=None,
        display_type="",
    ):
        super().__init__(
            items,
            search_type,
            len(items),
            len(items) if total is None else int(total),
            None,
        )
        self.index = int(index)
        self.provider_count = provider_count
        self.display_type = display_type
        self.transport = transport
        self.requested_id = requested_id
        self.endpoint = endpoint
        self.layout = layout or {}
        self.presentation = presentation
        self.presentation_error = presentation_error
        self.variant_pages = variant_pages or []
        self.next_variant_indices = {}
        self.raw = raw

    @property
    def is_preview_only(self):
        """Whether this playlist returned only its own word cloud.

        Spotify Free can mark the collection playable while returning this
        preview even for recursive enumeration. It supplies no queue items.
        """
        return (
            self.index == 0
            and self.total_matches == len(self) == 1
            and self[0].item_id == self.requested_id
            and self[0].item_type == "playlist"
            and self[0].display_type == "WORDCLOUD"
        )


def _milliseconds(value):
    """Keep zero distinct from absent or malformed timestamps."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isdecimal() and len(value) <= 19:
        return int(value)
    return None


def _policy_fields(policy):
    """Read the shared provider permission flags."""
    return {
        "can_play": policy("canPlay"),
        "can_enumerate": policy("canEnumerate"),
        "can_resume": policy("canResume"),
        "can_add_to_favorites": policy("canAddToFavorites"),
        "is_ephemeral": policy("isEphemeral"),
        "is_favorite": policy("isFavorite"),
        "can_seek": policy("canSeek"),
        "can_skip": policy("canSkip"),
        "can_scroll": policy("canScroll"),
        "can_cache": policy("canCache"),
    }


def _resource_fields(value, policy):
    """Read shared provider metadata without inferring permissions."""
    position = value("positionInformation") or {}

    def name(key):
        entry = value(key, "")
        return entry.get("name", "") if isinstance(entry, dict) else entry

    user_content = policy("userContent")
    return {
        "semantic_type": value("semanticType", ""),
        "podcast_id": value("podcastId", ""),
        "podcast": name("podcast"),
        "author": name("author"),
        "producer": name("producer"),
        "narrator": name("narrator"),
        "duration_ms": _milliseconds(value("durationMillis")),
        "position_ms": _milliseconds(position.get("offsetMillis")),
        "is_completed": _explicit_bool(
            position.get("isCompleted", value("isCompleted"))
        ),
        "read_only": policy("readOnly"),
        "renameable": policy("renameable"),
        "is_user_content": (
            user_content if user_content is not None else policy("isUserContent")
        ),
        "can_shuffle": policy("canShuffle"),
        "dynamic": value("dynamic"),
    }


def smapi_item(record, browser=None, *, item_class=MusicServiceBrowseItem):
    """Normalize one legacy SMAPI record."""
    stream_metadata = record.get("streamMetadata") or {}
    metadata = record.get("trackMetadata") or stream_metadata

    def value(key, default=None):
        return metadata.get(key, record.get(key, default))

    def track_policy(key):
        # TrackMetadata declares these flags for mediaMetadata; collections
        # declare their own flags directly, even if nested metadata is present.
        if record.get("kind") != "mediaCollection":
            inner = _explicit_bool(metadata.get(key))
            if inner is not None:
                return inner
        return _explicit_bool(record.get(key))

    album = value("album", "")
    if isinstance(album, dict):
        album = album.get("name", "")
    title = record.get("title") or record.get("name") or ""
    explicit = _explicit_bool(value("isExplicit"))
    if explicit is None:
        explicit = _explicit_from_tags(record.get("tags"))
    return item_class(
        browser=browser,
        item_id=str(record.get("id", "")),
        title=title,
        kind=record.get("kind", ""),
        item_type=str(record.get("itemType", "")),
        artist=value("artist", ""),
        album=album,
        album_artist=value("albumArtist", ""),
        artist_id=value("artistId", ""),
        album_id=value("albumId", ""),
        track_number=value("trackNumber"),
        summary=str(record.get("summary", "")),
        current_show=stream_metadata.get("currentShow", ""),
        description=stream_metadata.get("description", ""),
        album_art_uri=_artwork_uri(record),
        display_type=str(record.get("displayType", "")),
        duration=value("duration"),
        **_policy_fields(track_policy),
        **_resource_fields(value, track_policy),
        is_explicit=explicit,
        release_date=value("releaseDate", ""),
        mime_type=value("mimeType", ""),
        total=record.get("total", ""),
        has_out_of_band_metadata=_explicit_bool(record.get("hasOutOfBandMetadata")),
        raw=record,
    )
