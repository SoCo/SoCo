"""Manifest-driven content home-page browsing."""

import re
import uuid
from collections.abc import Mapping

import requests

from ...exceptions import MusicServiceException
from .models import MusicServiceBrowseItem, _resource_fields
from .util import (
    DESKTOP_USER_AGENT,
    _artwork_uri,
    _as_list,
    _as_mapping,
    _as_string,
    _explicit_bool,
    _explicit_from_tags,
)


def _validate_manifest_schema(manifest, service_name):
    """Accept schema versions through 1.0, matching native compatibility.

    Older descriptors can omit the version; retain that backward-compatible
    exception rather than accepting unsupported future schema versions.
    """
    if "schemaVersion" not in manifest:
        return
    version = manifest["schemaVersion"]
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+", version):
        raise MusicServiceException(
            f"{service_name} manifest has invalid schemaVersion {version!r}"
        )
    try:
        major, minor = map(int, version.split("."))
    except ValueError as error:
        raise MusicServiceException(
            f"{service_name} manifest has invalid schemaVersion {version!r}"
        ) from error
    if (major, minor) > (1, 0):
        raise MusicServiceException(
            f"{service_name} manifest schemaVersion {version!r} is unsupported"
        )


def _service_manifest(music_service, session, language="en-US"):
    """Fetch and decode the manifest advertised by ListAvailableServices."""
    if not music_service.manifest_uri:
        return {}
    try:
        response = session.get(
            music_service.manifest_uri,
            headers={"Accept": "application/json", "Accept-Language": language},
            timeout=20,
        )
        response.raise_for_status()
    except requests.RequestException as error:
        raise MusicServiceException(
            f"{music_service.service_name} manifest request failed: {error}"
        ) from error
    try:
        manifest = response.json()
    except ValueError as error:
        raise MusicServiceException(
            f"{music_service.service_name} manifest was not valid JSON"
        ) from error
    if not isinstance(manifest, Mapping):
        raise MusicServiceException(
            f"{music_service.service_name} manifest root was not an object"
        )
    _validate_manifest_schema(manifest, music_service.service_name)
    return manifest


def _content_endpoint(
    music_service, session, endpoint_type="browse", manifest=None, language="en-US"
):
    """Return a manifest content endpoint of the requested type.

    ``manifest`` may be passed when it has already been fetched (and cached)
    by the caller; otherwise it is downloaded here.
    """
    if manifest is None:
        manifest = _service_manifest(music_service, session, language=language)
    for endpoint_value in _as_list(manifest.get("endpoints")):
        endpoint = _as_mapping(endpoint_value)
        if endpoint.get("type") != endpoint_type:
            continue
        uri = _as_string(endpoint.get("uri"))
        if uri:
            return uri
    return ""


def _content_headers(
    music_service,
    account,
    device_id,
    controller_id,
    time_zone,
    explicit_content,
    language="en-US",
):
    headers = {
        "Accept-Language": language,
        "X-Sonos-Corr-Id": str(uuid.uuid4()),
        "X-Sonos-Controller-ID": controller_id,
        "User-Agent": DESKTOP_USER_AGENT,
        "Connection": "keep-alive",
    }
    if device_id:
        headers["X-Sonos-Device-Id"] = device_id
    if account.token:
        headers["Authorization"] = f"Bearer {account.token}"
    capabilities = int(music_service.capabilities)
    if capabilities & (1 << 16) and time_zone:
        headers["X-Sonos-Context-TimeZone"] = time_zone
    if capabilities & (1 << 21) and explicit_content:
        headers["X-Sonos-Context-ContentFiltering"] = "explicit"
    if capabilities & (1 << 22) and getattr(account, "device_cert", ""):
        headers["X-Sonos-DeviceCert"] = account.device_cert
    return headers


def _content_item(item, section=""):
    """Normalize a modern content JSON item for the public browse model."""
    item = _as_mapping(item)
    identity = _as_mapping(item.get("id"))
    content = _as_mapping(item.get("content"))
    object_id = _as_string(identity.get("objectId"))
    if not object_id:
        return None

    record = _as_mapping(content.get("track"))
    content_kind = "track"
    if not record:
        record = _as_mapping(content.get("container"))
        content_kind = "container"
    if not record:
        return None

    content_type = _as_string(record.get("contentType"))
    mime_type = _as_string(record.get("mimeType"))
    # Modern track records may use contentType for the media format rather
    # than the semantic resource type (e.g. SiriusXM application/x-mpegURL).
    if content_kind == "track" and content_type.lower().startswith(
        ("audio/", "application/", "video/")
    ):
        item_type = str(record.get("type") or content_kind)
        mime_type = mime_type or content_type
    else:
        item_type = str(content_type or record.get("type") or content_kind)
    policies = _as_mapping(item.get("browsePolicies"))

    def policy(key):
        if key in policies:
            return _explicit_bool(policies.get(key))
        return _explicit_bool(record.get(key))

    kind = "mediaCollection" if content_kind == "container" else "mediaMetadata"
    explicit = _explicit_bool(record.get("isExplicit"))
    if explicit is None:
        explicit = _explicit_from_tags(record.get("tags"))
    artist = _as_mapping(record.get("artist"))
    album = _as_mapping(record.get("album"))
    artist_name = _as_string(artist.get("name"))
    album_name = _as_string(album.get("name"))
    artist_id = _as_string(_as_mapping(artist.get("id")).get("objectId"))
    album_id = _as_string(_as_mapping(album.get("id")).get("objectId"))
    return MusicServiceBrowseItem(
        item_id=object_id,
        title=record.get("name") or "",
        kind=kind,
        item_type=item_type,
        artist=artist_name,
        album=album_name,
        album_artist=_as_string(record.get("albumArtist")),
        artist_id=artist_id,
        album_id=album_id,
        track_number=record.get("trackNumber"),
        summary=record.get("summary", ""),
        album_art_uri=_artwork_uri(record),
        source_transport="content",
        section=section,
        display_type=item.get("displayType", ""),
        can_play=policy("canPlay"),
        can_enumerate=policy("canEnumerate"),
        can_resume=policy("canResume"),
        can_add_to_favorites=policy("canAddToFavorites"),
        is_ephemeral=policy("isEphemeral"),
        duration=record.get("duration"),
        **_resource_fields(record.get, policy),
        is_favorite=policy("isFavorite"),
        is_explicit=explicit,
        can_seek=policy("canSeek"),
        can_skip=policy("canSkip"),
        can_scroll=policy("canScroll"),
        release_date=_as_string(record.get("releaseDate")),
        mime_type=mime_type,
        raw=dict(item),
    )
