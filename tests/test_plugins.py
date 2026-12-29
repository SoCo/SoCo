"""Tests for the bundled SoCo plugins."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from soco.plugins import wimp
from soco.plugins.plex import PlexPlugin


@pytest.mark.parametrize(
    "position, as_next, positions, order",
    [
        (0, False, [0, 0], [1, 2]),
        (0, True, [0, 5], [2, 1]),
        (5, False, [5, 5], [2, 1]),
    ],
)
def test_plex_list_forwards_queue_options(position, as_next, positions, order):
    speaker = Mock()
    enqueue = speaker.avTransport.AddURIToQueue
    enqueue.side_effect = [
        {"FirstTrackNumberEnqueued": "5"},
        {"FirstTrackNumberEnqueued": "5" if position or as_next else "6"},
    ]
    plugin = PlexPlugin(speaker)
    plugin._service_info = {"ServiceID": "212", "ServiceType": "54279"}
    playlists = [
        SimpleNamespace(
            _server=SimpleNamespace(machineIdentifier="server"),
            TYPE="playlist",
            title=f"Playlist {i}",
            ratingKey=str(i),
            isAudio=True,
        )
        for i in (1, 2)
    ]
    assert plugin.add_to_queue(playlists, position, as_next, timeout=4) == 5
    assert enqueue.call_count == 2
    for i, call in enumerate(enqueue.call_args_list):
        fields = dict(call.args[0])
        assert fields["DesiredFirstTrackNumberEnqueued"] == positions[i]
        assert fields["EnqueueAsNext"] == int(as_next)
        assert f"Playlist {order[i]}" in fields["EnqueuedURIMetaData"]
        assert call.kwargs == {"timeout": 4}


def test_wimp_deprecation():
    speaker = Mock()
    speaker.get_speaker_info.return_value = {"serial_number": "123"}
    with patch.object(wimp, "MusicServices") as services:
        services.return_value.GetSessionId.return_value = {"SessionId": "test"}
        with pytest.warns(UserWarning, match="WiMP plugin is deprecated"):
            plugin = wimp.Wimp(speaker, "example")
    assert plugin.username == "example"
