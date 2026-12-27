"""Desktop service policies and provider plugins, with no live accounts."""

from unittest.mock import Mock, call

import pytest

from soco.music_services import (
    AccountTier,
    ConfiguredMusicServiceAccount,
    MusicServiceBrowseItem,
    ServiceDescriptor,
)
from soco.plugins.direct_control import SpotifyConnect, direct_control_app
from soco.plugins.lastfm import LastFM


@pytest.mark.parametrize(
    "number,label,code",
    [
        (0, "unknown", ""),
        (1, "free", "fr"),
        (2, "paidLimited", "pl"),
        (3, "paidPremium", "pp"),
        (255, "none", "none"),
    ],
)
def test_tier_forms(number, label, code):
    for value in (number, str(number), label, code):
        account = ConfiguredMusicServiceAccount(201, 1, "", tier=value)
        assert account.tier is AccountTier(number)
        assert account.tier.label == label
        assert account.tier.code == code


@pytest.mark.parametrize("value", [None, "unrecognized", 4])
def test_unrecognized_tier(value):
    assert AccountTier.parse(value) is AccountTier.UNKNOWN


@pytest.mark.parametrize("sid", [9, 12])
def test_spotify_playback(sid):
    account = ConfiguredMusicServiceAccount(sid, 1, "", tier="paidPremium")
    item = MusicServiceBrowseItem(
        "test", "Test", "mediaCollection", "playlist", can_enumerate=True
    )
    assert direct_control_app(sid) == "spotify.connect.adapter"
    assert not SpotifyConnect.handles(account, item)
    item.can_enumerate = None
    assert not SpotifyConnect.handles(account, item)
    item.can_enumerate = False
    assert SpotifyConnect.handles(account, item)
    item.can_enumerate = True
    account.tier = AccountTier.FREE
    assert SpotifyConnect.handles(account, item)


@pytest.mark.parametrize(
    "sid,app",
    [
        (239, "com.audible.mobile.sonos"),
        (236, "com.pandora.dc"),
        (201, None),
        (303, None),
    ],
)
def test_adapter_registration_is_independent_of_spotify(sid, app):
    account = ConfiguredMusicServiceAccount(sid, 1, "", tier=1)
    assert direct_control_app(sid) == app
    assert not SpotifyConnect.handles(
        account, MusicServiceBrowseItem("id", "", "mediaCollection", "playlist")
    )


@pytest.mark.parametrize(
    "sid,custom",
    [(239, False), (240, True), (253, True), (254, False), (255, True), (256, False)],
)
def test_custom_service(sid, custom):
    descriptor = ServiceDescriptor.__new__(ServiceDescriptor)
    descriptor.service_id = str(sid)
    assert descriptor.is_custom is custom


def test_resume_spotify_connect(moco, monkeypatch):
    monkeypatch.setattr(moco, "_uid", "RINCON_EXAMPLE")
    moco.avTransport.reset_mock()
    SpotifyConnect(moco).resume()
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
    "account_type,md,enabled,expected",
    [(11, "2", True, "3"), (12, "3", False, "2"), (139, "a", True, "b")],
)
def test_lastfm_edit(account_type, md, enabled, expected):
    player = Mock()
    LastFM(player).set_scrobbling(account_type, "name", enabled, account_md=md)
    assert player.mock_calls == [
        call.systemProperties.EditAccountMd(
            [
                ("AccountType", account_type),
                ("AccountID", "name"),
                ("NewAccountMd", expected),
            ]
        )
    ]


def test_lastfm_refuses_smapi_account():
    player = Mock()
    with pytest.raises(ValueError):
        LastFM(player).set_scrobbling(3079, "name", True, account_md="0")
    assert not player.mock_calls
