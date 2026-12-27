"""Direct-control catalog, link and LastChange behavior without external apps."""

from types import SimpleNamespace
from unittest.mock import Mock, call
from xml.sax.saxutils import escape

import pytest
import requests

from soco.events_base import Event, parse_event_xml
from soco.exceptions import MusicServiceException
from soco.plugins.direct_control import (
    DirectControl,
    DirectControlApp,
    direct_control_app,
    get_application,
)


@pytest.fixture
def control():
    coordinator = Mock()
    coordinator.get_speaker_info.return_value = {"mac_address": "00-11-22-33-44-55"}
    group = SimpleNamespace(coordinator=coordinator, uid="RINCON_TEST:123")
    return DirectControl(SimpleNamespace(group=group))


@pytest.fixture
def catalog(monkeypatch):
    get_application.cache_clear()
    get = Mock()
    monkeypatch.setattr(requests, "get", get)
    yield get
    get_application.cache_clear()


def event(**fields):
    body = "".join(f'<r:{key} val="{escape(value)}"/>' for key, value in fields.items())
    change = (
        '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/" '
        'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/">'
        f'<InstanceID val="0">{body}</InstanceID></Event>'
    )
    xml = (
        '<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
        f"<e:property><LastChange>{escape(change)}</LastChange></e:property>"
        "</e:propertyset>"
    )
    return Event(
        "sid", "0", SimpleNamespace(service_type="AVTransport"), 0, parse_event_xml(xml)
    )


def test_partial_events_and_disconnect(control, catalog):
    assert control.update(
        event(
            DirectControlClientID="spotify.connect.adapter",
            DirectControlAccountID="sn_23",
            DirectControlIsSuspended="0",
            CurrentTrackURI="x-sonos-spotify:spotify:track:1?sid=12&sn=10",
        )
    )
    assert control.serial_number == 23
    assert control.display_name == "Spotify"
    assert control.suspended is False
    assert not control.update(event(DirectControlIsSuspended="1"))
    assert control.suspended is True and control.account_id == "sn_23"
    assert not control.update(event(DirectControlAccountID=""))
    assert control.serial_number == 10
    assert control.update(event(DirectControlClientID="com.pandora.dc"))
    assert control.display_name == "Pandora"
    assert control.serial_number is None and control.suspended is None
    assert control.update(event(DirectControlClientID="", DirectControlIsSuspended="0"))
    assert control.client_id == control.account_id == control.display_name == ""
    assert control.suspended is None
    catalog.assert_not_called()


@pytest.mark.parametrize(
    "name,expected",
    [
        ("alexa.bridge", "Amazon Alexa"),
        ("com.audible.mobile.sonos", "Audible"),
        ("com.sonos.airplay", "AirPlay"),
        ("com.sonos.bluetooth", "Bluetooth"),
        ("custom.app", "custom.app"),
    ],
)
def test_session_names(control, name, expected):
    control.update(
        event(
            DirectControlClientID=name,
            DirectControlAccountID="sn_0",
            CurrentTrackURI="https://example.org/?sn=3",
        )
    )
    assert control.display_name == expected
    assert control.serial_number is None


def test_catalog_cache_and_airplay_alias(catalog):
    catalog.return_value.json.return_value = {
        "name": " AirPlay ",
        "logoURL": " https://example.org/logo ",
    }
    app = get_application("com.sonos.airplay")
    assert app.name == "AirPlay" and app.logo_url == "https://example.org/logo"
    assert app.client_id == "com.sonos.airplay"
    assert get_application("com.sonos.airplay") is app
    catalog.assert_called_once_with(
        "https://dcapps.ws.sonos.com/v1/applications/com.sonos.dcv2.airplay.json",
        timeout=10,
    )


def test_catalog_failure_is_not_cached(catalog):
    catalog.return_value.raise_for_status.side_effect = [
        requests.HTTPError(),
        None,
        None,
    ]
    catalog.return_value.json.side_effect = [{"name": "  "}, {"name": "Provider"}]
    with pytest.raises(requests.HTTPError):
        get_application("test")
    with pytest.raises(MusicServiceException):
        get_application("test")
    assert get_application("test").name == "Provider"


@pytest.mark.parametrize("service,scheme", [(236, "pandora"), (239, "audible")])
def test_mobile_only_apps(control, service, scheme):
    links = {"activate": scheme + "://", "store": "market://details?id=example"}
    data = {"name": scheme, "links": {"android": links}}
    client = direct_control_app(service)
    app = DirectControlApp.from_catalog(client, data)
    opener = Mock()
    assert not app.launch(opener)
    assert not control.handoff(app, opener)
    opener.assert_not_called()
    mobile = DirectControlApp.from_catalog(client, data, "android")
    opener.side_effect = [False, True]
    assert mobile.launch(opener)
    assert opener.call_args_list == [call(links["activate"]), call(links["store"])]
    assert control.handoff_url(mobile) == scheme + "://?DeviceId=RINCON_TEST:123"
    control.soco.group.coordinator.get_speaker_info.assert_not_called()


def test_desktop_link_precedence_and_search(control):
    data = {
        "name": "Music",
        "links": {
            "activate": "old:",
            "otherStore": "old-store:",
            "default": {
                "activate": "music://?a=1",
                "search": "music:find:",
                "store": "store://",
            },
        },
    }
    app = DirectControlApp.from_catalog("music", data)
    assert control.handoff_url(app) == "music://?a=1&DeviceId=RINCON_TEST:123"
    opener = Mock(side_effect=[False, True])
    assert control.handoff(app, opener, query="A & é~/")
    assert opener.call_args_list == [
        call("music:find:A%20%26%20%c3%a9%7e%2f?DeviceId=RINCON_TEST:123"),
        call("store://"),
    ]
    assert (
        DirectControlApp.from_catalog(
            "music", {"name": "Music", "links": {"otherStore": "link:"}}
        ).store
        == "link:"
    )


def test_spotify_handoff_is_distinct_from_plain_launch(control):
    app = DirectControlApp.from_catalog(
        direct_control_app(12),
        {"name": "Spotify", "links": {"activate": "spotify://", "appStore": "unused:"}},
    )
    opener = Mock(return_value=True)
    assert not app.launch(opener)
    assert control.handoff_url(app, query="title") is None
    assert control.handoff(app, opener)
    opener.assert_called_once_with(
        "spotify://?DeviceId=6e8902a19ca2537acb345680256ad1613a07e33a"
    )
    control.soco.group.coordinator.play_uri.assert_not_called()
