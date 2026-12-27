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
from ..exceptions import MusicServiceException

_URI_SAFE_BYTES = (
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789$-_.!*'(),"
)


def escape_provider_id(value, *, preserve_escapes=False):
    """Encode UTF-8 text, retaining provider-supplied escapes when requested."""
    data = str(value).encode("utf-8")
    result = []
    index = 0
    while index < len(data):
        byte = data[index]
        if (
            preserve_escapes
            and byte == 37
            and index + 2 < len(data)
            and all(
                chr(part) in "0123456789abcdefABCDEF"
                for part in data[index + 1 : index + 3]
            )
        ):
            result.append(data[index : index + 3].decode("ascii"))
            index += 3
            continue
        result.append(chr(byte) if byte in _URI_SAFE_BYTES else f"%{byte:02x}")
        index += 1
    return "".join(result)


# File extension and the MIME type the player expects in protocolInfo.
_HTTP_FORMATS = {
    "audio/aac": ("mp4", "audio/mp4"),
    "audio/mp4": ("mp4", "audio/mp4"),
    "audio/mpeg": ("mp3", "audio/mpeg3"),
    "audio/mp3": ("mp3", "audio/mpeg3"),
    "audio/mpeg3": ("mp3", "audio/mpeg3"),
    "audio/wma": ("wma", "audio/wma"),
    "audio/wav": ("wav", "audio/wav"),
    "audio/aiff": ("aiff", "audio/aiff"),
    "audio/flac": ("flac", "audio/flac"),
    "audio/ogg": ("ogg", "application/ogg"),
    "application/ogg": ("ogg", "application/ogg"),
    "application/dash+xml": ("mpd", "application/dash+xml"),
    "application/octet-stream": ("unknown", "application/octet-stream"),
}
_SPECIAL_FORMATS = {
    "audio/x-ms-wma": ("x-sonos-mms", "sonos.com-mms:*:audio/x-ms-wma:*"),
    "audio/x-spotify": ("x-sonos-spotify", "sonos.com-spotify:*:audio/x-spotify:*"),
    "audio/vnd.radiotime": (
        "x-sonosapi-rtrecent",
        "sonos.com-rtrecent:*:audio/x-sonos-recent:*",
    ),
}
_HLS_MIME_TYPES = {
    "audio/mpegurl",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
}

# Sonos prefixes encode the playback flags in the low 16 bits.
_MEDIA_TYPES = {
    "track": ("10030020", "object.item.audioItem.musicTrack"),
    "stream": ("00090000", "object.item.audioItem.audioBroadcast"),
    "program": ("000c0068", "object.item.audioItem.audioBroadcast"),
    "show": ("10156128", "object.item.audioItem.show"),
    "episode": ("10156128", "object.item.audioItem.podcast"),
    "audiobook": ("101340c8", "object.item.audioItem.audioBook"),
}


def escape_id(item_id):
    """Escape a provider ID while retaining its existing percent escapes."""
    return escape_provider_id(item_id, preserve_escapes=True)


def normalize_item_type(item_type):
    """Resolve compound browse types such as trackList.program."""
    label = (item_type or "").lower()
    if label in ("episode.podcast", "episode.show"):
        return "episode"
    return label.rsplit(".", 1)[-1]


def _media_type(service_id, kind, mime):
    """Select the DIDL prefix and class together, including provider overrides."""
    try:
        prefix, klass = _MEDIA_TYPES[kind]
    except KeyError as error:
        raise MusicServiceException(
            f"Unsupported playback type {kind!r} cannot be played directly"
        ) from error
    if kind == "track":
        if service_id == 201 and mime in _HLS_MIME_TYPES:
            prefix = "10030028"
        elif service_id in (9, 12, 204):
            prefix = "10032020"
    return prefix, klass


def resolve_item(browser, item):
    """Resolve the fields needed to build a playback URI and DIDL.

    Args:
        browser (MusicService): The service/account to play through.
        item (MusicServiceBrowseItem):
            An item returned by a browse, search or metadata read.

    Returns:
        tuple: ``(item_id, item_type, mime, title)``. ``item_type`` is the
        normalized base type and ``mime`` is lowercased (both may be empty
        when the provider does not advertise them).
    """
    item_id = item.item_id
    title = item.title
    item_type = normalize_item_type(item.resource_type)
    mime = (item.mime_type or "").lower()

    # Programs and audiobooks use only the provider ID. For other
    # resources a missing MIME type can change the URI scheme.
    if item_type not in _MEDIA_TYPES or (
        not mime and item_type not in ("program", "audiobook")
    ):
        metadata = browser.get_media_metadata(item_id)
        if item_type not in _MEDIA_TYPES:
            item_type = normalize_item_type(metadata.item_type) or item_type
        mime = (metadata.mime_type or mime).lower()
        title = title or metadata.title

    return item_id, item_type, mime, title


def _uri(browser, path, flags):
    """Append the speaker's account identifiers in wire order."""
    return (
        f"{path}?sid={browser.descriptor.service_id}&flags={flags}"
        f"&sn={browser.account.serial_number}"
    )


def _resource(browser, item_id, kind, mime, prefix, flags):
    """Build a native resource with a matching URI and protocolInfo."""
    if kind == "program":
        path = f"x-sonosapi-radio:{item_id}"
        protocol = "x-sonosapi-radio:*:audio/x-sonosapi-radio:*"
    elif kind == "audiobook":
        path = f"x-rincon-cpcontainer:{prefix}{item_id}"
        protocol = "x-rincon-cpcontainer:*:*:*"
    elif kind == "stream":
        scheme = "x-sonosapi-hls" if mime in _HLS_MIME_TYPES else "x-sonosapi-stream"
        path = f"{scheme}:{item_id}"
        protocol = f"{scheme}:*:*:*"
    elif mime in _SPECIAL_FORMATS:
        scheme, protocol = _SPECIAL_FORMATS[mime]
        path = f"{scheme}:{item_id}"
    elif mime in _HLS_MIME_TYPES:
        protocol = "x-sonosapi-hls-static:*:*:*"
        if kind == "track" and int(browser.descriptor.service_id) == 201:
            item_id = escape_id(item_id)
            protocol = "sonos.com-http:*:application/x-mpegURL:*"
        path = f"x-sonosapi-hls-static:{item_id}"
    else:
        try:
            extension, media_type = _HTTP_FORMATS[mime]
        except KeyError as error:
            raise MusicServiceException(
                f"Unsupported MIME type {mime!r} for "
                f"{browser.descriptor.service_name} item {item_id!r}"
            ) from error
        item_id = escape_id(item_id)
        path = f"x-sonos-http:{item_id}.{extension}"
        protocol = f"sonos.com-http:*:{media_type}:*"
    return item_id, DidlResource(_uri(browser, path, flags), protocol)


def media_didl(browser, item_id, title, item_type, mime=None, *, item=None):
    """Build URI and DIDL together so both use the same provider ID and flags."""
    kind = normalize_item_type(item_type)
    mime = mime.lower() if mime is not None else None
    prefix, klass = _media_type(int(browser.descriptor.service_id), kind, mime)
    flags = int(prefix[4:], 16)
    if item is not None and kind in ("track", "episode", "show"):
        flags = _playback_flags(item, flags)
        prefix = f"{prefix[:4]}{flags & 0xFFFF:04x}"
    resources = []
    if mime is not None or kind in ("program", "audiobook", "stream"):
        item_id, resource = _resource(browser, item_id, kind, mime, prefix, flags)
        resources.append(resource)
    cls = didl_class_to_soco_class(klass)
    return cls(
        title,
        "1004006c" + item_id,
        prefix + item_id,
        desc=browser.account.udn or browser.descriptor.desc,
        resources=resources,
    )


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


def _playback_flags(item, flags):
    """Apply explicit policy fields to the resource's existing defaults."""
    if item.can_play is not None:
        flags = (flags & ~0x18) | (0x08 if item.can_play else 0x10)
    if item.can_add_to_favorites is not None:
        flags &= ~0x2020
        if item.can_add_to_favorites:
            flags |= {True: 0x2000, False: 0x20, None: 0x2020}[item.is_favorite]
    if item.can_skip is False:
        flags |= 0x80
    if item.has_out_of_band_metadata is True:
        flags |= 0x100
    if item.is_ephemeral is True:
        flags |= 0x1000
    if item.can_resume is True:
        flags |= 0x4000
    if item.can_seek is False:
        flags |= 0x8000
    if item.is_explicit is True:
        flags |= 0x10000

    return flags


def container_didl(browser, item):
    """Encode the provider collection and its flags for player-side expansion."""
    flags = _playback_flags(item, 0x08)
    if item.can_cache is not False:
        flags |= 0x40
    if item.can_scroll is not False:
        flags |= 0x02
    if item.is_user_content:
        flags |= 0x400
    if item.renameable:
        flags |= 0x800
    if item.can_enumerate is not False:
        flags |= 0x04
    type_code, klass = _CONTAINER_TYPES[item.item_type]
    prefix = 0x10000000 | (type_code << 16) | (flags & 0xFFFF)
    full_id = f"{prefix:08x}{escape_id(item.item_id)}"
    uri = _uri(browser, "x-rincon-cpcontainer:" + full_id, flags)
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


def resolve_didl(browser, item):
    """Build DIDL using the provider identifier and account descriptor."""
    if not item.item_id:
        raise MusicServiceException("Missing provider item ID")
    if item.item_type == "artist":
        return DidlMusicArtist(
            item.title,
            "",
            "10052064" + escape_id(item.item_id),
            desc=browser.account.udn or browser.descriptor.desc,
            album_art_uri=item.album_art_uri or None,
        )
    if item.item_type in ("album", "playlist") or (
        item.item_type == "show" and item.kind == "mediaCollection"
    ):
        return container_didl(browser, item)
    item_id, kind, mime, title = resolve_item(browser, item)
    result = media_didl(browser, item_id, title, kind, mime, item=item)
    if kind == "track":
        result.creator = item.artist or item.album_artist or None
        result.album = item.album or None
        result.original_track_number = item.track_number
    if item.album_art_uri:
        result.album_art_uri = item.album_art_uri
    return result
