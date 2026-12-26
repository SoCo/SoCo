"""Wimp provider fixtures through the shared SOAP, browse and DIDL paths."""

from unittest.mock import Mock, patch

import pytest

from soco.data_structures import SearchResult, to_didl_string
from soco.exceptions import DIDLMetadataError
from soco.plugins.wimp import Wimp
from soco.xml import XML

MS_TRACK_SEARCH_XML = """
<ns0:mediaMetadata xmlns:ns0="http://www.sonos.com/Services/1.1">
<ns0:id>trackid_24125935</ns0:id>
<ns0:itemType>track</ns0:itemType>
<ns0:mimeType>audio/aac</ns0:mimeType>
<ns0:title>Pilgrim</ns0:title>
<ns0:trackMetadata>
<ns0:artistId>artistid_4816276</ns0:artistId>
<ns0:artist>MØ</ns0:artist>
<ns0:composerId>artistid_4816276</ns0:composerId>
<ns0:composer>MØ</ns0:composer>
<ns0:albumId>albumid_24125922</ns0:albumId>
<ns0:album>Nytårsfesten 2014</ns0:album>
<ns0:albumArtistId>artistid_4816276</ns0:albumArtistId>
<ns0:albumArtist>MØ</ns0:albumArtist>
<ns0:duration>231</ns0:duration>
<ns0:albumArtURI>http://varnish01.music.aspiro.com/sca/imscale?h=90&amp;
w=90&amp;img=/content/sg19/vd00/music/prod/sonyddex/1386109801/
A10301A00030834072_20131203071914171/resources/A10301A00030834072_T-10764
_Image.jpg</ns0:albumArtURI>
<ns0:canPlay>true</ns0:canPlay>
<ns0:canSkip>true</ns0:canSkip>
<ns0:canAddToFavorites>true</ns0:canAddToFavorites>
</ns0:trackMetadata>
</ns0:mediaMetadata>
"""
MS_TRACK_SEARCH_XML = MS_TRACK_SEARCH_XML.replace("\n", "")
MS_TRACK_SEARCH_DICT = {
    "can_add_to_favorites": True,
    "composer": "M\xd8",
    "album_id": "albumid_24125922",
    "can_skip": True,
    "uri": "x-sonos-http:trackid_24125935.mp4?sid=20&flags=32",
    "item_id": "trackid_24125935",
    "item_type": "track",
    "extended_id": "00030020trackid_24125935",
    "duration": 231,
    "can_play": True,
    "composer_id": "artistid_4816276",
    "description": "SA_RINCON5127_4542255535",
    "album": "Nyt\xe5rsfesten 2014",
    "title": "Pilgrim",
    "artist": "M\xd8",
    "album_artist_id": "artistid_4816276",
    "album_art_uri": "http://varnish01.music.aspiro.com/sca/imscale?"
    "h=90&w=90&img=/content/sg19/vd00/music/prod/sonyddex"
    "/1386109801/A10301A00030834072_20131203071914171/"
    "resources/A10301A00030834072_T-10764_Image.jpg",
    "album_artist": "M\xd8",
    "parent_id": "00020064tracksearch:pilgrim",
    "service_id": 20,
    "artist_id": "artistid_4816276",
    "mime_type": "audio/aac",
}
MS_ALBUM_SEARCH_XML = """
<ns0:mediaCollection readOnly="true"
 xmlns:ns0="http://www.sonos.com/Services/1.1">
<ns0:id>albumid_5738780</ns0:id>
<ns0:itemType>album</ns0:itemType>
<ns0:title>Greatest De Unge År</ns0:title>
<ns0:artist>tv·2</ns0:artist>
<ns0:canPlay>true</ns0:canPlay>
<ns0:canAddToFavorites>true</ns0:canAddToFavorites>
<ns0:albumArtURI>http://varnish01.music.aspiro.com/sca/imscale?h=90&amp;w=90
&amp;img=/content/music8/prod/sonybmg/content/00000000000002304180/000/000/
000/000/056/501/97/00000000000005650197-1000x1000_72dpi_RGB_100Q.jpg
</ns0:albumArtURI>
</ns0:mediaCollection>
"""
MS_ALBUM_SEARCH_XML = MS_ALBUM_SEARCH_XML.replace("\n", "")
MS_ALBUM_SEARCH_DICT = {
    "can_add_to_favorites": True,
    "description": "SA_RINCON5127_4542255535",
    "artist": "tv\xb72",
    "title": "Greatest De Unge \xc5r",
    "album_art_uri": "http://varnish01.music.aspiro.com/sca/imscale?h=90&w=90"
    "&img=/content/music8/prod/sonybmg/content/"
    "00000000000002304180/000/000/000/000/056/501/97/"
    "00000000000005650197-1000x1000_72dpi_RGB_100Q.jpg",
    "uri": "x-rincon-cpcontainer:0004002calbumid_5738780",
    "parent_id": "00020064albumsearch:de unge",
    "item_type": "album",
    "extended_id": "0004002calbumid_5738780",
    "item_id": "albumid_5738780",
    "service_id": 20,
    "can_play": True,
}
MS_ARTIST_SEARCH_XML = """
<ns0:mediaCollection readOnly="true"
 xmlns:ns0="http://www.sonos.com/Services/1.1">
<ns0:id>artistid_4761386</ns0:id>
<ns0:itemType>artist</ns0:itemType>
<ns0:title>Fritjof Såheim</ns0:title>
<ns0:artist>Fritjof Såheim</ns0:artist>
<ns0:canAddToFavorites>true</ns0:canAddToFavorites>
<ns0:albumArtURI>http://varnish01.music.aspiro.com/im/im?h=42&amp;w=64&amp;
artistid=4761386</ns0:albumArtURI>
</ns0:mediaCollection>
"""
MS_ARTIST_SEARCH_XML = MS_ARTIST_SEARCH_XML.replace("\n", "")
MS_ARTIST_SEARCH_DICT = {
    "can_add_to_favorites": True,
    "description": "SA_RINCON5127_4542255535",
    "artist": "Fritjof S\xe5heim",
    "title": "Fritjof S\xe5heim",
    "album_art_uri": "http://varnish01.music.aspiro.com/im/im?h=42&w=64"
    "&artistid=4761386",
    "parent_id": "00020064artistsearch:Fritjof",
    "item_type": "artist",
    "extended_id": "10050024artistid_4761386",
    "item_id": "artistid_4761386",
    "service_id": 20,
}
MS_PLAYLIST_SEARCH_XML = """
<ns0:mediaCollection readOnly="true" xmlns:ns0="http://www.sonos.com/Services/1.1">
  <ns0:id>playlistid_133fe1ff-1f16-4300-b440-fb80573f19ce</ns0:id>
  <ns0:itemType>albumList</ns0:itemType>
  <ns0:title>Kunstnerliste: Dans &amp; Lær</ns0:title>
  <ns0:artist>39 sange</ns0:artist>
  <ns0:artistId>artistid_0</ns0:artistId>
  <ns0:canPlay>true</ns0:canPlay>
  <ns0:canEnumerate>true</ns0:canEnumerate>
  <ns0:canAddToFavorites>true</ns0:canAddToFavorites>
  <ns0:albumArtURI>http://varnish01.music.aspiro.com/im/im?h=160&amp;w=240&amp;rows=1&amp;cols=2&amp;artimg&amp;uuid=133fe1ff-1f16-4300-b440-fb80573f19ce</ns0:albumArtURI>
</ns0:mediaCollection>
"""
MS_PLAYLIST_SEARCH_XML = MS_PLAYLIST_SEARCH_XML.replace("\n", "")
MS_PLAYLIST_SEARCH_DICT = {
    "can_add_to_favorites": True,
    "description": "SA_RINCON5127_4542255535",
    "artist": "39 sange",
    "title": "Kunstnerliste: Dans & L\xe6r",
    "album_art_uri": "http://varnish01.music.aspiro.com/im/im?h=160&w=240&"
    "rows=1&cols=2&artimg&uuid=133fe1ff-1f16-4300-b440-"
    "fb80573f19ce",
    "uri": "x-rincon-cpcontainer:000d006cplaylistid_133fe1ff-1f16-4300-b440"
    "-fb80573f19ce",
    "parent_id": "00020064playlistsearch:Dans &",
    "item_type": "albumList",
    "extended_id": "000d006cplaylistid_133fe1ff-1f16-4300-b440-fb80573f19ce",
    "item_id": "playlistid_133fe1ff-1f16-4300-b440-fb80573f19ce",
    "service_id": 20,
    "artist_id": "artistid_0",
    "can_play": True,
    "can_enumerate": True,
}


@pytest.mark.parametrize(
    "category,xml,expected",
    [
        ("tracks", MS_TRACK_SEARCH_XML, MS_TRACK_SEARCH_DICT),
        ("albums", MS_ALBUM_SEARCH_XML, MS_ALBUM_SEARCH_DICT),
        ("artists", MS_ARTIST_SEARCH_XML, MS_ARTIST_SEARCH_DICT),
        ("playlists", MS_PLAYLIST_SEARCH_XML, MS_PLAYLIST_SEARCH_DICT),
    ],
)
def test_wimp_search(category, xml, expected):
    device = Mock()
    device.get_speaker_info.return_value = {"serial_number": "device"}
    device.musicServices.GetSessionId.return_value = {"SessionId": "session"}
    service = Wimp(device, "4542255535")
    response = XML.fromstring(
        f"<searchResult><count>1</count><total>2</total>{xml}</searchResult>"
    )
    term = expected["parent_id"].split(":", 1)[1]
    with patch("soco.soap.SoapMessage.call", return_value=response):
        page = service.get_music_service_information(category, term)
    assert isinstance(page, SearchResult)
    assert page.number_returned == 1 and page.total_matches == 2
    item = page[0]
    assert item.item_id == expected["item_id"]
    assert item.extended_id == expected["extended_id"]
    assert item.title == expected["title"]
    assert item.album_art_uri == expected["album_art_uri"]
    assert item.section == expected["parent_id"]
    if not expected.get("can_play"):
        with pytest.raises(DIDLMetadataError):
            item.to_didl()
        return
    didl = item.to_didl()
    assert didl.get_uri() == expected["uri"]
    assert didl.desc == expected["description"]
    assert didl.item_id in to_didl_string(item)
