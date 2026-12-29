"""Playback URI schemes and music sources used by Sonos players."""

from urllib.parse import parse_qsl, urlsplit

# Queue tracks for which we can embed metadata in a saved playlist ID.
PLAYLIST_TRACK_SCHEMES = {
    "x-sonos-http",
    "x-sonosprog-http",
    "x-sonos-spotify",
    "x-sonosapi-hls-static",
}

# These streams play directly, unlike static HLS tracks.
SERVICE_STREAM_SCHEMES = {"x-sonosapi-hls", "x-sonosapi-stream"}

# Artwork resolution also covers services without saved-playlist support.
SERVICE_ARTWORK_SCHEMES = (
    PLAYLIST_TRACK_SCHEMES
    | SERVICE_STREAM_SCHEMES
    | {
        "x-sonos-mms",
        "x-sonosprog-mms",
        "x-sonosprog-spotify",
        "x-sonosapi-radio",
        "x-sonosapi-rtrecent",
    }
)

DIRECT_FAVORITE_SCHEMES = SERVICE_STREAM_SCHEMES | {
    "hls-aac",
    "hls-radio",
    "x-rincon-buzzer",
    "x-rincon-mp3radio",
    "x-rincon-stream",
    "x-sonos-htastream",
}

# Music source names
MUSIC_SRC_LIBRARY = "LIBRARY"
MUSIC_SRC_RADIO = "RADIO"
MUSIC_SRC_WEB_FILE = "WEB_FILE"
MUSIC_SRC_LINE_IN = "LINE_IN"
MUSIC_SRC_TV = "TV"
MUSIC_SRC_AIRPLAY = "AIRPLAY"
MUSIC_SRC_SPOTIFY_CONNECT = "SPOTIFY_CONNECT"
MUSIC_SRC_UNKNOWN = "UNKNOWN"
MUSIC_SRC_NONE = "NONE"

# URI prefixes for music sources
SOURCES = {
    r"^$": MUSIC_SRC_NONE,
    r"^x-file-cifs:": MUSIC_SRC_LIBRARY,
    r"^x-rincon-mp3radio:": MUSIC_SRC_RADIO,
    r"^x-sonosapi-stream:": MUSIC_SRC_RADIO,
    r"^x-sonosapi-radio:": MUSIC_SRC_RADIO,
    r"^x-sonosapi-hls:": MUSIC_SRC_RADIO,
    r"^x-sonos-http:sonos": MUSIC_SRC_RADIO,
    r"^aac:": MUSIC_SRC_RADIO,
    r"^hls-radio:": MUSIC_SRC_RADIO,
    r"^https?:": MUSIC_SRC_WEB_FILE,
    r"^x-rincon-stream:": MUSIC_SRC_LINE_IN,
    r"^x-sonos-htastream:": MUSIC_SRC_TV,
    r"^x-sonos-vli:.*,airplay:": MUSIC_SRC_AIRPLAY,
    r"^x-sonos-vli:.*,spotify:": MUSIC_SRC_SPOTIFY_CONNECT,
}


def playback_scheme(uri):
    """Return the scheme as written, or an empty string if the colon is missing."""
    scheme, separator, _ = (uri or "").partition(":")
    return scheme if separator else ""


def is_direct_favorite_scheme(scheme):
    """Return whether the URI alone identifies a directly played favorite."""
    return scheme in DIRECT_FAVORITE_SCHEMES or scheme.startswith("x-sonosapi-radio")


def service_account_from_uri(uri):
    """Return the service ID and account serial from a Sonos playback URI."""
    scheme = (uri or "").partition(":")[0]
    if scheme in ("x-rincon-cpcontainer", "soco") or scheme.startswith(
        ("x-sonos-", "x-sonosapi-", "x-sonosprog-")
    ):
        params = dict(parse_qsl(urlsplit(uri).query))
        sid = params.get("sid", "")
        serial = params.get("sn", "")
        return (
            int(sid) if sid.isdecimal() else None,
            int(serial) if serial.isdecimal() else None,
        )
    return None, None
