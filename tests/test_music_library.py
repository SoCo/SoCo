from datetime import time
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree

import pytest

from conftest import DataLoader

from soco.data_structures import (
    DidlAlbumList,
    DidlComposer,
    DidlContainer,
    DidlFavorite,
    DidlMusicAlbum,
    DidlMusicAlbumCompilation,
    DidlMusicTrack,
    DidlPlaylistContainer,
    DidlResource,
    SearchResult,
)
from soco.data_structures_entry import from_didl_string
from soco.exceptions import SoCoException, SoCoUPnPException
from soco.music_library import MusicLibrary
from soco.services import ContentDirectory

# Play:1 and Playbar SOAP responses with the host and player IDs anonymized.
SHARES = DataLoader("music_library").load_json("shares.json")
SHARE = "//192.0.2.1/SoCo Music/Test %20 & More"

from conftest import DataLoader

METADATA = DataLoader("music_library")


class TestMusicLibrary:
    @pytest.fixture
    def browse(self, moco):
        browse = moco.contentDirectory.Browse
        browse.return_value = {
            "Result": (
                '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"/>'
            ),
            "NumberReturned": "0",
            "TotalMatches": "0",
            "UpdateID": "7",
        }
        return browse

    @pytest.fixture
    def metadata_browse(self, browse):
        browse.return_value.update(NumberReturned="1", TotalMatches="1")
        return browse

    @pytest.mark.parametrize(
        "fixture, expected_type, title",
        [
            ("composer.xml", DidlComposer, "Test & Composer"),
            ("genre_all.xml", DidlAlbumList, "All"),
        ],
    )
    def test_get_item_by_id(self, moco, metadata_browse, fixture, expected_type, title):
        xml = METADATA.load_xml(fixture)
        metadata_browse.return_value["Result"] = xml
        item_id = ElementTree.fromstring(xml)[0].attrib["id"]

        item = moco.music_library.get_item_by_id(item_id)

        metadata_browse.assert_called_once_with(
            [
                ("ObjectID", item_id),
                ("BrowseFlag", "BrowseMetadata"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 1),
                ("SortCriteria", ""),
            ]
        )
        assert isinstance(item, expected_type)
        assert item.item_id == item_id
        assert item.title == title

    @pytest.mark.parametrize(
        "fixture, search",
        [
            ("compilation.xml", "A:ALBUM:SoCo%20Sampler"),
            ("genre_compilation.xml", "A:GENRE/Test%20Genre/%20CMP:SoCo%20Sampler"),
        ],
    )
    def test_get_item_by_id_compilation(self, moco, metadata_browse, fixture, search):
        # BrowseMetadata reports these compilations as ordinary albums.
        xml = METADATA.load_xml(fixture)
        metadata_browse.return_value["Result"] = xml
        item_id = ElementTree.fromstring(xml)[0].attrib["id"]

        album = moco.music_library.get_item_by_id(item_id)

        request = dict(metadata_browse.call_args[0][0])
        assert request["BrowseFlag"] == "BrowseDirectChildren"
        assert request["ObjectID"] == search
        assert isinstance(album, DidlMusicAlbumCompilation)
        assert album.item_id == item_id

    def test_get_item_by_id_album_with_artist(self, moco, metadata_browse):
        metadata_browse.return_value.update(
            Result=METADATA.load_xml("album_search.xml"),
            NumberReturned="2",
            TotalMatches="2",
        )
        item_id = "A:ALBUM/Pi%20Test%20Album/Tester%201"

        album = moco.music_library.get_item_by_id(item_id, full_album_art_uri=True)

        request = dict(metadata_browse.call_args[0][0])
        assert request["BrowseFlag"] == "BrowseDirectChildren"
        assert request["ObjectID"] == "A:ALBUM:Pi%20Test%20Album"
        assert album.item_id == item_id
        assert album.title == "Pi Test Album"
        assert album.creator == "Tester 1"
        assert album.get_uri().endswith("#A:ALBUM/Pi%20Test%20Album")
        assert album.album_art_uri.startswith(moco.base_url + "/getaa")
        assert (
            moco.music_library.get_item_by_id("A:ALBUM/Pi%20Test%20Album/Other") is None
        )

    @pytest.mark.parametrize(
        "suffix, expected_type, title, offsets",
        [
            ("", DidlContainer, "//192.0.2.1/SoCo Music", []),
            ("/Test%20%2520%20%26%20More", DidlContainer, "Test %20 & More", [0]),
            ("/check.mp3", DidlMusicTrack, "Library Check", [0]),
            ("/Library.m3u", DidlPlaylistContainer, "Library.m3u", [0, 2]),
            ("/missing.mp3", None, None, [0, 2]),
        ],
    )
    def test_get_item_by_id_share(
        self, moco, metadata_browse, suffix, expected_type, title, offsets
    ):
        root = "S://192.0.2.1/SoCo%20Music"
        response = metadata_browse.return_value
        metadata_browse.side_effect = [
            dict(response, Result=METADATA.load_xml("shares.xml")),
            dict(
                response,
                Result=METADATA.load_xml("folder.xml"),
                NumberReturned="2",
                TotalMatches="3",
            ),
            dict(
                response, Result=METADATA.load_xml("folder_end.xml"), TotalMatches="3"
            ),
        ]

        item = moco.music_library.get_item_by_id(root + suffix)

        requests = [dict(call.args[0]) for call in metadata_browse.call_args_list]
        assert all(req["BrowseFlag"] == "BrowseDirectChildren" for req in requests)
        assert requests[0]["ObjectID"] == "S:"
        assert [(req["ObjectID"], req["StartingIndex"]) for req in requests[1:]] == [
            (root, offset) for offset in offsets
        ]
        if expected_type is None:
            assert item is None
        else:
            assert isinstance(item, expected_type)
            assert item.item_id == root + suffix
            assert item.title == title

    def test_get_item_by_id_playlist_track(self, moco, metadata_browse):
        # The 101st track in a saved playlist has a doubly escaped resource ID.
        xml = METADATA.load_xml("playlist_track.xml")
        metadata_browse.return_value["Result"] = xml
        item_id = ElementTree.fromstring(xml)[0].attrib["id"]

        track = moco.music_library.get_item_by_id(item_id)

        assert dict(metadata_browse.call_args[0][0])["ObjectID"] == item_id
        assert isinstance(track, DidlMusicTrack)
        assert track.parent_id == "SQ:47"
        assert track.title == "Anon: Noel Nouvelet"

    def test_get_item_by_id_favorite(self, moco, metadata_browse):
        metadata_browse.return_value["Result"] = METADATA.load_xml("favorite.xml")
        favorite = moco.music_library.get_item_by_id("FV:2/95")
        assert isinstance(favorite, DidlFavorite)
        assert favorite.reference.title == "The Civil Wars"
        assert not favorite.is_playable

    def test_get_item_by_id_playlist_artwork(self, moco, metadata_browse):
        metadata_browse.return_value["Result"] = METADATA.load_xml("saved_playlist.xml")
        playlist = moco.music_library.get_item_by_id("SQ:47", full_album_art_uri=True)
        assert isinstance(playlist, DidlPlaylistContainer)
        assert playlist.get_uri() == "file:///jffs/settings/savedqueues.rsq#47"
        assert len(playlist.album_art_uris) == 4
        original = moco.music_library.get_item_by_id("SQ:47")
        assert all(uri.startswith("/getaa") for uri in original.album_art_uris)
        assert playlist.album_art_uris == [
            moco.base_url + uri for uri in original.album_art_uris
        ]

    def test_get_item_by_id_missing(self, moco, browse):
        browse.return_value["Result"] = METADATA.load_xml("missing.xml")
        assert moco.music_library.get_item_by_id("SQ:2147483647") is None

    def test_get_item_by_id_upnp_errors(self, moco, browse):
        # An invalid playlist ID fails before the speaker looks up the playlist.
        browse.side_effect = SoCoUPnPException("No such object", "701", "error XML")
        assert moco.music_library.get_item_by_id("SQ:missing") is None

        browse.side_effect = SoCoUPnPException("Invalid Args", "402", "error XML")
        with pytest.raises(SoCoUPnPException):
            moco.music_library.get_item_by_id("SQ:47")

    def test_missing_playlist_still_raises_on_edit(self, moco, browse):
        browse.side_effect = SoCoUPnPException("No such object", "701", "error XML")
        with pytest.raises(SoCoUPnPException):
            moco.move_in_sonos_playlist("SQ:47", 0, 1)
        moco.avTransport.ReorderTracksInSavedQueue.assert_not_called()

    @pytest.mark.parametrize(
        "search_type, idstring, object_id",
        [
            ("albums", "/Album", "A:ALBUM/Album"),
            ("albums", "A:ALBUM/Album", "A:ALBUM/Album"),
            ("sonos_playlists", "12", "SQ:12"),
            ("sonos_playlists", "SQ:12", "SQ:12"),
            (
                "playlists",
                "S://host/My%20Music/list.m3u",
                "S://host/My%20Music/list.m3u",
            ),
        ],
    )
    def test_browse_by_idstring(self, moco, browse, search_type, idstring, object_id):
        result = moco.music_library.browse_by_idstring(
            search_type, idstring, start=3, max_items=7
        )
        browse.assert_called_once_with(
            [
                ("ObjectID", object_id),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 3),
                ("RequestedCount", 7),
                ("SortCriteria", ""),
            ]
        )
        assert result.search_type == "browse"
        assert result.update_id == 7

    @pytest.mark.parametrize(
        "category",
        [
            "all",
            "shortcuts",
            "albums",
            "tracks",
            "playlists",
            "stations",
            "audiobooks",
            "shows",
            "misc",
        ],
    )
    def test_favorite_category(self, moco, category, browse):
        result = moco.favorites.get(category=category, start=2, max_items=5)
        args = dict(browse.call_args[0][0])
        assert args["ObjectID"] == "FV:2/:" + category
        assert args["StartingIndex"] == 2
        assert args["RequestedCount"] == 5
        assert result.search_type == "sonos_favorites"
        assert result.update_id == 7

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"category": "artists"},
            {"category": "tracks", "search_term": "song"},
            {"category": "albums", "subcategories": ["artist"]},
        ],
    )
    def test_invalid_favorite_category(self, moco, kwargs):
        with pytest.raises(ValueError):
            moco.music_library.get_sonos_favorites(**kwargs)
        moco.contentDirectory.Browse.assert_not_called()

    def test_complete_result_stops_on_premature_empty_page(self, moco, browse):
        browse.return_value["TotalMatches"] = "1"
        browse.side_effect = [browse.return_value, AssertionError("Repeated page")]

        with pytest.raises(SoCoException, match="empty page"):
            moco.music_library.get_tracks(complete_result=True)

    def test_favorite_browse_without_category(self, moco, browse):
        moco.favorites.get()
        assert dict(browse.call_args[0][0])["ObjectID"] == "FV:2"
        moco.music_library.get_sonos_favorites(0, 10, False, "stations", [""], True)
        args = dict(browse.call_args[0][0])
        assert args["ObjectID"] == "FV:2/:stations"
        assert args["RequestedCount"] == 100000

    @pytest.mark.parametrize(
        "track_uri,path",
        [
            (
                "x-file-cifs://server/Music/My%20Song.mp3",
                "/getaa?u=x-file-cifs%3A%2F%2Fserver%2FMusic%2FMy%2520Song.mp3",
            ),
            (
                "x-sonos-http:track%3A123.mp3?sid=204&flags=8224&sn=1",
                "/getaa?s=1&u=x-sonos-http%3Atrack%253A123.mp3"
                "%3Fsid%3D204%26flags%3D8224%26sn%3D1",
            ),
            (
                "x-sonos-spotify:spotify%3atrack%3a5bcTCx?sid=12&flags=8224&sn=3",
                "/getaa?s=1&u=x-sonos-spotify%3Aspotify%253atrack%253a5bcTCx"
                "%3Fsid%3D12%26flags%3D8224%26sn%3D3",
            ),
            (
                "x-sonosapi-hls-static:track-%3esoundcloud%3atracks%3a1610992905"
                "?sid=160&flags=8232&sn=25",
                "/getaa?s=1&u=x-sonosapi-hls-static%3Atrack-%253esoundcloud"
                "%253atracks%253a1610992905%3Fsid%3D160%26flags%3D8232%26sn%3D25",
            ),
            (
                "x-file-cifs://server/Música/A+B #1.mp3",
                "/getaa?u=x-file-cifs%3A%2F%2Fserver%2FM%C3%BAsica"
                "%2FA%2BB%20%231.mp3",
            ),
        ],
    )
    def test_build_track_album_art_uri(self, moco, track_uri, path):
        assert moco.music_library.build_track_album_art_uri(track_uri) == (
            moco.base_url + path
        )
        moco.contentDirectory.Browse.assert_not_called()
        moco.avTransport.GetPositionInfo.assert_not_called()

    @pytest.mark.parametrize(
        "scheme",
        [
            "x-sonos-http",
            "X-Sonos-Http",
            "x-sonosprog-http",
            "x-sonos-mms",
            "x-sonosprog-mms",
            "x-sonosapi-stream",
            "x-sonosapi-hls",
            "x-sonosapi-hls-static",
            "x-sonosapi-radio",
            "x-sonosapi-rtrecent",
            "x-sonos-spotify",
            "x-sonosprog-spotify",
        ],
    )
    def test_build_track_album_art_service_schemes(self, moco, scheme):
        assert moco.music_library.build_track_album_art_uri(f"{scheme}:item") == (
            f"{moco.base_url}/getaa?s=1&u={scheme}%3Aitem"
        )

    @pytest.mark.parametrize(
        "uri,expected",
        [
            (
                "http://server/track.mp3?name=A+B",
                "http%3A%2F%2Fserver%2Ftrack.mp3%3Fname%3DA%2BB",
            ),
            (
                "https://server/track.mp3",
                "https%3A%2F%2Fserver%2Ftrack.mp3",
            ),
            (
                "x-unknown:item",
                "x-unknown%3Aitem",
            ),
            (
                "x-sonos-http-other:item",
                "x-sonos-http-other%3Aitem",
            ),
        ],
    )
    def test_build_track_album_art_nonservice_schemes(self, moco, uri, expected):
        assert moco.music_library.build_track_album_art_uri(uri) == (
            f"{moco.base_url}/getaa?u={expected}"
        )

    @pytest.mark.parametrize("scheme", ["http", "HTTP"])
    def test_build_track_album_art_wmp(self, moco, scheme):
        uri = f"{scheme}://server.x-udn/WMPNSSv4/track.mp3"
        assert moco.music_library.build_track_album_art_uri(uri) == (
            f"{moco.base_url}/getaa?m=1&u={scheme}%3A%2F%2Fserver.x-udn"
            "%2FWMPNSSv4%2Ftrack.mp3%3FalbumArt%3Dtrue"
        )

    @pytest.mark.parametrize(
        "uri",
        [
            "https://server.x-udn/WMPNSSv4/track.mp3",
            "http://server.x-udn/track.mp3",
            "http://server.x-udn/wmpnssv4/track.mp3",
        ],
    )
    def test_build_track_album_art_invalid_wmp(self, moco, uri):
        assert moco.music_library.build_track_album_art_uri(uri) is None

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("HTTPS://example.com/art.jpg", "HTTPS://example.com/art.jpg"),
            ("//cdn.example.com/art.jpg", "http://cdn.example.com/art.jpg"),
            ("/getaa?u=artwork", None),  # relative to the speaker
            # Malformed absolute link: returned unchanged, must not raise
            ("http://[bad/x", "http://[bad/x"),
        ],
    )
    def test_build_album_art_full_uri(self, moco, url, expected):
        if expected is None:
            expected = moco.base_url + url
        assert moco.music_library.build_album_art_full_uri(url) == expected

    def test_search_track_no_result(self, moco):
        moco.contentDirectory.reset_mock()
        # Browse returns an exception if the artist can't be found
        # <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"
        #  s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
        #   <s:Body>
        #     <s:Fault>
        #       <faultcode>s:Client</faultcode>
        #       <faultstring>UPnPError</faultstring>
        #       <detail>
        #         <UPnPError xmlns="urn:schemas-upnp-org:control-1-0">
        #           <errorCode>701</errorCode>
        #         </UPnPError>
        #       </detail>
        #     </s:Fault>
        #   </s:Body>
        # </s:Envelope>
        moco.contentDirectory.Browse.side_effect = SoCoUPnPException(
            "No such object", "701", "error XML"
        )

        result = moco.music_library.search_track("artist")

        assert len(result) == 0

        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", "A:ALBUMARTIST/artist/"),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 100000),
                ("SortCriteria", ""),
            ]
        )

    def test_search_track_no_artist_album_track(self, moco):
        moco.contentDirectory.reset_mock()
        # Browse returns an empty result set if artist and album and
        # track cannot be found
        moco.contentDirectory.Browse.side_effect = None
        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "0",
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"></DIDL-Lite>'
            ),
            "TotalMatches": "0",
            "UpdateID": "0",
        }

        result = moco.music_library.search_track("artist", "album", "track")

        assert len(result) == 0

        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", "A:ALBUMARTIST/artist/album:track"),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 100000),
                ("SortCriteria", ""),
            ]
        )

    def test_search_track_artist_albums(self, moco):
        moco.contentDirectory.reset_mock()
        moco.contentDirectory.Browse.side_effect = None
        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "2",
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:ns0="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                'xmlns:ns2="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                '<container id="A:ALBUMARTIST/The%20Artist/First%20Album" '
                'parentID="A:ALBUMARTIST/The%20Artist" restricted="true">'
                "<dc:title>First Album</dc:title>"
                "<ns2:class>object.container.album.musicAlbum</ns2:class>"
                '<res protocolInfo="x-rincon-playlist:*:*:*">'
                "x-rincon-playlist:RINCON_000123456789001400#A:ALBUMARTIST/"
                "The%20Artist/First%20Album</res>"
                "<dc:creator>The Artist</dc:creator>"
                "<ns2:albumArtURI>/getaa?u=x-file-cifs%3a%2f%2fserver%2fThe%2520Artist"
                "%2fFirst%2520Album%2ftrack2.mp3&amp;v=432</ns2:albumArtURI>"
                "</container>"
                '<container id="A:ALBUMARTIST/The%20Artist/Second%20Album" '
                'parentID="A:ALBUMARTIST/The%20Artist" restricted="true">'
                "<dc:title>Second Album</dc:title>"
                "<ns2:class>object.container.album.musicAlbum</ns2:class>"
                '<res protocolInfo="x-rincon-playlist:*:*:*">x-rincon-playlist:'
                "RINCON_000123456789001400#A:ALBUMARTIST/The%20Artist/Second%20Album"
                "</res>"
                "<dc:creator>The Artist</dc:creator>"
                "<ns2:albumArtURI>/getaa?u=x-file-cifs%3a%2f%2fserver%2fThe%2520Artist"
                "%2fSecond%2520Album%2ftrack2.mp3&amp;v=432</ns2:albumArtURI>"
                "</container>"
                "</DIDL-Lite>"
            ),
            "TotalMatches": "2",
            "UpdateID": "0",
        }
        results = moco.music_library.search_track("The Artist")

        assert results.number_returned == 2

        album = results[0]
        assert album.title == "First Album"
        assert album.item_id == "A:ALBUMARTIST/The%20Artist/First%20Album"
        album = results[1]
        assert album.title == "Second Album"
        assert album.item_id == "A:ALBUMARTIST/The%20Artist/Second%20Album"

        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", "A:ALBUMARTIST/The%20Artist/"),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 100000),
                ("SortCriteria", ""),
            ]
        )

    def test_search_track_artist_album_tracks(self, moco):
        moco.contentDirectory.reset_mock()
        moco.contentDirectory.Browse.side_effect = None
        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "3",
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:ns0="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                'xmlns:ns1="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                '<item id="S://server/The%20Artist/The%20Album/'
                '03%20-%20Track%20Title%201.mp3" '
                'parentID="A:ALBUMARTIST/The%20Artist/The%20Album" restricted="true">'
                '<res protocolInfo="x-file-cifs:*:audio/mpeg:*">x-file-cifs://server/'
                "The%20Artist/The%20Album/03%20-%20Track%20Title%201.mp3</res>"
                "<ns1:albumArtURI>/getaa?u=x-file-cifs%3a%2f%2fserver%2fThe%2520Artist"
                "%2fThe%2520Album%2f03%2520-%2520Track%2520Title%25201.mp3&amp;v=432"
                "</ns1:albumArtURI>"
                "<dc:title>Track Title 1</dc:title>"
                "<ns1:class>object.item.audioItem.musicTrack</ns1:class>"
                "<dc:creator>The Artist</dc:creator>"
                "<ns1:album>The Album</ns1:album>"
                "<ns1:originalTrackNumber>3</ns1:originalTrackNumber>"
                "</item>"
                '<item id="S://server/The%20Artist/The%20Album/'
                '04%20-%20Track%20Title%202.m4a" '
                'parentID="A:ALBUMARTIST/The%20Artist/The%20Album" restricted="true">'
                '<res protocolInfo="x-file-cifs:*:audio/mp4:*">x-file-cifs://server/'
                "The%20Artist/The%20Album/04%20-%20Track%20Title%202.m4a</res>"
                "<ns1:albumArtURI>/getaa?u=x-file-cifs%3a%2f%2fserver%2fThe%2520"
                "Artist%2fThe%2520Album%2f04%2520-%2520Track%2520Title%25202.m4a"
                "&amp;v=432</ns1:albumArtURI>"
                "<dc:title>Track Title 2</dc:title>"
                "<ns1:class>object.item.audioItem.musicTrack</ns1:class>"
                "<dc:creator>The Artist</dc:creator>"
                "<ns1:album>The Album</ns1:album>"
                "<ns1:originalTrackNumber>4</ns1:originalTrackNumber>"
                "</item>"
                '<item id="S://server/The%20Artist/The%20Album/'
                '05%20-%20Track%20Title%203.mp3" '
                'parentID="A:ALBUMARTIST/The%20Artist/The%20Album" restricted="true">'
                '<res protocolInfo="x-file-cifs:*:audio/mpeg:*">'
                "x-file-cifs://server/The%20Artist/The%20Album/"
                "05%20-%20Track%20Title%203.mp3</res>"
                "<ns1:albumArtURI>/getaa?u=x-file-cifs%3a%2f%2fserver%2fThe%2520"
                "Artist%2fThe%2520Album%2f05%2520-%2520Track%2520Title%25203.mp3"
                "&amp;v=432</ns1:albumArtURI>"
                "<dc:title>Track Title 3</dc:title>"
                "<ns1:class>object.item.audioItem.musicTrack</ns1:class>"
                "<dc:creator>The Artist</dc:creator>"
                "<ns1:album>The Album</ns1:album>"
                "<ns1:originalTrackNumber>5</ns1:originalTrackNumber>"
                "</item>"
                "</DIDL-Lite>"
            ),
            "TotalMatches": "3",
            "UpdateID": "0",
        }

        results = moco.music_library.search_track("The Artist", "The Album")

        assert len(results) == 3

        track = results[0]
        assert track.title == "Track Title 1"
        assert (
            track.item_id
            == "S://server/The%20Artist/The%20Album/03%20-%20Track%20Title%201.mp3"
        )
        track = results[1]
        assert track.title == "Track Title 2"
        assert (
            track.item_id
            == "S://server/The%20Artist/The%20Album/04%20-%20Track%20Title%202.m4a"
        )
        track = results[2]
        assert track.title == "Track Title 3"
        assert (
            track.item_id
            == "S://server/The%20Artist/The%20Album/05%20-%20Track%20Title%203.mp3"
        )

        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", "A:ALBUMARTIST/The%20Artist/The%20Album"),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 100000),
                ("SortCriteria", ""),
            ]
        )

    def test_soco_library_updating(self, moco):
        moco.contentDirectory.GetShareIndexInProgress.return_value = {"IsIndexing": "0"}
        assert not moco.music_library.library_updating
        moco.contentDirectory.reset_mock()
        moco.contentDirectory.GetShareIndexInProgress.return_value = {"IsIndexing": "1"}
        assert moco.music_library.library_updating

    def test_soco_start_library_update(self, moco):
        moco.contentDirectory.RefreshShareIndex.return_value = True
        assert moco.music_library.start_library_update()
        moco.contentDirectory.RefreshShareIndex.assert_called_with(
            [
                ("AlbumArtistDisplayOption", ""),
            ]
        )

    def test_soco_list_library_shares(self, moco):
        # Multiple shares
        moco.contentDirectory.Browse.return_value = {
            "TotalMatches": "2",
            "NumberReturned": "2",
            "UpdateID": "0",
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<container id="S://share_host/music_01/Music/Lossless" '
                'parentID="S:" restricted="true"><dc:title>//share_host/music_01/Music/'
                "Lossless"
                "</dc:title><upnp:class>object.container</upnp:class><res "
                'protocolInfo="x-rincon-playlist:*:*:*">'
                "x-rincon-playlist:RINCON_XXXXXXXXXXXXX1400"
                "#S://share_host/music_01/Music/Lossless</res></container>"
                '<container id="S://share_host_2/music_01" parentID="S:" '
                'restricted="true">'
                "<dc:title>//share_host_2/music_01</dc:title>"
                "<upnp:class>object.container"
                '</upnp:class><res protocolInfo="x-rincon-playlist:*:*:*">'
                "x-rincon-playlist"
                ":RINCON_XXXXXXXXXXXXX1400#S://share_host_2/music_01</res>"
                "</container></DIDL-Lite>"
            ),
        }
        results = moco.music_library.list_library_shares()
        assert len(results) == 2
        assert "//share_host/music_01/Music/Lossless" in results
        assert "//share_host_2/music_01" in results

        moco.contentDirectory.Browse.return_value = SHARES["shares"]
        assert moco.music_library.list_library_shares() == [SHARE]
        moco.contentDirectory.Browse.return_value = SHARES["empty"]
        assert moco.music_library.list_library_shares() == []

    def test_add_library_share(self, moco):
        service = moco.contentDirectory
        service.Browse.return_value = SHARES["empty"]
        service.CreateObject.return_value = SHARES["create"]
        share = moco.music_library.add_library_share(SHARE)
        assert share.title == SHARE
        assert share.item_id == SHARES["create"]["ObjectID"]

        args = dict(service.CreateObject.call_args[0][0])
        assert args["ContainerID"] == "S:"
        assert from_didl_string(args["Elements"])[0].title == SHARE
        assert "usernameX" not in args["Elements"]
        assert "passwordX" not in args["Elements"]

    @pytest.mark.parametrize("path", [SHARE.upper(), "//192.0.2.1/SoCo Music/"])
    def test_add_share_cannot_replace_existing_share(self, moco, path):
        moco.contentDirectory.Browse.return_value = SHARES["shares"]
        with pytest.raises(ValueError, match="replace"):
            moco.music_library.add_library_share(path)
        moco.contentDirectory.CreateObject.assert_not_called()

    def test_share_conflict(self, moco):
        fault = DataLoader("music_library").load_xml("share_conflict.xml")
        with pytest.raises(SoCoUPnPException, match="already covered") as exc:
            ContentDirectory(moco).handle_upnp_error(fault)
        assert exc.value.error_code == "911"

    @pytest.mark.parametrize(
        "name, object_id",
        [
            (SHARE, SHARES["create"]["ObjectID"]),
            # An unknown name, or one that's already escaped, is sent unchanged
            ("//host/My%20Music", "S://host/My%20Music"),
        ],
    )
    def test_delete_share_uses_its_id(self, moco, name, object_id):
        moco.contentDirectory.Browse.return_value = SHARES["shares"]
        moco.music_library.delete_library_share(name)
        moco.contentDirectory.DestroyObject.assert_called_once_with(
            [("ObjectID", object_id)]
        )

    def test_library_index(self, moco):
        service = moco.contentDirectory
        service.GetLastIndexChange.return_value = SHARES["last_change"]
        library = moco.music_library
        assert library.last_index_change == "S2026-12-27 08:49:33"
        library.start_library_update(full=True)
        service.RefreshShareIndex.assert_called_once_with(
            [("AlbumArtistDisplayOption", "FULL")]
        )
        with pytest.raises(ValueError):
            library.start_library_update("WMP", full=True)

    @pytest.mark.parametrize("order", ["zh-CN", "ja-JP", ""])
    def test_request_resort(self, moco, order):
        moco.music_library.request_resort(order)
        moco.contentDirectory.RequestResort.assert_called_once_with(
            [("SortOrder", order)]
        )

    @pytest.mark.parametrize(
        "key, expected", [("scheduled", time(4, 23, 17)), ("disabled", None)]
    )
    def test_daily_index_refresh_time(self, moco, key, expected):
        with patch.object(moco, "alarmClock") as alarm:
            response = SHARES[key]
            alarm.GetDailyIndexRefreshTime.return_value = response
            assert moco.music_library.daily_index_refresh_time == expected
            moco.music_library.daily_index_refresh_time = expected
            alarm.SetDailyIndexRefreshTime.assert_called_once_with(
                [
                    (
                        "DesiredDailyIndexRefreshTime",
                        response["CurrentDailyIndexRefreshTime"],
                    )
                ]
            )

    def test_soco_delete_library_share(self, moco):
        share = "//host/share"
        moco.contentDirectory.Browse.return_value = SHARES["empty"]
        moco.music_library.delete_library_share(share)
        moco.contentDirectory.DestroyObject.assert_called_once_with(
            [("ObjectID", "S:" + share)]
        )

    def test_get_albums_for_artist_includes_subclasses(self, moco):
        """get_albums_for_artist must include DidlMusicAlbum subclasses.

        Previously used ``item.__class__ == DidlMusicAlbum`` which silently
        excluded subclasses such as DidlMusicAlbumCompilation.
        """
        res = DidlResource(
            uri="x-rincon-playlist:RINCON_000XXX1400#A:1",
            protocol_info="x-rincon-playlist:*:*:*",
        )
        album = DidlMusicAlbum(
            title="Album", parent_id="A:", item_id="A:1", resources=[res]
        )
        compilation = DidlMusicAlbumCompilation(
            title="Compilation", parent_id="A:", item_id="A:2", resources=[res]
        )
        track = DidlMusicTrack(
            title="Track", parent_id="Q:0", item_id="Q:0/1", resources=[res]
        )
        fake_result = SearchResult(
            [album, compilation, track],
            search_type="albums",
            number_returned=3,
            total_matches=3,
            update_id="0",
        )
        with patch.object(
            moco.music_library, "get_album_artists", return_value=fake_result
        ):
            result = moco.music_library.get_albums_for_artist("Some Artist")

        assert len(result) == 2
        assert album in result
        assert compilation in result
        assert track not in result


def test_playlist_cover_url(moco):
    # Sonos Browse(SQ:) may supply multiple albumArtURI elements per playlist.
    # Expose all artwork without changing the first URI used by existing callers.
    moco.contentDirectory.Browse.return_value = {
        "NumberReturned": "2",
        "TotalMatches": "2",
        "UpdateID": "0",
        "Result": (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<container id="SQ:1" parentID="SQ:" restricted="false">'
            "<dc:title>Playlist</dc:title>"
            "<upnp:class>object.container.playlistContainer</upnp:class>"
            "<upnp:albumArtURI>/getaa?u=1</upnp:albumArtURI>"
            "<upnp:albumArtURI>/getaa?u=2</upnp:albumArtURI>"
            "<upnp:albumArtURI>/getaa?u=3</upnp:albumArtURI>"
            "<upnp:albumArtURI>/getaa?u=4</upnp:albumArtURI>"
            '</container><container id="SQ:2" parentID="SQ:" restricted="false">'
            "<dc:title>Empty playlist</dc:title>"
            "<upnp:class>object.container.playlistContainer</upnp:class>"
            "</container></DIDL-Lite>"
        ),
    }
    playlist, empty = moco.music_library.get_music_library_information(
        "sonos_playlists"
    )
    assert playlist.album_art_uri == "/getaa?u=1"
    assert playlist.album_art_uris == [f"/getaa?u={i}" for i in range(1, 5)]
    assert not getattr(empty, "album_art_uri", None)

    playlist, empty = moco.music_library.get_music_library_information(
        "sonos_playlists", full_album_art_uri=True
    )
    assert playlist.album_art_uri == moco.base_url + "/getaa?u=1"
    assert playlist.album_art_uris == [
        moco.base_url + f"/getaa?u={i}" for i in range(1, 5)
    ]
    relative = moco.music_library.get_music_library_information("sonos_playlists")[0]
    assert relative.album_art_uris == [f"/getaa?u={i}" for i in range(1, 5)]
    assert not getattr(empty, "album_art_uri", None)


def test_relative_artwork_is_independent_between_speakers():
    # Both speakers return an identical DIDL playlist track page; the relative
    # artwork URL must be resolved against the speaker queried by this caller.
    result = {
        "NumberReturned": "1",
        "TotalMatches": "1",
        "UpdateID": "0",
        "Result": (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<item id="SQ:3/1" parentID="SQ:3" restricted="true">'
            "<dc:title>Playlist track</dc:title>"
            "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
            "<upnp:albumArtURI>/getaa?u=artwork</upnp:albumArtURI>"
            "</item></DIDL-Lite>"
        ),
    }

    def library(ip):
        content_directory = Mock()
        content_directory.Browse.return_value = result
        return MusicLibrary(
            SimpleNamespace(
                base_url=f"http://{ip}:1400", contentDirectory=content_directory
            )
        )

    first_library = library("192.0.2.1")
    second_library = library("192.0.2.2")
    playlist = DidlPlaylistContainer("Playlist", "SQ:", "SQ:3")
    first = first_library.browse(playlist, full_album_art_uri=True)[0]
    second = second_library.browse(playlist, full_album_art_uri=True)[0]
    relative = first_library.browse(playlist)[0]
    assert first.album_art_uri == "http://192.0.2.1:1400/getaa?u=artwork"
    assert second.album_art_uri == "http://192.0.2.2:1400/getaa?u=artwork"
    assert relative.album_art_uri == "/getaa?u=artwork"
