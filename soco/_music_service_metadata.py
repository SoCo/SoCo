"""Music service identifiers shared by the controller and playlist code."""

from copy import copy
from string import ascii_letters, digits
from urllib.parse import parse_qs, unquote_to_bytes, urlsplit

from .data_structures import DidlMusicTrack

_SAFE_ID_BYTES = (ascii_letters + digits + "$-_.!*'(),").encode("ascii")


def service_type_for_id(service_id):
    """Return the Sonos service type used in DIDL descriptors."""
    return str(int(service_id) * 256 + 7)


def token_descriptor(service_type):
    """Return the default Sonos token descriptor for a service type."""
    return f"SA_RINCON{service_type}_X_#Svc{service_type}-0-Token"


def _escape_id(value):
    """Canonicalize raw or percent-encoded IDs using Sonos byte escaping."""
    # Plex IDs can contain literal colons. Decode once, preserve case in the
    # ID itself and use lowercase hex for escapes, including slashes and ~.
    return "".join(
        chr(byte) if byte in _SAFE_ID_BYTES else f"%{byte:02x}"
        for byte in unquote_to_bytes(value)
    )


def service_track_from_queue(item):
    """Return a service track for a queue entry, or the original if unknown.

    A Q:0 position is local to the queue. Saving it to a playlist can leave
    the title, artist and album blank even when Sonos accepts the URI.
    """
    if (
        not isinstance(item, DidlMusicTrack)
        or item.parent_id != "Q:0"
        or not item.resources
    ):
        return item

    resource = item.get_uri()
    if not resource:
        return item
    try:
        uri = urlsplit(resource)
    except ValueError:
        return item
    if uri.netloc or uri.scheme not in (
        "x-sonos-http",
        "x-sonosprog-http",
        "x-sonos-spotify",
    ):
        return item

    track_id = uri.path
    if uri.scheme != "x-sonos-spotify":
        track_id, _, extension = track_id.rpartition(".")
        if not extension:
            return item

    params = parse_qs(uri.query)
    try:
        sid = int(params["sid"][0])
        flags = int(params["flags"][0])
    except (KeyError, ValueError):
        return item
    if not track_id or not 0 < sid < 255 or not 0 <= flags <= 0xFFFF:
        return item

    # The saved track prefix contains type 3 and the full 16-bit flags.
    # The IDs used for service browsing can have different flags.
    track = copy(item)
    track.parent_id = ""
    track.item_id = f"0003{flags:04x}{_escape_id(track_id)}"
    if not track.desc or track.desc == "RINCON_AssociatedZPUDN":
        track.desc = token_descriptor(service_type_for_id(sid))
    return track
