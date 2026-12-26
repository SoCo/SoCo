"""Shared XML/item helpers for configured music-service browsing."""

from collections.abc import Mapping

from ..xml import NAMESPACES

SMAPI_NS = NAMESPACES["ms"]

# User agent used for Sonos controller-style requests. Keep it explicit
# rather than relying on requests' default user agent.
DESKTOP_USER_AGENT = (
    "Linux UPnP/1.0 Sonos/90.0-77070 (WDCR:Microsoft Windows NT 10.0.19045 64-bit)"
)


def strip_namespaces(root):
    """Normalize provider element names once. Keep attributes such as xml:lang."""
    for node in root.iter():
        node.tag = node.tag.rpartition("}")[2]


def _element_value(node):
    """Convert a SMAPI result element without discarding nested metadata.

    Third-party services are not consistent enough for a fixed schema at this
    boundary. The conversion therefore preserves unknown fields and repeated
    elements, and the public browse models normalize only the small set of
    fields needed to navigate the result.
    """
    if len(node) == 0:
        return node.text or ""

    result = {}
    for child in node:
        name = child.tag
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
        if normalized in ("true", "1"):
            return True
        if normalized in ("false", "0"):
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


def _artwork_uri(record):
    """Return the provider URI, preserving any template tokens."""
    if not isinstance(record, Mapping):
        return ""
    for key in ("albumArtURI", "albumArtUri", "imageUrl", "logo", "album_art_uri"):
        value = record.get(key)
        if isinstance(value, str) and value:
            return value

    for key in (
        "streamMetadata",
        "trackMetadata",
        "metadata",
        "container",
        "track",
        "album",
    ):
        if key in record:
            value = _artwork_uri(record[key])
            if value:
                return value
    return ""
