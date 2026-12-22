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
