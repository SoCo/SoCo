"""Shared XML/item helpers for configured music-service browsing."""

from collections.abc import Mapping

SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
SMAPI_NS = "http://www.sonos.com/Services/1.1"

# User agent used for Sonos controller-style requests. Keep it explicit
# rather than relying on requests' default user agent.
DESKTOP_USER_AGENT = (
    "Linux UPnP/1.0 Sonos/90.0-77070 (WDCR:Microsoft Windows NT 10.0.19045 64-bit)"
)


def _as_mapping(value):
    """Return a provider mapping, or an empty mapping for a malformed value."""
    return value if isinstance(value, Mapping) else {}


def _as_list(value):
    """Return a provider list, or an empty list for a malformed value."""
    return value if isinstance(value, list) else []


def _as_string(value):
    """Return a provider string, or an empty string for a malformed value."""
    return value if isinstance(value, str) else ""


def _local_name(tag):
    """Return an XML tag name without its namespace."""
    return tag.rsplit("}", 1)[-1]


def _children(node, name):
    """Return descendants whose local XML name matches ``name``."""
    return [child for child in node.iter() if _local_name(child.tag) == name]


def _child_text(node, name, default=""):
    """Return the text of a direct child identified by local XML name."""
    for child in node:
        if _local_name(child.tag) == name:
            return child.text or default
    return default


def _element_value(node):
    """Convert a SMAPI result element without discarding nested metadata.

    Third-party services are not consistent enough for a fixed schema at this
    boundary. The conversion therefore preserves unknown fields and repeated
    elements, and the public browse models normalize only the small set of
    fields needed to navigate the result.
    """
    if not list(node):
        return node.text or ""

    result = {}
    for child in node:
        name = _local_name(child.tag)
        value = _element_value(child)
        if name not in result:
            result[name] = value
            continue
        if not isinstance(result[name], list):
            result[name] = [result[name]]
        result[name].append(value)
    return result


def _explicit_bool(value):
    """Return a provider boolean only when it is explicitly represented."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.lower()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    return None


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


def _artwork_uri(record, *, template=False):
    """Resolve legacy/modern artwork shapes, optionally preserving URI tokens."""
    record = _as_mapping(record)
    if not record:
        return ""

    keys = ("albumArtURI", "albumArtUri", "imageUrl", "logo")
    if not template:
        keys = ("album_art_uri",) + keys
    for key in keys:
        value = _as_string(record.get(key))
        if value:
            return (
                value
                if template
                else value.replace("${width}", "400")
                .replace("${height}", "400")
                .replace("${ratio}", "1x1")
            )

    for key in (
        "streamMetadata",
        "trackMetadata",
        "metadata",
        "container",
        "track",
        "album",
    ):
        value = _artwork_uri(record.get(key), template=template)
        if value:
            return value
    return _as_string(record.get("album_art_uri")) if template else ""


def _legacy_item_kind(provider_kind, record):
    """Normalize SMAPI mediaCollection items into containers or playable items.

    A provider ``mediaCollection`` element is a container unless it declares
    ``canEnumerate=false`` (a playable item wrapped in a collection element).
    ``itemType`` is not a reliable signal either way.
    """
    if provider_kind != "mediaCollection":
        return provider_kind

    object_id = str(record.get("id", "")).lower()
    # Upsell banners are controller actions, not browse containers.
    if object_id.startswith("upsell-banner/"):
        return "mediaMetadata"

    can_enumerate = _explicit_bool(record.get("canEnumerate"))
    if can_enumerate is False:
        return "mediaMetadata"
    return provider_kind
