# pylint: disable=protected-access
"""Features reported by a Sonos Device."""


FEATURE1_MAP = {
    'RCA_LINE_IN': 0x1,
    '35MM_LINE_IN': 0x2,
    'DOCK_ANALOG_IN': 0x4,
    'USB_LINEIN': 0x8,
    'INTERNAL_LINEIN': 0x10,
    'HTAUDIO_IN_MASK': 0xFF00,
    'TOSLINK_HT_IN': 0x8000,
    'HDMI_ARC': 0x4000,
    'HDMI_EARC': 0x2000,
    'AUDIO_OUT_MASK': 0xFFFF0000,
    'RCA_LINE_OUT': 0x10000,
    '35MM_LINE_OUT': 0x20000,
    'COAX_DIGITAL_OUT': 0x100000,
    'TOSLINK_DIGITAL_OUT': 0x200000,
    'SPEAKER_OUT': 0x1000000,
    'HEADPHONE_OUT': 0x2000000,
    'SUB_OUT': 0x4000000
}


FEATURE2_MAP = {
    'WIFI': 0x10,
    'ETHERNET': 0x20,
    '2PORT_SWITCH': 0x40,
    '4PORT_SWITCH': 0x80,
    'WIFI_2GHZ': 0x100,
    'WIFI_5GHZ': 0x200,
    'CONCURRENT_2GHZ_5GHZ': 0x400,
    'USB_ETHERNET': 0x800,
    'BUTTON_PLAY_PAUSE': 0x1000,
    'BUTTON_VOL_ROCKER': 0x2000,
    'BUTTON_MUTE': 0x4000,
    'BUTTON_JOIN': 0x8000,
    'CAPTOUCH_ABC': 0x10000,
    'BUTTON_WIFIBT_MODE': 0x20000,
    'CAPTOUCH_JOIN': 0x40000,
    'MICROPHONE_SWITCH': 0x80000,
    'SUB': 0x100000,
    'HT_SOURCE': 0x200000,
    'MONO_SPEAKER': 0x400000,
    'VOICE': 0x800000,
    'BLE': 0x1000000,
    'BTCLASSIC': 0x2000000,
    'MICROPHONE': 0x4000000,
    'REAR_LEDS': 0x8000000,
    'IR_SENSOR': 0x10000000,
    'IR_TRANSMITTER': 0x20000000,
    'NFC_SENSOR': 0x40000000,
    '12V_TRIGGER': 0x80000000
}



FEATURE3_MAP = {
    'EXTENDER': 0x1,
    'STEREO_PAIR': 0x2,
    'CONTROLLER_CFG_SATELLITE': 0x4,
    'EQ_COLLECTION': 0x8,
    'TUNABLE_CROSSOVER': 0x10,
    'EQ_BALANCE': 0x20,
    'CUSTOM_SATELLITE': 0x40,
    'PORTABLE': 0x80,
    'THIRDPARTY': 0x100,
    'DETECT_SPEAKERS': 0x200,
    'SELF_TRUEPLAY': 0x400,
    'DUALBAND_STATION': 0x800,
    'WIRELESS_SONOSNET': 0x1000,
    'MUST_PAUSE_FOR_AUDIOCLIP': 0x2000,
    'ROOM_DETECTION_CHIRP': 0x4000,
    'SWAP_INITIATOR': 0x8000,
    'LED_STATUS': 0x10000,
    'LED_MUTE': 0x20000,
    'BLE_DISCONNECT_SCAN': 0x40000,
    'LACKS_HI_RES_MUSIC': 0x80000,
    'HEIGHT_CHANNEL_TUNING': 0x100000,
    'DUAL_MONO': 0x200000,
    'WIDEVINE': 0x400000,
    'DOLBY_ATMOS': 0x800000,
    'ATE': 0x1000000,
    'WAKEABLE': 0x2000000,
    'HLS_V7': 0x4000000,
    'MUSE_OVER_BLE': 0x8000000,
    'VIDEO_PLAYBACK': 0x20000000,
    'SUPPORTS_FLEXIBLE_SURROUNDS': 0x40000000,
    'HP_SWAP_TARGET': 0x80000000
}



FEATURE4_MAP = {
    'EPHEMERAL_PLAYER': 0x1,
    'RECONFIGURABLE_OUTPUTS': 0x2,
    'AUTOMATIC_WIRED_SOFTAP': 0x4,
    'EPHEMERAL_BONDING': 0x8,
    'IS_HEADPHONE_MEDIAPLAYER': 0x10,
    'SUPPORTS_HEADPHONE_LAN_PLAYBACK': 0x20,
    'AREA_ZONE': 0x40,
    'SUPPORTS_SPS_ORCHESTRATION': 0x80
}



FEATURE_GROUP_TO_MAP = {
    'feature1': FEATURE1_MAP,
    'feature2': FEATURE2_MAP,
    'feature3': FEATURE3_MAP,
    'feature4': FEATURE4_MAP,
    'zoneType': {}
}



def _find_feature_word(device, name):
    """Return a valid unsigned word or None for missing or invalid data."""
    value = device.findtext("{urn:schemas-upnp-org:device-1-0}" + name)
    try:
        result = int(value, 0)
    except (TypeError, ValueError):
        return None
    return result if 0 <= result <= 0xFFFFFFFF else None



def decode_device_features(feature_values):
    features = {}
    for feature, value in feature_values.items():
        feature_map = FEATURE_GROUP_TO_MAP[feature]
        feature_keys = list(feature_map.keys())
        for key in feature_keys:
            supported = bool(value & feature_map[key])
            features[key] = supported
    return features



def get_device_features(device):
    feature_values = {}
    for key in ("feature1", "feature2", "feature3", "feature4", "zoneType"):
        value = _find_feature_word(device, key)
        if value is not None:
            feature_values[key] = value
    features = decode_device_features(feature_values)
    return features


