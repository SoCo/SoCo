"""Manifest-driven content home-page browsing."""

import uuid
from collections.abc import Mapping

import requests

from ..exceptions import MusicServiceException
from .models import (
    MusicServiceBrowseItem,
    MusicServiceBrowseSection,
    _explicit_from_tags,
    _policy_fields,
    _resource_fields,
)
from .smapi import DESKTOP_USER_AGENT, _artwork_uri, _explicit_bool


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
    return manifest


def _content_endpoint(manifest):
    """Return the advertised home-page endpoint."""
    for endpoint in manifest.get("endpoints", []):
        if endpoint.get("type") == "browse" and endpoint.get("uri"):
            return endpoint["uri"]
    return ""


def manifest_version(manifest, key):
    """Return the advertised version of a manifest document, if any."""
    return manifest.get(key, {}).get("version")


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
    if capabilities & (1 << 22) and account.device_cert:
        headers["X-Sonos-DeviceCert"] = account.device_cert
    return headers


def _content_item(item, section="", browser=None):
    """Normalize a modern content JSON item for the public browse model."""
    object_id = item.get("id", {}).get("objectId")
    content = item.get("content", {})
    if not object_id:
        return None

    record = content.get("track")
    content_kind = "track"
    if not record:
        record = content.get("container")
        content_kind = "container"
    if not record:
        return None

    content_type = record.get("contentType", "")
    mime_type = record.get("mimeType", "")
    # Modern track records may use contentType for the media format rather
    # than the semantic resource type (e.g. SiriusXM application/x-mpegURL).
    if content_kind == "track" and content_type.lower().startswith(
        ("audio/", "application/", "video/")
    ):
        item_type = str(record.get("type") or content_kind)
        mime_type = mime_type or content_type
    else:
        item_type = str(content_type or record.get("type") or content_kind)
    policies = item.get("browsePolicies", {})

    def policy(key):
        return _explicit_bool(policies.get(key, record.get(key)))

    kind = "mediaCollection" if content_kind == "container" else "mediaMetadata"
    explicit = _explicit_bool(record.get("isExplicit"))
    if explicit is None:
        explicit = _explicit_from_tags(record.get("tags"))
    artist = record.get("artist") or {}
    album = record.get("album") or {}
    return MusicServiceBrowseItem(
        browser=browser,
        item_id=object_id,
        title=record.get("name") or "",
        kind=kind,
        item_type=item_type,
        artist=artist.get("name", ""),
        album=album.get("name", ""),
        album_artist=record.get("albumArtist", ""),
        artist_id=artist.get("id", {}).get("objectId", ""),
        album_id=album.get("id", {}).get("objectId", ""),
        track_number=record.get("trackNumber"),
        summary=record.get("summary", ""),
        album_art_uri=_artwork_uri(record),
        source_transport="content",
        section=section,
        display_type=item.get("displayType", ""),
        duration=record.get("duration"),
        **_policy_fields(policy),
        **_resource_fields(record.get, policy),
        is_explicit=explicit,
        release_date=record.get("releaseDate", ""),
        mime_type=mime_type,
        has_out_of_band_metadata=_explicit_bool(item.get("hasOutOfBandMetadata")),
        raw=item,
    )


def _content_section(view, browser):
    """Build one home section and the ordered preview returned with it."""
    container = view.get("content", {}).get("container")
    object_id = view.get("id", {}).get("objectId")
    if not container or not object_id:
        return None
    items = []
    for raw in view.get("items", []):
        item = _content_item(raw, section=object_id, browser=browser)
        if item is not None:
            items.append(item)
    policies = view.get("browsePolicies", {})
    return MusicServiceBrowseSection(
        item_id=object_id,
        album_art_uri=_artwork_uri(view) or _artwork_uri(container),
        title=container.get("name", ""),
        display_type=view.get("displayType", ""),
        items=items,
        total=int(view["total"]) if view.get("total") is not None else len(items),
        can_enumerate=_explicit_bool(policies.get("canEnumerate")),
        can_play=_explicit_bool(policies.get("canPlay")),
        can_add_to_favorites=_explicit_bool(policies.get("canAddToFavorites")),
        is_ephemeral=_explicit_bool(policies.get("isEphemeral")),
        is_favorite=_explicit_bool(policies.get("isFavorite")),
        raw=view,
    )


def parse_page(page, browser):
    """Normalize a content home page into browse sections."""
    if not isinstance(page, Mapping):
        raise MusicServiceException("Content browse root was not an object")
    views = page.get("views", [])
    if not isinstance(views, list):
        raise MusicServiceException("Content views must be a list")
    sections = []
    for index, view in enumerate(views):
        try:
            section = _content_section(view, browser)
        except (AttributeError, TypeError, ValueError) as error:
            raise MusicServiceException(
                f"Invalid content view at index {index}"
            ) from error
        if section is not None:
            sections.append(section)
    return sections
