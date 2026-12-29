"""Tests for the snapshot module."""

from unittest.mock import MagicMock, PropertyMock, call, patch

import pytest

from soco.data_structures import DidlMusicTrack, DidlResource, Queue, to_didl_string
from soco.exceptions import SoCoException, SoCoSlaveException, SoCoUPnPException
from soco.snapshot import Snapshot

QUEUE_URI = "x-rincon-queue:RINCON_000XXX1400#0"


def playing_local_queue(moco):
    """Point the mock device at its local queue, as returned by GetMediaInfo."""
    moco.avTransport.GetMediaInfo.return_value = {
        "CurrentURI": QUEUE_URI,
        "CurrentURIMetaData": "",
    }
    return patch.object(
        moco,
        "get_current_track_info",
        return_value={"playlist_position": "", "position": ""},
    )


def make_track(uri, protocol_info="http-get:*:audio/mpeg:*"):
    """Create a DidlMusicTrack with a resource URI, as returned by get_queue."""
    resource = DidlResource(uri=uri, protocol_info=protocol_info)
    return DidlMusicTrack(
        title="Test Track",
        parent_id="Q:0",
        item_id="Q:0/1",
        resources=[resource],
    )


def test_restore_queue_batches(moco):
    """Keep order and metadata across the 16-item request boundary."""
    tracks = [make_track(f"http://example.org/{i}.mp3") for i in range(17)]
    tracks[0].title = "Title & Artist"
    tracks[-1] = make_track("x-file-cifs://nas/music/end.mp3")
    snap = Snapshot(moco, snapshot_queue=True)
    snap.queue = [tracks]
    snap._restore_queue()
    transport = moco.avTransport
    transport.RemoveAllTracksFromQueue.assert_called_once()
    calls = transport.AddMultipleURIsToQueue.call_args_list
    assert len(calls) == 2
    for request, batch in zip(calls, [tracks[:16], tracks[16:]]):
        args = dict(request[0][0])
        assert args["NumberOfURIs"] == len(batch)
        assert args["EnqueuedURIs"] == " ".join(t.get_uri() for t in batch)
        assert args["EnqueuedURIsMetaData"] == " ".join(
            to_didl_string(t) for t in batch
        )
    transport.AddURIToQueue.assert_not_called()


def test_restore_queue_pages(moco):
    snap = Snapshot(moco, snapshot_queue=True)
    pages = [
        [make_track("http://example.org/one.mp3")],
        [make_track("http://example.org/two.mp3")],
    ]
    snap.queue = pages
    moco.add_multiple_to_queue = MagicMock()
    snap._restore_queue()
    assert moco.add_multiple_to_queue.call_args_list == [call(page) for page in pages]


@pytest.mark.parametrize("saved", [True, False])
def test_restore_empty_queue(moco, saved):
    """An empty saved queue clears the queue. An unsaved one is left alone."""
    snap = Snapshot(moco, snapshot_queue=saved)
    snap._restore_queue()
    assert moco.avTransport.RemoveAllTracksFromQueue.call_count == int(saved)
    moco.avTransport.AddMultipleURIsToQueue.assert_not_called()


def test_restore_queue_metadata(moco):
    track = make_track("x-sonos-http:librarytrack%3ai.abc.mp4?sid=204&sn=2")
    track.tags = "5"
    snap = Snapshot(moco, snapshot_queue=True)
    snap.queue = [[track]]
    snap._restore_queue()
    args = dict(moco.avTransport.AddMultipleURIsToQueue.call_args[0][0])
    assert args["EnqueuedURIs"] == track.get_uri()
    assert ":ATest%20Track,,,0000000000,5" in args["EnqueuedURIsMetaData"]
    assert track.item_id == "Q:0/1"


def test_unchanged_queue(moco):
    moco.contentDirectory.Browse.return_value = {
        "Result": (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
            '<container childCount="1"/></DIDL-Lite>'
        ),
        "UpdateID": "7",
    }
    snap = Snapshot(moco, snapshot_queue=True)
    with patch.object(
        moco, "get_queue", return_value=Queue([make_track("a")], 1, 1, 7)
    ):
        snap._save_queue()
        snap._restore_queue()
    moco.avTransport.RemoveAllTracksFromQueue.assert_not_called()
    moco.avTransport.AddMultipleURIsToQueue.assert_not_called()


def test_queue_paging():
    device = MagicMock()
    snap = Snapshot(device, snapshot_queue=True)
    page = Queue([make_track("a")], 1, 2, 41)
    device.get_queue.side_effect = [page, Queue([make_track("b")], 1, 2, 42)]
    with pytest.raises(SoCoException, match="changed"):
        snap._save_queue()
    device.get_queue.assert_called_with(1, 400)


@pytest.mark.parametrize("fail", [True, False])
def test_restore_shuffled_queue(fail):
    """Select the track in saved order and restore shuffle even if the seek fails."""
    device = MagicMock()
    mode = PropertyMock()
    type(device).play_mode = mode
    device.shuffle = True
    device.get_current_transport_info.return_value = None
    snap = Snapshot(device, snapshot_queue=True)
    snap.is_playing_queue = True
    snap.play_mode = "SHUFFLE_NOREPEAT"
    snap.playlist_position = 2
    snap.queue = [
        [make_track("http://example.org/a"), make_track("http://example.org/b")]
    ]
    events = MagicMock()
    events.attach_mock(mode, "mode")
    events.attach_mock(device.add_multiple_to_queue, "add")
    events.attach_mock(device.play_from_queue, "select")
    if fail:
        device.play_from_queue.side_effect = RuntimeError
        with pytest.raises(RuntimeError):
            snap._restore_coordinator()
    else:
        snap._restore_coordinator()
    assert events.mock_calls == [
        call.mode("NORMAL"),
        call.add(snap.queue[0]),
        call.select(1, False),
        call.mode("SHUFFLE_NOREPEAT"),
    ]


def test_restore_empty_uri_clears_selected_resource():
    """Restoring an empty source clears a resource selected by a test."""
    device = MagicMock()
    device.get_current_transport_info.return_value = {
        "current_transport_state": "STOPPED"
    }

    snap = Snapshot(device)
    snap.is_coordinator = True
    snap.media_uri = ""
    snap.media_metadata = ""

    snap._restore_coordinator()

    device.play_uri.assert_called_once_with("", "", start=False)


def test_snapshot_skips_cross_fade_when_not_coordinator(moco):
    """cross_fade must not be read on a non-coordinator (#621)."""
    with playing_local_queue(moco):
        with patch.object(
            type(moco), "is_coordinator", new_callable=PropertyMock, return_value=False
        ):
            snap = Snapshot(moco)
            assert snap.snapshot() is False
    assert snap.cross_fade is None


def test_snapshot_saves_cross_fade_when_coordinator(moco):
    """cross_fade is saved when the device is a coordinator."""
    with playing_local_queue(moco):
        with patch.object(
            type(moco), "is_coordinator", new_callable=PropertyMock, return_value=True
        ):
            with patch.object(
                type(moco), "cross_fade", new_callable=PropertyMock, return_value=False
            ) as cross_fade:
                snap = Snapshot(moco)
                assert snap.snapshot() is True
    cross_fade.assert_called_once()
    assert snap.cross_fade is False


def test_snapshot_skips_cross_fade_when_coordinator_status_changes(moco):
    """cross_fade is skipped if the device stops being coordinator mid-snapshot."""
    with playing_local_queue(moco):
        with patch.object(
            type(moco), "is_coordinator", new_callable=PropertyMock, return_value=True
        ):
            with patch.object(
                type(moco),
                "cross_fade",
                new_callable=PropertyMock,
                side_effect=SoCoSlaveException,
            ):
                snap = Snapshot(moco)
                assert snap.snapshot() is True
    assert snap.cross_fade is None


def restore_queue_position(moco, cross_fade):
    """Run the coordinator restore for a snapshot taken while playing the queue.

    Returns the mock for the cross_fade property.
    """
    snap = Snapshot(moco)
    snap.is_playing_queue = True
    snap.playlist_position = 1
    snap.track_position = ""
    snap.play_mode = "NORMAL"
    snap.cross_fade = cross_fade
    with patch.object(moco, "get_current_transport_info", return_value=None):
        with patch.object(moco, "play_from_queue"):
            with patch.object(type(moco), "play_mode", new_callable=PropertyMock):
                with patch.object(
                    type(moco), "cross_fade", new_callable=PropertyMock
                ) as cross_fade_mock:
                    snap._restore_coordinator()
    return cross_fade_mock


def test_restore_skips_cross_fade_when_not_saved(moco):
    """cross_fade is not restored if it could not be read during the snapshot."""
    cross_fade_mock = restore_queue_position(moco, cross_fade=None)
    cross_fade_mock.assert_not_called()


def test_restore_sets_cross_fade_when_saved(moco):
    """cross_fade is restored when it was saved during the snapshot."""
    cross_fade_mock = restore_queue_position(moco, cross_fade=True)
    cross_fade_mock.assert_called_once_with(True)


def upnp_error(code):
    """Create a SoCoUPnPException with the given UPnP error code."""
    return SoCoUPnPException("UPnP Error %s" % code, code, "<error/>")


def restore_while_playing(moco, pause_error=None, stop_error=None):
    """Run the coordinator restore with the speaker reporting PLAYING.

    The snapshot holds nothing to reinstate, so only the initial pause (or
    stop) is exercised.
    """
    snap = Snapshot(moco)
    snap.media_uri = ""
    with patch.object(
        moco,
        "get_current_transport_info",
        return_value={"current_transport_state": "PLAYING"},
    ):
        with patch.object(moco, "pause", side_effect=pause_error) as pause:
            with patch.object(moco, "stop", side_effect=stop_error) as stop:
                snap._restore_coordinator()
    return pause, stop


def test_restore_pauses_when_playing(moco):
    """A playing speaker is paused, not stopped, before restoring."""
    pause, stop = restore_while_playing(moco)
    pause.assert_called_once_with()
    stop.assert_not_called()


def test_restore_stops_when_pause_not_available(moco):
    """UPnP error 701 from pause() falls back to stop() (#584)."""
    pause, stop = restore_while_playing(moco, pause_error=upnp_error("701"))
    pause.assert_called_once_with()
    stop.assert_called_once_with()


def test_restore_ignores_701_from_stop_after_pause(moco):
    """If stop() is not available either, the restore carries on."""
    _, stop = restore_while_playing(
        moco, pause_error=upnp_error("701"), stop_error=upnp_error("701")
    )
    stop.assert_called_once_with()


@pytest.mark.parametrize(
    "pause_error, stop_error",
    [(upnp_error("501"), None), (upnp_error("701"), upnp_error("501"))],
)
def test_restore_raises_other_upnp_errors(moco, pause_error, stop_error):
    """UPnP errors other than 701 are still raised."""
    with pytest.raises(SoCoUPnPException) as excinfo:
        restore_while_playing(moco, pause_error=pause_error, stop_error=stop_error)
    assert excinfo.value.error_code == "501"


VLI_URI = "x-sonos-vli:RINCON_000XXX1400:2,spotify:abcdef"
CLOUD_QUEUE_URI = "x-rincon-queue:RINCON_000XXX1400#6"
ALERT_URI = "x-rincon-mp3radio://example.com/alert.mp3"


def snapshot_playing(moco, uri):
    """Snapshot a playing coordinator whose current source is ``uri``."""
    moco.avTransport.GetMediaInfo.return_value = {
        "CurrentURI": uri,
        "CurrentURIMetaData": "<meta/>",
    }
    with patch.object(
        moco,
        "get_current_transport_info",
        return_value={"current_transport_state": "PLAYING"},
    ):
        snap = Snapshot(moco)
        snap.snapshot()
    return snap


def restore_with_current_uri(moco, snap, uri):
    """Restore ``snap`` with the speaker's current source set to ``uri``.

    Returns the mocks for play, play_uri and stop.
    """
    moco.avTransport.GetMediaInfo.return_value = {
        "CurrentURI": uri,
        "CurrentURIMetaData": "",
    }
    with patch.object(
        moco,
        "get_current_transport_info",
        return_value={"current_transport_state": "STOPPED"},
    ), patch.object(moco, "play") as play, patch.object(
        moco, "play_uri"
    ) as play_uri, patch.object(
        moco, "stop"
    ) as stop:
        snap.restore()
    return play, play_uri, stop


def test_snapshot_flags_external_source(moco):
    """An x-sonos-vli source (e.g. Spotify Connect) is flagged as external."""
    snap = snapshot_playing(moco, VLI_URI)
    assert snap.is_playing_external_source
    assert not snap.is_playing_cloud_queue
    assert not snap.is_playing_queue


@pytest.mark.parametrize("uri", [VLI_URI, CLOUD_QUEUE_URI])
def test_restore_unrestorable_source_replaced(moco, uri):
    """If an alert replaced a source that can't be reinstated, restoring
    neither passes its URI to play_uri (UPnP error 402, #761) nor plays
    again, which would repeat the alert."""
    snap = snapshot_playing(moco, uri)
    play, play_uri, _ = restore_with_current_uri(moco, snap, ALERT_URI)
    play_uri.assert_not_called()
    play.assert_not_called()


@pytest.mark.parametrize("uri", [VLI_URI, CLOUD_QUEUE_URI])
def test_restore_unrestorable_source_still_selected(moco, uri):
    """If a source that can't be reinstated is still selected, it is
    resumed."""
    snap = snapshot_playing(moco, uri)
    play, play_uri, _ = restore_with_current_uri(moco, snap, uri)
    play_uri.assert_not_called()
    play.assert_called_once_with()


def test_restore_stream_still_reinstated_and_played(moco):
    """An ordinary stream is still reinstated with play_uri and played."""
    snap = snapshot_playing(moco, "x-rincon-mp3radio://example.com/radio.mp3")
    play, play_uri, _ = restore_with_current_uri(moco, snap, ALERT_URI)
    play_uri.assert_called_once_with(
        "x-rincon-mp3radio://example.com/radio.mp3", "<meta/>", start=False
    )
    play.assert_called_once_with()
