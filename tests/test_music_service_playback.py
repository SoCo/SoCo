"""Tests for music-service playback URI and DIDL metadata builders."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from soco.data_structures import to_didl_string
from soco.xml import XML
from soco.exceptions import MusicServiceException
from soco.music_services import MusicServiceBrowseItem, MusicService
from soco.music_services.resources import (
    container_didl,
    media_didl,
    escape_id,
    normalize_item_type,
    resolve_item,
)


def make_browser(
    service_id="204", serial=3, udn="SA_RINCON52231_X_#Svc204-00abcdef-Token"
):
    account = SimpleNamespace(serial_number=serial, udn=udn)
    music_service = SimpleNamespace(
        desc="SA_RINCON52231_",
        service_id=service_id,
        service_name="Example",
        auth_type="AppLink",
    )
    return SimpleNamespace(
        account=account,
        descriptor=music_service,
    )


def test_normalize_item_type():
    assert normalize_item_type("track") == "track"
    assert normalize_item_type("trackList.program") == "program"
    assert normalize_item_type("station.broadcast") == "broadcast"
    assert normalize_item_type("") == ""
    assert normalize_item_type(None) == ""


def test_escape_id():
    assert escape_id("song:1844932150") == "song%3a1844932150"
    assert escape_id("a/b?c=d&e#f") == "a%2fb%3fc%3dd%26e%23f"
    assert escape_id("A & Café%2f") == "A%20%26%20Caf%c3%a9%2f"
    assert escape_id("100% ready") == "100%25%20ready"


def test_semantic_episode_uses_podcast_playback_type():
    browser = make_browser()
    item = MusicServiceBrowseItem(
        "episode:1",
        "Episode",
        "mediaMetadata",
        "track",
        semantic_type="episode.podcast",
        mime_type="audio/mpeg",
        can_play=False,
        can_seek=False,
        browser=browser,
    )
    media = item.to_didl()
    assert media.item_class == "object.item.audioItem.podcast"
    assert media.item_id.startswith("1015e130")


def test_build_uri_track_apple_music_flags_override():
    browser = make_browser(service_id="204")
    uri = media_didl(
        browser, "song:1844932150", "Title", "track", "audio/aac"
    ).get_uri()

    assert uri == ("x-sonos-http:song%3a1844932150.mp4?sid=204&flags=8224&sn=3")


def test_build_uri_track_generic_mime_extension_and_flags():
    browser = make_browser(service_id="201")
    assert (
        media_didl(browser, "song:1", "Title", "track", "audio/aac")
        .get_uri()
        .endswith(".mp4?sid=201&flags=32&sn=3")
    )
    assert (
        media_didl(browser, "song:1", "Title", "track", "audio/mpeg")
        .get_uri()
        .endswith(".mp3?sid=201&flags=32&sn=3")
    )
    # Unknown MIME types are rejected rather than guessed as .mp3.
    with pytest.raises(MusicServiceException, match="Unsupported MIME type"):
        media_didl(browser, "song:1", "Title", "track", "audio/weird").get_uri()


def test_build_uri_track_special_mime_types():
    browser = make_browser(service_id="12")
    # Spotify tracks map to x-sonos-spotify with the 0x2020 prefix flags,
    # never the x-sonosapi-stream radio scheme.
    assert media_didl(
        browser, "spotify:track:1", "Title", "track", "audio/x-spotify"
    ).get_uri() == ("x-sonos-spotify:spotify:track:1?sid=12&flags=8224&sn=3")
    assert media_didl(browser, "track:1", "Title", "track", "audio/flac").get_uri() == (
        "x-sonos-http:track%3a1.flac?sid=12&flags=8224&sn=3"
    )


def test_build_uri_track_binary_mime_mappings():
    browser = make_browser(service_id="201")
    assert (
        media_didl(browser, "song:1", "Title", "track", "audio/wav")
        .get_uri()
        .endswith(".wav?sid=201&flags=32&sn=3")
    )
    assert (
        media_didl(browser, "song:1", "Title", "track", "audio/aiff")
        .get_uri()
        .endswith(".aiff?sid=201&flags=32&sn=3")
    )
    assert (
        media_didl(browser, "song:1", "Title", "track", "application/dash+xml")
        .get_uri()
        .endswith(".mpd?sid=201&flags=32&sn=3")
    )
    assert (
        media_didl(browser, "song:1", "Title", "track", "application/octet-stream")
        .get_uri()
        .endswith(".unknown?sid=201&flags=32&sn=3")
    )
    assert media_didl(
        browser, "song:1", "Title", "track", "audio/x-ms-wma"
    ).get_uri() == ("x-sonos-mms:song:1?sid=201&flags=32&sn=3")
    assert media_didl(
        browser, "song:1", "Title", "program", "audio/x-ms-wma"
    ).get_uri() == ("x-sonosapi-radio:song:1?sid=201&flags=104&sn=3")


def test_build_uri_stream_variants():
    browser = make_browser(service_id="254")
    assert media_didl(browser, "s49815", "Title", "stream", "").get_uri() == (
        "x-sonosapi-stream:s49815?sid=254&flags=0&sn=3"
    )
    assert media_didl(browser, "s49815", "Title", "stream", "audio/aac").get_uri() == (
        "x-sonosapi-stream:s49815?sid=254&flags=0&sn=3"
    )
    assert media_didl(
        browser, "s1", "Title", "stream", "application/x-mpegurl"
    ).get_uri() == ("x-sonosapi-hls:s1?sid=254&flags=0&sn=3")
    assert media_didl(browser, "s1", "Title", "stream", "audio/mpegurl").get_uri() == (
        "x-sonosapi-hls:s1?sid=254&flags=0&sn=3"
    )
    assert media_didl(
        browser, "s1", "Title", "stream", "audio/x-mpegurl"
    ).get_uri() == ("x-sonosapi-stream:s1?sid=254&flags=0&sn=3")
    assert media_didl(
        browser, "s1", "Title", "stream", "audio/vnd.radiotime"
    ).get_uri() == ("x-sonosapi-stream:s1?sid=254&flags=0&sn=3")


def test_build_uri_program_show_audiobook():
    browser = make_browser(service_id="314")
    assert media_didl(browser, "Playlist:mix1", "Title", "program").get_uri() == (
        "x-sonosapi-radio:Playlist:mix1?sid=314&flags=104&sn=3"
    )
    assert media_didl(browser, "show:1", "Title", "show", "audio/mpeg").get_uri() == (
        "x-sonos-http:show%3a1.mp3?sid=314&flags=24872&sn=3"
    )
    assert media_didl(browser, "book:1", "Title", "audiobook").get_uri() == (
        "x-rincon-cpcontainer:101340c8book:1?sid=314&flags=16584&sn=3"
    )


def test_build_uri_unknown_type_raises():
    browser = make_browser()
    with pytest.raises(MusicServiceException, match="cannot be played"):
        media_didl(browser, "library", "Title", "albumList")


def test_build_uri_normalizes_compound_type():
    browser = make_browser(service_id="303")
    uri = media_didl(browser, "sonos:2997", "Title", "trackList.program").get_uri()

    assert uri == "x-sonosapi-radio:sonos:2997?sid=303&flags=104&sn=3"


def test_build_metadata_contains_desc_class_and_item_id():
    browser = make_browser()
    metadata = to_didl_string(media_didl(browser, "song:1", "Title", "track"))

    assert 'id="10032020song:1"' in metadata
    assert "<upnp:class>object.item.audioItem.musicTrack</upnp:class>" in metadata
    assert ">SA_RINCON52231_X_#Svc204-00abcdef-Token</desc>" in metadata
    assert "<res" not in metadata


@pytest.mark.parametrize(
    "service_id, item_id, mime, escaped_id, extension, prefix, flags",
    [
        (
            204,
            "librarytrack:i.example",
            "audio/aac",
            "librarytrack%3ai.example",
            "mp4",
            "10032020",
            8224,
        ),
        (268, "pe:123:456", "audio/mp3", "pe%3a123%3a456", "mp3", "10030020", 32),
        (268, "pe%3a123%3a456", "audio/mp3", "pe%3a123%3a456", "mp3", "10030020", 32),
    ],
)
def test_http_playback_escapes_provider_ids(
    service_id, item_id, mime, escaped_id, extension, prefix, flags
):
    """Real players reject raw-colon x-sonos-http URI/DIDL with UPnP 800."""
    browser = make_browser(service_id=service_id)
    media = media_didl(browser, item_id, "Track", "track", mime)
    uri = media.get_uri()
    assert (
        uri
        == f"x-sonos-http:{escaped_id}.{extension}?sid={service_id}&flags={flags}&sn=3"
    )
    metadata = to_didl_string(media)
    assert f'id="{prefix}{escaped_id}"' in metadata
    assert f'parentID="1004006c{escaped_id}"' in metadata
    assert uri.replace("&", "&amp;") in metadata


def test_build_metadata_spotify_has_protocol_info_and_udn():
    # Review regression: the Spotify DIDL must carry the Spotify resource
    # protocol info and the configured account UDN (in <desc>) for the
    # player to dereference the account's credentials.
    browser = make_browser()
    media = media_didl(
        browser, "spotify:track:1", "So What", "track", "audio/x-spotify"
    )
    uri = media.get_uri()
    metadata = to_didl_string(media)

    assert '<res protocolInfo="sonos.com-spotify:*:audio/x-spotify:*">' in metadata
    assert ">SA_RINCON52231_X_#Svc204-00abcdef-Token</desc>" in metadata
    assert "<upnp:class>object.item.audioItem.musicTrack</upnp:class>" in metadata
    assert uri.replace("&", "&amp;") in metadata


def test_metadata_preserves_numeric_ids_and_rejects_unknown_types():
    browser = make_browser()
    metadata = to_didl_string(media_didl(browser, "1234567890", "Track", "track"))
    assert 'id="100320201234567890"' in metadata
    with pytest.raises(MusicServiceException, match="Unsupported playback type"):
        media_didl(browser, "1234567890", "Unknown", "future")


def test_build_metadata_stream_uses_broadcast_class():
    browser = make_browser()
    metadata = to_didl_string(media_didl(browser, "s1", "Station", "stream"))

    assert 'id="00090000s1"' in metadata
    assert "<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>" in metadata


def test_build_metadata_escapes_title():
    browser = make_browser()
    metadata = to_didl_string(media_didl(browser, "song:1", "A & B < C", "track"))

    assert "<dc:title>A &amp; B &lt; C</dc:title>" in metadata


def test_resolve_item_uses_browse_fields_without_media_call():
    calls = []
    browser = SimpleNamespace(get_media_metadata=lambda *_a: calls.append(1) or None)
    item = MusicServiceBrowseItem(
        item_id="song:1",
        title="Title",
        kind="mediaMetadata",
        item_type="track",
        mime_type="audio/aac",
    )

    item_id, item_type, mime, title = resolve_item(browser, item)

    assert (item_id, item_type, mime, title) == (
        "song:1",
        "track",
        "audio/aac",
        "Title",
    )
    assert calls == []


@pytest.mark.parametrize(
    "content_type, scheme",
    [
        ("application/x-mpegURL", "x-sonosapi-hls-static:"),
        ("audio/mpeg", "x-sonos-http:"),
    ],
)
def test_resolve_modern_track_uses_normalized_mime_without_metadata_call(
    content_type, scheme
):
    from soco.music_services.content import _content_item

    browser = make_browser(service_id=307, serial=107)
    browser.get_media_metadata = Mock(
        side_effect=AssertionError("complete browse metadata needs no SOAP lookup")
    )
    item = _content_item(
        {
            "id": {"objectId": "episode-audio:sample"},
            "content": {"track": {"type": "track", "contentType": content_type}},
            "browsePolicies": {"canPlay": True},
        }
    )
    item_id, kind, mime, _title = resolve_item(browser, item)
    assert (item_id, kind, mime) == (
        "episode-audio:sample",
        "track",
        content_type.lower(),
    )
    uri = media_didl(browser, item_id, "Title", kind, mime).get_uri()
    assert uri.startswith(scheme)
    # Same URI as when the old resolver filled in type/MIME from SOAP.
    assert uri == media_didl(browser, item_id, "Title", "track", content_type).get_uri()
    browser.get_media_metadata.assert_not_called()


def test_unknown_type_resolves_from_provider_metadata():
    browser = make_browser()
    browser.get_media_metadata = Mock(
        return_value=MusicServiceBrowseItem(
            "s1", "Station", "mediaMetadata", "stream", mime_type="audio/mpeg"
        )
    )
    item = MusicServiceBrowseItem("s1", "", "mediaMetadata", "station.broadcast")
    assert resolve_item(browser, item) == ("s1", "stream", "audio/mpeg", "Station")
    browser.get_media_metadata.assert_called_once_with("s1")


def test_resolve_item_propagates_metadata_failure():
    browser = SimpleNamespace(
        get_media_metadata=lambda _id: (_ for _ in ()).throw(
            MusicServiceException("provider down")
        )
    )
    item = MusicServiceBrowseItem(
        item_id="s1",
        title="Station",
        kind="mediaMetadata",
        item_type="stream",
        raw={},
    )

    with pytest.raises(MusicServiceException, match="provider down"):
        resolve_item(browser, item)


@pytest.mark.parametrize(
    "service_id, mime, scheme",
    [
        (204, "audio/aac", "x-sonos-http:song%3a1.mp4"),
        (9, "audio/x-spotify", "x-sonos-spotify:song:1"),
        (12, "audio/x-spotify", "x-sonos-spotify:song:1"),
    ],
)
def test_play_uri_uses_item_account(moco, service_id, mime, scheme):
    browser = make_browser(service_id, serial=35)
    item = MusicServiceBrowseItem(
        "song:1", "Title", "mediaMetadata", "track", mime_type=mime, browser=browser
    )
    moco.play_uri(item, timeout=7)
    fields = dict(moco.avTransport.SetAVTransportURI.call_args.args[0])
    assert fields["CurrentURI"] == f"{scheme}?sid={service_id}&flags=8224&sn=35"
    assert browser.account.udn in fields["CurrentURIMetaData"]
    assert moco.avTransport.Play.call_args.kwargs == {"timeout": 7}


def test_anonymous_service_uses_descriptor(moco):
    browser = make_browser(254, serial=0, udn="")
    browser.descriptor.auth_type = "Anonymous"
    item = MusicServiceBrowseItem(
        "s1",
        "Station",
        "mediaMetadata",
        "stream",
        browser=browser,
        mime_type="audio/mpeg",
    )
    moco.play_uri(item)
    fields = dict(moco.avTransport.SetAVTransportURI.call_args.args[0])
    assert browser.descriptor.desc in fields["CurrentURIMetaData"]


@pytest.mark.parametrize(
    "kind, prefix, klass",
    [
        ("album", "1004004e", "object.container.album.musicAlbum"),
        ("playlist", "1006004e", "object.container.playlistContainer"),
    ],
)
def test_container_didl(kind, prefix, klass):
    item = MusicServiceBrowseItem(
        item_id="example:a/b",
        title="A & B",
        kind="mediaCollection",
        item_type=kind,
        can_play=True,
        display_type="ExampleView",
    )
    obj = container_didl(make_browser(), item)
    uri, metadata = obj.get_uri(), to_didl_string(obj)
    assert uri == f"x-rincon-cpcontainer:{prefix}example%3aa%2fb?sid=204&flags=78&sn=3"
    assert f'id="{prefix}example%3aa%2fb"' in metadata
    assert f"<upnp:class>{klass}.#ExampleView</upnp:class>" in metadata
    assert "<dc:title>A &amp; B</dc:title>" in metadata
    assert "<res" not in metadata


def test_container_policy_matches_native_playlist_capture():
    item = MusicServiceBrowseItem(
        item_id="catalog/playlists/example/#prime_playlist",
        title="Playlist",
        kind="mediaCollection",
        item_type="playlist",
        can_play=True,
        can_enumerate=True,
        can_add_to_favorites=True,
        can_scroll=False,
    )
    uri = container_didl(make_browser(service_id=201), item).get_uri()
    assert uri == (
        "x-rincon-cpcontainer:1006206ccatalog%2fplaylists%2fexample%2f%23prime_playlist"
        "?sid=201&flags=8300&sn=3"
    )


def test_explicit_browse_denials_clear_desktop_default_flags():
    item = MusicServiceBrowseItem(
        "group",
        "Group",
        "mediaCollection",
        "playlist",
        can_play=True,
        can_enumerate=False,
        can_scroll=False,
        can_cache=False,
    )
    assert item.can_enumerate is False
    assert (
        container_didl(make_browser(), item)
        .get_uri()
        .startswith("x-rincon-cpcontainer:10060008group?")
    )


@pytest.mark.parametrize("can_play", [True, False, None])
@pytest.mark.parametrize("kind", ["album", "playlist", "show"])
def test_collection_uses_provider_flags_without_fetching_permissions(
    moco, kind, can_play
):
    browser = make_browser()
    browser.get_extended_metadata = Mock()
    item = MusicServiceBrowseItem(
        "id:1",
        "Title",
        "mediaCollection",
        kind,
        browser=browser,
        can_play=can_play,
        can_shuffle=False,
        can_add_to_favorites=False,
    )
    media = item.to_didl()
    browser.get_extended_metadata.assert_not_called()
    moco.avTransport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "3"}
    assert moco.add_to_queue(item) == 3
    fields = dict(moco.avTransport.AddURIToQueue.call_args.args[0])
    assert fields["EnqueuedURI"] == media.get_uri()
    assert fields["EnqueuedURI"].startswith("x-rincon-cpcontainer:")
    flags = 86 if can_play is False else 78
    assert f"&flags={flags}&" in fields["EnqueuedURI"]
    assert "<res" not in fields["EnqueuedURIMetaData"]


@pytest.mark.parametrize("can_play", [True, False, None])
def test_track_permissions_are_advisory(can_play):
    item = MusicServiceBrowseItem(
        "id:1",
        "Title",
        "mediaMetadata",
        "track",
        browser=make_browser(),
        mime_type="audio/mpeg",
        can_play=can_play,
    )
    assert item.to_didl().get_uri().startswith("x-sonos-http:")
    assert item.can_play is can_play


@pytest.mark.parametrize("kind", ["trackList.program", "program", "audiobook"])
def test_id_only_schemes_skip_metadata_request(kind):
    browser = make_browser()
    browser.get_media_metadata = Mock(side_effect=MusicServiceException("unsupported"))
    item = MusicServiceBrowseItem("p:1", "Title", "mediaMetadata", kind)
    item_id, item_type, mime, title = resolve_item(browser, item)
    assert title == "Title"
    assert (
        media_didl(browser, item_id, "Title", item_type, mime)
        .get_uri()
        .startswith(
            "x-rincon-cpcontainer:" if kind == "audiobook" else "x-sonosapi-radio:p:1?"
        )
    )
    browser.get_media_metadata.assert_not_called()


def test_wrong_provider_identity_is_still_rejected():
    browser = object.__new__(MusicService)
    browser._result = Mock(
        return_value=XML.fromstring(
            "<getMediaMetadataResult><id>other</id><itemType>track</itemType>"
            "</getMediaMetadataResult>"
        )
    )
    with pytest.raises(MusicServiceException, match="different item"):
        browser.get_media_metadata("song:1")


def test_amazon_hls_track_matches_player_expanded_playlist():
    browser = make_browser(service_id=201)
    item_id = "catalog:track:asin:EXAMPLE"
    mime = "application/vnd.apple.mpegurl"
    media = media_didl(browser, item_id, "Track", "track", mime)
    uri = media.get_uri()
    assert (
        uri == "x-sonosapi-hls-static:catalog%3atrack%3aasin%3aEXAMPLE"
        "?sid=201&flags=40&sn=3"
    )
    metadata = to_didl_string(media)
    assert 'id="10030028catalog%3atrack%3aasin%3aEXAMPLE"' in metadata
    assert 'protocolInfo="sonos.com-http:*:application/x-mpegURL:*"' in metadata


@pytest.mark.parametrize(
    "operation,position", [("replace", 0), ("append", 0), ("now", 3)]
)
def test_play_now_uses_returned_position_without_queue_snapshot(
    moco, monkeypatch, operation, position
):
    browser = make_browser()
    album = MusicServiceBrowseItem(
        "album:1", "Album", "mediaCollection", "album", browser=browser
    )
    transport = moco.avTransport
    transport.AddURIToQueue.return_value = {
        "FirstTrackNumberEnqueued": "2",
        "NewUpdateID": "ignored",
    }
    play = Mock()
    monkeypatch.setattr(moco, "play_from_queue", play)
    monkeypatch.setattr(
        moco, "get_current_media_info", Mock(return_value={"uri": "x-rincon-queue:A#0"})
    )
    monkeypatch.setattr(
        moco, "get_current_track_info", Mock(return_value={"playlist_position": "2"})
    )
    moco.play_now(
        album,
        replace_queue=operation == "replace",
        after_current=operation != "append",
        start_index=5,
    )
    assert [c[0] for c in transport.method_calls] == (
        ["RemoveAllTracksFromQueue", "AddURIToQueue"]
        if operation == "replace"
        else ["AddURIToQueue"]
    )
    fields = dict(transport.AddURIToQueue.call_args.args[0])
    assert fields["DesiredFirstTrackNumberEnqueued"] == position
    assert fields["EnqueueAsNext"] == 0
    play.assert_called_once_with(6)
    assert moco.get_current_media_info.called == (operation == "now")
    moco.contentDirectory.Browse.assert_not_called()


def test_play_now_propagates_the_original_fault(moco):
    from soco.exceptions import SoCoUPnPException

    fault = SoCoUPnPException("Rejected", "804", "")
    moco.avTransport.AddURIToQueue.side_effect = fault
    album = MusicServiceBrowseItem(
        "a", "Album", "mediaCollection", "album", browser=make_browser()
    )
    with pytest.raises(SoCoUPnPException) as error:
        moco.play_now(album, replace_queue=True)
    assert error.value is fault
    moco.avTransport.RemoveAllTracksFromQueue.assert_called_once()
    moco.avTransport.Play.assert_not_called()
    moco.contentDirectory.Browse.assert_not_called()


def test_explicit_position_keeps_shuffle_priority(moco):
    item = MusicServiceBrowseItem(
        "a", "Album", "mediaCollection", "album", browser=make_browser()
    )
    transport = moco.avTransport
    transport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "7"}
    assert moco.add_to_queue(item, position=7, as_next=True) == 7
    args = dict(transport.AddURIToQueue.call_args.args[0])
    assert args["DesiredFirstTrackNumberEnqueued"] == 7
    assert args["EnqueueAsNext"] == 1
    transport.GetMediaInfo.assert_not_called()


def test_favorite_and_playlist_share_the_same_provider_item(moco):
    item = MusicServiceBrowseItem(
        "song:1",
        "Example",
        "mediaMetadata",
        "track",
        browser=make_browser(),
        mime_type="audio/mpeg",
        can_add_to_favorites=False,
    )

    def create(arguments):
        xml = dict(arguments)["Elements"].replace('id=""', 'id="FV:2/1"', 1)
        return {"ObjectID": "FV:2/1", "Result": xml}

    moco.contentDirectory.CreateObject.side_effect = create
    favorite = moco.favorites.add(item)
    assert favorite.get_uri() == item.to_didl().get_uri()
    add = moco.avTransport.AddURIToSavedQueue
    add.return_value = {"NewUpdateID": "2"}
    playlist = SimpleNamespace(item_id="SQ:1")
    assert moco.add_item_to_sonos_playlist(item, playlist, update_id=1) == 2
    assert dict(add.call_args.args[0])["EnqueuedURI"] == favorite.get_uri()
    moco.contentDirectory.Browse.assert_not_called()


@pytest.mark.parametrize("kind,code", [("album", 4), ("playlist", 6), ("show", 8)])
def test_explicit_container_keeps_type_and_full_uri_flags(kind, code):
    item = MusicServiceBrowseItem(
        "test",
        "Test",
        "mediaCollection",
        kind,
        can_cache=False,
        can_scroll=True,
        is_user_content=True,
        is_explicit=True,
        can_enumerate=True,
    )
    result = container_didl(make_browser(), item)
    assert result.item_id == f"100{code}040etest"
    assert f"&flags={0x1040E}&" in result.get_uri()


def test_track_policy_and_metadata_on_wire():
    item = MusicServiceBrowseItem(
        "track:1",
        "Song",
        "mediaMetadata",
        "track",
        browser=make_browser(service_id="201"),
        mime_type="application/vnd.apple.mpegurl",
        artist="A & B",
        album="Songs",
        track_number=3,
        can_play=True,
        can_add_to_favorites=False,
        can_seek=False,
        can_skip=False,
        is_explicit=True,
    )
    result = item.to_didl()
    assert result.item_id == "10038088track%3a1"
    assert (
        result.get_uri()
        == f"x-sonosapi-hls-static:track%3a1?sid=201&flags={0x18088}&sn=3"
    )
    xml = XML.fromstring(to_didl_string(result))
    assert xml.findtext(".//{*}creator") == "A & B"
    assert xml.findtext(".//{*}album") == "Songs"
    assert xml.findtext(".//{*}originalTrackNumber") == "3"
