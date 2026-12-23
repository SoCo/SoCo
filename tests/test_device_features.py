"""Tests for the feature flags advertised in a Sonos device description."""

import pytest

from soco.device_features import FEATURE_GROUP_TO_MAP, get_device_features
from soco.exceptions import NotSupportedException
from soco.xml import XML


def description(words, model_name="Sonos Playbar"):
    """Device description with only the requested feature words."""
    fields = "".join(
        f"<{key}>{value}</{key}>" for key, value in words.items() if value is not None
    )
    return (
        '<root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
        "<roomName>Room</roomName>"
        "<serialNum>00-11-22-33-44-55:E</serialNum>"
        f"<modelName>{model_name}</modelName>{fields}"
        "</device></root>"
    )


def decode(words):
    """Decode a representative device XML payload."""
    device = XML.fromstring(description(words)).find(
        "{urn:schemas-upnp-org:device-1-0}device"
    )
    return get_device_features(device)


@pytest.mark.parametrize(
    "words, enabled",
    [
        # Independently checked live deviceFeatures on a Play:1.
        (
            {
                "feature1": "0x0",
                "feature2": "0x00403332",
                "feature3": "0x0009380e",
                "feature4": "0x0",
                "zoneType": "9",
            },
            {
                "MONO_SPEAKER",
                "BUTTON_VOL_ROCKER",
                "BUTTON_PLAY_PAUSE",
                "WIFI_5GHZ",
                "WIFI_2GHZ",
                "ETHERNET",
                "WIFI",
                "STEREO_PAIR",
                "DUALBAND_STATION",
                "LED_STATUS",
                "CONTROLLER_CFG_SATELLITE",
                "WIRELESS_SONOSNET",
                "EQ_COLLECTION",
                "MUST_PAUSE_FOR_AUDIOCLIP",
                "LACKS_HI_RES_MUSIC",
            },
        ),
        # Independently checked live deviceFeatures on a Playbar.
        (
            {
                "feature1": "0x8000",
                "feature2": "0x30206772",
                "feature3": "0x00037008",
                "feature4": "0x0",
                "zoneType": "10",
            },
            {
                "2PORT_SWITCH",
                "BUTTON_MUTE",
                "BUTTON_VOL_ROCKER",
                "CONCURRENT_2GHZ_5GHZ",
                "EQ_COLLECTION",
                "ETHERNET",
                "HT_SOURCE",
                "IR_SENSOR",
                "IR_TRANSMITTER",
                "LED_MUTE",
                "LED_STATUS",
                "MUST_PAUSE_FOR_AUDIOCLIP",
                "ROOM_DETECTION_CHIRP",
                "TOSLINK_HT_IN",
                "WIFI",
                "WIFI_2GHZ",
                "WIFI_5GHZ",
                "WIRELESS_SONOSNET",
            },
        ),
        # Exercise high bits, modern flags and decimal input independently.
        (
            {
                "feature1": "16",
                "feature2": "0x88000000",
                "feature3": "0xa0000000",
                "feature4": "224",
            },
            {
                "INTERNAL_LINEIN",
                "REAR_LEDS",
                "12V_TRIGGER",
                "VIDEO_PLAYBACK",
                "HP_SWAP_TARGET",
                "SUPPORTS_HEADPHONE_LAN_PLAYBACK",
                "AREA_ZONE",
                "SUPPORTS_SPS_ORCHESTRATION",
            },
        ),
    ],
)
def test_named_flags(words, enabled):
    """Only individual native feature flags appear in the flat mapping."""
    features = decode(words)
    assert {key for key, value in features.items() if value} == enabled
    assert all(isinstance(value, bool) for value in features.values())
    assert "zoneType" not in features
    assert "AirPlayEnabled" not in features
    assert "AUDIO_OUT_MASK" not in features
    assert "HTAUDIO_IN_MASK" not in features


@pytest.mark.parametrize(
    "word, key, mask",
    [
        (word, key, mask)
        for word, flags in FEATURE_GROUP_TO_MAP.items()
        for key, mask in flags.items()
    ],
)
def test_single_flag(word, key, mask):
    """Each named bit is independent from all other flags and groups."""
    words = dict.fromkeys(FEATURE_GROUP_TO_MAP, "0")
    words[word] = str(mask)
    features = decode(words)
    assert {name for name, value in features.items() if value} == {key}


@pytest.mark.parametrize("invalid", [None, "", "garbage", "-1", "0x100000000"])
def test_missing_or_invalid_word(invalid):
    """Missing and malformed words differ from a reported zero."""
    features = decode(
        {"feature1": "0x1", "feature2": invalid, "feature3": "0", "feature4": "0"}
    )
    assert features["RCA_LINE_IN"] is True
    assert features["HT_SOURCE"] is None
    assert features["WIFI"] is None
    assert features["DOLBY_ATMOS"] is False
    assert features["AREA_ZONE"] is False


def test_features_share_speaker_info_cache(moco, requests_mock):
    """The existing description request fetches both caches."""
    moco._uid = "RINCON_TEST1400"
    url = moco.base_url + "/xml/device_description.xml"
    requests_mock.get(
        url, text=description({"feature2": "0x200000", "feature3": "0x800000"})
    )
    assert moco.speaker_info == {}
    assert moco.features["HT_SOURCE"] is True
    info = moco.get_speaker_info()
    assert requests_mock.call_count == 1
    assert set(info) == {
        "zone_name",
        "player_icon",
        "uid",
        "serial_number",
        "software_version",
        "hardware_version",
        "model_number",
        "model_name",
        "display_version",
        "mac_address",
    }

    features = moco.features
    features["HT_SOURCE"] = False
    features["invented"] = True
    assert moco.features["HT_SOURCE"] is True
    assert "invented" not in moco.features

    requests_mock.get(url, text=description({"feature2": "0"}))
    assert moco.get_speaker_info(refresh=True) is info
    assert requests_mock.call_count == 2
    assert moco.features["HT_SOURCE"] is False
    assert moco.features["DOLBY_ATMOS"] is None

    # A response with no device invalidates the previous feature values.
    requests_mock.get(url, text='<root xmlns="urn:schemas-upnp-org:device-1-0"/>')
    assert moco.get_speaker_info(refresh=True) is None
    assert moco.features["HT_SOURCE"] is None
    assert requests_mock.call_count == 3


def test_speaker_info_fetch_before_features(moco, requests_mock):
    """Loading the speaker info first also populates the features."""
    moco._uid = "RINCON_TEST1400"
    requests_mock.get(
        moco.base_url + "/xml/device_description.xml",
        text=description({"feature2": "0x200000"}),
    )
    moco.get_speaker_info()
    assert moco.features["HT_SOURCE"] is True
    assert requests_mock.call_count == 1


@pytest.mark.parametrize(
    "model, word, legacy, home_theater",
    [
        ("Sonos Playbar", None, True, True),
        ("Sonos Playbar", "invalid", True, True),
        ("Sonos Playbar", "0", True, False),
        ("Sonos Amp", None, True, True),
        ("Sonos Amp", "0x200000", True, True),
        ("Sonos Play:1", None, False, False),
        ("Sonos Play:1", "0", False, False),
        ("Future player", "0x200000", False, True),
    ],
)
def test_home_theater_source(moco, requests_mock, model, word, legacy, home_theater):
    """Use the native home theater flag, falling back only when unreadable."""
    moco._uid = "RINCON_TEST1400"
    requests_mock.get(
        moco.base_url + "/xml/device_description.xml",
        text=description({"feature2": word}, model),
    )
    assert moco.is_home_theater_source is home_theater
    assert moco.is_soundbar is legacy

    # An existing control must follow the new gate, not the legacy model test.
    moco.renderingControl.GetEQ.return_value = {"CurrentValue": "1"}
    assert moco.night_mode is (True if home_theater else None)
    if home_theater:
        moco.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "NightMode")]
        )
        moco.night_mode = False
        moco.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "NightMode"), ("DesiredValue", 0)]
        )
    else:
        moco.renderingControl.GetEQ.assert_not_called()
        with pytest.raises(NotSupportedException):
            moco.night_mode = False
        moco.renderingControl.SetEQ.assert_not_called()
    assert requests_mock.call_count == 1
