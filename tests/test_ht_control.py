"""Test home theater control with SOAP and device description fixtures."""

from pathlib import Path

import pytest

from soco import SoCo, config
from soco.exceptions import NotSupportedException, SoCoUPnPException
from soco.services import HTControl

from conftest import IP_ADDR

DEVICE_DESCRIPTION = """<root xmlns="urn:schemas-upnp-org:device-1-0">
<device>
  <modelName>Sonos Example</modelName>
  <serialNum>00-11-22-33-44-55:E</serialNum>
  <serviceList>{services}</serviceList>
</device>
</root>"""
HT_CONTROL_DESCRIPTION = """<service>
  <serviceType>urn:schemas-upnp-org:service:HTControl:1</serviceType>
  <serviceId>urn:upnp-org:serviceId:HTControl</serviceId>
  <controlURL>/HTControl/Control</controlURL>
  <eventSubURL>/HTControl/Event</eventSubURL>
  <SCPDURL>/xml/HTControl1.xml</SCPDURL>
</service>"""


@pytest.fixture
def player():
    """Player without network-dependent UID lookup."""
    player = SoCo(IP_ADDR)
    player._uid = "RINCON_00112233445501400"
    return player


@pytest.fixture
def theater(player, requests_mock):
    """A player advertising the actual service in its device description."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml",
        text=DEVICE_DESCRIPTION.format(services=HT_CONTROL_DESCRIPTION),
    )
    return player


def soap_response(requests_mock, player, action, arguments=""):
    """Register one SOAP action response."""
    return requests_mock.post(
        player.base_url + "/HTControl/Control",
        request_headers={
            "SOAPACTION": f"urn:schemas-upnp-org:service:HTControl:1#{action}"
        },
        text=(
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
            "<s:Body>"
            f'<u:{action}Response xmlns:u="urn:schemas-upnp-org:service:HTControl:1">'
            f"{arguments}</u:{action}Response></s:Body></s:Envelope>"
        ),
    )


def test_ht_control_service(player, requests_mock):
    """The service uses the advertised paths and supports dynamic actions."""
    service = player.htControl
    assert isinstance(service, HTControl)
    assert service.control_url == "/HTControl/Control"
    assert service.event_subscription_url == "/HTControl/Event"
    assert service.scpd_url == "/xml/HTControl1.xml"

    scpd = Path(__file__).parent / "data" / "ht_control.xml"
    requests_mock.get(player.base_url + service.scpd_url, text=scpd.read_text())
    assert {action.name for action in service.actions} == {
        "SetIRRepeaterState",
        "GetIRRepeaterState",
        "IdentifyIRRemote",
        "LearnIRCode",
        "CommitLearnedIRCodes",
        "IsRemoteConfigured",
        "GetLEDFeedbackState",
        "SetLEDFeedbackState",
    }


def test_support_from_device_description(theater, requests_mock):
    """Use service advertisement, not a soundbar-model allowlist or SCPD existence."""
    assert theater.has_ht_control is True
    assert theater.is_soundbar is False
    assert theater.has_ht_control is True
    assert requests_mock.call_count == 1
    requests_mock.get(
        theater.base_url + "/xml/device_description.xml",
        text=DEVICE_DESCRIPTION.format(services=""),
    )
    theater.get_speaker_info(refresh=True)
    assert theater.has_ht_control is False
    assert requests_mock.call_count == 2


def test_unsupported_player(player, requests_mock):
    """Do not make calls to the home theater endpoint when not advertised."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml",
        text=DEVICE_DESCRIPTION.format(services=""),
    )
    assert player.has_ht_control is False
    assert player.ir_repeater_enabled is None
    assert player.ir_signal_light is None
    assert player.ir_remote_configured is None
    with pytest.raises(NotSupportedException):
        player.ir_repeater_enabled = True
    with pytest.raises(NotSupportedException):
        player.ir_signal_light = False
    with pytest.raises(NotSupportedException):
        player.identify_ir_remote()
    with pytest.raises(NotSupportedException):
        player.learn_ir_code("VolUp")
    with pytest.raises(NotSupportedException):
        player.commit_learned_ir_codes("TV")
    assert requests_mock.call_count == 1


@pytest.mark.parametrize(
    "state,expected", [("On", True), ("Off", False), ("Disabled", None)]
)
def test_repeater_getter(theater, requests_mock, state, expected):
    soap_response(
        requests_mock,
        theater,
        "GetIRRepeaterState",
        f"<CurrentIRRepeaterState>{state}</CurrentIRRepeaterState>",
    )
    assert theater.ir_repeater_enabled is expected


def test_unknown_repeater_state(theater, requests_mock):
    soap_response(
        requests_mock,
        theater,
        "GetIRRepeaterState",
        "<CurrentIRRepeaterState>Unexpected</CurrentIRRepeaterState>",
    )
    with pytest.raises(KeyError):
        _ = theater.ir_repeater_enabled


@pytest.mark.parametrize("enabled,state", [(True, "On"), (False, "Off")])
def test_repeater_setter(theater, requests_mock, enabled, state):
    setter = soap_response(requests_mock, theater, "SetIRRepeaterState")
    theater.ir_repeater_enabled = enabled
    assert setter.call_count == 1
    assert (
        f"<DesiredIRRepeaterState>{state}</DesiredIRRepeaterState>"
        in setter.last_request.text
    )


@pytest.mark.parametrize("enabled,state", [(True, "On"), (False, "Off")])
def test_signal_light(theater, requests_mock, enabled, state):
    getter = soap_response(
        requests_mock,
        theater,
        "GetLEDFeedbackState",
        f"<LEDFeedbackState>{state}</LEDFeedbackState>",
    )
    setter = soap_response(requests_mock, theater, "SetLEDFeedbackState")
    assert theater.ir_signal_light is enabled
    assert getter.call_count == 1
    theater.ir_signal_light = enabled
    assert setter.call_count == 1
    assert f"<LEDFeedbackState>{state}</LEDFeedbackState>" in setter.last_request.text


@pytest.mark.parametrize("state,expected", [("1", True), ("0", False)])
def test_remote_configured(theater, requests_mock, state, expected):
    soap_response(
        requests_mock,
        theater,
        "IsRemoteConfigured",
        f"<RemoteConfigured>{state}</RemoteConfigured>",
    )
    assert theater.ir_remote_configured is expected
    with pytest.raises(AttributeError):
        theater.ir_remote_configured = not expected


def test_soap_error_propagates(theater, requests_mock):
    """An advertised service returning a fault is not silently deemed unsupported."""
    requests_mock.post(
        theater.base_url + "/HTControl/Control",
        status_code=500,
        text='<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
        '<s:Body><s:Fault><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
        "<errorCode>501</errorCode><errorDescription>Action Failed</errorDescription>"
        "</UPnPError></detail></s:Fault></s:Body></s:Envelope>",
    )
    with pytest.raises(SoCoUPnPException):
        _ = theater.ir_signal_light


@pytest.mark.parametrize("timeout_ms", [0, 20000, 60000])
def test_identify_remote(theater, requests_mock, timeout_ms):
    """Pass the capture timeout unchanged and wait for the speaker's response."""
    response = soap_response(requests_mock, theater, "IdentifyIRRemote")
    assert theater.identify_ir_remote(timeout_ms) is True
    request = response.last_request
    assert f"<Timeout>{timeout_ms}</Timeout>" in request.text
    assert request.timeout == config.REQUEST_TIMEOUT + (timeout_ms or 10000) / 1000


@pytest.mark.parametrize("code", ["VolUp", "VolDown", "VolMute"])
def test_learn_ir_code(theater, requests_mock, code):
    """Learning a button does not implicitly commit or identify a remote."""
    response = soap_response(requests_mock, theater, "LearnIRCode")
    assert theater.learn_ir_code(code, timeout_ms=45000) is True
    assert (
        f"<IRCode>{code}</IRCode><Timeout>45000</Timeout>" in response.last_request.text
    )
    assert requests_mock.call_count == 2


def test_commit_ir_codes(theater, requests_mock):
    """Commit the remote with its selected name."""
    response = soap_response(requests_mock, theater, "CommitLearnedIRCodes")
    assert theater.commit_learned_ir_codes("TV & receiver") is True
    assert "<Name>TV &amp; receiver</Name>" in response.last_request.text


def test_learning_request_without_http_timeout(theater, requests_mock, monkeypatch):
    """Respect an explicitly unlimited HTTP timeout."""
    monkeypatch.setattr(config, "REQUEST_TIMEOUT", None)
    response = soap_response(requests_mock, theater, "IdentifyIRRemote")
    assert theater.identify_ir_remote() is True
    assert response.last_request.timeout is None


@pytest.mark.parametrize(
    "method,args,action,error_code,description",
    [
        ("identify_ir_remote", (60001,), "IdentifyIRRemote", 402, "Invalid Args"),
        ("identify_ir_remote", (), "IdentifyIRRemote", 801, "IR operation timed out"),
        ("identify_ir_remote", (), "IdentifyIRRemote", 802, "not found in database"),
        ("learn_ir_code", ("VolUp",), "LearnIRCode", 801, "IR operation timed out"),
        ("learn_ir_code", ("VolUp", 60001), "LearnIRCode", 402, "Invalid Args"),
        (
            "commit_learned_ir_codes",
            ("TV",),
            "CommitLearnedIRCodes",
            803,
            "Not all required IR codes",
        ),
        ("commit_learned_ir_codes", ("",), "CommitLearnedIRCodes", 402, "Invalid Args"),
        (
            "commit_learned_ir_codes",
            ("TV",),
            "CommitLearnedIRCodes",
            801,
            "code submission failed",
        ),
    ],
)
def test_learning_faults(
    theater, requests_mock, method, args, action, error_code, description
):
    """Preserve the exact speaker error and describe service-specific failures."""
    response = requests_mock.post(
        theater.base_url + "/HTControl/Control",
        request_headers={
            "SOAPACTION": f"urn:schemas-upnp-org:service:HTControl:1#{action}"
        },
        status_code=500,
        text='<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
        '<s:Body><s:Fault><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
        f"<errorCode>{error_code}</errorCode>"
        "</UPnPError></detail></s:Fault></s:Body></s:Envelope>",
    )
    with pytest.raises(SoCoUPnPException, match=description) as exc:
        getattr(theater, method)(*args)
    assert exc.value.error_code == str(error_code)
    assert description in exc.value.error_description
    assert f"<errorCode>{error_code}</errorCode>".encode() in exc.value.error_xml
    assert response.call_count == 1


def test_disabled_repeater_fault(theater, requests_mock):
    """Do not preflight or suppress the native Invalid Action error."""
    response = requests_mock.post(
        theater.base_url + "/HTControl/Control",
        request_headers={
            "SOAPACTION": "urn:schemas-upnp-org:service:HTControl:1#SetIRRepeaterState"
        },
        status_code=500,
        text='<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
        '<s:Body><s:Fault><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
        "<errorCode>401</errorCode>"
        "</UPnPError></detail></s:Fault></s:Body></s:Envelope>",
    )
    with pytest.raises(SoCoUPnPException, match="Invalid Action"):
        theater.ir_repeater_enabled = True
    assert response.call_count == 1
    assert requests_mock.call_count == 2


@pytest.mark.parametrize("code", ["", "volup", "VolumeUp", "Input"])
def test_invalid_button_name(theater, requests_mock, code):
    """Unknown names could otherwise leave the firmware capturing the last button."""
    with pytest.raises(ValueError, match="IR code"):
        theater.learn_ir_code(code)
    assert requests_mock.call_count == 1


def test_ht_fault_map_is_service_specific(theater):
    """IR errors must not replace the meanings used by other services."""
    assert theater.htControl.UPNP_ERRORS[801] == (
        "IR operation timed out or code submission failed"
    )
    assert theater.htControl.UPNP_ERRORS[802] == "IR remote code not found in database"
    assert (
        theater.htControl.UPNP_ERRORS[803]
        == "Not all required IR codes have been learned"
    )
    assert theater.alarmClock.UPNP_ERRORS[801] == "Already an alarm for this time"
    assert 802 not in theater.alarmClock.UPNP_ERRORS
    assert 803 not in theater.alarmClock.UPNP_ERRORS
