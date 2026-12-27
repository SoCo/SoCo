"""Semantic decoders for Sonos UPnP event variables."""

import csv
import re
from copy import deepcopy
from typing import Dict, List, NamedTuple, Optional, Tuple, Union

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
    """Playback state and the independent native state flags.

    A flag is None when the event contains an unrecognized token. S1 speakers
    don't send ``lan_swappable``, so it is None for them.
    """

    state: str
    unplayable: Optional[bool]
    member: Optional[bool]
    no_content: Optional[bool]
    lan_swappable: Optional[bool] = None


class QueueData(NamedTuple):
    """Fields reported for one queue in a Queue notification."""

    update_id: Optional[int] = None
    curated: Optional[bool] = None
    queue_owner_id: Optional[str] = None


class EventData:
    """Typed values from a single notification, without polling or merging events.

    Missing or invalid fields default to None. Use the original event variables
    to distinguish a missing field from an explicit empty value. Volume and
    mute refer to the group for GroupRenderingControl and the speaker for
    RenderingControl. Durations and time positions are expressed in seconds.
    """

    # DeviceProperties
    active_zone_id: Optional[str] = None
    air_play_enabled: Optional[bool] = None
    alexa_cbl_supported: Optional[bool] = None
    available_headphone_sessions: Optional[int] = None
    available_room_calibration: Optional[str] = None
    battery_info: Optional[Dict[str, Union[int, str]]] = None
    behind_wifi_extender: Optional[int] = None
    channel_freq: Optional[int] = None
    channel_map_set: Optional[Dict[str, Tuple[str, ...]]] = None
    config_mode: Optional[str] = None
    configuration: Optional[str] = None
    connection_type: Optional[int] = None
    eth_link: Optional[bool] = None
    has_configured_ssid: Optional[bool] = None
    hdmi_cec_available: Optional[bool] = None
    headphone_id: Optional[str] = None
    ht_bonded_zone_commit_state: Optional[int] = None
    ht_sat_chan_map_set: Optional[Dict[str, Tuple[str, ...]]] = None
    icon: Optional[str] = None
    is_bridge: Optional[bool] = None
    is_idle: Optional[bool] = None
    is_visible: Optional[bool] = None
    last_changed_play_state: Optional[LastChangedPlayState] = None
    mic_enabled: Optional[bool] = None
    more_info: Optional[Dict[str, Union[int, str]]] = None
    orientation: Optional[int] = None
    player_name: Optional[str] = None
    room_calibration_state: Optional[int] = None
    secure_reg_state: Optional[int] = None
    settings_replication_state: Optional[Tuple[UpdateVersion, ...]] = None
    supports_audio_clip: Optional[bool] = None
    supports_audio_in: Optional[bool] = None
    svc_active: Optional[bool] = None
    tv_configuration_error: Optional[bool] = None
    voice_service_configured: Optional[bool] = None
    wifi_enabled: Optional[bool] = None
    wireless_mode: Optional[int] = None

    # ContentDirectory
    browseable: Optional[bool] = None
    container_update_ids: Optional[Dict[str, int]] = None
    favorite_presets_update_id: Optional[UpdateVersion] = None
    favorites_update_id: Optional[UpdateVersion] = None
    radio_favorites_update_id: Optional[UpdateVersion] = None
    radio_location_update_id: Optional[UpdateVersion] = None
    recently_played_update_id: Optional[UpdateVersion] = None
    saved_queues_update_id: Optional[UpdateVersion] = None
    share_index_in_progress: Optional[bool] = None
    share_index_last_error: Optional[str] = None
    share_list_update_id: Optional[UpdateVersion] = None
    system_update_id: Optional[int] = None
    user_radio_update_id: Optional[UpdateVersion] = None

    # AlarmClock
    alarm_list_version: Optional[UpdateVersion] = None
    daily_index_refresh_time: Optional[str] = None
    date_format: Optional[str] = None
    time_format: Optional[str] = None
    time_generation: Optional[int] = None
    time_server: Optional[Tuple[str, ...]] = None
    time_zone: Optional[str] = None

    # MusicServices
    service_list_version: Optional[UpdateVersion] = None

    # ZoneGroupTopology
    alarm_run_sequence: Optional[str] = None
    areas_update_id: Optional[str] = None
    available_software_update: Optional[Dict[str, str]] = None
    muse_household_id: Optional[str] = None
    netsettings_update_id: Optional[int] = None
    source_areas_update_id: Optional[str] = None
    vanished_devices: Optional[Tuple[VanishedDevice, ...]] = None
    zone_group_id: Optional[str] = None
    zone_group_name: Optional[str] = None
    zone_player_uuids_in_group: Optional[Tuple[str, ...]] = None

    # RenderingControl
    audio_delay: Optional[int] = None
    audio_delay_left_rear: Optional[int] = None
    audio_delay_right_rear: Optional[int] = None
    balance: Optional[Tuple[int, int]] = None
    bass: Optional[int] = None
    dialog_mode: Optional[bool] = None
    fixed_volume: Optional[bool] = None
    headphone_connected: Optional[bool] = None
    height_channel_level: Optional[int] = None
    loudness: Optional[bool] = None
    loudness_channels: Optional[Dict[str, bool]] = None
    mute: Optional[bool] = None
    mute_channels: Optional[Dict[str, bool]] = None
    night_mode: Optional[bool] = None
    preset_name_list: Optional[Tuple[str, ...]] = None
    room_calibration_available: Optional[bool] = None
    room_calibration_enabled: Optional[bool] = None
    sonar_calibration_available: Optional[bool] = None
    sonar_enabled: Optional[bool] = None
    speaker_size: Optional[int] = None
    speech_enhance_enabled: Optional[bool] = None
    speech_enhance_level: Optional[int] = None
    sub_crossover: Optional[int] = None
    sub_enabled: Optional[bool] = None
    sub_gain: Optional[int] = None
    sub_polarity: Optional[int] = None
    supports_fixed_volume: Optional[bool] = None
    supports_max_dialog_level: Optional[bool] = None
    surround_enabled: Optional[bool] = None
    surround_full_volume_enabled: Optional[int] = None
    surround_volume_music: Optional[int] = None
    surround_volume_tv: Optional[int] = None
    treble: Optional[int] = None
    trueplay: Optional[bool] = None
    volume: Optional[int] = None
    volume_channels: Optional[Dict[str, int]] = None
    volume_db: Optional[int] = None
    volume_db_channels: Optional[Dict[str, int]] = None

    # AVTransport
    absolute_counter_position: Optional[int] = None
    absolute_time_position: Optional[float] = None
    alarm_id_running: Optional[int] = None
    alarm_logged_start_time: Optional[str] = None
    alarm_running: Optional[bool] = None
    av_transport_uri: Optional[str] = None
    av_transport_uri_meta_data: Optional[DidlObject] = None
    available_actions: Optional[List[str]] = None
    coordinator_uid: Optional[str] = None
    cross_fade: Optional[bool] = None
    current_media_duration: Optional[float] = None
    current_record_quality_mode: Optional[str] = None
    current_section: Optional[int] = None
    current_track: Optional[int] = None
    current_track_duration: Optional[float] = None
    current_track_meta_data: Optional[DidlObject] = None
    current_track_uri: Optional[str] = None
    current_valid_play_modes: Optional[Tuple[str, ...]] = None
    direct_control_account_id: Optional[str] = None
    direct_control_client_id: Optional[str] = None
    direct_control_is_suspended: Optional[bool] = None
    enqueued_transport_uri: Optional[str] = None
    enqueued_transport_uri_meta_data: Optional[DidlObject] = None
    next_av_transport_uri: Optional[str] = None
    next_av_transport_uri_meta_data: Optional[DidlObject] = None
    next_track_meta_data: Optional[DidlObject] = None
    next_track_uri: Optional[str] = None
    number_of_tracks: Optional[int] = None
    play_mode: Optional[str] = None
    playback_storage_medium: Optional[str] = None
    possible_playback_storage_media: Optional[Tuple[str, ...]] = None
    possible_record_quality_modes: Optional[Tuple[str, ...]] = None
    possible_record_storage_media: Optional[Tuple[str, ...]] = None
    queue_update_id: Optional[int] = None
    record_medium_write_status: Optional[str] = None
    record_storage_medium: Optional[str] = None
    relative_counter_position: Optional[int] = None
    relative_time_position: Optional[float] = None
    repeat: Optional[Union[bool, str]] = None
    restart_pending: Optional[bool] = None
    shuffle: Optional[bool] = None
    sleep_timer_generation: Optional[int] = None
    snooze_running: Optional[bool] = None
    transport_error_code: Optional[int] = None
    transport_error_description: Optional[str] = None
    transport_error_http_code: Optional[int] = None
    transport_error_uri: Optional[str] = None
    transport_play_speed: Optional[str] = None
    transport_state: Optional[str] = None
    transport_status: Optional[str] = None

    # Queue
    curated: Optional[bool] = None
    queue_owner_id: Optional[str] = None
    queues: Optional[Dict[str, QueueData]] = None
    update_id: Optional[int] = None

    # ConnectionManager
    current_connection_ids: Optional[Tuple[int, ...]] = None
    sink_protocol_info: Optional[Tuple[str, ...]] = None
    source_protocol_info: Optional[Tuple[str, ...]] = None

    # GroupManagement
    is_coordinator: Optional[bool] = None
    local_group_uuid: Optional[str] = None
    reset_volume_after: Optional[bool] = None
    source_area_ids: Optional[str] = None
    virtual_line_in_group_id: Optional[str] = None
    volume_av_transport_uri: Optional[str] = None

    # SystemProperties
    update_idx: Optional[int] = None
    voice_update_id: Optional[int] = None

    # GroupRenderingControl
    group_volume_changeable: Optional[bool] = None

    # AudioIn
    audio_input_name: Optional[str] = None
    left_line_in_level: Optional[int] = None
    line_in_attributes: Optional[Tuple[str, str]] = None
    line_in_connected: Optional[bool] = None
    line_in_level: Optional[Tuple[int, int]] = None
    playing: Optional[bool] = None
    right_line_in_level: Optional[int] = None

    # HTControl
    ir_repeater_state: Optional[str] = None
    tos_link_connected: Optional[bool] = None

    @property
    def dialog_level(self) -> Optional[bool]:
        """Alias for dialog_mode. See speech_enhance_level for the number."""
        return self.dialog_mode

    @property
    def surround_mode(self) -> Optional[int]:
        """Alias for surround_full_volume_enabled."""
        return self.surround_full_volume_enabled

    @property
    def surround_level(self) -> Optional[int]:
        """Alias for surround_volume_tv."""
        return self.surround_volume_tv

    @property
    def music_surround_level(self) -> Optional[int]:
        """Alias for surround_volume_music."""
        return self.surround_volume_music


def _csv(value):
    """Decode a UPnP comma list with backslash-escaped commas and backslashes."""
    reader = csv.reader(
        [value or ""], escapechar="\\", quoting=csv.QUOTE_NONE, strict=True
    )
    return tuple(next(reader))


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
    # Newer software may add more fields, so ignore any that aren't known
    state, unplayable, member, no_content, *extra = _csv(value)
    return LastChangedPlayState(
        state,
        _state_flag(unplayable, "UNPLAYABLE"),
        _state_flag(member, "MEMBER"),
        _state_flag(no_content, "NO-CONTENT"),
        _state_flag(extra[0], "LAN-SWAPPABLE") if extra else None,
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
                "secure_reg_state",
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
        "invisible": lambda value: not _boolean(value),
        "voice_config_state": lambda value: bool(int(value)),
        "mic_enabled": lambda value: bool(int(value)),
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
                "surround_mode",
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
            ),
            _boolean,
        ),
        "preset_name_list": _csv,
    },
    "AVTransport": {
        "current_transport_actions": lambda value: [
            action.split("_")[-1] for action in _tokens(value)
        ],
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
    "volume": "volume_channels",
    "volume_db": "volume_db_channels",
    "mute": "mute_channels",
    "loudness": "loudness_channels",
    "container_update_i_ds": "container_update_ids",
    "current_connection_i_ds": "current_connection_ids",
    "zone_player_uui_ds_in_group": "zone_player_uuids_in_group",
    "zone_group_state": "vanished_devices",
    "zone_name": "player_name",
    "is_zone_bridge": "is_bridge",
    "invisible": "is_visible",
    "voice_config_state": "voice_service_configured",
    "current_play_mode": "play_mode",
    "current_crossfade_mode": "cross_fade",
    "current_transport_actions": "available_actions",
    "output_fixed": "fixed_volume",
    "supports_output_fixed": "supports_fixed_volume",
    "surround_level": "surround_volume_tv",
    "music_surround_level": "surround_volume_music",
    "surround_mode": "surround_full_volume_enabled",
    "dialog_level": "speech_enhance_level",
    "speech_enhance_enable": "speech_enhance_enabled",
    "group_volume": "volume",
    "group_mute": "mute",
    "group_coordinator_is_local": "is_coordinator",
}


def _rendering_control(data: EventData):
    if data.volume_channels is not None:
        data.volume = data.volume_channels.get("Master")
        if "LF" in data.volume_channels and "RF" in data.volume_channels:
            data.balance = (data.volume_channels["LF"], data.volume_channels["RF"])
    if data.volume_db_channels is not None:
        data.volume_db = data.volume_db_channels.get("Master")
    if data.mute_channels is not None:
        data.mute = data.mute_channels.get("Master")
    if data.loudness_channels is not None:
        data.loudness = data.loudness_channels.get("Master")
    if data.speech_enhance_level is not None:
        data.dialog_mode = bool(data.speech_enhance_level)
    if data.room_calibration_available is not False:
        data.trueplay = data.room_calibration_enabled


def _transport(data: EventData):
    if data.play_mode is not None:
        # core imports the event listener during initialization.
        from .core import PLAY_MODES  # pylint: disable=import-outside-toplevel

        data.shuffle, data.repeat = PLAY_MODES.get(data.play_mode, (None, None))
    if data.transport_error_description:
        code = data.transport_error_description.partition(",")[0]
        data.transport_error_code = _optional_value(code, int)
    uri = data.av_transport_uri
    if uri and uri.startswith("x-rincon:") and uri == data.current_track_uri:
        data.coordinator_uid = uri.partition(":")[2] or None


def _decoded_fields(service_type, variables):
    for name, parser in _EVENT_PARSERS.get(service_type, {}).items():
        if name not in variables:
            continue
        try:
            value = parser(variables[name])
        except (TypeError, ValueError, csv.Error, XML.ParseError, SoCoException):
            continue
        yield _FIELD_NAMES.get(name, name), value


def parse_event_data(service_type, variables, queues=None) -> EventData:
    """Decode a single service notification without changing its raw values."""
    data = EventData()
    for name, value in _decoded_fields(service_type, variables):
        setattr(data, name, value)

    if service_type == "DeviceProperties":
        if data.more_info is not None:
            data.battery_info = _battery_info(data.more_info)
        if data.voice_service_configured is False:
            data.mic_enabled = None
    elif service_type == "RenderingControl":
        _rendering_control(data)
    elif service_type == "AVTransport":
        _transport(data)
    elif service_type == "AudioIn":
        if data.left_line_in_level is not None and data.right_line_in_level is not None:
            data.line_in_level = (data.left_line_in_level, data.right_line_in_level)
        if data.audio_input_name is not None and data.icon is not None:
            data.line_in_attributes = (data.audio_input_name, data.icon)
    elif service_type == "Queue" and queues:
        data.queues = {
            key: QueueData(**dict(_decoded_fields("Queue", fields)))
            for key, fields in queues.items()
        }
    return data
