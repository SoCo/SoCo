"""Tests for the semantic event data view."""

from types import SimpleNamespace
from unittest import mock
from xml.sax.saxutils import escape

import pytest

from soco.data_structures import DidlMusicTrack, to_didl_string
from soco.exceptions import SoCoFault
from soco.event_data import (
    LastChangedPlayState,
    UpdateVersion,
    VanishedDevice,
    parse_battery_event,
    parse_container_update_ids,
    parse_event_data,
)
from soco.events_base import Event, parse_event_xml


def event_xml(**properties):
    return (
        '<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
        + "".join(
            f"<e:property><{key}>{escape(value)}</{key}></e:property>"
            for key, value in properties.items()
        )
        + "</e:propertyset>"
    )


def parsed_event(service_type, **properties):
    return Event(
        "sid",
        "0",
        SimpleNamespace(service_type=service_type),
        0,
        parse_event_xml(event_xml(**properties)),
    )


def test_device_properties_more_info():
    more_info = (
        r"SPID:opaque,RawBattPct:97,BattPct:100,BattChg:CHARGING,BattTmp:23,"
        r"TargetRoomName:Kitchen:East\, West\\Back,BtSrcName:Phone\, Simon,"
        r"FutureField:unchanged"
    )
    event = parsed_event("DeviceProperties", MoreInfo=more_info, MicEnabled="1")
    assert event.parsed == {
        "mic_enabled": 1,
        "more_info": {
            "spid": "opaque",
            "raw_battery_percent": 97,
            "battery_percent": 100,
            "battery_charge_state": "CHARGING",
            "battery_temperature": 23,
            "target_room_name": "Kitchen:East, West\\Back",
            "bluetooth_source_name": "Phone, Simon",
            "FutureField": "unchanged",
        },
        "battery_info": {"Level": 100, "PowerSource": "EXTERNAL"},
    }
    assert event.variables["more_info"] == more_info


@pytest.mark.parametrize(
    ("more_info", "expected"),
    [
        (
            "RawBattPct:100,BattPct:100,BattChg:CHARGING,BattTmp:23",
            {"Level": 100, "PowerSource": "EXTERNAL"},
        ),
        (
            "BattChg:CHARGING,RawBattPct:100,BattPct:100,BattTmp:25",
            {"Level": 100, "PowerSource": "EXTERNAL"},
        ),
        (
            "BattChg:NOT_CHARGING,RawBattPct:58,BattPct:60,BattTmp:25",
            {"Level": 60, "PowerSource": "BATTERY"},
        ),
        ("BattChg:UNKNOWN,RawBattPct:100,BattPct:100", {"Level": 100}),
        ("BattChg:UNKNOWN", {}),
        ("BattPct:0", {"Level": 0}),
        ("BattPct:UNKNOWN,BattChg:NOT_CHARGING", {"PowerSource": "BATTERY"}),
        ("BattChg:CHARGING", {"PowerSource": "EXTERNAL"}),
        ("TargetRoomName:Kitchen:East,BattPct:", {}),
        (None, {}),
        ("", {}),
    ],
)
def test_battery_events(more_info, expected):
    assert parse_battery_event(more_info) == expected
    event = parsed_event("DeviceProperties", MoreInfo=more_info or "")
    assert event.parsed["battery_info"] == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("FV:2,1,Q:1,34", {"FV:2": 1, "Q:1": 34}),
        ("FV:2,0", {"FV:2": 0}),
        (None, {}),
        ("", {}),
    ],
)
def test_container_updates(value, expected):
    assert parse_container_update_ids(value) == expected


def test_content_directory():
    event = parsed_event(
        "ContentDirectory",
        ContainerUpdateIDs="FV:2,1,SQ:,34",
        FavoritesUpdateID="RINCON_TEST:unused,14",
        SavedQueuesUpdateID="RINCON_TEST,0",
        RadioLocationUpdateID="3",
        Browseable="0",
        SystemUpdateID="2",
    )
    assert event.parsed == {
        "container_update_ids": {"FV:2": 1, "SQ:": 34},
        "favorites_update_id": UpdateVersion("RINCON_TEST:unused", 14),
        "saved_queues_update_id": UpdateVersion("RINCON_TEST", 0),
        "radio_location_update_id": UpdateVersion(None, 3),
        "browseable": False,
        "system_update_id": 2,
    }
    assert event.container_update_i_ds == "FV:2,1,SQ:,34"


def test_duplicate_container_update_ids_are_invalid():
    with pytest.raises(ValueError):
        parse_container_update_ids("FV:2,1,FV:2,2")


def test_no_silent_partial_container_decode():
    event = parsed_event(
        "ContentDirectory",
        ContainerUpdateIDs="FV:2,1,SQ:",
        FavoritesUpdateID="",
        SystemUpdateID="2",
    )
    assert event.parsed == {"system_update_id": 2}


def test_alarm_clock():
    event = parsed_event(
        "AlarmClock",
        AlarmListVersion="RINCON_ABC1400:0",
        TimeGeneration="20000001",
        TimeServer="0.example,1.example",
    )
    assert event.parsed == {
        "alarm_list_version": UpdateVersion("RINCON_ABC1400", 0),
        "time_generation": 20000001,
        "time_server": ("0.example", "1.example"),
    }


def test_music_services_version():
    event = parsed_event("MusicServices", ServiceListVersion="RINCON_ABC1400:17")
    assert event.parsed == {"service_list_version": UpdateVersion("RINCON_ABC1400", 17)}


def test_zone_group_topology():
    state = (
        "<ZoneGroupState><ZoneGroups/>"
        "<VanishedDevices>"
        '<Device UUID="RINCON_MOVE1400" ZoneName="Move" Reason="sleeping"/>'
        '<Device UUID="RINCON_OTHER1400" ZoneName="Other" Reason="future reason"/>'
        "</VanishedDevices></ZoneGroupState>"
    )
    event = parsed_event(
        "ZoneGroupTopology",
        ZoneGroupState=state,
        ZonePlayerUUIDsInGroup="RINCON_FIRST1400,RINCON_SECOND1400",
        ZoneGroupID="RINCON_FIRST1400:3071866168",
        ThirdPartyMediaServersX="private",
    )
    assert event.parsed == {
        "zone_group_id": "RINCON_FIRST1400:3071866168",
        "zone_player_uuids_in_group": ("RINCON_FIRST1400", "RINCON_SECOND1400"),
        "vanished_devices": (
            VanishedDevice("RINCON_MOVE1400", "Move", "sleeping"),
            VanishedDevice("RINCON_OTHER1400", "Other", "future reason"),
        ),
    }
    assert event.variables["third_party_media_servers_x"] == "[redacted]"


def test_vanished_device_details():
    state = (
        "<ZoneGroupState><VanishedDevices>"
        '<Device UUID="RINCON_MOVE1400" ZoneName="Move" Reason="LOW BATTERY" '
        'ModelInfo="native" LastSeenUTC="2026-12-24T10:00:00" '
        'MoreInfo="BattPct:0,BattChg:NOT_CHARGING" ActiveZoneID="active" SWGen="2" '
        'ChannelMapSet="RINCON_A1400:LF,LF;RINCON_B1400:RF,RF"/>'
        '<Device UUID="RINCON_OLD1400" MoreInfo="BattPct:UNKNOWN" SWGen="invalid"/>'
        "</VanishedDevices></ZoneGroupState>"
    )
    devices = parsed_event("ZoneGroupTopology", ZoneGroupState=state).parsed[
        "vanished_devices"
    ]
    assert devices == (
        VanishedDevice(
            "RINCON_MOVE1400",
            "Move",
            "LOW BATTERY",
            model_info="native",
            last_seen_utc="2026-12-24T10:00:00",
            more_info={"battery_percent": 0, "battery_charge_state": "NOT_CHARGING"},
            channel_map_set={
                "RINCON_A1400": ("LF", "LF"),
                "RINCON_B1400": ("RF", "RF"),
            },
            active_zone_id="active",
            sw_gen=2,
        ),
        VanishedDevice("RINCON_OLD1400", None, None, more_info={}),
    )


def test_metadata_view_preserves_raw_and_faults():
    track = DidlMusicTrack(title="Test track", parent_id="P", item_id="T")
    variables = {
        "current_track_meta_data": track,
        "next_track_meta_data": "",
        "enqueued_transport_uri_meta_data": SoCoFault(ValueError("broken metadata")),
    }
    parsed = parse_event_data("AVTransport", variables)
    assert parsed["current_track_meta_data"] == track
    assert parsed["next_track_meta_data"] is None
    assert "enqueued_transport_uri_meta_data" not in parsed
    parsed["current_track_meta_data"].title = "Different"
    assert track.title == "Test track"


def test_native_device_properties_compounds():
    event = parsed_event(
        "DeviceProperties",
        LastChangedPlayState="PLAYING,,MEMBER,",
        SettingsReplicationState="RINCON_A1400,14,RINCON_B1400,0,RINCON_A1400,130",
        AvailableRoomCalibration="opaque calibration ID",
        RoomCalibrationState="4",
        AvailableHeadphoneSessions="0",
    )
    assert event.parsed == {
        "last_changed_play_state": LastChangedPlayState("PLAYING", False, True, False),
        "settings_replication_state": (
            UpdateVersion("RINCON_A1400", 14),
            UpdateVersion("RINCON_B1400", 0),
            UpdateVersion("RINCON_A1400", 130),
        ),
        "available_room_calibration": "opaque calibration ID",
        "room_calibration_state": 4,
        "available_headphone_sessions": 0,
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "STOPPED,UNPLAYABLE,,NO-CONTENT",
            LastChangedPlayState("STOPPED", True, False, True),
        ),
        ("PLAYING,FUTURE,MEMBER,", LastChangedPlayState("PLAYING", None, True, False)),
        ("STOPPED,,,", LastChangedPlayState("STOPPED", False, False, False)),
    ],
)
def test_native_last_changed_play_state_flags(value, expected):
    event = parsed_event("DeviceProperties", LastChangedPlayState=value)
    assert event.parsed["last_changed_play_state"] == expected


def test_malformed_last_changed_play_state_remains_raw():
    event = parsed_event("DeviceProperties", LastChangedPlayState="PLAYING,MEMBER")
    assert event.parsed == {}
    assert event.last_changed_play_state == "PLAYING,MEMBER"


def test_channel_map_preserves_duplicate_channels():
    event = parsed_event(
        "DeviceProperties",
        ChannelMapSet="RINCON_A1400:LF,LF;RINCON_B1400:RF,RF",
        HTSatChanMapSet="RINCON_A1400:LF,RF;RINCON_C1400:LR;RINCON_D1400:RR",
    )
    assert event.parsed == {
        "channel_map_set": {"RINCON_A1400": ("LF", "LF"), "RINCON_B1400": ("RF", "RF")},
        "ht_sat_chan_map_set": {
            "RINCON_A1400": ("LF", "RF"),
            "RINCON_C1400": ("LR",),
            "RINCON_D1400": ("RR",),
        },
    }


def test_rendering_control_last_change():
    event = parsed_event(
        "RenderingControl",
        LastChange=(
            '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/RCS/">'
            '<InstanceID val="0"><Volume channel="LF" val="80"/>'
            '<Mute channel="Master" val="0"/><Mute channel="RF" val="UNKNOWN"/>'
            '<Bass val="-3"/><DialogLevel val="4"/><SubGain val="0"/>'
            '<HeightChannelLevel val="-2"/><SubPolarity val="0"/>'
            '<SonarCalibrationAvailable val="1"/><SubEnabled val="0"/>'
            "</InstanceID></Event>"
        ),
    )
    assert event.parsed == {
        "volume": {"LF": 80},
        "mute": {"Master": False},
        "bass": -3,
        "dialog_level": 4,
        "sub_gain": 0,
        "height_channel_level": -2,
        "sub_polarity": 0,
        "sonar_calibration_available": True,
        "sub_enabled": False,
    }
    assert type(event.parsed["sub_polarity"]) is int
    assert event.variables["volume"] == {"LF": "80"}
    assert event.variables["mute"]["RF"] == "UNKNOWN"
    event.parsed["volume"]["LF"] = 0
    assert event.parsed["volume"] == {"LF": 80}


def test_av_transport_last_change():
    event = parsed_event(
        "AVTransport",
        LastChange=(
            '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/" '
            'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/">'
            '<InstanceID val="0"><TransportState val="STOPPED"/>'
            '<CurrentPlayMode val="NORMAL"/><CurrentTrackDuration val="1:02:03.5"/>'
            '<CurrentMediaDuration val="NOT_IMPLEMENTED"/>'
            '<NumberOfTracks val="0"/><r:CurrentCrossfadeMode val="0"/>'
            '<r:CurrentValidPlayModes val="SHUFFLE,REPEAT,REPEATONE,CROSSFADE"/>'
            '<r:SleepTimerGeneration val="8"/>'
            '<AVTransportURI val="x-rincon:RINCON_FIRST1400"/>'
            '<CurrentTrackURI val="x-rincon:RINCON_FIRST1400"/>'
            "</InstanceID></Event>"
        ),
    )
    assert event.parsed == {
        "transport_state": "STOPPED",
        "current_play_mode": "NORMAL",
        "current_track_duration": 3723.5,
        "current_media_duration": None,
        "number_of_tracks": 0,
        "current_crossfade_mode": False,
        "current_valid_play_modes": ("SHUFFLE", "REPEAT", "REPEATONE", "CROSSFADE"),
        "sleep_timer_generation": 8,
        "av_transport_uri": "x-rincon:RINCON_FIRST1400",
        "current_track_uri": "x-rincon:RINCON_FIRST1400",
        "coordinator_uid": "RINCON_FIRST1400",
    }


def test_additional_services():
    event = parsed_event(
        "ConnectionManager",
        CurrentConnectionIDs="0,2",
        SinkProtocolInfo="",
        SourceProtocolInfo="http-get:*:audio/mpeg:*,http-get:*:audio/flac:*",
    )
    assert event.parsed == {
        "current_connection_ids": (0, 2),
        "sink_protocol_info": (),
        "source_protocol_info": ("http-get:*:audio/mpeg:*", "http-get:*:audio/flac:*"),
    }
    event = parsed_event(
        "GroupManagement",
        GroupCoordinatorIsLocal="1",
        ResetVolumeAfter="0",
        LocalGroupUUID="opaque",
        VirtualLineInGroupID="group",
    )
    assert event.parsed == {
        "group_coordinator_is_local": True,
        "reset_volume_after": False,
        "local_group_uuid": "opaque",
        "virtual_line_in_group_id": "group",
    }
    event = parsed_event(
        "SystemProperties",
        UpdateID="3",
        UpdateIDX="4",
        VoiceUpdateID="5",
        CustomerID="private",
        ThirdPartyHash="private",
    )
    assert event.parsed == {"update_id": 3, "update_idx": 4, "voice_update_id": 5}


def test_empty_vs_absent_lists_and_unknown_service():
    assert parse_event_data("AVTransport", {"current_valid_play_modes": ""}) == {
        "current_valid_play_modes": ()
    }
    assert parse_event_data("AVTransport", {}) == {}
    assert parse_event_data("UnknownService", {"volume": "50"}) == {}


@pytest.mark.parametrize(
    ("service", "variables", "expected"),
    [
        (
            "GroupRenderingControl",
            {"group_volume": "5", "group_mute": "0", "group_volume_changeable": "1"},
            {"group_volume": 5, "group_mute": False, "group_volume_changeable": True},
        ),
        (
            "AudioIn",
            {"line_in_connected": "1", "left_line_in_level": "-4", "playing": "0"},
            {"line_in_connected": True, "left_line_in_level": -4, "playing": False},
        ),
        (
            "HTControl",
            {"tos_link_connected": "1", "ir_repeater_state": "enabled"},
            {"tos_link_connected": True, "ir_repeater_state": "enabled"},
        ),
        (
            "Queue",
            {"update_id": "0", "curated": "1"},
            {"update_id": 0, "curated": True},
        ),
    ],
)
def test_service_parsers(service, variables, expected):
    assert parse_event_data(service, variables) == expected


@pytest.fixture
def notification():
    """A native DeviceProperties notification and a mock subscription."""
    service = mock.Mock(service_type="DeviceProperties", service_id="DeviceProperties")
    subscription = mock.Mock(service=service)
    subscriptions_map = mock.Mock()
    subscriptions_map.get_subscription.return_value = subscription
    content = event_xml(MoreInfo="BattPct:80,BattChg:NOT_CHARGING")
    return subscription, subscriptions_map, content


def _assert_delivered_event(subscription):
    event = subscription.send_event.call_args.args[0]
    assert event.parsed["battery_info"] == {"Level": 80, "PowerSource": "BATTERY"}
    assert event.more_info == "BattPct:80,BattChg:NOT_CHARGING"


def test_threaded_notification(notification):
    from soco.events import EventNotifyHandler

    subscription, subscriptions_map, content = notification
    handler = EventNotifyHandler.__new__(EventNotifyHandler)
    handler.subscriptions_map = subscriptions_map
    handler.handle_notification({"sid": "sid", "seq": "0"}, content.encode())
    _assert_delivered_event(subscription)


@pytest.mark.asyncio
async def test_asyncio_notification(notification):
    pytest.importorskip("aiohttp")
    from soco.events_asyncio import EventNotifyHandler

    subscription, subscriptions_map, content = notification
    handler = EventNotifyHandler()
    handler.subscriptions_map = subscriptions_map
    request = mock.Mock(headers={"sid": "sid", "seq": "0"})
    request.text = mock.AsyncMock(return_value=content)
    response = await handler.notify(request)
    assert response.status == 200
    _assert_delivered_event(subscription)


def test_twisted_notification(notification):
    pytest.importorskip("twisted")
    from soco.events_twisted import EventNotifyHandler

    subscription, subscriptions_map, content = notification
    handler = EventNotifyHandler()
    handler.subscriptions_map = subscriptions_map
    request = mock.Mock()
    request.requestHeaders.getAllRawHeaders.return_value = [
        (b"SID", [b"sid"]),
        (b"SEQ", [b"0"]),
    ]
    request.content.read.return_value = content.encode()
    assert handler.render_NOTIFY(request) == b"OK"
    _assert_delivered_event(subscription)


def test_multiple_queue_ids():
    xml = event_xml(
        LastChange=(
            '<Event xmlns="urn:schemas-sonos-com:metadata-1-0/Queue/">'
            '<QueueID val="0"><UpdateID val="0"/><Curated val="0"/>'
            '<QueueOwnerID val=""/></QueueID>'
            '<QueueID val="18446744073709551615"><UpdateID val="7"/>'
            '<Curated val="1"/><QueueOwnerID val="owner"/></QueueID></Event>'
        )
    )
    event = Event.from_notify("sid", "1", "Queue", 0, xml)
    assert (
        event.variables
        == parse_event_xml(xml)
        == {"update_id": "0", "curated": "0", "queue_owner_id": ""}
    )
    first = {"update_id": 0, "curated": False, "queue_owner_id": ""}
    second = {"update_id": 7, "curated": True, "queue_owner_id": "owner"}
    assert event.parsed == {
        **first,
        "queues": {"0": first, "18446744073709551615": second},
    }
    event.parsed["queues"]["0"].clear()
    assert event.parsed["queues"]["0"] == first


@pytest.mark.parametrize("change", ["", "<Event/>"])
def test_empty_last_change_preserves_siblings(change):
    assert parse_event_xml(event_xml(LastChange=change, Other="0")) == {"other": "0"}


def test_transport_error_details():
    description = r"10005,52231,Track\, name,Service,uri,,0"
    event = parsed_event(
        "AVTransport",
        LastChange=(
            '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/"><InstanceID val="0">'
            f'<TransportErrorDescription val="{description}"/>'
            '<TransportErrorHttpCode val="503"/><TransportErrorURI val="uri"/>'
            "</InstanceID></Event>"
        ),
    )
    assert event.parsed == {
        "transport_error_code": 10005,
        "transport_error_description": description,
        "transport_error_http_code": 503,
        "transport_error_uri": "uri",
    }


def test_topology_update_identifiers():
    event = parsed_event(
        "ZoneGroupTopology",
        AreasUpdateID="0abcd",
        NetsettingsUpdateID="0",
        AvailableSoftwareUpdate=(
            '<UpdateItem xmlns="urn:schemas-rinconnetworks-com:update-1-0" '
            'Type="Software" Version="98.0" UpdateURL="url"/>'
        ),
    )
    assert event.parsed == {
        "areas_update_id": "0abcd",
        "netsettings_update_id": 0,
        "available_software_update": {
            "type": "Software",
            "version": "98.0",
            "update_url": "url",
        },
    }


def test_virtual_line_in():
    xml = to_didl_string(DidlMusicTrack(title="Song", parent_id="P", item_id="T"))
    event = parsed_event("VirtualLineIn", CurrentTrackMetaData=xml)
    assert event.current_track_meta_data == xml
    assert event.parsed["current_track_meta_data"].title == "Song"
    assert parsed_event("VirtualLineIn", CurrentTrackMetaData="").parsed == {
        "current_track_meta_data": None
    }
    assert parsed_event("VirtualLineIn", CurrentTrackMetaData="bad").parsed == {}


@pytest.mark.parametrize(
    "duration", ["0:60:00", "0:00:nan", "0:00:inf", "0:00:60", "0:00:1e1"]
)
def test_invalid_duration_does_not_hide_sibling(duration):
    assert parse_event_data(
        "AVTransport", {"current_track_duration": duration, "current_track": "0"}
    ) == {"current_track": 0}
