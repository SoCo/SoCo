"""Playback URI and DIDL metadata builders for configured music services.

The player resolves music-service streams itself. The URI it needs is keyed
on the item type, MIME type and the item-id prefix: the prefix carries the
playback flags and type code, while the MIME type selects a scheme and file
extension. The DIDL metadata carries the account's service descriptor
(``cdudn``) so the player knows which account's credentials to use.

This module maps provider identifiers and policy to standard SoCo DIDL
objects. It performs no speaker operations.
"""

from ..data_structures import (
    DidlContainer,
    DidlMusicArtist,
    DidlResource,
    didl_class_to_soco_class,
)
from ..exceptions import MusicServiceAuthException, MusicServiceException
from .util import _explicit_bool

# MIME type -> file extension for ``x-sonos-http:`` track URIs.
_MIME_TO_EXT = {
    "audio/aac": "mp4",
    "audio/mp4": "mp4",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mpeg3": "mp3",
    "audio/wma": "wma",
    "audio/wav": "wav",
    "audio/aiff": "aiff",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "application/dash+xml": "mpd",
    "application/octet-stream": "unknown",
}

# MIME type -> DIDL resource protocolInfo.
_MIME_TO_PROTOCOL_INFO = {
    "audio/x-ms-wma": "sonos.com-mms:*:audio/x-ms-wma:*",
    "audio/mp3": "sonos.com-http:*:audio/mpeg3:*",
    "audio/mpeg": "sonos.com-http:*:audio/mpeg3:*",
    "audio/mpeg3": "sonos.com-http:*:audio/mpeg3:*",
    "audio/wma": "sonos.com-http:*:audio/wma:*",
    "audio/aac": "sonos.com-http:*:audio/mp4:*",
    "audio/mp4": "sonos.com-http:*:audio/mp4:*",
    "audio/wav": "sonos.com-http:*:audio/wav:*",
    "audio/aiff": "sonos.com-http:*:audio/aiff:*",
    "audio/flac": "sonos.com-http:*:audio/flac:*",
    "audio/x-spotify": "sonos.com-spotify:*:audio/x-spotify:*",
    "application/ogg": "sonos.com-http:*:application/ogg:*",
    "audio/ogg": "sonos.com-http:*:application/ogg:*",
    "audio/vnd.radiotime": "sonos.com-rtrecent:*:audio/x-sonos-recent:*",
    "application/dash+xml": "sonos.com-http:*:application/dash+xml:*",
    "application/octet-stream": "sonos.com-http:*:application/octet-stream:*",
}

_HLS_MIME_TYPES = {
    "audio/mpegurl",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
}

# DIDL ``upnp:class`` per normalized item type.
_ITEM_CLASSES = {
    "track": "object.item.audioItem.musicTrack",
    "stream": "object.item.audioItem.audioBroadcast",
    "program": "object.item.audioItem.audioBroadcast",
    "show": "object.item.audioItem.show",
    "episode": "object.item.audioItem.podcast",
    "audiobook": "object.item.audioItem.audioBook",
}

# DIDL item-id prefix per item type. The low 16 bits of the prefix are the
# playback flags; the next byte is the item type code.
_ITEM_ID_PREFIXES = {
    "track": "10030020",
    "stream": "00090000",
    "program": "000c0068",
    "show": "10156128",
    "episode": "10156128",
    "audiobook": "101340c8",
}

# Services whose tracks use the 0x2020 flag prefix instead of 0x0020.
_TRACK_PREFIX_OVERRIDES = {9: "10032020", 12: "10032020", 204: "10032020"}


def escape_id(item_id):
    """Percent-encode punctuation in a provider item id.

    The x-sonos-http URI and its DIDL item identifiers require embedded
    provider punctuation to be escaped, as emitted by the native controller.
    """
    return (
        str(item_id)
        .replace(":", "%3a")
        .replace("/", "%2f")
        .replace("?", "%3f")
        .replace("=", "%3d")
        .replace("&", "%26")
        .replace("#", "%23")
    )


def normalize_item_type(item_type):
    """Return the base item type from a possibly-compound browse type.

    Sonos Radio, for example, advertises ``trackList.program`` and
    ``station.broadcast`` where the authoritative provider type is the part
    after the dot.
    """
    if not item_type:
        return ""
    if str(item_type).lower() in ("episode.podcast", "episode.show"):
        return "episode"
    return str(item_type).rsplit(".", 1)[-1].lower()


def _amazon_hls_track(browser, item_type, mime):
    """Match Amazon tracks returned by the player's SOAP queue expansion."""
    return (
        int(browser.descriptor.service_id) == 201
        and item_type == "track"
        and mime.lower() in _HLS_MIME_TYPES
    )


def _prefix_for(browser, item_type, mime=""):
    """Choose the Sonos prefix separately from the opaque provider ID."""
    if item_type not in _ITEM_ID_PREFIXES:
        raise MusicServiceException(f"Unsupported playback type {item_type!r}")
    if _amazon_hls_track(browser, item_type, mime):
        return "10030028"
    if item_type == "track":
        return _TRACK_PREFIX_OVERRIDES.get(
            int(browser.descriptor.service_id), _ITEM_ID_PREFIXES["track"]
        )
    return _ITEM_ID_PREFIXES[item_type]


def _flags_from_prefix(prefix):
    """Return the playback flags encoded in an item-id prefix."""
    return int(prefix, 16) & 0xFFFF


def resolve_item(browser, item, *, for_playback=False):
    """Resolve the fields needed to build a playback URI and DIDL.

    Args:
        browser (MusicService): The service/account to play through.
        item (MusicServiceBrowseItem):
            An item returned by a browse, search or metadata read.
        for_playback (bool): Reject explicit play denials. Other consumers
            such as favorites can still resolve the resource.

    Returns:
        tuple: ``(item_id, item_type, mime, title)``. ``item_type`` is the
        normalized base type and ``mime`` is lowercased (both may be empty
        when the provider does not advertise them).
    """
    if for_playback and item.can_play is False:
        raise MusicServiceException("Provider item is not playable")
    item_id = item.item_id
    title = item.title
    item_type = normalize_item_type(item.item_type)
    mime = (item.mime_type or "").lower()

    # Compound browse types (eg ``trackList.program``) and missing MIME
    # information need the provider's authoritative ``getMediaMetadata``.
    # The browse type already tells us the right shape for known types (a
    # ``trackList.program`` is a program, not the ``track`` some providers
    # report back), so only adopt the metadata's item type when the browse
    # type is unrecognised (eg ``station.broadcast`` -> ``stream``).
    if item_type not in _ITEM_CLASSES or not mime:
        try:
            metadata = browser.get_media_metadata(item_id)
        except MusicServiceAuthException:
            raise
        except MusicServiceException:
            # These schemes depend only on the browse type and provider ID.
            if item_type not in ("program", "audiobook"):
                raise
            metadata = None
        if metadata:
            if for_playback and metadata.can_play is False:
                raise MusicServiceException("Provider item is not playable")
            metadata_type = normalize_item_type(metadata.item_type)
            if item_type not in _ITEM_CLASSES:
                item_type = metadata_type or item_type
            mime = (metadata.mime_type or mime).lower()
            title = title or metadata.title

    return item_id, item_type, mime, title


def _uri(scheme, item_id, extension, service_id, flags, serial):
    """Build one player URI in the order the player expects."""
    return (
        f"{scheme}{item_id}{extension}?sid={service_id}" f"&flags={flags}&sn={serial}"
    )


def build_uri(browser, item_id, item_type, mime=""):
    """Return the player URI for one playable item.

    Args:
        browser (MusicService): The service/account to play through.
        item_id (str): The provider item id (eg ``song:1844932150``).
        item_type (str): The normalized item type (``track``, ``stream``,
            ``program``, ``show``, ``episode`` or ``audiobook``).
        mime (str): The provider MIME type, when known.

    Returns:
        str: A URI to hand to :meth:`SoCo.play_uri` or
        :meth:`SoCo.add_uri_to_queue`.

    Raises:
        MusicServiceException: If ``item_type`` is not playable or the MIME
            type has no known URI mapping.
    """
    item_type = normalize_item_type(item_type)
    if item_type not in _ITEM_CLASSES:
        raise MusicServiceException(
            f"{browser.descriptor.service_name} items of type "
            f"{item_type or 'unknown'!r} cannot be played directly; browse "
            "into the item to find a playable track or stream"
        )

    service_id = int(browser.descriptor.service_id)
    serial = browser.account.serial_number
    prefix = _prefix_for(browser, item_type, mime or "")
    flags = _flags_from_prefix(prefix)
    mime = (mime or "").lower()

    if item_type == "program":
        return _uri("x-sonosapi-radio:", item_id, "", service_id, flags, serial)

    if item_type == "audiobook":
        return _uri(
            "x-rincon-cpcontainer:",
            prefix + item_id,
            "",
            service_id,
            flags,
            serial,
        )

    if item_type == "stream":
        scheme = "x-sonosapi-hls:" if mime in _HLS_MIME_TYPES else "x-sonosapi-stream:"
        return _uri(scheme, item_id, "", service_id, flags, serial)

    if mime == "audio/x-ms-wma":
        return _uri("x-sonos-mms:", item_id, "", service_id, flags, serial)

    if mime == "audio/x-spotify":
        return _uri("x-sonos-spotify:", item_id, "", service_id, flags, serial)

    if mime == "audio/vnd.radiotime":
        return _uri("x-sonosapi-rtrecent:", item_id, "", service_id, flags, serial)

    if mime in _HLS_MIME_TYPES:
        if _amazon_hls_track(browser, item_type, mime):
            item_id = escape_id(item_id)
        return _uri("x-sonosapi-hls-static:", item_id, "", service_id, flags, serial)

    extension = _MIME_TO_EXT.get(mime)
    if extension is None:
        raise MusicServiceException(
            f"Unsupported MIME type {mime!r} for "
            f"{browser.descriptor.service_name} item {item_id!r}"
        )
    return _uri(
        "x-sonos-http:",
        escape_id(item_id),
        f".{extension}",
        service_id,
        flags,
        serial,
    )


def _protocol_info(item_type, mime):
    """Return the DIDL resource protocolInfo for an item."""
    mime = (mime or "").lower()
    if item_type == "program":
        return "x-sonosapi-radio:*:audio/x-sonosapi-radio:*"
    if item_type == "audiobook":
        return "x-rincon-cpcontainer:*:*:*"
    if item_type == "stream":
        if mime in _HLS_MIME_TYPES:
            return "x-sonosapi-hls:*:*:*"
        return "x-sonosapi-stream:*:*:*"
    if mime in _HLS_MIME_TYPES:
        return "x-sonosapi-hls-static:*:*:*"
    return _MIME_TO_PROTOCOL_INFO.get(mime, "")


def media_didl(browser, item_id, title, item_type, mime="", uri=""):
    """Build the provider's concrete track, broadcast or other DIDL item."""
    item_type = normalize_item_type(item_type)
    prefix = _prefix_for(browser, item_type, mime or "")
    klass = _ITEM_CLASSES[item_type]
    amazon_hls = _amazon_hls_track(browser, item_type, mime or "")
    if uri.startswith("x-sonos-http:") or amazon_hls:
        item_id = escape_id(item_id)
    full_id = prefix + item_id
    desc = browser.account.udn or browser.descriptor.desc
    protocol_info = (
        "sonos.com-http:*:application/x-mpegURL:*"
        if amazon_hls
        else _protocol_info(item_type, mime)
    )
    cls = didl_class_to_soco_class(klass)
    resources = [DidlResource(uri, protocol_info)] if uri else []
    return cls(title, "1004006c" + item_id, full_id, desc=desc, resources=resources)


class ServiceContainer(DidlContainer):
    """Sonos expands a service container using its separately supplied URI."""

    tag = "item"
    _translation = {
        "album": ("upnp", "album"),
        "creator": ("dc", "creator"),
        "album_art_uri": ("upnp", "albumArtURI"),
        "album_artist": ("r", "albumArtist"),
        "description": ("r", "description"),
    }

    def to_element(self, include_namespaces=False):
        element = super().to_element(include_namespaces)
        for resource in element.findall("res"):
            element.remove(resource)
        return element


# Native extended object types for ordinary music-service containers.
_CONTAINER_TYPES = {
    "album": (4, "object.container.album.musicAlbum"),
    "playlist": (6, "object.container.playlistContainer"),
    "show": (8, "object.container"),
}


def is_contextual_show(item):
    """Whether a browsable show supports selecting an episode, not Play All."""
    return (
        item.item_type == "show"
        and item.kind == "mediaCollection"
        and item.can_enumerate is not False
        and item.can_play is False
    )


def container_didl(browser, item):
    """Build a DIDL object for player-side expansion of a playable collection.

    Album and playlist expansion is distinct from single-item AVTransport
    playback. A browsable show with a false play policy can also be expanded
    for contextual episode selection; this does not make the show itself playable.
    """
    contextual_show = is_contextual_show(item)
    if not contextual_show and (
        item.item_type not in ("album", "playlist") or item.can_play is not True
    ):
        raise MusicServiceException(
            "Only a playable album, playlist or browsable show can be expanded"
        )
    if not item.item_id:
        raise MusicServiceException("Music-service container has no item ID")

    # The extended identifier combines item type and policy flags.
    # 0x40 denotes a collection, 0x08 canPlay, 0x10 cannotPlay.
    flags = 0x50 if contextual_show else 0x48
    if item.can_enumerate is True:
        flags |= 0x04
    if item.can_add_to_favorites is True:
        flags |= {True: 0x2000, False: 0x20, None: 0x2020}[item.is_favorite]
    if item.can_skip is False:
        flags |= 0x80
    if _explicit_bool(item.raw.get("hasOutOfBandMetadata")) is True:
        flags |= 0x100
    if item.is_ephemeral is True:
        flags |= 0x1000
    if item.can_resume is True:
        flags |= 0x4000
    if item.can_seek is False:
        flags |= 0x8000
    if item.is_explicit is True:
        flags |= 0x10000

    type_code, klass = _CONTAINER_TYPES[item.item_type]
    full_id = f"{0x10000000 | (type_code << 16) | flags:08x}{escape_id(item.item_id)}"
    uri = _uri(
        "x-rincon-cpcontainer:",
        full_id,
        "",
        browser.descriptor.service_id,
        flags,
        browser.account.serial_number,
    )
    if item.display_type:
        klass += ".#" + item.display_type
    result = ServiceContainer(
        item.title,
        "",
        full_id,
        desc=browser.account.udn or browser.descriptor.desc,
        resources=[DidlResource(uri, "x-rincon-cpcontainer:*:*:*")],
        album=item.album or None,
        creator=item.artist or None,
        album_art_uri=item.album_art_uri or None,
        album_artist=item.album_artist or None,
        description=item.summary or None,
    )
    result.item_class = klass
    return result


def resolve_didl(browser, item, purpose, start_index, shuffle):
    """Apply account and provider policy before materializing a resource."""
    if browser.descriptor.auth_type == "Anonymous" and not browser.account.udn:
        raise MusicServiceException(
            f"{browser.descriptor.service_name} is not added to this household"
        )
    if not item.item_id:
        raise MusicServiceException("Missing provider item ID")
    favorite = purpose == "favorite"
    if favorite and item.can_add_to_favorites is False:
        raise MusicServiceException("Provider does not allow favorites")
    if favorite and item.item_type == "artist":
        return DidlMusicArtist(
            item.title,
            "",
            "10052064" + escape_id(item.item_id),
            desc=browser.account.udn or browser.descriptor.desc,
            album_art_uri=item.album_art_uri or None,
        )
    queued = purpose in ("queue", "play")
    if item.item_type in ("album", "playlist") or (queued and item.item_type == "show"):
        if purpose == "direct":
            raise MusicServiceException("Use the queue for a collection")
        if item.item_type == "show" and purpose == "play" and start_index is None:
            raise MusicServiceException("Select an episode position within the show")
        if shuffle and item.can_shuffle is False:
            raise MusicServiceException("Provider does not allow shuffle")
        if item.can_play is None:
            primary = browser.get_extended_metadata(item)["primary"]
            if (
                not primary
                or primary.item_id != item.item_id
                or primary.item_type != item.item_type
            ):
                raise MusicServiceException(
                    "Provider returned different container metadata"
                )
            item = primary
        if shuffle and item.can_shuffle is False:
            raise MusicServiceException("Provider does not allow shuffle")
        if item.item_type == "show" and not is_contextual_show(item):
            raise MusicServiceException(
                "Provider show is not a browsable episode collection"
            )
        if item.item_type != "show" and item.can_play is not True:
            raise MusicServiceException("Provider container is not explicitly playable")
        return container_didl(browser, item)
    item_id, kind, mime, title = resolve_item(
        browser, item, for_playback=queued or purpose == "direct"
    )
    if queued and kind not in ("track", "episode"):
        raise MusicServiceException("Select a track or episode for the queue")
    uri = build_uri(browser, item_id, kind, mime)
    result = media_didl(browser, item_id, title, kind, mime, uri)
    if item.album_art_uri:
        result.album_art_uri = item.album_art_uri
    return result
