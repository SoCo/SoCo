"""Tests for the media metadata parsing."""

import pytest

from conftest import DataLoader

DATA_LOADER = DataLoader("media_metadata_payloads")
MEDIA_TEST_SOURCES = ("bbc", "cifs", "pandora", "sonos_radio", "tunein", "tunein_2")


def test_metadata_parsing(moco):
    for media_source in MEDIA_TEST_SOURCES:
        metadata_info = DATA_LOADER.load_json(f"{media_source}.json")
        moco.avTransport.GetPositionInfo.return_value = metadata_info["input"]
        assert moco.get_current_track_info() == metadata_info["result"]
        moco.avTransport.GetPositionInfo.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        moco.avTransport.reset_mock()


@pytest.mark.parametrize("duration", ["0:00:00", "0:01:41"])
@pytest.mark.parametrize(
    "title, expected",
    [
        ("Gigue", "Gigue"),
        ("01 Gigue", "01 Gigue"),
        ("01 Gigue.ogg", ""),
        ("http://music.local/01%20Gigue.ogg?play=1", ""),
    ],
)
def test_web_file_title(moco, title, expected, duration):
    """Title filtering applies with or without a known duration (#950)."""
    moco.avTransport.GetPositionInfo.return_value = {
        "Track": "1",
        "TrackDuration": duration,
        "RelTime": "0:00:06",
        "TrackURI": "http://music.local/01%20Gigue.ogg?play=1",
        "TrackMetaData": (
            '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<item><dc:title>{title}</dc:title>"
            "<dc:creator>Froberger</dc:creator></item></DIDL-Lite>"
        ),
    }
    track = moco.get_current_track_info()
    assert track["title"] == expected
    assert track["artist"] == "Froberger"


@pytest.mark.parametrize("art_uri", ["/getaa?s=1", ""])
@pytest.mark.parametrize(
    "stream_content",
    ["", "Artist - Song", "TYPE=SNG|TITLE Song|ARTIST Artist|ALBUM Album"],
)
def test_radio_album_art(moco, stream_content, art_uri):
    """Album art is returned with and without an artist in streamContent.

    An empty albumArtURI element gives no album art.
    """
    moco.avTransport.GetPositionInfo.return_value = {
        "Track": "1",
        "TrackDuration": "0:00:00",
        "RelTime": "0:00:06",
        "TrackURI": "x-sonosapi-stream:s1",
        "TrackMetaData": (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<item id="-1" parentID="-1" restricted="true">'
            "<dc:title>s1</dc:title><upnp:class>object.item</upnp:class>"
            f"<r:streamContent>{stream_content}</r:streamContent>"
            f"<upnp:albumArtURI>{art_uri}</upnp:albumArtURI></item></DIDL-Lite>"
        ),
    }
    track = moco.get_current_track_info()
    expected = f"http://{moco.ip_address}:1400{art_uri}" if art_uri else ""
    assert track["album_art"] == expected


@pytest.mark.parametrize(
    "uri, service_id, account_serial",
    [
        ("x-sonos-spotify:spotify%3atrack%3aabc?sid=9&flags=8224&sn=3", "9", "3"),
        ("soco://track?sid=9&sn=3", "9", "3"),
        ("x-rincon-cpcontainer:album?sid=9&sn=3", "9", "3"),
        ("x-sonos-http:track.mp3?sn=0&sid=9", "9", "0"),
        ("x-sonos-http?sid=204&sn=5", "204", "5"),
        ("x-sonosapi-radio:ST:123?sid=2&flags=32", "2", ""),
        ("x-sonosapi-stream:s1?sid=bad&sn=4", "", "4"),
        ("x-sonosapi-stream:s1?sn=3", "", "3"),
        ("x-sonos-http:track.mp3?sid=9&sn=-1", "9", ""),
        ("https://example.com/song?sid=9&sn=3", "", ""),
        ("", "", ""),
    ],
)
def test_track_service_account(moco, uri, service_id, account_serial):
    """Read the playback identifiers even without track metadata."""
    moco.avTransport.GetPositionInfo.return_value = {
        "Track": "1",
        "TrackDuration": "0:03:00",
        "RelTime": "0:00:01",
        "TrackURI": uri,
        "TrackMetaData": "",
    }
    track = moco.get_current_track_info()
    assert track["service_id"] == service_id
    assert track["account_serial"] == account_serial
