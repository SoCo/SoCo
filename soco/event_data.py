"""Semantic decoders for Sonos UPnP event variables."""

import csv
import re
from copy import deepcopy
from typing import NamedTuple, Optional

from .data_structures import DidlObject, from_didl_string
from .exceptions import SoCoException
from .utils import camel_to_underscore
from .xml import XML


class UpdateVersion(NamedTuple):
    """A native update counter and its origin identifier, when supplied."""

    origin_id: Optional[str]
    update_id: int


class VanishedDevice(NamedTuple):
    """A device reported as vanished in ZoneGroupState."""

    uid: str
    name: Optional[str]
    reason: Optional[str]
    model_info: Optional[str] = None
    last_seen_utc: Optional[str] = None
    more_info: Optional[dict] = None
    channel_map_set: Optional[dict] = None
    ht_sat_chan_map_set: Optional[dict] = None
    active_zone_id: Optional[str] = None
    sw_gen: Optional[int] = None


class LastChangedPlayState(NamedTuple):
    """Playback state and the three independent native state flags.

    A flag is None when the event contains an unrecognized token.
    """

    state: str
    unplayable: Optional[bool]
    member: Optional[bool]
    no_content: Optional[bool]


def _csv(value):
    """Decode a UPnP comma list with backslash-escaped commas and backslashes."""
    if not value:
        return ()
    return tuple(
        next(csv.reader([value], escapechar="\\", quoting=csv.QUOTE_NONE, strict=True))
    )


def _tokens(value):
    return tuple(token.strip() for token in _csv(value))


def _integer_list(value):
    return tuple(map(int, _csv(value)))


def _boolean(value):
    if isinstance(value, str):
        value = value.lower()
    if value in ("1", 1, "true", "yes"):
        return True
    if value in ("0", 0, "false", "no"):
        return False
    raise ValueError("Unknown boolean value")


def _text(value):
    if value is None or isinstance(value, str):
        return value
    raise ValueError("Expected a string")


def _channel_values(value, parser):
    if not isinstance(value, dict):
        raise ValueError("Expected a channel map")
    result = {}
    for channel, channel_value in value.items():
        try:
            result[channel] = parser(channel_value)
        except (TypeError, ValueError):
            continue
    return result


def _channel_ints(value):
    return _channel_values(value, int)


def _channel_booleans(value):
    return _channel_values(value, _boolean)


def _duration(value):
    """Convert UPnP elapsed-time notation to seconds."""
    if value in (None, "", "NOT_IMPLEMENTED"):
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]+:[0-5]?[0-9]:[0-5]?[0-9](?:\.[0-9]+)?", value
    ):
        raise ValueError("Invalid UPnP elapsed time")
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _metadata(value):
    if value in (None, ""):
        return None
    if not isinstance(value, DidlObject):
        raise ValueError("Invalid DIDL metadata")
    return deepcopy(value)


def _direct_metadata(value):
    """VirtualLineIn sends DIDL directly, outside LastChange."""
    if not value:
        return None
    if XML.fromstring(_text(value)).tag.rsplit("}", 1)[-1] != "DIDL-Lite":
        raise ValueError("Expected DIDL-Lite metadata")
    items = from_didl_string(value)
    if not items:
        raise ValueError("Empty DIDL metadata")
    return items[0]


def _update_version(value):
    if not isinstance(value, str):
        raise ValueError("Expected an update version string")
    origin, separator, update_id = value.partition(",")
    if not separator:
        return UpdateVersion(None, int(origin))
    return UpdateVersion(origin, int(update_id))


def parse_update_version(value):
    """Decode a native colon-separated origin identifier and update counter."""
    if not isinstance(value, str):
        raise ValueError("Expected an update version string")
    origin, update_id = value.split(":")
    if not origin:
        raise ValueError("Missing update version origin")
    return UpdateVersion(origin, int(update_id))


def _id_counter_pairs(value):
    """Decode the player's literal comma-separated identifier/counter pairs."""
    fields = _text(value).split(",") if value else ()
    if len(fields) % 2:
        raise ValueError("Unpaired update counter")
    return tuple(
        (fields[index], int(fields[index + 1])) for index in range(0, len(fields), 2)
    )


def parse_container_update_ids(value):
    """Decode an event's container-ID and update-counter pairs."""
    pairs = _id_counter_pairs(value)
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate container update ID")
    return result


def _settings_replication_state(value):
    # The vector's positions identify settings. The same origin can occur
    # multiple times, so retain the order and duplicates.
    return tuple(UpdateVersion(*pair) for pair in _id_counter_pairs(value))


def _state_flag(value, expected):
    if value == expected:
        return True
    if not value:
        return False
    return None


def _last_changed_play_state(value):
    if not value:
        return None
    state, unplayable, member, no_content = _csv(value)
    return LastChangedPlayState(
        state,
        _state_flag(unplayable, "UNPLAYABLE"),
        _state_flag(member, "MEMBER"),
        _state_flag(no_content, "NO-CONTENT"),
    )


def _channel_map(value):
    if not value:
        return {}
    return {
        uid: tuple(channels.split(","))
        for uid, channels in (entry.split(":", 1) for entry in _text(value).split(";"))
    }


def _optional_value(value, parser):
    if value is not None:
        try:
            return parser(value)
        except (TypeError, ValueError, csv.Error):
            pass
    return None


def _software_update(value):
    """Read the advertised update descriptor without resolving its URLs."""
    if not value:
        return None
    item = XML.fromstring(value)
    if item.tag.rsplit("}", 1)[-1] != "UpdateItem":
        raise ValueError("Expected an UpdateItem")
    return {camel_to_underscore(key): val for key, val in item.attrib.items()}


def _vanished_devices(value):
    if not value:
        return ()
    tree = XML.fromstring(value)
    devices = tree.find("VanishedDevices")
    if devices is None:
        return ()
    return tuple(
        VanishedDevice(
            uid=device.attrib["UUID"],
            name=device.get("ZoneName"),
            reason=device.get("Reason"),
            model_info=device.get("ModelInfo"),
            last_seen_utc=device.get("LastSeenUTC"),
            more_info=_optional_value(device.get("MoreInfo"), parse_more_info),
            channel_map_set=_optional_value(device.get("ChannelMapSet"), _channel_map),
            ht_sat_chan_map_set=_optional_value(
                device.get("HTSatChanMapSet"), _channel_map
            ),
            active_zone_id=device.get("ActiveZoneID"),
            sw_gen=_optional_value(device.get("SWGen"), int),
        )
        for device in devices
        if "UUID" in device.attrib
    )


_MORE_INFO_FIELDS = {
    "SPID": ("spid", str),
    "RawBattPct": ("raw_battery_percent", int),
    "BattPct": ("battery_percent", int),
    "BattChg": ("battery_charge_state", str),
    "BattTmp": ("battery_temperature", int),
    "TargetRoomName": ("target_room_name", str),
    "BtSrcName": ("bluetooth_source_name", str),
}


def parse_more_info(value):
    """Decode DeviceProperties MoreInfo using its native escaped list format.

    Known battery numbers are integers; other values are strings. Unknown
    nonempty keys retain their original names and values.
    """
    result = {}
    for entry in _csv(value):
        key, separator, raw_value = entry.partition(":")
        if not key or not separator or not raw_value:
            continue
        name, parser = _MORE_INFO_FIELDS.get(key, (key, str))
        try:
            result[name] = parser(raw_value)
        except ValueError:
            continue
    return result


def _battery_info(more_info):
    battery_info = {}
    if "battery_percent" in more_info:
        battery_info["Level"] = more_info["battery_percent"]
    charge_state = more_info.get("battery_charge_state")
    if charge_state == "CHARGING":
        battery_info["PowerSource"] = "EXTERNAL"
    elif charge_state == "NOT_CHARGING":
        battery_info["PowerSource"] = "BATTERY"
    return battery_info


def parse_battery_event(value):
    """Extract Level and coarse PowerSource from a MoreInfo event.

    For compatibility with existing battery-event handling, CHARGING and
    NOT_CHARGING map to coarse EXTERNAL and BATTERY respectively. This is an
    interpretation of charge state, not a direct reading of the power supply;
    the original charging state remains available in the decoded MoreInfo.
    """
    return _battery_info(parse_more_info(value))


# Each service declares its own field decoders. These apply to both direct
# event variables and the fields extracted from LastChange.
_EVENT_PARSERS = {
    "DeviceProperties": {
        **dict.fromkeys(
            (
                "air_play_enabled",
                "alexa_cbl_supported",
                "eth_link",
                "has_configured_ssid",
                "hdmi_cec_available",
                "invisible",
                "is_idle",
                "is_zone_bridge",
                "supports_audio_clip",
                "supports_audio_in",
                "svc_active",
                "tv_configuration_error",
                "wifi_enabled",
            ),
            _boolean,
        ),
        **dict.fromkeys(
            (
                "behind_wifi_extender",
                "channel_freq",
                "connection_type",
                "ht_bonded_zone_commit_state",
                "mic_enabled",
                "secure_reg_state",
                "voice_config_state",
                "wireless_mode",
                "orientation",
                # 0 UNDEFINED, 1 ENABLED_AVAILABLE, 2 ENABLED_UNAVAILABLE,
                # 3 DISABLED_AVAILABLE, 4 DISABLED_UNAVAILABLE; other INVALID.
                "room_calibration_state",
                "available_headphone_sessions",
            ),
            int,
        ),
        **dict.fromkeys(("zone_name", "icon", "configuration", "config_mode"), _text),
        "more_info": parse_more_info,
        "last_changed_play_state": _last_changed_play_state,
        "settings_replication_state": _settings_replication_state,
        "available_room_calibration": _text,
        "active_zone_id": _text,
        "headphone_id": _text,
        "channel_map_set": _channel_map,
        "ht_sat_chan_map_set": _channel_map,
    },
    "ContentDirectory": {
        "system_update_id": int,
        "container_update_i_ds": parse_container_update_ids,
        **dict.fromkeys(
            (
                "favorites_update_id",
                "favorite_presets_update_id",
                "radio_favorites_update_id",
                "radio_location_update_id",
                "recently_played_update_id",
                "saved_queues_update_id",
                "share_list_update_id",
                "user_radio_update_id",
            ),
            _update_version,
        ),
        "browseable": _boolean,
        "share_index_in_progress": _boolean,
        "share_index_last_error": _text,
    },
    "AlarmClock": {
        "alarm_list_version": parse_update_version,
        "time_generation": int,
        **dict.fromkeys(
            ("date_format", "time_format", "time_zone", "daily_index_refresh_time"),
            _text,
        ),
        "time_server": _tokens,
    },
    "MusicServices": {"service_list_version": parse_update_version},
    "ZoneGroupTopology": {
        "available_software_update": _software_update,
        "alarm_run_sequence": _text,
        "areas_update_id": _text,
        "source_areas_update_id": _text,
        "netsettings_update_id": int,
        "muse_household_id": _text,
        "zone_group_name": _text,
        "zone_group_id": _text,
        "zone_player_uui_ds_in_group": _csv,
        "zone_group_state": _vanished_devices,
    },
    "RenderingControl": {
        "volume": _channel_ints,
        "mute": _channel_booleans,
        "loudness": _channel_booleans,
        "volume_db": _channel_ints,
        **dict.fromkeys(
            (
                "audio_delay",
                "audio_delay_left_rear",
                "audio_delay_right_rear",
                "bass",
                "treble",
                "dialog_level",
                "music_surround_level",
                "speaker_size",
                "sub_crossover",
                "sub_gain",
                "surround_level",
                "height_channel_level",
                "sub_polarity",
            ),
            int,
        ),
        **dict.fromkeys(
            (
                "headphone_connected",
                "night_mode",
                "output_fixed",
                "room_calibration_available",
                "room_calibration_enabled",
                "sonar_calibration_available",
                "sonar_enabled",
                "speech_enhance_enabled",
                "speech_enhance_enable",
                "sub_enabled",
                "supports_max_dialog_level",
                "supports_output_fixed",
                "surround_enabled",
                "surround_mode",
            ),
            _boolean,
        ),
        "preset_name_list": _csv,
    },
    "AVTransport": {
        **dict.fromkeys(
            (
                "alarm_running",
                "current_crossfade_mode",
                "direct_control_is_suspended",
                "restart_pending",
                "snooze_running",
            ),
            _boolean,
        ),
        **dict.fromkeys(
            (
                "transport_error_http_code",
                "alarm_id_running",
                "current_section",
                "current_track",
                "number_of_tracks",
                "queue_update_id",
                "sleep_timer_generation",
                "absolute_counter_position",
                "relative_counter_position",
            ),
            int,
        ),
        **dict.fromkeys(
            (
                "current_media_duration",
                "current_track_duration",
                "absolute_time_position",
                "relative_time_position",
            ),
            _duration,
        ),
        **dict.fromkeys(
            (
                "transport_error_description",
                "transport_error_uri",
                "direct_control_client_id",
                "direct_control_account_id",
                "record_storage_medium",
                "record_medium_write_status",
                "current_record_quality_mode",
                "alarm_logged_start_time",
                "current_play_mode",
                "playback_storage_medium",
                "transport_play_speed",
                "transport_state",
                "transport_status",
                "current_track_uri",
                "enqueued_transport_uri",
                "av_transport_uri",
                "next_track_uri",
                "next_av_transport_uri",
            ),
            _text,
        ),
        **dict.fromkeys(
            (
                "current_track_meta_data",
                "enqueued_transport_uri_meta_data",
                "av_transport_uri_meta_data",
                "next_track_meta_data",
                "next_av_transport_uri_meta_data",
            ),
            _metadata,
        ),
        **dict.fromkeys(
            (
                "current_transport_actions",
                "current_valid_play_modes",
                "possible_playback_storage_media",
                "possible_record_quality_modes",
                "possible_record_storage_media",
            ),
            _tokens,
        ),
    },
    "VirtualLineIn": {"current_track_meta_data": _direct_metadata},
    "Queue": {"curated": _boolean, "update_id": int, "queue_owner_id": _text},
    "ConnectionManager": {
        "current_connection_i_ds": _integer_list,
        "sink_protocol_info": _csv,
        "source_protocol_info": _csv,
    },
    "GroupManagement": {
        "group_coordinator_is_local": _boolean,
        "reset_volume_after": _boolean,
        "local_group_uuid": _text,
        "source_area_ids": _text,
        "volume_av_transport_uri": _text,
        "virtual_line_in_group_id": _text,
    },
    "SystemProperties": {
        "update_id": int,
        "update_idx": int,
        "voice_update_id": int,
    },
    "GroupRenderingControl": {
        "group_volume": int,
        "group_mute": _boolean,
        "group_volume_changeable": _boolean,
    },
    "AudioIn": {
        "audio_input_name": _text,
        "icon": _text,
        "line_in_connected": _boolean,
        "playing": _boolean,
        "left_line_in_level": int,
        "right_line_in_level": int,
    },
    "HTControl": {
        "tos_link_connected": _boolean,
        "ir_repeater_state": _text,
    },
}

_FIELD_NAMES = {
    "container_update_i_ds": "container_update_ids",
    "current_connection_i_ds": "current_connection_ids",
    "zone_player_uui_ds_in_group": "zone_player_uuids_in_group",
    "zone_group_state": "vanished_devices",
}


def parse_event_data(service_type, variables):
    """Decode known fields from a service event.

    The input is the legacy variables dict returned by parse_event_xml.
    Missing or invalid fields are omitted. Explicit empty lists and zero/false
    values are retained; durations and time positions are expressed in seconds.
    Unknown fields remain available in the original variables. The derived
    battery_info reflects charge state, not an exact power supply reading.
    """
    result = {}
    for name, parser in _EVENT_PARSERS.get(service_type, {}).items():
        if name not in variables:
            continue
        try:
            result[_FIELD_NAMES.get(name, name)] = parser(variables[name])
        except (TypeError, ValueError, csv.Error, XML.ParseError, SoCoException):
            continue

    if service_type == "DeviceProperties" and "more_info" in result:
        result["battery_info"] = _battery_info(result["more_info"])
    elif service_type == "AVTransport":
        description = result.get("transport_error_description")
        if description:
            code = _optional_value(description.partition(",")[0], int)
            if code is not None:
                result["transport_error_code"] = code
        uri = result.get("av_transport_uri")
        if (
            uri
            and uri.startswith("x-rincon:")
            and uri == result.get("current_track_uri")
        ):
            coordinator_uid = uri.partition(":")[2]
            if coordinator_uid:
                result["coordinator_uid"] = coordinator_uid
    return result
