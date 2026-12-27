"""Shared XML/item helpers for configured music-service browsing."""

from collections.abc import Mapping

from ..xml import NAMESPACES

SMAPI_NS = NAMESPACES["ms"]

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
