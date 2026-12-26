"""SMAPI metadata fixtures using the shared item model."""

from collections import OrderedDict
from unittest.mock import Mock

import pytest
from soco.music_services.models import smapi_item
from soco.music_services.credentials import ConfiguredMusicServiceAccount
from soco.data_structures import DidlMusicTrack, to_didl_string

# DATA
RESPONSES = []
RESPONSES.append(
    OrderedDict(
        [
            (
                "searchResult",
                OrderedDict(
                    [
                        ("index", "0"),
                        ("count", "2"),
                        ("total", "17230"),
                        (
                            "mediaCollection",
                            [
                                OrderedDict(
                                    [
                                        ("id", "album/43820695"),
                                        ("itemType", "album"),
                                        ("title", "Black Mosque"),
                                        ("artist", "Black Mosque"),
                                        ("artistId", "artist/6689314"),
                                        ("canPlay", "true"),
                                        ("canEnumerate", "true"),
                                        ("canAddToFavorites", "true"),
                                        ("canSkip", "true"),
                                        (
                                            "albumArtURI",
                                            "http://resources.wimpmusic.com/images/"
                                            "2238a5cd/ed4d/4ad0/848d/40356f11bda0/"
                                            "640x640.jpg",
                                        ),
                                        ("canAddToFavorite", "true"),
                                    ]
                                ),
                                OrderedDict(
                                    [
                                        ("id", "album/50340580"),
                                        ("itemType", "album"),
                                        ("title", "Black Hippy 2"),
                                        ("artist", "Black Hippy"),
                                        ("artistId", "artist/3882538"),
                                        ("canPlay", "true"),
                                        ("canEnumerate", "true"),
                                        ("canAddToFavorites", "true"),
                                        ("canSkip", "true"),
                                        (
                                            "albumArtURI",
                                            "http://resources.wimpmusic.com/images/"
                                            "eefb1532/dfe9/"
                                            "46bd/8775/c583844bc098/640x640.jpg",
                                        ),
                                        ("canAddToFavorite", "true"),
                                    ]
                                ),
                            ],
                        ),
                    ]
                ),
            )
        ]
    )
)
RESPONSES.append(
    OrderedDict(
        [
            (
                "getMetadataResult",
                OrderedDict(
                    [
                        (
                            "mediaMetadata",
                            OrderedDict(
                                [
                                    ("id", "Track@catalog:/tracks/104655624"),
                                    ("title", "Take Me Into Your Skin"),
                                    ("itemType", "track"),
                                    ("mimeType", "audio/aac"),
                                    (
                                        "trackMetadata",
                                        OrderedDict(
                                            [
                                                (
                                                    "albumArtURI",
                                                    "http://artwork.cdn.247e.com/"
                                                    "covers/104655587/256x256",
                                                ),
                                                (
                                                    "artistId",
                                                    "Artist@catalog:/artists/219591",
                                                ),
                                                ("artist", "Trentemøller"),
                                                ("album", "The Last Resort"),
                                                ("duration", "464"),
                                                ("canPlay", "true"),
                                                ("canSkip", "true"),
                                                ("canAddToFavorites", "true"),
                                                ("trackNumber", "1"),
                                            ]
                                        ),
                                    ),
                                ]
                            ),
                        ),
                        ("count", "1"),
                        ("index", "0"),
                        ("total", "13"),
                    ]
                ),
            )
        ]
    )
)
# Test case for issue #988: single result returned as plain dict (e.g., Amazon Music)
RESPONSES.append(
    {
        "searchResult": {
            "index": "0",
            "count": "1",
            "total": "1",
            "mediaMetadata": {
                "id": "track/amazon123",
                "title": "Single Result Track",
                "itemType": "track",
                "mimeType": "audio/mp4",
                "trackMetadata": {
                    "albumArtURI": "http://example.com/art.jpg",
                    "artistId": "artist/456",
                    "artist": "Test Artist",
                    "album": "Test Album",
                    "duration": "300",
                    "canPlay": "true",
                    "canSkip": "true",
                    "canAddToFavorites": "true",
                    "trackNumber": "1",
                },
            },
        }
    }
)


@pytest.mark.parametrize("response,count", list(zip(RESPONSES, (2, 1, 1))))
def test_service_records_preserve_provider_identity(response, count):
    page = next(iter(response.values()))
    rows = page.get("mediaCollection") or page.get("mediaMetadata")
    if isinstance(rows, dict):
        rows = [rows]
    assert len(rows) == count
    for raw in rows:
        item = smapi_item(raw)
        assert item.item_id == raw["id"]
        assert item.title == raw["title"]
        assert item.can_play is True
        assert item.artist
        assert item.album_art_uri


def test_single_dict_track_resolves_to_standard_didl(moco):
    service = Mock()
    service.descriptor.service_id = "201"
    service.account = ConfiguredMusicServiceAccount(201, 3, "sample-account")
    item = smapi_item(RESPONSES[2]["searchResult"]["mediaMetadata"], service)
    assert item.title == "Single Result Track"
    assert item.item_id == "track/amazon123"
    media = item.to_didl()
    assert isinstance(media, DidlMusicTrack)
    assert "sample-account" in to_didl_string(media)
    moco.avTransport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "1"}
    assert moco.add_to_queue(media) == 1
    fields = dict(moco.avTransport.AddURIToQueue.call_args.args[0])
    assert fields["EnqueuedURI"] == media.get_uri()
    assert fields["EnqueuedURIMetaData"] == to_didl_string(media)


def test_malformed_field_does_not_discard_provider_data():
    item = smapi_item(
        {"id": "1", "trackMetadata": {"duration": "3.5", "canPlay": "None"}}
    )
    assert item.duration == "3.5"
    assert item.can_play is None
    assert item.raw["trackMetadata"]["canPlay"] == "None"
