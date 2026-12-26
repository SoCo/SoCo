"""Tests for music-service playback URI and DIDL metadata builders."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from soco import SoCo
from soco.data_structures import to_didl_string
from soco.exceptions import MusicServiceAuthException, MusicServiceException, QueueError
from soco.music_services import MusicServiceBrowseItem, MusicService
from soco.music_services.resources import (
    container_didl,
    media_didl,
    build_uri,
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


def test_build_uri_track_apple_music_flags_override():
    browser = make_browser(service_id="204")
    uri = build_uri(browser, "song:1844932150", "track", "audio/aac")

    assert uri == ("x-sonos-http:song%3a1844932150.mp4?sid=204&flags=8224&sn=3")


def test_build_uri_track_generic_mime_extension_and_flags():
    browser = make_browser(service_id="201")
    assert build_uri(browser, "song:1", "track", "audio/aac").endswith(
        ".mp4?sid=201&flags=32&sn=3"
    )
    assert build_uri(browser, "song:1", "track", "audio/mpeg").endswith(
        ".mp3?sid=201&flags=32&sn=3"
    )
    # Unknown MIME types are rejected rather than guessed as .mp3.
    with pytest.raises(MusicServiceException, match="Unsupported MIME type"):
        build_uri(browser, "song:1", "track", "audio/weird")


def test_build_uri_track_special_mime_types():
    browser = make_browser(service_id="12")
    # Spotify tracks map to x-sonos-spotify with the 0x2020 prefix flags,
    # never the x-sonosapi-stream radio scheme.
    assert build_uri(browser, "spotify:track:1", "track", "audio/x-spotify") == (
        "x-sonos-spotify:spotify:track:1?sid=12&flags=8224&sn=3"
    )
    assert build_uri(browser, "track:1", "track", "audio/flac") == (
        "x-sonos-http:track%3a1.flac?sid=12&flags=8224&sn=3"
    )


def test_build_uri_track_binary_mime_mappings():
    browser = make_browser(service_id="201")
    assert build_uri(browser, "song:1", "track", "audio/wav").endswith(
        ".wav?sid=201&flags=32&sn=3"
    )
    assert build_uri(browser, "song:1", "track", "audio/aiff").endswith(
        ".aiff?sid=201&flags=32&sn=3"
    )
    assert build_uri(browser, "song:1", "track", "application/dash+xml").endswith(
        ".mpd?sid=201&flags=32&sn=3"
    )
    assert build_uri(browser, "song:1", "track", "application/octet-stream").endswith(
        ".unknown?sid=201&flags=32&sn=3"
    )
    assert build_uri(browser, "song:1", "track", "audio/x-ms-wma") == (
        "x-sonos-mms:song:1?sid=201&flags=32&sn=3"
    )
    assert build_uri(browser, "song:1", "program", "audio/x-ms-wma") == (
        "x-sonosapi-radio:song:1?sid=201&flags=104&sn=3"
    )


def test_build_uri_stream_variants():
    browser = make_browser(service_id="254")
    assert build_uri(browser, "s49815", "stream", "") == (
        "x-sonosapi-stream:s49815?sid=254&flags=0&sn=3"
    )
    assert build_uri(browser, "s49815", "stream", "audio/aac") == (
        "x-sonosapi-stream:s49815?sid=254&flags=0&sn=3"
    )
    assert build_uri(browser, "s1", "stream", "application/x-mpegurl") == (
        "x-sonosapi-hls:s1?sid=254&flags=0&sn=3"
    )
    assert build_uri(browser, "s1", "stream", "audio/mpegurl") == (
        "x-sonosapi-hls:s1?sid=254&flags=0&sn=3"
    )
    assert build_uri(browser, "s1", "stream", "audio/x-mpegurl") == (
        "x-sonosapi-stream:s1?sid=254&flags=0&sn=3"
    )
    assert build_uri(browser, "s1", "stream", "audio/vnd.radiotime") == (
        "x-sonosapi-stream:s1?sid=254&flags=0&sn=3"
    )


def test_build_uri_program_show_audiobook():
    browser = make_browser(service_id="314")
    assert build_uri(browser, "Playlist:mix1", "program") == (
        "x-sonosapi-radio:Playlist:mix1?sid=314&flags=104&sn=3"
    )
    assert build_uri(browser, "show:1", "show", "audio/mpeg") == (
        "x-sonos-http:show%3a1.mp3?sid=314&flags=24872&sn=3"
    )
    assert build_uri(browser, "book:1", "audiobook") == (
        "x-rincon-cpcontainer:101340c8book:1?sid=314&flags=16584&sn=3"
    )


def test_build_uri_unknown_type_raises():
    browser = make_browser()
    with pytest.raises(MusicServiceException, match="cannot be played"):
        build_uri(browser, "library", "albumList")


def test_build_uri_normalizes_compound_type():
    browser = make_browser(service_id="303")
    uri = build_uri(browser, "sonos:2997", "trackList.program")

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
    uri = build_uri(browser, item_id, "track", mime)
    assert (
        uri
        == f"x-sonos-http:{escaped_id}.{extension}?sid={service_id}&flags={flags}&sn=3"
    )
    metadata = to_didl_string(
        media_didl(browser, item_id, "Track", "track", mime=mime, uri=uri)
    )
    assert f'id="{prefix}{escaped_id}"' in metadata
    assert f'parentID="1004006c{escaped_id}"' in metadata
    assert uri.replace("&", "&amp;") in metadata


def test_build_metadata_spotify_has_protocol_info_and_udn():
    # Review regression: the Spotify DIDL must carry the Spotify resource
    # protocol info and the configured account UDN (in <desc>) for the
    # player to dereference the account's credentials.
    browser = make_browser()
    uri = build_uri(browser, "spotify:track:1", "track", "audio/x-spotify")
    metadata = to_didl_string(
        media_didl(
            browser,
            "spotify:track:1",
            "So What",
            "track",
            mime="audio/x-spotify",
            uri=uri,
        )
    )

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
    uri = build_uri(browser, item_id, kind, mime)
    assert uri.startswith(scheme)
    # Same URI as when the old resolver filled in type/MIME from SOAP.
    assert uri == build_uri(browser, item_id, "track", content_type)
    browser.get_media_metadata.assert_not_called()


def test_resolve_item_fetches_media_for_compound_type():
    browser = SimpleNamespace(
        get_media_metadata=lambda _id: MusicServiceBrowseItem(
            _id, "Hit List", "mediaMetadata", "program"
        )
    )
    item = MusicServiceBrowseItem(
        item_id="sonos:2997",
        title="Hit List",
        kind="mediaMetadata",
        item_type="trackList.program",
        raw={},
    )

    item_id, item_type, mime, title = resolve_item(browser, item)

    assert (item_id, item_type, mime, title) == (
        "sonos:2997",
        "program",
        "",
        "Hit List",
    )


def test_resolve_item_keeps_known_type_when_media_disagrees():
    # SiriusXM's ``trackList.program`` channels report ``itemType=track`` from
    # getMediaMetadata, but the browse type (program) is authoritative and
    # must not be overridden to a track.
    browser = SimpleNamespace(
        get_media_metadata=lambda _id: MusicServiceBrowseItem(
            _id,
            "Queens of Pop",
            "mediaMetadata",
            "track",
            mime_type="application/x-mpegURL",
        )
    )
    item = MusicServiceBrowseItem(
        item_id="channel-xtra:61893114",
        title="Queens of Pop",
        kind="mediaMetadata",
        item_type="trackList.program",
        raw={},
    )

    item_id, item_type, mime, title = resolve_item(browser, item)

    assert (item_id, item_type, mime, title) == (
        "channel-xtra:61893114",
        "program",
        "application/x-mpegurl",
        "Queens of Pop",
    )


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


def test_anonymous_unlinked_service_cannot_play(moco):
    browser = make_browser(254, serial=0, udn="")
    browser.descriptor.auth_type = "Anonymous"
    item = MusicServiceBrowseItem(
        "s1", "Station", "mediaMetadata", "stream", browser=browser
    )
    with pytest.raises(MusicServiceException, match="not added"):
        moco.play_uri(item)
    moco.avTransport.SetAVTransportURI.assert_not_called()


@pytest.mark.parametrize(
    "kind, prefix, klass",
    [
        ("album", "10040048", "object.container.album.musicAlbum"),
        ("playlist", "10060048", "object.container.playlistContainer"),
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
    assert uri == f"x-rincon-cpcontainer:{prefix}example%3aa%2fb?sid=204&flags=72&sn=3"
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
    )
    uri = container_didl(make_browser(service_id=201), item).get_uri()
    assert uri == (
        "x-rincon-cpcontainer:1006206ccatalog%2fplaylists%2fexample%2f%23prime_playlist"
        "?sid=201&flags=8300&sn=3"
    )


class QueuePlayer(SoCo):
    """Run the real queue implementation with a stub transport."""

    is_coordinator = True
    queue_size = 2
    shuffle = False

    @classmethod
    def create(cls):
        player = object.__new__(cls)
        player.avTransport = Mock()
        player.get_queue = Mock()
        player.clear_queue = Mock()
        player.play_from_queue = Mock()
        player.remove_range_from_queue = Mock()
        player.get_current_media_info = Mock(
            return_value={"uri": "x-rincon-queue:abc#0"}
        )
        player.get_current_track_info = Mock(return_value={"playlist_position": "2"})
        return player


def make_collection_browser():
    browser = object.__new__(MusicService)
    browser.descriptor = SimpleNamespace(
        service_id=204, service_name="Example", auth_type="AppLink", desc="unused"
    )
    browser.account = SimpleNamespace(serial_number=3, udn="example-cdudn")
    browser.device = QueuePlayer.create()
    browser.device.avTransport.AddURIToQueue.return_value = {
        "FirstTrackNumberEnqueued": "3",
        "NumTracksAdded": "5",
    }
    browser.get_extended_metadata = Mock()
    return browser


@pytest.mark.parametrize("can_play", [False, True, None])
def test_play_respects_explicit_provider_policy(can_play):
    browser = make_collection_browser()
    item = MusicServiceBrowseItem(
        "song:1",
        "Track",
        "mediaMetadata",
        "track",
        browser=browser,
        can_play=can_play,
        mime_type="audio/mpeg",
    )
    if can_play is False:
        with pytest.raises(MusicServiceException, match="not playable"):
            browser.device.play_uri(item)
        browser.device.avTransport.SetAVTransportURI.assert_not_called()
    else:
        browser.device.play_uri(item)
        browser.device.avTransport.SetAVTransportURI.assert_called_once()


def make_collection(browser, can_play=True, item_id="album:1"):
    return MusicServiceBrowseItem(
        item_id=item_id,
        title="Album",
        kind="mediaCollection",
        item_type="album",
        browser=browser,
        can_play=can_play,
    )


def test_enqueue_container_expands_with_provider_uri_and_no_transport_writes():
    browser = make_collection_browser()
    assert browser.device.add_to_queue(make_collection(browser)) == 3
    fields = dict(browser.device.avTransport.AddURIToQueue.call_args.args[0])
    assert (
        fields["EnqueuedURI"]
        == "x-rincon-cpcontainer:10040048album%3a1?sid=204&flags=72&sn=3"
    )
    assert fields["DesiredFirstTrackNumberEnqueued"] == 0
    browser.device.play_from_queue.assert_not_called()
    browser.device.clear_queue.assert_not_called()


def test_container_policy_hydrates_only_matching_provider_identity():
    browser = make_collection_browser()
    browser.get_extended_metadata.return_value = {"primary": make_collection(browser)}
    assert browser.device.add_to_queue(make_collection(browser, None)) == 3
    browser.device.avTransport.AddURIToQueue.reset_mock()
    browser.get_extended_metadata.return_value = {
        "primary": make_collection(browser, item_id="album:other")
    }
    with pytest.raises(MusicServiceException, match="different container"):
        browser.device.add_to_queue(make_collection(browser, None))
    browser.device.avTransport.AddURIToQueue.assert_not_called()
    browser.get_extended_metadata.reset_mock()
    with pytest.raises(MusicServiceException, match="not explicitly playable"):
        browser.device.add_to_queue(make_collection(browser, False))
    browser.get_extended_metadata.assert_not_called()


def test_play_container_preserves_existing_queue_by_default():
    browser = make_collection_browser()
    assert browser.device.play_now(make_collection(browser)) == 5
    browser.device.play_from_queue.assert_called_once_with(2)
    browser.device.remove_range_from_queue.assert_not_called()
    browser.device.clear_queue.assert_not_called()


def test_play_container_explicit_replace_after_successful_expansion():
    browser = make_collection_browser()
    browser.device.queue_size = 2
    browser.device.get_queue.return_value = SimpleNamespace(
        total_matches=7, update_id=19
    )
    assert (
        browser.device.play_now(
            make_collection(browser), replace_queue=True, shuffle=True
        )
        == 5
    )
    browser.device.remove_range_from_queue.assert_called_once_with(0, 2, update_id=19)
    browser.device.play_from_queue.assert_called_once_with(0)
    assert browser.device.shuffle is True


def test_play_container_queue_changed_never_removes_previous_items():
    browser = make_collection_browser()
    browser.device.queue_size = 2
    browser.device.get_queue.return_value = SimpleNamespace(
        total_matches=8, update_id=20
    )
    with pytest.raises(QueueError, match="Queue changed"):
        browser.device.play_now(make_collection(browser), replace_queue=True)
    browser.device.remove_range_from_queue.assert_not_called()
    browser.device.play_from_queue.assert_not_called()


def test_play_container_failed_expansion_never_removes_previous_items():
    browser = make_collection_browser()
    browser.device.queue_size = 2
    browser.device.avTransport.AddURIToQueue.return_value = {
        "FirstTrackNumberEnqueued": "0",
        "NumTracksAdded": "0",
    }
    with pytest.raises(QueueError, match="did not add"):
        browser.device.play_now(make_collection(browser), replace_queue=True)
    browser.device.remove_range_from_queue.assert_not_called()
    browser.device.play_from_queue.assert_not_called()


@pytest.mark.parametrize("replace_queue, expected_index", [(False, 4), (True, 2)])
def test_play_container_from_selected_track(replace_queue, expected_index):
    browser = make_collection_browser()
    browser.device.queue_size = 2
    browser.device.get_queue.return_value = SimpleNamespace(
        total_matches=7, update_id=19
    )
    assert (
        browser.device.play_now(
            make_collection(browser),
            replace_queue=replace_queue,
            shuffle=False,
            start_index=2,
        )
        == 5
    )
    browser.device.play_from_queue.assert_called_once_with(expected_index)
    assert browser.device.shuffle is False
    if replace_queue:
        browser.device.remove_range_from_queue.assert_called_once_with(
            0, 2, update_id=19
        )
    else:
        browser.device.remove_range_from_queue.assert_not_called()


@pytest.mark.parametrize("index", [-1, True, "2", 1.5])
def test_invalid_collection_start_index_never_enqueues(index):
    browser = make_collection_browser()
    with pytest.raises(ValueError, match="nonnegative integer"):
        browser.device.play_now(make_collection(browser), start_index=index)
    browser.device.avTransport.AddURIToQueue.assert_not_called()


def test_collection_start_beyond_expansion_does_not_remove_or_play():
    browser = make_collection_browser()
    browser.device.queue_size = 2
    with pytest.raises(QueueError, match="outside the expanded"):
        browser.device.play_now(
            make_collection(browser), replace_queue=True, start_index=5
        )
    browser.device.remove_range_from_queue.assert_not_called()
    browser.device.play_from_queue.assert_not_called()


def make_show(browser, can_play=False, can_enumerate=None):
    return MusicServiceBrowseItem(
        item_id="p:1606458407",
        title="Show",
        kind="mediaCollection",
        item_type="show",
        browser=browser,
        can_play=can_play,
        can_enumerate=can_enumerate,
    )


def test_show_episode_context_preserves_parent_cannot_play_flag():
    browser = make_collection_browser()
    item = make_show(browser)
    assert browser.device.add_to_queue(item) == 3
    fields = dict(browser.device.avTransport.AddURIToQueue.call_args.args[0])
    assert fields["EnqueuedURI"] == (
        "x-rincon-cpcontainer:10080050p%3a1606458407?sid=204&flags=80&sn=3"
    )
    assert "<upnp:class>object.container</upnp:class>" in fields["EnqueuedURIMetaData"]
    assert "<res" not in fields["EnqueuedURIMetaData"]
    browser.device.play_from_queue.assert_not_called()


def test_show_without_episode_position_does_not_play_all():
    browser = make_collection_browser()
    with pytest.raises(MusicServiceException, match="episode position"):
        browser.device.play_now(make_show(browser))
    browser.device.avTransport.AddURIToQueue.assert_not_called()


def test_show_context_hydrates_exact_provider_primary():
    browser = make_collection_browser()
    browser.get_extended_metadata.return_value = {"primary": make_show(browser)}
    assert browser.device.add_to_queue(make_show(browser, None)) == 3
    browser.device.play_from_queue.assert_not_called()


def test_non_browsable_show_cannot_expand():
    browser = make_collection_browser()
    with pytest.raises(MusicServiceException, match="browsable episode"):
        browser.device.add_to_queue(make_show(browser, can_enumerate=False))
    browser.device.avTransport.AddURIToQueue.assert_not_called()


@pytest.mark.parametrize("kind", ["trackList.program", "program", "audiobook"])
def test_optional_metadata_failure_keeps_typed_uri(kind):
    browser = make_browser()
    browser.get_media_metadata = Mock(side_effect=MusicServiceException("unsupported"))
    item = MusicServiceBrowseItem("p:1", "Title", "mediaMetadata", kind)
    item_id, item_type, mime, title = resolve_item(browser, item)
    assert title == "Title"
    assert build_uri(browser, item_id, item_type, mime).startswith(
        "x-rincon-cpcontainer:" if kind == "audiobook" else "x-sonosapi-radio:p:1?"
    )
    browser.get_media_metadata.side_effect = MusicServiceAuthException("expired")
    with pytest.raises(MusicServiceAuthException):
        resolve_item(browser, item)


def queue_track(browser, **kwargs):
    return MusicServiceBrowseItem(
        "song:1",
        "A & B",
        "mediaMetadata",
        "track",
        mime_type="audio/mpeg",
        browser=browser,
        **kwargs,
    )


@pytest.mark.parametrize("container", [False, True])
@pytest.mark.parametrize("active, expected", [(True, 4), (False, 1)])
def test_play_next_uses_active_source_and_shuffle_flag(container, active, expected):
    browser = make_collection_browser()
    player = browser.device
    player.get_current_media_info.return_value = {
        "uri": "x-rincon-queue:RINCON_1#0" if active else "x-sonosapi-radio:test"
    }
    player.get_current_track_info.return_value = {"playlist_position": "3"}
    item = make_collection(browser) if container else queue_track(browser)
    browser.device.add_to_queue(item, as_next=True)
    fields = dict(player.avTransport.AddURIToQueue.call_args.args[0])
    assert fields["DesiredFirstTrackNumberEnqueued"] == expected
    assert fields["EnqueueAsNext"] == 1
    if not active:
        player.get_current_track_info.assert_not_called()
    player.play_from_queue.assert_not_called()


def test_track_append_matches_direct_playback():
    browser = make_collection_browser()
    player = browser.device
    player.avTransport.AddURIToQueue.return_value = {
        "FirstTrackNumberEnqueued": "9",
        "NumTracksAdded": "1",
    }
    assert browser.device.add_to_queue(queue_track(browser), timeout=7) == 9
    call = player.avTransport.AddURIToQueue.call_args
    fields = dict(call.args[0])
    assert call.kwargs == {"timeout": 7}
    assert fields["DesiredFirstTrackNumberEnqueued"] == fields["EnqueueAsNext"] == 0
    player.get_current_media_info.assert_not_called()
    player.avTransport.SetAVTransportURI.assert_not_called()
    browser.device.play_uri(queue_track(browser))
    direct = dict(player.avTransport.SetAVTransportURI.call_args.args[0])
    assert direct["CurrentURI"] == fields["EnqueuedURI"]
    assert direct["CurrentURIMetaData"] == fields["EnqueuedURIMetaData"]


@pytest.mark.parametrize("track", ["NOT_IMPLEMENTED", "-1", None, "4294967295"])
def test_next_rejects_unresolved_track(track):
    browser = make_collection_browser()
    browser.device.get_current_media_info.return_value = {"uri": "x-rincon-queue:A#0"}
    browser.device.get_current_track_info.return_value = {"playlist_position": track}
    with pytest.raises(QueueError):
        browser.device.add_to_queue(queue_track(browser), as_next=True)
    browser.device.avTransport.AddURIToQueue.assert_not_called()


@pytest.mark.parametrize(
    "field", [{"id": "other"}, {"trackMetadata": {"canPlay": "false"}}]
)
def test_play_rejects_mismatched_or_denied_metadata(field):
    browser = make_collection_browser()
    browser._client = Mock()
    browser._client.get_media_metadata.return_value = {
        "itemType": "track",
        "mimeType": "audio/mpeg",
        **field,
    }
    with pytest.raises(MusicServiceException):
        browser.device.play_uri(browser.get_media_metadata("song:1"))
    browser.device.avTransport.SetAVTransportURI.assert_not_called()


def test_replace_rejects_same_size_queue_revision_change():
    browser = make_collection_browser()
    browser.device.queue_size = 2
    browser.device.avTransport.AddURIToQueue.return_value["NewUpdateID"] = "18"
    browser.device.get_queue.return_value = SimpleNamespace(
        total_matches=7, update_id=19
    )
    with pytest.raises(QueueError, match="Queue changed"):
        browser.device.play_now(make_collection(browser), replace_queue=True)
    browser.device.remove_range_from_queue.assert_not_called()
    browser.device.play_from_queue.assert_not_called()


@pytest.mark.parametrize("replace", [True, False])
def test_play_now_uses_selected_room_and_queue_position(replace):
    browser = make_collection_browser()
    target = QueuePlayer.create()
    target.get_current_media_info.return_value = {"uri": "x-rincon-queue:A#0"}
    target.get_current_track_info.return_value = {"playlist_position": "1"}
    target.avTransport.AddURIToQueue.return_value = {
        "FirstTrackNumberEnqueued": "3" if replace else "2",
        "NumTracksAdded": "1",
    }
    target.get_queue.return_value = SimpleNamespace(total_matches=3, update_id=13)
    assert target.play_now(queue_track(browser), replace_queue=replace) == 1
    fields = dict(target.avTransport.AddURIToQueue.call_args.args[0])
    assert fields["DesiredFirstTrackNumberEnqueued"] == (0 if replace else 2)
    if replace:
        target.remove_range_from_queue.assert_called_once_with(0, 2, update_id=13)
    else:
        target.remove_range_from_queue.assert_not_called()
    target.play_from_queue.assert_called_once_with(0 if replace else 1)
    assert not browser.device.avTransport.mock_calls


@pytest.mark.parametrize(
    "kwargs",
    [
        {"as_next": "false"},
        {"position": True},
        {"position": -1},
        {"position": 2, "as_next": True},
        {"position": 2**32},
    ],
)
def test_bad_queue_options_never_enqueue(kwargs):
    browser = make_collection_browser()
    with pytest.raises(ValueError):
        browser.device.add_to_queue(queue_track(browser), **kwargs)
    browser.device.avTransport.AddURIToQueue.assert_not_called()


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"FirstTrackNumberEnqueued": None},
        {"FirstTrackNumberEnqueued": "1", "NumTracksAdded": "NaN"},
    ],
)
def test_bad_insert_response_never_starts_or_deletes(response):
    browser = make_collection_browser()
    browser.device.queue_size = 4
    browser.device.avTransport.AddURIToQueue.return_value = response
    with pytest.raises(QueueError, match="insertion response"):
        browser.device.play_now(queue_track(browser), replace_queue=True)
    browser.device.remove_range_from_queue.assert_not_called()
    browser.device.play_from_queue.assert_not_called()


def test_denied_metadata_still_resolves_for_nonplayback_uses():
    browser = make_collection_browser()
    browser._client = Mock()
    browser._client.get_media_metadata = Mock(
        return_value={
            "id": "song:1",
            "itemType": "track",
            "mimeType": "audio/mpeg",
            "canPlay": False,
        }
    )
    item = browser.get_media_metadata("song:1")
    assert item.to_didl().get_uri().startswith("x-sonos-http:")
    with pytest.raises(MusicServiceException, match="not playable"):
        browser.device.add_to_queue(item)
    browser.device.avTransport.AddURIToQueue.assert_not_called()


@pytest.mark.parametrize("hydrate", [True, False])
def test_collection_shuffle_denial_precedes_queue_mutation(hydrate):
    browser = make_collection_browser()
    album = make_collection(browser)
    album.can_shuffle = False
    browser.get_extended_metadata.return_value = {"primary": album}
    with pytest.raises(MusicServiceException, match="shuffle"):
        browser.device.play_now(
            make_collection(browser, None) if hydrate else album, shuffle=True
        )
    browser.device.avTransport.AddURIToQueue.assert_not_called()
    browser.device.play_from_queue.assert_not_called()


def test_amazon_hls_track_matches_player_expanded_playlist():
    browser = make_browser(service_id=201)
    item_id = "catalog:track:asin:EXAMPLE"
    mime = "application/vnd.apple.mpegurl"
    uri = build_uri(browser, item_id, "track", mime)
    assert (
        uri == "x-sonosapi-hls-static:catalog%3atrack%3aasin%3aEXAMPLE"
        "?sid=201&flags=40&sn=3"
    )
    metadata = to_didl_string(
        media_didl(browser, item_id, "Example", "track", mime, uri)
    )
    assert 'id="10030028catalog%3atrack%3aasin%3aEXAMPLE"' in metadata
    assert 'protocolInfo="sonos.com-http:*:application/x-mpegURL:*"' in metadata
