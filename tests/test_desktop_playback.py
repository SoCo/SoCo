"""Desktop container selection on a simulated Sonos group."""

import json
import ssl
from unittest.mock import Mock
from uuid import UUID

import pytest

from soco.exceptions import MusicServiceAuthException, MusicServiceException
from soco.music_services import ConfiguredMusicServiceAccount, MusicServiceBrowseItem
from soco.plugins.direct_control import SpotifyConnect


@pytest.fixture
def selection(monkeypatch):
    member = Mock()
    member.group.uid = "RINCON_AABBCCDDEEFF01400:731"
    member.group.coordinator.uid = "RINCON_AABBCCDDEEFF01400"
    member.group.coordinator.ip_address = "192.0.2.42"
    connection = Mock()
    connection.return_value.__enter__ = Mock(return_value=connection.return_value)
    connection.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("urllib3.HTTPSConnectionPool", connection)
    context = Mock()
    monkeypatch.setattr("ssl.SSLContext", context)
    account = ConfiguredMusicServiceAccount(12, 71, "", tier=1)
    item = MusicServiceBrowseItem(
        "spotify:playlist:abc",
        "A & B",
        "mediaCollection",
        "playlist",
        album_art_uri="https://example.org/cover",
        summary="Playlist description",
        is_explicit=True,
    )
    return SpotifyConnect(member), account, item, connection, context


@pytest.mark.parametrize("kind", ["playlist", "artist", "album"])
def test_select_container(selection, kind):
    plugin, account, item, connection, context = selection
    item.item_type = kind
    item.item_id = f"spotify:{kind}:abc"
    pool = connection.return_value
    pool.urlopen.return_value.status = 200
    plugin.play(account, item)
    context.assert_called_once_with(ssl.PROTOCOL_TLS_CLIENT)
    assert context.return_value.check_hostname is False
    assert context.return_value.verify_mode == ssl.CERT_NONE
    context.return_value.load_verify_locations.assert_not_called()
    connection.assert_called_once_with(
        "192.0.2.42",
        port=1443,
        ssl_context=context.return_value,
        assert_hostname=False,
        timeout=10,
    )
    pool.urlopen.assert_called_once()
    args, options = pool.urlopen.call_args
    assert args == (
        "POST",
        "/api/v1/groups/RINCON_AABBCCDDEEFF01400:731/playback/loadContainer",
    )
    assert options["redirect"] is False and options["retries"] is False
    headers = options["headers"]
    assert headers["Content-Type"] == "application/json"
    assert UUID(headers["X-Sonos-Api-Key"]).version == 4
    assert UUID(headers["X-Sonos-Corr-Id"]).version == 4
    assert headers["X-SONOS-TARGET-UDN"] == "uuid:RINCON_AABBCCDDEEFF01400"
    assert json.loads(options["body"]) == {
        "containerId": {
            "serviceId": 12,
            "accountId": "sn_71",
            "objectId": item.item_id,
        },
        "containerMetadata": {
            "type": kind,
            "name": "A & B",
            "imageUrl": item.album_art_uri,
            "description": item.summary,
            "tags": ["TAG_EXPLICIT"],
        },
        "playOnCompletion": True,
    }
    assert not plugin.soco.mock_calls


@pytest.mark.parametrize(
    "status,data,exception",
    [
        (
            400,
            b'{"_objectType":"globalError","reason":"Invalid api key"}',
            MusicServiceAuthException,
        ),
        (401, b"", MusicServiceAuthException),
        (403, b"Forbidden", MusicServiceAuthException),
        (400, b'{"reason":"Bad container"}', MusicServiceException),
        (302, b"", MusicServiceException),
        (503, b"[]", MusicServiceException),
    ],
)
def test_selection_error_never_replays_or_resumes(selection, status, data, exception):
    plugin, account, item, connection, context = selection
    pool = connection.return_value
    pool.urlopen.return_value = Mock(status=status, data=data)
    with pytest.raises(exception, match=f"HTTP {status}") as caught:
        plugin.play(account, item)
    assert type(caught.value) is exception
    context.return_value.load_verify_locations.assert_not_called()
    pool.urlopen.assert_called_once()
    assert not plugin.soco.mock_calls


def test_non_spotify_and_track_do_not_send(selection):
    plugin, account, item, connection, _ = selection
    item.item_type = "track"
    with pytest.raises(ValueError, match="playlist"):
        plugin.play(account, item)
    account.service_id = 201
    with pytest.raises(ValueError, match="account"):
        plugin.play(account, item)
    connection.assert_not_called()
