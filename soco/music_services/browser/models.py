"""Normalized browse models for configured music-service browsing."""

from .util import (
    _artwork_uri,
    _as_mapping,
    _as_string,
    _explicit_bool,
    _explicit_from_tags,
)


class MusicServiceBrowseItem:
    """One normalized read-only item returned by a configured service."""

    def __init__(
        self,
        item_id,
        title,
        kind,
        item_type="",
        artist="",
        album="",
        album_artist="",
        artist_id="",
        album_id="",
        track_number=None,
        summary="",
        album_art_uri="",
        source_transport="smapi",
        section="",
        display_type="",
        variant="",
        can_play=None,
        can_enumerate=None,
        can_resume=None,
        can_add_to_favorites=None,
        is_ephemeral=None,
        duration=None,
        is_favorite=None,
        is_explicit=None,
        can_seek=None,
        can_skip=None,
        can_scroll=None,
        release_date="",
        mime_type="",
        layout=None,
        raw=None,
        album_art_uri_template="",
        current_show="",
        description="",
    ):
        self.item_id = item_id
        self.title = title
        self.kind = kind
        self.item_type = item_type
        self.artist = artist
        self.album = album
        self.album_artist = album_artist
        self.artist_id = artist_id
        self.album_id = album_id
        self.track_number = track_number
        self.summary = summary
        self.current_show = current_show
        self.description = description
        self.album_art_uri = album_art_uri
        self.album_art_uri_template = album_art_uri_template or album_art_uri
        self.source_transport = source_transport
        self.section = section
        self.display_type = display_type
        self.variant = variant
        self.can_play = can_play
        self.can_enumerate = can_enumerate
        self.can_resume = can_resume
        self.can_add_to_favorites = can_add_to_favorites
        self.is_ephemeral = is_ephemeral
        self.duration = duration
        self.is_favorite = is_favorite
        self.is_explicit = is_explicit
        self.can_seek = can_seek
        self.can_skip = can_skip
        self.can_scroll = can_scroll
        self.release_date = release_date
        self.mime_type = mime_type
        self.layout = layout or {}
        self.raw = raw or {}

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} {self.title!r} "
            f"({self.item_id}) at {hex(id(self))}>"
        )

    @property
    def can_browse(self):
        """bool: Whether selecting this item should request child metadata."""
        if self.can_enumerate is not None:
            return self.can_enumerate
        if self.source_transport == "content":
            # Modern station cards wrap stream resources in a container,
            # but without an explicit enumeration policy they are leaf details.
            if self.item_type == "station":
                return False
            # An unnamed placeholder has no known resource type or action.
            if self.item_type == "unknown" and self.title == self.item_id:
                return False
        return self.kind == "mediaCollection"


class MusicServiceBrowseSection:
    """One ordered modern-root view with its embedded child items."""

    def __init__(
        self,
        section_id,
        title,
        display_type="",
        items=None,
        total=None,
        can_enumerate=None,
        can_play=None,
        can_add_to_favorites=None,
        is_ephemeral=None,
        is_favorite=None,
        layout=None,
        raw=None,
    ):
        self.section_id = section_id
        self.title = title
        self.display_type = display_type
        self.items = list(items or [])
        self.total = len(self.items) if total is None else int(total)
        self.can_enumerate = can_enumerate
        self.can_play = can_play
        self.can_add_to_favorites = can_add_to_favorites
        self.is_ephemeral = is_ephemeral
        self.is_favorite = is_favorite
        self.layout = layout or {}
        self.raw = raw or {}

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} {self.title!r} "
            f"({self.section_id}) items={len(self.items)} at {hex(id(self))}>"
        )


class MusicServiceBrowseResult:
    """A page of items returned by :class:`MusicServiceBrowser`.

    ``count`` is the number of normalized items. ``provider_count`` is the
    consumed SOAP page size for advancing the provider index, or ``None``
    for a modern root preview or a merged multi-route search. Merged searches
    carry individual offsets/counts in ``variant_pages``.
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
        sections=None,
        variant_pages=None,
        raw=None,
        provider_count=None,
    ):
        self.items = list(items)
        self.sections = list(sections or [])
        self.index = int(index)
        self.count = len(self.items)
        self.provider_count = provider_count
        self.total = self.count if total is None else int(total)
        self.transport = transport
        self.requested_id = requested_id
        self.endpoint = endpoint
        self.layout = layout or {}
        self.presentation = presentation
        self.presentation_error = presentation_error
        self.variant_pages = list(variant_pages or [])
        self.raw = raw

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} count={self.count} "
            f"total={self.total} transport={self.transport!r} "
            f"at {hex(id(self))}>"
        )


def _legacy_item(record, source_transport="smapi"):
    """Normalize one legacy SMAPI record."""
    stream_metadata = _as_mapping(record.get("streamMetadata"))
    metadata = _as_mapping(record.get("trackMetadata") or stream_metadata)

    def field(key, default=None):
        if key in metadata:
            return metadata[key]
        return record.get(key, default)

    def track_policy(key):
        # TrackMetadata declares these flags for mediaMetadata; collections
        # declare their own flags directly, even if nested metadata is present.
        outer = _explicit_bool(record.get(key))
        inner = _explicit_bool(metadata.get(key))
        if record.get("provider_kind", record.get("kind")) == "mediaCollection":
            return outer
        return inner if inner is not None else outer

    artist = _as_string(field("artist", ""))
    album_value = field("album", "")
    album = _as_string(album_value) or _as_string(_as_mapping(album_value).get("name"))
    album_artist = _as_string(field("albumArtist", ""))
    artist_id = _as_string(field("artistId", ""))
    album_id = _as_string(field("albumId", ""))
    track_number = field("trackNumber")
    title = record.get("title") or record.get("name") or record.get("id", "")
    explicit = _explicit_bool(field("isExplicit"))
    if explicit is None:
        explicit = _explicit_from_tags(record.get("tags"))
    return MusicServiceBrowseItem(
        item_id=str(record.get("id", "")),
        title=title,
        kind=record.get("kind", record.get("provider_kind", "mediaMetadata")),
        item_type=str(record.get("itemType", "")),
        artist=artist,
        album=album,
        album_artist=album_artist,
        artist_id=artist_id,
        album_id=album_id,
        track_number=track_number,
        summary=str(record.get("summary", "")),
        current_show=_as_string(stream_metadata.get("currentShow")),
        description=_as_string(stream_metadata.get("description")),
        album_art_uri=_artwork_uri(record),
        album_art_uri_template=_artwork_uri(record, template=True),
        source_transport=source_transport,
        display_type=str(record.get("displayType", "")),
        can_play=track_policy("canPlay"),
        can_enumerate=_explicit_bool(record.get("canEnumerate")),
        can_resume=track_policy("canResume"),
        can_add_to_favorites=track_policy("canAddToFavorites"),
        is_ephemeral=_explicit_bool(record.get("isEphemeral")),
        duration=field("duration"),
        is_favorite=track_policy("isFavorite"),
        is_explicit=explicit,
        can_seek=track_policy("canSeek"),
        can_skip=track_policy("canSkip"),
        can_scroll=_explicit_bool(record.get("canScroll")),
        release_date=_as_string(field("releaseDate", "")),
        mime_type=_as_string(field("mimeType", "")),
        raw=dict(record),
    )
