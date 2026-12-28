"""Tests for the services module."""

# These tests require pytest.


import copy
from pathlib import Path
import time

import pytest

from soco import SoCo
from soco.cache import TimedCache
from soco.exceptions import SoCoUPnPException, UnknownSoCoException
from soco.services import (
    AVTransport,
    ContentDirectory,
    Service,
    Action,
    Argument,
    Vartype,
)

from unittest import mock

# Dummy known-good errors/responses etc.  These are not necessarily valid as
# actual commands, but are valid XML/UPnP. They also contain unicode characters
# to test unicode handling.

DUMMY_ERROR = "".join(
    [
        '<?xml version="1.0"?>',
        "<s:Envelope ",
        'xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" ',
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">',
        "<s:Body>",
        "<s:Fault>",
        "<faultcode>s:Client</faultcode>",
        "<faultstring>UPnPError</faultstring>",
        "<detail>",
        '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0">',
        "<errorCode>607</errorCode>",
        "<errorDescription>Oops μИⅠℂ☺ΔЄ💋</errorDescription>",
        "</UPnPError>",
        "</detail>",
        "</s:Fault>",
        "</s:Body>",
        "</s:Envelope>",
    ]
)  # noqa PEP8

DUMMY_ERROR_NO_ERROR_CODE = "".join(
    [
        '<?xml version="1.0"?>',
        "<s:Envelope ",
        'xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" ',
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">',
        "<s:Body>",
        "<s:Fault>",
        "<faultcode>s:Client</faultcode>",
        "<faultstring>UPnPError</faultstring>",
        "<detail>",
        '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0">',
        "<errorDescription>Oops μИⅠℂ☺ΔЄ💋</errorDescription>",
        "</UPnPError>",
        "</detail>",
        "</s:Fault>",
        "</s:Body>",
        "</s:Envelope>",
    ]
)  # noqa PEP8

DUMMY_ERROR_EMPTY_RESPONSE = ""

DUMMY_VALID_RESPONSE = "".join(
    [
        '<?xml version="1.0"?>',
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"',
        ' s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">',
        "<s:Body>",
        "<u:GetLEDStateResponse ",
        'xmlns:u="urn:schemas-upnp-org:service:DeviceProperties:1">',
        "<CurrentLEDState>On</CurrentLEDState>",
        "<Unicode>μИⅠℂ☺ΔЄ💋</Unicode>",
        "</u:GetLEDStateResponse>",
        "</s:Body>",
        "</s:Envelope>",
    ]
)  # noqa PEP8

DUMMY_VALID_ACTION = "".join(
    [
        '<?xml version="1.0"?>',
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"',
        ' s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">',
        "<s:Body>",
        "<u:SetAVTransportURI ",
        'xmlns:u="urn:schemas-upnp-org:service:Service:1">',
        "<InstanceID>0</InstanceID>",
        "<CurrentURI>URI</CurrentURI>",
        "<CurrentURIMetaData></CurrentURIMetaData>",
        "<Unicode>μИⅠℂ☺ΔЄ💋</Unicode>" "</u:SetAVTransportURI>",
        "</s:Body>" "</s:Envelope>",
    ]
)  # noqa PEP8

DUMMY_VARTYPE = Vartype("string", None, None, None)

DUMMY_ACTIONS = [
    Action(
        name="Test",
        in_args=[
            Argument(name="Argument1", vartype=DUMMY_VARTYPE),
            Argument(name="Argument2", vartype=DUMMY_VARTYPE),
        ],
        out_args=[],
    )
]

DUMMY_ARGS = [("Argument1", 1), ("Argument2", 2)]

DUMMY_ARGS_ALTERNATIVE = [("Argument1", 3), ("Argument2", 2)]


@pytest.fixture()
def service():
    """A mock Service, for use as a test fixture."""

    mock_soco = mock.MagicMock()
    mock_soco.ip_address = "192.168.1.101"
    mock_soco.base_url = "http://192.168.1.101:1400"
    mock_service = Service(mock_soco)
    return mock_service


@pytest.fixture()
def content_directory_service():
    """A mock content directory service, for use as a test fixture."""

    mock_soco = mock.MagicMock()
    mock_soco.ip_address = "192.168.1.101"
    mock_soco.base_url = "http://192.168.1.101:1400"
    mock_service = ContentDirectory(mock_soco)
    return mock_service


def test_init_defaults(service):
    """Check default properties are set up correctly."""
    assert service.service_type == "Service"
    assert service.version == 1
    assert service.service_id == "Service"
    assert service.base_url == "http://192.168.1.101:1400"
    assert service.control_url == "/Service/Control"
    assert service.scpd_url == "/xml/Service1.xml"
    assert service.event_subscription_url == "/Service/Event"


def test_init_alternate_port():
    """Check that services preserve a player's non-default UPnP port."""
    service = Service(SoCo("192.168.1.101", 1500))

    assert service.base_url == "http://192.168.1.101:1500"


def test_method_dispatcher_function_creation(service):
    """Testing __getattr__ functionality."""
    import inspect

    # There should be no testing method
    assert "testing" not in service.__dict__.keys()
    # but we should be able to inspect it
    assert inspect.ismethod(service.testing)
    # and then, having examined it, the method should be cached on the instance
    assert "testing" in service.__dict__.keys()
    assert service.testing.__name__ == "testing"
    # check that send_command is actually called when we invoke a method
    service.send_command = lambda x, y: f"Hello {x}"
    assert service.testing(service) == "Hello testing"


def test_copy_sends_no_action(service):
    """Special method lookups are not sent to the device as actions."""
    with mock.patch("requests.post") as post:
        assert getattr(service, "__deepcopy__", None) is None
        duplicate = copy.copy(service)
    post.assert_not_called()
    assert duplicate.soco is service.soco
    assert duplicate.cache is service.cache


def test_method_dispatcher_arg_count(service):
    """_dispatcher should pass its args to send_command."""
    service.send_command = mock.Mock()
    # http://bugs.python.org/issue7688
    # __name__ must be a string in python 2
    method = service.__getattr__("test")
    assert method("onearg")
    service.send_command.assert_called_with("test", "onearg")
    assert method()  # no args
    service.send_command.assert_called_with("test")
    assert method("one", cache_timeout=4)  # one arg + cache_timeout
    service.send_command.assert_called_with("test", "one", cache_timeout=4)


def test_wrap(service):
    """wrapping args in XML properly."""
    assert (
        service.wrap_arguments([("first", "one"), ("second", 2)])
        == "<first>one</first><second>2</second>"
    )
    assert service.wrap_arguments() == ""
    # Unicode
    assert (
        service.wrap_arguments([("unicode", "μИⅠℂ☺ΔЄ💋")])
        == "<unicode>μИⅠℂ☺ΔЄ💋</unicode>"
    )
    # XML escaping - do we also need &apos; ?
    assert (
        service.wrap_arguments([("weird", '&<"2')]) == "<weird>&amp;&lt;&quot;2</weird>"
    )


def test_unwrap(service):
    """unwrapping args from XML."""
    assert service.unwrap_arguments(DUMMY_VALID_RESPONSE) == {
        "CurrentLEDState": "On",
        "Unicode": "μИⅠℂ☺ΔЄ💋",
    }


def test_unwrap_invalid_char(service):
    """Test unwrapping args from XML with invalid char"""
    responce_with_invalid_char = DUMMY_VALID_RESPONSE.replace("μИⅠℂ☺ΔЄ💋", "AB")
    # Note, the invalid ^D (code point 0x04) should be filtered out
    assert service.unwrap_arguments(responce_with_invalid_char) == {
        "CurrentLEDState": "On",
        "Unicode": "AB",
    }


def test_compose(service):
    """Test argument composition."""
    service._actions = DUMMY_ACTIONS
    service.DEFAULT_ARGS = {}

    # Detect unknown action
    with pytest.raises(AttributeError):
        service.compose_args("Error", {})
    # Detect missing / unknown arguments
    with pytest.raises(ValueError):
        service.compose_args("Test", {"Argument1": 1})
    with pytest.raises(ValueError):
        service.compose_args("Test", dict(DUMMY_ARGS + [("Error", 3)]))

    # Check correct output
    assert service.compose_args("Test", dict(DUMMY_ARGS)) == DUMMY_ARGS

    # Set Argument1 = 1 as default
    service.DEFAULT_ARGS = dict(DUMMY_ARGS[:1])

    # Check that arguments are completed with default values
    assert service.compose_args("Test", dict(DUMMY_ARGS[1:])) == DUMMY_ARGS
    # Check that given arguments override the default values
    assert (
        service.compose_args("Test", dict(DUMMY_ARGS_ALTERNATIVE))
        == DUMMY_ARGS_ALTERNATIVE
    )


def test_compose_default_from_service_description(service):
    """Test that defaults in the service description fill missing arguments."""
    play_mode = Vartype("string", "NORMAL", ["NORMAL", "SHUFFLE"], None)
    service._actions = [
        Action(
            name="SetPlayMode",
            in_args=[
                Argument(name="InstanceID", vartype=Vartype("ui4", None, None, None)),
                Argument(name="NewPlayMode", vartype=play_mode),
            ],
            out_args=[],
        )
    ]
    service.DEFAULT_ARGS = {}

    assert service.compose_args("SetPlayMode", {"InstanceID": 0}) == [
        ("InstanceID", 0),
        ("NewPlayMode", "NORMAL"),
    ]
    # A given argument overrides the default
    assert service.compose_args(
        "SetPlayMode", {"InstanceID": 0, "NewPlayMode": "SHUFFLE"}
    ) == [("InstanceID", 0), ("NewPlayMode", "SHUFFLE")]
    # An argument without a default is still required
    with pytest.raises(ValueError, match="Missing argument 'InstanceID'"):
        service.compose_args("SetPlayMode", {"NewPlayMode": "SHUFFLE"})


def test_build_command(service):
    """Test creation of SOAP body and headers from a command."""
    headers, body = service.build_command(
        "SetAVTransportURI",
        [
            ("InstanceID", 0),
            ("CurrentURI", "URI"),
            ("CurrentURIMetaData", ""),
            ("Unicode", "μИⅠℂ☺ΔЄ💋"),
        ],
    )
    assert body == DUMMY_VALID_ACTION
    assert headers == {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": "urn:schemas-upnp-org:service:Service:1#SetAVTransportURI",
    }


def _ok_response():
    response = mock.MagicMock()
    response.headers = {}
    response.status_code = 200
    response.text = DUMMY_VALID_RESPONSE
    return response


def test_send_command(service):
    """Sending a command should result in an http request."""
    with mock.patch("requests.post", return_value=_ok_response()) as fake_post:
        result = service.send_command(
            "SetAVTransportURI",
            [
                ("InstanceID", 0),
                ("CurrentURI", "URI"),
                ("CurrentURIMetaData", ""),
                ("Unicode", "μИⅠℂ☺ΔЄ💋"),
            ],
        )
        assert result == {"CurrentLEDState": "On", "Unicode": "μИⅠℂ☺ΔЄ💋"}
        fake_post.assert_called_once_with(
            "http://192.168.1.101:1400/Service/Control",
            headers=mock.ANY,
            data=DUMMY_VALID_ACTION.encode("utf-8"),
            timeout=20,
        )


@pytest.mark.parametrize("action", ["GetMediaInfo", "Browse", "ListAvailableServices"])
def test_send_command_caches_read_only_action(service, action):
    """A read-only action is cached for cache_timeout seconds."""
    args = [("InstanceID", 0)]
    with mock.patch("requests.post", return_value=_ok_response()) as fake_post:
        service.send_command(action, args, cache_timeout=2)
        assert fake_post.call_count == 1
        # The cache is primed, so the same call doesn't hit the network
        result = service.send_command(action, args)
        assert result == {"CurrentLEDState": "On", "Unicode": "μИⅠℂ☺ΔЄ💋"}
        assert fake_post.call_count == 1
        # but a call with different arguments does
        service.send_command(action, [("InstanceID", 1)])
        assert fake_post.call_count == 2
        # and so does the same call once the cache entry has expired
        with mock.patch("soco.cache.time", return_value=time.time() + 3):
            service.send_command(action, args)
        assert fake_post.call_count == 3


def test_send_command_never_caches_other_actions(service):
    """An action that may change state is always sent, even if a
    cache_timeout is given or the cache has a default timeout."""
    service.cache.default_timeout = 10
    args = [("InstanceID", 0), ("Speed", 1)]
    with mock.patch("requests.post", return_value=_ok_response()) as fake_post:
        service.send_command("Play", args, cache_timeout=10)
        service.send_command("Play", args, cache_timeout=10)
        service.send_command("Play", args)
        assert fake_post.call_count == 3


def test_send_command_other_action_clears_cache(service):
    """A successful state-changing action drops cached reads."""
    get_args = [("InstanceID", 0), ("Channel", "Master")]
    with mock.patch("requests.post", return_value=_ok_response()) as fake_post:
        service.send_command("GetVolume", get_args, cache_timeout=10)
        service.send_command("GetVolume", get_args)
        assert fake_post.call_count == 1
        service.send_command(
            "SetVolume",
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredVolume", 5)],
        )
        assert fake_post.call_count == 2
        # The cached volume is gone, so it is read again
        service.send_command("GetVolume", get_args)
        assert fake_post.call_count == 3


def test_write_with_custom_cache_invalidates_service_cache(service):
    """A successful write invalidates both the custom and default caches."""
    args = [("InstanceID", 0), ("Channel", "Master")]
    other = TimedCache(default_timeout=10)
    with mock.patch("requests.post", return_value=_ok_response()) as post:
        before = service.send_command("GetMute", args, cache_timeout=10)
        service.send_command("GetMute", args, cache=other)
        post.return_value.text = DUMMY_VALID_RESPONSE.replace(
            "CurrentLEDState>On", "CurrentLEDState>Off"
        )
        service.send_command("SetMute", args, cache=other)
        assert service.send_command("GetMute", args) != before
        assert service.send_command("GetMute", args, cache=other) != before
        assert post.call_count == 5


@pytest.mark.parametrize(
    "action",
    [
        "AddURIToQueue",
        "AddMultipleURIsToQueue",
        "AddURIToSavedQueue",
        "RemoveTrackFromQueue",
        "RemoveTrackRangeFromQueue",
        "RemoveAllTracksFromQueue",
        "ReorderTracksInQueue",
        "ReorderTracksInSavedQueue",
        "CreateSavedQueue",
        "SaveQueue",
    ],
)
def test_transport_write_invalidates_browse(service, action):
    """Queue mutations invalidate cached ContentDirectory Browse results."""
    directory = ContentDirectory(service.soco)
    service.soco.contentDirectory = directory
    transport = AVTransport(service.soco)
    args = [("ObjectID", "Q:0")]
    with mock.patch("requests.post", return_value=_ok_response()) as post:
        before = directory.send_command("Browse", args, cache_timeout=10)
        assert directory.send_command("Browse", args) == before
        assert post.call_count == 1
        post.return_value.text = DUMMY_VALID_RESPONSE.replace(
            "CurrentLEDState>On", "CurrentLEDState>Off"
        )
        transport.send_command(action, [("InstanceID", 0)])
        assert directory.send_command("Browse", args) != before
        assert post.call_count == 3


def test_transport_non_queue_write_keeps_browse_cache(service):
    """Do not invalidate ContentDirectory for unrelated transport writes."""
    directory = ContentDirectory(service.soco)
    service.soco.contentDirectory = directory
    transport = AVTransport(service.soco)
    args = [("ObjectID", "Q:0")]
    with mock.patch("requests.post", return_value=_ok_response()) as post:
        before = directory.send_command("Browse", args, cache_timeout=10)
        transport.send_command("Stop", [("InstanceID", 0)])
        assert directory.send_command("Browse", args) == before
        assert post.call_count == 2


def test_build_command_content_directory(content_directory_service):
    """Test creation of headers for content directory."""
    headers, _ = content_directory_service.build_command(
        "Browse",
        [
            ("ObjectID", "FV:2"),
            ("BrowseFlag", "BrowseDirectChildren"),
            (
                "Filter",
                "dc:title,res,dc:creator,upnp:artist,upnp:album,upnp:albumArtURI",
            ),
            ("StartingIndex", "0"),
            ("RequestedCount", "100"),
            ("SortCriteria", ""),
        ],
    )
    assert headers == {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": "urn:schemas-upnp-org:service:ContentDirectory:1#Browse",
        "USER-AGENT": "Sonos/83.1-61210",
    }


def test_handle_upnp_error(service):
    """Check errors are extracted properly."""
    with pytest.raises(SoCoUPnPException) as E:
        service.handle_upnp_error(DUMMY_ERROR)
    assert (
        "UPnP Error 607 received: Signature Failure from 192.168.1.101"
        == E.value.message
    )
    assert E.value.error_code == "607"
    assert E.value.error_description == "Signature Failure"


def test_handle_upnp_error_with_no_error_code(service):
    """Check errors are extracted properly."""
    with pytest.raises(UnknownSoCoException):
        service.handle_upnp_error(DUMMY_ERROR_NO_ERROR_CODE)


def test_handle_upnp_error_with_empty_response(service):
    """Check errors are extracted properly."""
    with pytest.raises(UnknownSoCoException):
        service.handle_upnp_error(DUMMY_ERROR_EMPTY_RESPONSE)


def test_iter_actions_arguments(service):
    """Resolve input and output arguments against the ConnectionManager SCPD."""
    fixture = Path(__file__).parent / "data" / "services" / "connection_manager.xml"
    with mock.patch("requests.get") as get:
        get.return_value.content = fixture.read_bytes()
        protocols, ids, info = service.iter_actions()

    integer = Vartype("i4", None, None, None)
    string = Vartype("string", None, None, None)
    assert protocols == Action(
        "GetProtocolInfo", [], [Argument("Source", string), Argument("Sink", string)]
    )
    assert ids == Action(
        "GetCurrentConnectionIDs", [], [Argument("ConnectionIDs", string)]
    )
    assert info.name == "GetCurrentConnectionInfo"
    assert info.in_args == [Argument("ConnectionID", integer)]
    direction = Vartype("string", None, ["Input", "Output"], None)
    statuses = [
        "OK",
        "ContentFormatMismatch",
        "InsufficientBandwidth",
        "UnreliableChannel",
        "Unknown",
    ]
    assert info.out_args == [
        Argument("RcsID", integer),
        Argument("AVTransportID", integer),
        Argument("ProtocolInfo", string),
        Argument("PeerConnectionManager", string),
        Argument("PeerConnectionID", integer),
        Argument("Direction", direction),
        Argument("Status", Vartype("string", None, statuses, None)),
    ]


def test_iter_actions_without_arguments(service):
    """Sonos omits argumentList on some actions and leaves it empty on others."""
    # Action elements from SystemProperties, MusicServices, ZoneGroupTopology
    # and Queue on a Sonos Move.
    scpd = b"""
    <scpd xmlns="urn:schemas-upnp-org:service-1-0">
      <actionList>
        <action>
          <name>DoPostUpdateTasks</name>
        </action>
        <action>
          <name>ResetThirdPartyCredentials</name>
        </action>
        <action>
          <name>UpdateAvailableServices</name>
        </action>
        <action>
          <name>ReportAlarmStartedRunning</name>
        </action>
        <action>
          <name>Backup</name>
          <argumentList>
          </argumentList>
        </action>
      </actionList>
    </scpd>
    """
    with mock.patch("requests.get") as get:
        get.return_value.content = scpd
        assert list(service.iter_actions()) == [
            Action("DoPostUpdateTasks", [], []),
            Action("ResetThirdPartyCredentials", [], []),
            Action("UpdateAvailableServices", [], []),
            Action("ReportAlarmStartedRunning", [], []),
            Action("Backup", [], []),
        ]


def test_iter_actions_constraints(service):
    """Keep input order and resolve defaults and ranges from state variables."""
    scpd = b"""
    <scpd xmlns="urn:schemas-upnp-org:service-1-0">
      <actionList>
        <action>
          <name>SetLevel</name>
          <argumentList>
            <argument>
              <name>Channel</name><direction>in</direction>
              <relatedStateVariable>A_ARG_TYPE_Channel</relatedStateVariable>
            </argument>
            <argument>
              <name>DesiredLevel</name><direction>in</direction>
              <relatedStateVariable>Level</relatedStateVariable>
            </argument>
          </argumentList>
        </action>
      </actionList>
      <serviceStateTable>
        <stateVariable>
          <name>Level</name><dataType>ui2</dataType>
          <allowedValueRange>
            <minimum>0</minimum><maximum>100</maximum><step>1</step>
          </allowedValueRange>
        </stateVariable>
        <stateVariable sendEvents="no">
          <name>A_ARG_TYPE_Channel</name><dataType>string</dataType>
          <defaultValue>Master</defaultValue>
        </stateVariable>
      </serviceStateTable>
    </scpd>
    """
    with mock.patch("requests.get") as get:
        get.return_value.content = scpd
        (set_level,) = service.iter_actions()

    channel = Vartype("string", "Master", None, None)
    level = Vartype("ui2", None, None, ["0", "100", "1"])
    assert set_level == Action(
        "SetLevel", [Argument("Channel", channel), Argument("DesiredLevel", level)], []
    )


def test_event_vars(service):
    """State variables are read from the serviceStateTable of the SCPD."""
    scpd = (
        '<scpd xmlns="urn:schemas-upnp-org:service-1-0">'
        "<serviceStateTable>"
        '<stateVariable sendEvents="yes">'
        "<name>LastChange</name><dataType>string</dataType>"
        "</stateVariable>"
        '<stateVariable sendEvents="no">'
        "<name>A_ARG_TYPE_InstanceID</name><dataType>ui4</dataType>"
        "</stateVariable>"
        # sendEvents defaults to "yes" in the UPnP Device Architecture
        "<stateVariable>"
        "<name>SystemUpdateID</name><dataType>ui4</dataType>"
        "</stateVariable>"
        "</serviceStateTable>"
        "</scpd>"
    )
    with mock.patch("requests.get", return_value=mock.Mock(text=scpd)):
        assert service.event_vars == [
            ("LastChange", "string"),
            ("SystemUpdateID", "ui4"),
        ]
