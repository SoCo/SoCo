"""Tests for the UPnP service contracts advertised by Sonos devices."""

from pathlib import Path
from unittest import mock
import xml.etree.ElementTree as ET

import pytest

from soco import SoCo
from soco.services import (
    GroupManagement,
    MS_ConnectionManager,
    MR_ConnectionManager,
    QPlay,
    Queue,
)


def test_soco_service_attributes():
    """Construct all existing service classes without contacting the player."""
    with mock.patch("requests.get") as get, mock.patch("requests.post") as post:
        player = SoCo("192.168.1.101", 1500)
        assert isinstance(player.groupManagement, GroupManagement)
        assert isinstance(player.qPlay, QPlay)
        assert isinstance(player.msConnectionManager, MS_ConnectionManager)
        assert isinstance(player.mrConnectionManager, MR_ConnectionManager)
        assert isinstance(player.queue, Queue)
    get.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize(
    ("attribute", "control_url"),
    [
        ("alarmClock", "/AlarmClock/Control"),
        ("audioIn", "/AudioIn/Control"),
        ("musicServices", "/MusicServices/Control"),
        ("deviceProperties", "/DeviceProperties/Control"),
        ("systemProperties", "/SystemProperties/Control"),
        ("zoneGroupTopology", "/ZoneGroupTopology/Control"),
        ("groupManagement", "/GroupManagement/Control"),
        ("qPlay", "/QPlay/Control"),
        ("contentDirectory", "/MediaServer/ContentDirectory/Control"),
        ("msConnectionManager", "/MediaServer/ConnectionManager/Control"),
        ("renderingControl", "/MediaRenderer/RenderingControl/Control"),
        ("mrConnectionManager", "/MediaRenderer/ConnectionManager/Control"),
        ("avTransport", "/MediaRenderer/AVTransport/Control"),
        ("queue", "/MediaRenderer/Queue/Control"),
        ("virtualLineIn", "/MediaRenderer/VirtualLineIn/Control"),
        ("groupRenderingControl", "/MediaRenderer/GroupRenderingControl/Control"),
    ],
)
def test_advertised_service_contract(attribute, control_url):
    """Check endpoint paths and both SOAP namespaces against real descriptors."""
    fixture = Path(__file__).parent / "data" / "services" / "advertised_services.xml"
    ns = {"d": "urn:schemas-upnp-org:device-1-0"}
    advertised = next(
        service
        for service in ET.parse(fixture).getroot()
        if service.findtext("d:controlURL", namespaces=ns) == control_url
    )
    service = getattr(SoCo("192.168.1.101", 1500), attribute)
    assert service.base_url == "http://192.168.1.101:1500"
    assert service.control_url == advertised.findtext("d:controlURL", namespaces=ns)
    assert service.scpd_url == advertised.findtext("d:SCPDURL", namespaces=ns)
    assert service.event_subscription_url == advertised.findtext(
        "d:eventSubURL", namespaces=ns
    )

    service_type = advertised.findtext("d:serviceType", namespaces=ns)
    action = "TestAction"
    headers, body = service.build_command(action, [("Value", 0)])
    assert headers["SOAPACTION"] == f'"{service_type}#{action}"'
    method = ET.fromstring(body)[0][0]
    assert method.tag == f"{{{service_type}}}{action}"
    assert method.findtext("Value") == "0"


@pytest.mark.parametrize("attribute", ["msConnectionManager", "mrConnectionManager"])
def test_connection_manager_discovery(attribute):
    """Both ConnectionManagers discover keyword arguments from the shared SCPD."""
    fixture = Path(__file__).parent / "data" / "services" / "connection_manager.xml"
    service = getattr(SoCo("192.168.1.101", 1500), attribute)
    with mock.patch("requests.get") as get:
        get.return_value.content = fixture.read_bytes()
        assert [action.name for action in service.actions] == [
            "GetProtocolInfo",
            "GetCurrentConnectionIDs",
            "GetCurrentConnectionInfo",
        ]
        assert service.compose_args(
            "GetCurrentConnectionInfo", {"ConnectionID": 0}
        ) == [("ConnectionID", 0)]
        get.assert_called_once_with(
            "http://192.168.1.101:1500/xml/ConnectionManager1.xml", timeout=10
        )
    # Preserve existing distinct shorthand identifiers used in event logging.
    assert service.service_id == type(service).__name__
