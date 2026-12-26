"""Plex items use the same queue commands as other providers."""

from types import SimpleNamespace

import pytest

from soco.plugins.plex import PlexPlugin


@pytest.mark.parametrize("as_next", [False, True])
def test_plex_list_insert(moco, as_next, monkeypatch):
    plugin = PlexPlugin(moco)
    plugin._service_info = {"Id": "212", "ServiceType": "54279"}
    monkeypatch.setattr(moco, "get_current_media_info", lambda: {"uri": "radio"})
    items = [
        SimpleNamespace(
            _server=SimpleNamespace(machineIdentifier="server"),
            ratingKey=str(i),
            title=f"Music & {i}",
            TYPE="playlist",
            isAudio=True,
        )
        for i in range(2)
    ]
    enqueue = moco.avTransport.AddURIToQueue
    enqueue.return_value = {"FirstTrackNumberEnqueued": "1"}
    assert plugin.add_to_queue(items, as_next=as_next, timeout=4) == 1
    assert enqueue.call_count == 2
    for i, call in enumerate(enqueue.call_args_list):
        fields = dict(call.args[0])
        assert fields["DesiredFirstTrackNumberEnqueued"] == int(as_next)
        assert fields["EnqueueAsNext"] == int(as_next)
        assert fields["EnqueuedURI"].startswith("x-rincon-cpcontainer:")
        assert f"Music &amp; {1 - i if as_next else i}" in fields["EnqueuedURIMetaData"]
        assert call.kwargs == {"timeout": 4}
