"""Integration test data_structures_entry"""

import pytest

from soco.xml import XML, ns_tag
from soco.data_structures_entry import from_didl_string
from soco.data_structures import (
    didl_class_to_soco_class,
    to_didl_string,
    DidlMusicTrack,
    DidlMusicArtist,
    DidlMusicGenre,
    DidlContainer,
    DidlPlaylistContainer,
    DidlMusicAlbum,
    DidlRecentShow,
    DidlPlaylistContainerTracklist,
    DidlMusicAlbumCompilation,
    DidlAlbumList,
    DidlSameArtist,
    DidlComposer,
    DidlRadioShow,
    DidlMusicAlbumFavorite,
    DidlPlaylistContainerFavorite,
    DidlAudioBroadcastFavorite,
    DidlAudioBroadcast,
    DidlFavorite,
    DidlPodcast,
)


from conftest import DataLoader

DATA_LOADER = DataLoader("data_structures_entry_integration")


TEST_ITEMS_DATA = (
    (DidlMusicTrack, *DATA_LOADER.load_xml_and_json("track")),
    (DidlMusicAlbum, *DATA_LOADER.load_xml_and_json("album")),
    (DidlMusicArtist, *DATA_LOADER.load_xml_and_json("artist")),
    (DidlMusicGenre, *DATA_LOADER.load_xml_and_json("genre")),
    (DidlContainer, *DATA_LOADER.load_xml_and_json("share")),
    (DidlPlaylistContainer, *DATA_LOADER.load_xml_and_json("playlist")),
    (
        DidlPlaylistContainerFavorite,
        *DATA_LOADER.load_xml_and_json("playlist_favorite"),
    ),
    (
        DidlPlaylistContainerFavorite,
        *DATA_LOADER.load_xml_and_json("playlist_favorite_swedish"),
    ),
    (DidlAudioBroadcast, *DATA_LOADER.load_xml_and_json("audio_broadcast")),
    (DidlFavorite, *DATA_LOADER.load_xml_and_json("favorite")),
    (DidlPodcast, *DATA_LOADER.load_xml_and_json("podcast")),
)


@pytest.mark.parametrize(
    "klass,didl_xml_string,data",
    TEST_ITEMS_DATA,
    ids=[i[0].__name__ for i in TEST_ITEMS_DATA],
)
def test_items(klass, didl_xml_string, data):
    """Test standard DIDL item loading"""
    item = from_didl_string(didl_xml_string)[0]
    assert item.__class__ is klass
    for key, value in data.items():
        assert getattr(item, key) == value


@pytest.mark.parametrize(
    "fixture,klass",
    [
        ("composer", DidlComposer),
        ("radio_show", DidlRadioShow),
        # Play:1 BrowseMetadata captures and the radio favorite from SoCo #301.
        ("album_list", DidlAlbumList),
        ("same_artist", DidlSameArtist),
        ("audio_broadcast_favorite", DidlAudioBroadcastFavorite),
        # Android 7.4 replay with TuneIn metadata and sanitized favorite resMD.
        ("recent_show", DidlRecentShow),
        ("album_favorite", DidlMusicAlbumFavorite),
        # Playbar 86.8 replay with Deezer charts and a simulated compilation row.
        ("tracklist", DidlPlaylistContainerTracklist),
        ("album_compilation", DidlMusicAlbumCompilation),
    ],
)
def test_vendor_extended_didl_class(fixture, klass):
    """Parse vendor metadata and retain the class across a DIDL round trip."""
    xml, data = DATA_LOADER.load_xml_and_json(fixture)
    item = from_didl_string(xml)[0]
    serialized = to_didl_string(item)
    for parsed in (item, from_didl_string(serialized)[0]):
        assert type(parsed) is klass
        for key, value in data.items():
            assert getattr(parsed, key) == value
    class_tag = ns_tag("upnp", "class")
    original_class = XML.fromstring(xml)[0].findtext(class_tag)
    assert XML.fromstring(serialized)[0].findtext(class_tag) == original_class


@pytest.mark.parametrize(
    "base,view,expected",
    [
        (
            DidlPlaylistContainer,
            "#PlaylistView.sonos-favorite",
            DidlPlaylistContainerFavorite,
        ),
        (DidlMusicAlbum, ".#AlbumView.sonos-favorite", DidlMusicAlbumFavorite),
        (DidlAudioBroadcast, ".#Station.sonos-favorite", DidlAudioBroadcastFavorite),
        (
            DidlPlaylistContainer,
            ".#PlaylistView.sonos-favoriteX",
            DidlPlaylistContainer,
        ),
        (DidlMusicTrack, ".#TrackView.sonos-favorite", DidlMusicTrack),
    ],
)
def test_service_view_class(base, view, expected):
    """Only known favorite classes get the exact trailing marker."""
    assert didl_class_to_soco_class(base.item_class + view) is expected


def test_playlist_view_is_ignored():
    """An ordinary service view does not change the serialized playlist."""
    xml = DATA_LOADER.load_xml("playlist_view.xml")
    item = from_didl_string(xml)[0]
    plain = from_didl_string(xml.replace(".#PlaylistView", ""))[0]
    assert type(item) is DidlPlaylistContainer
    assert item == plain
    assert item.to_dict() == plain.to_dict()
    assert to_didl_string(item) == to_didl_string(plain)


def test_tracklist_empty_resource():
    """The transport writer emits an empty resource without protocolInfo."""
    item = from_didl_string(DATA_LOADER.load_xml("tracklist.xml"))[0]
    assert item.get_uri() == ""
    assert item.resources[0].protocol_info == "DUMMY_ADDED_BY_QUIRK"


@pytest.mark.parametrize("fixture", ["album_list", "same_artist", "album_compilation"])
def test_library_container_uri(fixture):
    """Library resources refer to the container by ID."""
    item = from_didl_string(DATA_LOADER.load_xml(f"{fixture}.xml"))[0]
    assert (
        item.get_uri() == f"x-rincon-playlist:RINCON_00012345678901400#{item.item_id}"
    )


def test_favorite_station_reference():
    """A Playbar FV:2/:stations response embeds the station in escaped resMD."""
    favorite = from_didl_string(DATA_LOADER.load_xml("favorite.xml"))[0]
    station = favorite.reference
    assert station.__class__ is DidlAudioBroadcast
    assert station.title == favorite.title
    assert station.item_id == "10092120live%3a9468"
    assert station.get_uri() == "x-sonosapi-hls:live%3a9468?sid=37&flags=8480&sn=1"


def test_podcast_round_trip():
    """Test that a podcast's Sonos-specific fields survive conversion to DIDL
    and back."""
    item = from_didl_string(DATA_LOADER.load_xml("podcast.xml"))[0]
    copy = from_didl_string(to_didl_string(item))[0]
    assert copy.__class__ is DidlPodcast
    assert copy.podcast == "A Charles Paris Mystery"
    assert copy.release_date == "2026-11-02T00:00:00Z"


def test_from_didl_string_missing_upnp_class_raises():
    """Test that from_didl_string raises DIDLMetadataError when a DIDL item
    has no upnp:class element."""
    from soco.exceptions import DIDLMetadataError

    didl_missing_class = (
        '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
        ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
        '<item id="1" parentID="0" restricted="true">'
        "<dc:title>A Track Without Class</dc:title>"
        "</item>"
        "</DIDL-Lite>"
    )
    with pytest.raises(DIDLMetadataError) as excinfo:
        from_didl_string(didl_missing_class)
    assert "upnp:class" in str(excinfo.value)
