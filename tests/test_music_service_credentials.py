"""Regression tests for linked music service credentials."""

from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest

from soco.music_services.music_service import MusicServiceSoapClient
from soco.soap import SoapMessage


@pytest.mark.parametrize("auth_type", ["AppLink", "DeviceLink"])
@pytest.mark.parametrize("linked", [True, False])
def test_link_credentials_exclude_context(auth_type, linked):
    """An empty context inside credentials makes Libby reject valid tokens."""
    device = Mock(household_id="household")
    device.systemProperties.GetString.return_value = {"StringValue": "device"}
    device.deviceProperties.GetHouseholdID.return_value = {
        "CurrentHouseholdID": "household"
    }
    service = Mock(auth_type=auth_type, service_id="1")
    store = Mock()
    store.has_token.return_value = linked
    store.load_token_pair.return_value = ("token", "key")
    client = MusicServiceSoapClient("https://example.org", 5, service, store, device)
    message = SoapMessage(
        endpoint=client.endpoint,
        method="getMetadata" if linked else "getDeviceAuthToken",
        namespace=client.namespace,
        soap_header=client.get_soap_header(),
        parameters=[],
    )
    _, data = message.prepare()
    ns = {"s": "http://schemas.xmlsoap.org/soap/envelope/", "m": client.namespace}
    credentials = ET.fromstring(data).find("s:Header/m:credentials", ns)
    assert credentials is not None
    assert credentials.find("m:context", ns) is None
    assert credentials.findtext("m:deviceId", namespaces=ns) == "device"
    assert credentials.findtext("m:deviceProvider", namespaces=ns) == "Sonos"
    login = credentials.find("m:loginToken", ns)
    if linked:
        assert login is not None
        assert login.findtext("m:token", namespaces=ns) == "token"
        assert login.findtext("m:key", namespaces=ns) == "key"
        assert login.findtext("m:householdId", namespaces=ns) == "household"
    else:
        assert login is None
