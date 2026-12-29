"""Spotify Connect playback against a simulated Sonos group."""

from unittest.mock import Mock, call

import pytest

from soco.exceptions import MusicServiceAuthException, MusicServiceException
from soco.plugins.spotify_connect import (
    DIRECT_CONTROL_API_KEY,
    SpotifyConnect,
)


@pytest.fixture
def selection(monkeypatch):
    member = Mock()
    member.group.uid = "RINCON_AABBCCDDEEFF01400:731"
    member.group.coordinator.uid = "RINCON_AABBCCDDEEFF01400"
    member.group.coordinator.ip_address = "192.0.2.42"
    member.group.coordinator.musicServices.ListAvailableServices.return_value = {
        "AvailableServiceTypeList": "519,3079"
    }
    response = Mock(status_code=200)
    post = Mock(return_value=response)
    monkeypatch.setattr("soco.plugins.spotify_connect.requests.post", post)
    return SpotifyConnect(member), post, response


@pytest.mark.parametrize("kind", ["playlist", "artist", "album"])
def test_select_container(selection, kind):
    plugin, post, _ = selection
    plugin.play(f"spotify:{kind}:abc", account_serial=71)
    post.assert_called_once()
    args, options = post.call_args
    assert args == (
        "https://192.0.2.42:1443"
        "/api/v1/groups/RINCON_AABBCCDDEEFF01400:731/playback/loadContainer",
    )
    assert options["timeout"] == 10
    assert options["verify"] is False
    assert options["allow_redirects"] is False
    assert options["headers"] == {
        "X-Sonos-Api-Key": DIRECT_CONTROL_API_KEY,
    }
    assert DIRECT_CONTROL_API_KEY == "SOCO-DIRECTPLAY"
    assert options["json"] == {
        "containerId": {
            "objectId": f"spotify:{kind}:abc",
            "serviceId": 12,
            "accountId": "sn_71",
        },
        "containerMetadata": {
            "type": kind,
            "name": "Spotify",
            "imageUrl": "",
            "tags": [],
        },
        "playOnCompletion": True,
    }
    plugin.soco.group.coordinator.avTransport.Play.assert_not_called()


def test_custom_timeout_is_forwarded(selection):
    plugin, post, _ = selection
    plugin.play("spotify:playlist:abc", account_serial=71, timeout=5)
    assert post.call_args.kwargs["timeout"] == 5


def test_default_account(selection):
    plugin, post, _ = selection
    plugin.play("spotify:playlist:abc")
    assert post.call_args.kwargs["json"]["containerId"]["accountId"] == "sn_0"


@pytest.mark.parametrize(
    "status,error,exception,message",
    [
        (
            400,
            {"reason": "Invalid api key"},
            MusicServiceAuthException,
            "The controller is not authorized",
        ),
        (
            400,
            {"errorCode": "ERROR_API_KEY_VALIDATION_FAILED"},
            MusicServiceAuthException,
            "The controller is not authorized",
        ),
        (401, {}, MusicServiceAuthException, "The controller is not authorized"),
        (403, None, MusicServiceAuthException, "The controller is not authorized"),
        (400, {"reason": "Bad container"}, MusicServiceException, "Bad container"),
        (302, None, MusicServiceException, "Failed to load Spotify container: 302"),
        (503, [], MusicServiceException, "Failed to load Spotify container: 503"),
    ],
)
def test_selection_error_never_replays_or_resumes(
    selection, status, error, exception, message
):
    plugin, post, response = selection
    response.status_code = status
    if error is None:
        response.json.side_effect = ValueError
    else:
        response.json.return_value = error
    with pytest.raises(exception, match=message) as caught:
        plugin.play("spotify:playlist:abc", account_serial=71)
    assert type(caught.value) is exception
    post.assert_called_once()
    plugin.soco.group.coordinator.avTransport.Play.assert_not_called()


def test_resume_spotify_connect(moco, monkeypatch):
    monkeypatch.setattr(moco, "_uid", "RINCON_EXAMPLE")
    moco.avTransport.reset_mock()
    member = Mock()
    member.group.coordinator = moco
    SpotifyConnect(member).resume()
    assert moco.avTransport.method_calls == [
        call.SetAVTransportURI(
            [
                ("InstanceID", 0),
                ("CurrentURI", f"x-sonos-vli:{moco.uid}:2,spotify:soco"),
                ("CurrentURIMetaData", ""),
            ]
        ),
        call.Play([("InstanceID", 0), ("Speed", 1)]),
    ]


@pytest.mark.parametrize(
    "kind", ["album", "show", "episode", "playlist", "artist", "audiobook"]
)
def test_spotify_link(selection, kind):
    plugin, post, _ = selection
    plugin.play(
        f"https://open.spotify.com/intl-de/{kind}/abc?si=xyz#ref", account_serial=71
    )
    body = post.call_args.kwargs["json"]
    assert body["containerId"]["objectId"] == f"spotify:{kind}:abc"
    assert body["containerMetadata"]["type"] == kind


@pytest.mark.parametrize(
    "track", ["spotify:track:abc", "https://open.spotify.com/track/abc?si=xyz"]
)
def test_track_uses_generic_container(selection, track):
    plugin, post, _ = selection
    plugin.play(track)
    post.assert_called_once()
    assert post.call_args.args[0].endswith("/playback/loadContainer")
    body = post.call_args.kwargs["json"]
    assert body["containerId"]["objectId"] == "spotify:track:abc"
    assert body["containerMetadata"]["type"] == "container"
    plugin.soco.group.coordinator.avTransport.AddURIToQueue.assert_not_called()


def test_service_selection(selection):
    plugin, post, _ = selection
    services = plugin.soco.group.coordinator.musicServices.ListAvailableServices
    services.return_value = {"AvailableServiceTypeList": "2311,519"}
    plugin.play("spotify:track:abc", account_serial=71)
    assert post.call_args.kwargs["json"]["containerId"]["serviceId"] == 9
    services.return_value = {"AvailableServiceTypeList": "2311,3079"}
    with pytest.raises(ValueError, match="service_id"):
        plugin.play("spotify:track:abc", account_serial=71)
    post.assert_called_once()
    services.reset_mock()
    plugin.play("spotify:track:abc", account_serial=71, service_id=12)
    services.assert_not_called()
    assert post.call_args.kwargs["json"]["containerId"]["serviceId"] == 12


def test_unavailable(selection):
    plugin, post, _ = selection
    plugin.soco.group.coordinator.musicServices.ListAvailableServices.return_value = {
        "AvailableServiceTypeList": "519"
    }
    with pytest.raises(MusicServiceException, match="unavailable"):
        plugin.play("spotify:track:abc", account_serial=71)
    post.assert_not_called()


def test_invalid_link(selection):
    plugin, post, _ = selection
    with pytest.raises(ValueError, match="Spotify"):
        plugin.play("https://open.spotify.com/search/abc", account_serial=71)
    post.assert_not_called()
