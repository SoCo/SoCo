"""Tests for the events_base module."""

import copy
import logging
import socket
from unittest import mock
from urllib.error import URLError
from xml.sax.saxutils import escape, quoteattr

import pytest
import requests

from soco import config
from soco.data_structures import DidlAudioBroadcast, DidlAudioLineIn
from soco.events import (
    STOP_LISTENING_TIMEOUT,
    EventListener,
    EventNotifyHandler,
    Subscription,
)
from soco.events_base import (
    Event,
    get_listen_ip,
    parse_event_xml,
    redact_event_content,
)
from soco.exceptions import DIDLMetadataError, SoCoFault
from soco.services import ZoneGroupTopology

from conftest import DataLoader

DATA_LOADER = DataLoader("data_structures_entry_integration")


DUMMY_EVENT = """
<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">
    <e:property>
        <ZoneGroupState>&lt;ZoneGroups&gt;&lt;
            ZoneGroup Coordinator="RINCON_000XXX01400"
            ID="RINCON_000XXX1400:56"&gt;&lt;
            ZoneGroupMember UUID="RINCON_000XXX400"
            Location="http://XXX" ZoneName="Living Room"
            Icon="x-rincon-roomicon:living" Configuration="1"
            SoftwareVersion="XXXX"
            MinCompatibleVersion="XXXX"
            LegacyCompatibleVersion="XXXX" BootSeq="48"/&gt;&lt;
            /ZoneGroup&gt;&lt;ZoneGroup Coordinator="RINCON_000XXXX01400"
            ID="RINCON_000XXXX1400:0"&gt;&lt;
            ZoneGroupMember UUID="RINCON_000XXXX1400"
            Location="http://192.168.1.100:1400/xml/device_description.xml"
            ZoneName="BRIDGE" Icon="x-rincon-roomicon:zoneextender"
            Configuration="1" Invisible="1" IsZoneBridge="1"
            SoftwareVersion="XXXX" MinCompatibleVersion="XXXX"
            LegacyCompatibleVersion="XXXX" BootSeq="37"/&gt;&lt;
            /ZoneGroup&gt;&lt;ZoneGroup Coordinator="RINCON_000XXXX1400"
            ID="RINCON_000XXXX1400:57"&gt;&lt;
            ZoneGroupMember UUID="RINCON_000XXXX01400"
            Location="http://192.168.1.102:1400/xml/device_description.xml"
            ZoneName="Kitchen" Icon="x-rincon-roomicon:kitchen"
            Configuration="1" SoftwareVersion="XXXX"
            MinCompatibleVersion="XXXX" LegacyCompatibleVersion="XXXX"
            BootSeq="56"/&gt;&lt;/ZoneGroup&gt;&lt;/ZoneGroups&gt;
         </ZoneGroupState>
    </e:property>
    <e:property>
        <ThirdPartyMediaServersX>...s+3N9Lby8yoJD/QOC4W</ThirdPartyMediaServersX>
    </e:property>
    <e:property>
        <AvailableSoftwareUpdate>&lt;UpdateItem
            xmlns="urn:schemas-rinconnetworks-com:update-1-0"
            Type="Software" Version="XXXX"
            UpdateURL="http://update-firmware.sonos.com/XXXX"
            DownloadSize="0"
            ManifestURL="http://update-firmware.sonos.com/XX"/&gt;
         </AvailableSoftwareUpdate>
    </e:property>
    <e:property>
        <AlarmRunSequence>RINCON_000EXXXXXX0:56:0</AlarmRunSequence>
    </e:property>
    <e:property>
        <ZoneGroupName>Kitchen</ZoneGroupName>
    </e:property>
    <e:property>
        <ZoneGroupID>RINCON_000XXXX01400:57</ZoneGroupID>
    </e:property>
    <e:property>
        <ZonePlayerUUIDsInGroup>RINCON_000XXX1400</ZonePlayerUUIDsInGroup>
    </e:property>
</e:propertyset>
"""


def test_event_object():
    # Basic initialisation
    dummy_event = Event("123", "456", "dummy", 123456.7, {"zone": "kitchen"})
    assert dummy_event.sid == "123"
    assert dummy_event.seq == "456"
    assert dummy_event.timestamp == 123456.7
    assert dummy_event.service == "dummy"
    assert dummy_event.variables == {"zone": "kitchen"}
    # attribute access
    assert dummy_event.zone == "kitchen"
    # Should not access non-existent attributes
    with pytest.raises(AttributeError):
        _ = dummy_event.non_existent
    # Should be read only
    with pytest.raises(TypeError):
        dummy_event.new_var = 4
    with pytest.raises(TypeError):
        dummy_event.sid = 4


def test_event_copy():
    event = Event("123", "456", "dummy", 123456.7, {"zone": "kitchen"})
    duplicate = copy.copy(event)
    assert (duplicate.sid, duplicate.seq) == ("123", "456")
    assert duplicate.variables == {"zone": "kitchen"}


def test_event_parsing():
    event_dict = parse_event_xml(DUMMY_EVENT)
    assert event_dict["zone_group_state"]
    assert event_dict["alarm_run_sequence"] == "RINCON_000EXXXXXX0:56:0"
    assert event_dict["zone_group_id"] == "RINCON_000XXXX01400:57"


def test_event_parsing_redacts_third_party_media_servers_by_default():
    """The ThirdPartyMediaServersX blob holds encrypted credentials."""
    event_dict = parse_event_xml(DUMMY_EVENT)
    assert event_dict["third_party_media_servers_x"] == "[redacted]"
    assert (
        parse_event_xml(DUMMY_EVENT, include_sensitive=True)[
            "third_party_media_servers_x"
        ]
        == "...s+3N9Lby8yoJD/QOC4W"
    )


@pytest.mark.parametrize("content", [DUMMY_EVENT, DUMMY_EVENT.encode("utf-8")])
def test_redact_event_content(content):
    redacted = redact_event_content(content)
    assert type(redacted) is type(content)
    as_text = redacted if isinstance(redacted, str) else redacted.decode("utf-8")
    assert "s+3N9Lby8yoJD/QOC4W" not in as_text
    assert "<ThirdPartyMediaServersX>[redacted]</ThirdPartyMediaServersX>" in as_text
    # The rest of the event is untouched
    assert "RINCON_000EXXXXXX0:56:0" in as_text


def test_redact_event_content_without_blob():
    content = b"<e:propertyset><e:property><Foo>bar</Foo></e:property></e:propertyset>"
    assert redact_event_content(content) == content


def test_service_subscribe_passes_include_sensitive():
    from soco.services import Service

    service = Service(mock.Mock(base_url="http://192.0.2.1:1400"))
    subscription = mock.Mock()
    subscription.subscribe.return_value = subscription
    events_module = mock.Mock()
    events_module.Subscription.return_value = subscription

    with mock.patch.object(config, "EVENTS_MODULE", events_module):
        result = service.subscribe(include_sensitive=True)

    events_module.Subscription.assert_called_once_with(
        service, None, include_sensitive=True
    )
    subscription.subscribe.assert_called_once_with(
        requested_timeout=None, auto_renew=False, strict=True
    )
    assert result is subscription


def test_event_parsing_linein():
    xml_message = DATA_LOADER.load_xml("source_linein.xml")
    result = parse_event_xml(xml_message)
    linein: DidlAudioLineIn = result["av_transport_uri_meta_data"]
    assert linein.item_class == "object.item.audioItem.linein"
    assert linein.title == "loadLineIn"


def test_event_parsing_null_value():
    """parse_event_xml must not raise AttributeError when a LastChange variable
    has neither a 'val' attribute nor text content (value is None).
    """
    # Inner LastChange XML contains <CurrentTrackURI/> — no val attr, no text.
    event_xml = (
        '<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
        "<e:property>"
        "<LastChange>"
        '&lt;Event xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/"&gt;'
        '&lt;InstanceID val="0"&gt;'
        "&lt;CurrentTrackURI/&gt;"
        "&lt;/InstanceID&gt;"
        "&lt;/Event&gt;"
        "</LastChange>"
        "</e:property>"
        "</e:propertyset>"
    )
    # Before the fix this raised
    # AttributeError: 'NoneType' has no attribute 'startswith'
    result = parse_event_xml(event_xml)
    assert result["current_track_uri"] is None


_BROADCAST_DIDL = (
    '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
    '<item id="0" parentID="0" restricted="1"><dc:title>Zone 1</dc:title>'
    "<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>"
    '<res protocolInfo="http-get:*:audio/mpeg:*">'
    "http://192.0.2.10:7090/streams/1/current.mp3</res>"
    "</item></DIDL-Lite>"
)


def _metadata_event(metadata):
    """Build an AVTransport event carrying metadata in a LastChange variable."""
    last_change = (
        '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/">'
        '<InstanceID val="0">'
        '<TransportState val="PLAYING"/>'
        f"<EnqueuedTransportURIMetaData val={quoteattr(metadata)}/>"
        '<CurrentTrackURI val="http://example.com/track.mp3"/>'
        "</InstanceID></Event>"
    )
    return (
        '<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
        "<e:property><LastChange>"
        + escape(last_change)
        + "</LastChange></e:property></e:propertyset>"
    )


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        '<?xml version="1.0"?>',
        '<?xml version="1.0" encoding="utf-8"?>',
        '<?xml version="1.0"?>\n  ',
        "  \n",
        '﻿<?xml version="1.0"?>',
    ],
)
def test_event_parsing_didl_with_xml_declaration(prefix):
    """DIDL metadata preceded by an XML declaration, whitespace or a BOM is
    still parsed into a DIDL object (issue #1043).
    """
    result = parse_event_xml(_metadata_event(prefix + _BROADCAST_DIDL))
    metadata = result["enqueued_transport_uri_meta_data"]
    assert isinstance(metadata, DidlAudioBroadcast)
    assert metadata.title == "Zone 1"


def test_event_parsing_non_didl_after_xml_declaration_is_str():
    """An XML declaration followed by something other than DIDL-Lite is left
    as a string.
    """
    value = '<?xml version="1.0"?><Other/>'
    result = parse_event_xml(_metadata_event(value))
    assert result["enqueued_transport_uri_meta_data"] == value


def test_event_parsing_malformed_upnp_class_is_fault():
    """A UPnP class with an empty segment yields a SoCoFault for that variable
    rather than preventing the whole event from being parsed.
    """
    didl = _BROADCAST_DIDL.replace(
        "object.item.audioItem.audioBroadcast", "object.item..sonos-favorite"
    )
    result = parse_event_xml(_metadata_event(didl))
    # parse_event_xml only converts SoCoExceptions into faults, so the class
    # must be rejected with DIDLMetadataError. It used to raise IndexError,
    # which escaped and lost every variable in the event.
    fault = result["enqueued_transport_uri_meta_data"]
    assert isinstance(fault, SoCoFault)
    assert isinstance(fault.exception.__cause__, DIDLMetadataError)


@pytest.mark.parametrize(
    "metadata",
    [
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"/>',
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
        "</DIDL-Lite>",
    ],
)
def test_handle_notification_delivers_event_with_empty_didl(metadata):
    """Empty DIDL metadata must not prevent delivery of sibling state variables."""
    subscription = mock.Mock()
    handler = EventNotifyHandler.__new__(EventNotifyHandler)
    handler.subscriptions_map = mock.Mock()
    handler.subscriptions_map.get_subscription.return_value = subscription
    handler.log_event = mock.Mock()

    handler.handle_notification(
        {"seq": "0", "sid": "uuid:test_sid"}, _metadata_event(metadata)
    )

    subscription.send_event.assert_called_once()
    event = subscription.send_event.call_args.args[0]
    assert event.transport_state == "PLAYING"
    assert event.current_track_uri == "http://example.com/track.mp3"
    fault = event.enqueued_transport_uri_meta_data
    assert isinstance(fault, SoCoFault)
    assert isinstance(fault.exception.__cause__, DIDLMetadataError)
    assert fault.exception.metadata == metadata


def _zgt_service():
    """A real ZoneGroupTopology service backed by mocks."""
    zgs = mock.Mock()
    soco = mock.Mock()
    soco.ip_address = "192.168.1.100"
    soco.zone_group_state = zgs
    return ZoneGroupTopology(soco), zgs


def test_update_cache_on_event_updates_zone_group_state():
    """ZGS events must update the shared ZoneGroupState."""
    service, zgs = _zgt_service()
    event = Event("sid", "0", service, 123.0, {"zone_group_state": "<ZoneGroups/>"})

    service._update_cache_on_event(event)

    zgs.process_payload.assert_called_once_with(
        payload="<ZoneGroups/>", source="event", source_ip="192.168.1.100"
    )


def test_update_cache_on_event_without_zone_group_state():
    """Non-ZGS events must not touch the ZoneGroupState."""
    service, zgs = _zgt_service()
    event = Event("sid", "0", service, 123.0, {"transport_state": "PLAYING"})

    service._update_cache_on_event(event)

    zgs.process_payload.assert_not_called()


def test_update_cache_on_event_zgs_failure_logs(caplog):
    """A failing ZGS update must be logged, not raised.

    The generic event handler calls this hook before delivering the event, so
    swallowing here is what keeps a bad payload from suppressing delivery.
    """
    service, zgs = _zgt_service()
    zgs.process_payload.side_effect = ValueError("bad ZGS")
    event = Event("sid", "0", service, 123.0, {"zone_group_state": "<ZoneGroups/>"})

    with caplog.at_level(logging.ERROR, logger="soco.services"):
        service._update_cache_on_event(event)  # must not raise

    assert "Failed to process zone_group_state event" in caplog.text


def test_handle_notification_delivers_event_despite_zgs_failure(caplog):
    """A ZGS failure in the cache hook must not suppress event delivery.

    Exercises the real chain: EventNotifyHandler.handle_notification ->
    ZoneGroupTopology._update_cache_on_event -> subscription.send_event.
    """
    zgs = mock.Mock()
    zgs.process_payload.side_effect = ValueError("bad ZGS")
    soco = mock.Mock()
    soco.ip_address = "192.168.1.100"
    soco.zone_group_state = zgs
    service = ZoneGroupTopology(soco)
    subscription = mock.Mock()
    subscription.service = service
    subscriptions_map = mock.Mock()
    subscriptions_map.get_subscription.return_value = subscription

    # Bypass BaseHTTPRequestHandler.__init__, which needs a live request/socket.
    handler = EventNotifyHandler.__new__(EventNotifyHandler)
    handler.subscriptions_map = subscriptions_map
    handler.log_event = mock.Mock()  # Isolate from handler init-dependent logging.

    with caplog.at_level(logging.ERROR, logger="soco.services"):
        handler.handle_notification({"seq": "0", "sid": "uuid:test_sid"}, DUMMY_EVENT)

    handler.log_event.assert_called_once()
    subscription.send_event.assert_called_once()
    assert "Failed to process zone_group_state event" in caplog.text


def test_get_listen_ip_uses_non_blocking_connect():
    """get_listen_ip must use a non-blocking UDP connect (#978)."""
    sock = mock.Mock()
    sock.getsockname.return_value = ("192.168.1.50", 12345)
    with mock.patch.object(config, "EVENT_LISTENER_IP", None):
        with mock.patch("soco.events_base.socket.socket", return_value=sock):
            result = get_listen_ip("192.168.1.42")
    assert result == "192.168.1.50"
    sock.setblocking.assert_called_once_with(False)
    sock.connect.assert_called_once_with(("192.168.1.42", config.EVENT_LISTENER_PORT))


def test_get_listen_ip_connect_in_progress():
    """A connect left in EINPROGRESS must still return the local IP."""
    sock = mock.Mock()
    sock.connect.side_effect = BlockingIOError("in progress")
    sock.getsockname.return_value = ("192.168.1.50", 12345)
    with mock.patch.object(config, "EVENT_LISTENER_IP", None):
        with mock.patch("soco.events_base.socket.socket", return_value=sock):
            result = get_listen_ip("192.168.1.42")
    assert result == "192.168.1.50"


def test_get_listen_ip_connect_failure():
    """An OSError from connect must return None."""
    sock = mock.Mock()
    sock.connect.side_effect = OSError("no route to host")
    with mock.patch.object(config, "EVENT_LISTENER_IP", None):
        with mock.patch("soco.events_base.socket.socket", return_value=sock):
            result = get_listen_ip("192.168.1.42")
    assert result is None


def test_handle_notification_redacts_logged_content(caplog):
    """The debug log of the raw event must not include the
    ThirdPartyMediaServersX blob."""
    service, _ = _zgt_service()
    subscription = mock.Mock()
    subscription.service = service
    subscriptions_map = mock.Mock()
    subscriptions_map.get_subscription.return_value = subscription

    handler = EventNotifyHandler.__new__(EventNotifyHandler)
    handler.subscriptions_map = subscriptions_map
    handler.log_event = mock.Mock()

    with caplog.at_level(logging.DEBUG, logger="soco.events_base"):
        handler.handle_notification(
            {"seq": "0", "sid": "uuid:test_sid"}, DUMMY_EVENT.encode("utf-8")
        )

    assert "Event content:" in caplog.text
    assert "s+3N9Lby8yoJD/QOC4W" not in caplog.text
    assert "[redacted]" in caplog.text


class TestEventListenerStopListening:
    """Tests for the threading EventListener.stop_listening()"""

    @staticmethod
    def _listener():
        listener = EventListener()
        listener._listener_thread = mock.Mock()  # pylint: disable=protected-access
        listener._listener_thread.is_alive.return_value = False
        return listener

    def test_dummy_request_has_timeout(self):
        """The wake-up request must not be able to block indefinitely"""
        listener = self._listener()
        with mock.patch("soco.events.urlopen") as urlopen:
            listener.stop_listening(("127.0.0.1", 1400))
        urlopen.assert_called_once_with(
            "http://127.0.0.1:1400/", timeout=STOP_LISTENING_TIMEOUT
        )
        listener._listener_thread.stop.assert_called_once_with()
        listener._listener_thread.join.assert_called_once_with(1)

    @pytest.mark.parametrize(
        "error",
        [
            URLError("connection refused"),
            socket.timeout("timed out"),
            TimeoutError("timed out"),
            ConnectionResetError("reset"),
        ],
    )
    def test_dummy_request_errors_are_ignored(self, error):
        """Errors and timeouts from the wake-up request are ignored"""
        listener = self._listener()
        with mock.patch("soco.events.urlopen", side_effect=error):
            listener.stop_listening(("127.0.0.1", 1400))
        listener._listener_thread.join.assert_called_once_with(1)


def _response(status_code, headers=None):
    response = requests.Response()
    response.status_code = status_code
    response.headers.update(headers or {})
    return response


def _subscription():
    service = mock.Mock()
    service.base_url = "http://192.168.1.101:1400"
    service.event_subscription_url = "/MediaRenderer/AVTransport/Event"
    subscription = Subscription(service)
    subscription.event_listener = mock.Mock(
        is_running=True, address=("192.168.1.2", 1400)
    )
    return subscription


def _active_subscription():
    subscription = _subscription()
    granted = _response(200, {"sid": "uuid:1", "timeout": "Second-600"})
    with mock.patch("requests.request", return_value=granted):
        subscription.subscribe()
    return subscription


@pytest.mark.parametrize("status_code", [412, 500])
def test_subscribe_raises_on_error_status(status_code):
    subscription = _subscription()
    with mock.patch("requests.request", return_value=_response(status_code)):
        with pytest.raises(requests.exceptions.HTTPError):
            subscription.subscribe()
    assert not subscription.is_subscribed


@pytest.mark.parametrize(
    "outcome", [_response(500), requests.exceptions.ConnectionError()]
)
def test_subscribe_not_strict_returns_the_subscription(outcome):
    subscription = _subscription()
    with mock.patch("requests.request", side_effect=[outcome]):
        assert subscription.subscribe(strict=False) is subscription
    assert not subscription.is_subscribed


@pytest.mark.parametrize("status_code", [412, 500])
def test_autorenew_reports_error_status(status_code):
    subscription = _active_subscription()
    subscription.auto_renew_fail = mock.Mock()
    with mock.patch("requests.request", return_value=_response(status_code)):
        subscription.renew(is_autorenew=True, strict=False)
    (error,) = subscription.auto_renew_fail.call_args.args
    assert error.response.status_code == status_code
    assert not subscription.is_subscribed


@pytest.mark.parametrize("status_code", [412, 500])
def test_unsubscribe_ignores_error_status(status_code):
    subscription = _active_subscription()
    with mock.patch("requests.request", return_value=_response(status_code)):
        assert subscription.unsubscribe() is subscription
    assert not subscription.is_subscribed
