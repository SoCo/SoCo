"""Tests for the feature flags advertised in a Sonos device description."""

from unittest import mock

import pytest

from soco.core import requires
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
    "model, word, home_theater",
    [
        ("Sonos Playbar", None, True),
        ("Sonos Playbar", "invalid", True),
        ("Sonos Playbar", "0", False),
        ("Sonos Amp", None, True),
        ("Sonos Amp", "0x200000", True),
        ("Sonos Amp", "0", False),
        ("Sonos Play:1", None, False),
        ("Sonos Play:1", "0", False),
        ("Future player", "0x200000", True),
    ],
)
def test_home_theater_source(moco, requests_mock, model, word, home_theater):
    """Use the native home theater flag, falling back only when unreadable."""
    moco._uid = "RINCON_TEST1400"
    requests_mock.get(
        moco.base_url + "/xml/device_description.xml",
        text=description({"feature2": word}, model),
    )
    assert moco.is_home_theater_source is home_theater
    assert moco.is_soundbar is home_theater

    # An existing control must follow the feature flag.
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


def test_home_theater_fallback_refresh(moco, requests_mock):
    """A description refresh updates the model fallback and native flag."""
    moco._uid = "RINCON_TEST1400"
    url = moco.base_url + "/xml/device_description.xml"
    requests_mock.get(url, text=description({}, "Sonos Playbar"))
    assert moco.is_soundbar is True

    requests_mock.get(url, text=description({}, "Sonos Play:1"))
    moco.get_speaker_info(refresh=True)
    assert moco.is_soundbar is False

    requests_mock.get(url, text=description({"feature2": "0x200000"}, "New model"))
    moco.get_speaker_info(refresh=True)
    assert moco.is_soundbar is True


@pytest.mark.parametrize(
    "word, channel, is_subwoofer",
    [
        ("0x100000", None, True),
        ("0x100000", "SW", True),
        ("0", "SW", True),
        ("0", None, False),
        (None, "SW", True),
        ("invalid", "SW", True),
        (None, "LR", False),
    ],
)
def test_is_subwoofer(moco, requests_mock, word, channel, is_subwoofer):
    """A player is a Sub if bonded as one or if it reports the hardware flag."""
    moco._uid = "RINCON_TEST1400"
    requests_mock.get(
        moco.base_url + "/xml/device_description.xml",
        text=description({"feature2": word}),
    )
    with mock.patch.object(
        type(moco), "channel", new_callable=mock.PropertyMock, return_value=channel
    ):
        assert moco.is_subwoofer is is_subwoofer
    # The device description isn't needed if the topology identifies the Sub.
    assert requests_mock.call_count == (0 if channel == "SW" else 1)


@pytest.mark.parametrize(
    "model, word, channel_map, has_subwoofer, poll",
    [
        ("New amplifier", "0x4000000", None, True, False),
        ("Sonos Amp", "0", None, False, True),
        ("Sonos Amp", None, None, True, False),
        ("Sonos Amp", "invalid", None, True, False),
        ("Sonos Playbar", "0", "RINCON_TEST:SW", True, True),
        ("Sonos Playbar", None, "RINCON_TEST:SW", True, True),
        ("Sonos Playbar", "0", "RINCON_TEST:LR", False, True),
        ("Sonos Playbar", None, None, False, True),
    ],
)
def test_has_subwoofer(
    moco, requests_mock, model, word, channel_map, has_subwoofer, poll
):
    """Use the wired connection flag without changing bonded Sub detection."""
    moco._uid = "RINCON_TEST1400"
    requests_mock.get(
        moco.base_url + "/xml/device_description.xml",
        text=description({"feature1": word}, model),
    )
    moco._ht_sat_chan_map = channel_map
    zone_group_state = mock.Mock()
    with mock.patch.object(
        type(moco),
        "zone_group_state",
        new_callable=mock.PropertyMock,
        return_value=zone_group_state,
    ):
        assert moco.has_subwoofer is has_subwoofer
    if poll:
        zone_group_state.poll.assert_called_once_with(moco)
    else:
        zone_group_state.poll.assert_not_called()


@pytest.mark.parametrize(
    "model, word, supported",
    [
        ("New amplifier", "0x10", True),
        ("Sonos Sub", "0x10", True),
        ("Sonos Amp", "0", False),
        ("Sonos Amp", None, True),
        ("Sonos Amp", "invalid", True),
        ("Sonos Playbar", "0", False),
        ("Sonos Playbar", None, False),
    ],
)
def test_sub_crossover(moco, requests_mock, model, word, supported):
    """Read and write crossover only when the native flag or legacy Amp allows."""
    moco._uid = "RINCON_TEST1400"
    requests_mock.get(
        moco.base_url + "/xml/device_description.xml",
        text=description({"feature3": word}, model),
    )
    assert moco.supports_sub_crossover is supported
    moco.renderingControl.GetEQ.assert_not_called()
    moco.renderingControl.GetEQ.return_value = {"CurrentValue": "80"}
    assert moco.sub_crossover == (80 if supported else None)

    if supported:
        moco.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SubCrossover")]
        )
        for invalid in (-1, 1, 49, 111):
            with pytest.raises(ValueError):
                moco.sub_crossover = invalid
        moco.renderingControl.SetEQ.assert_not_called()
        # A Sub can report 0, so it must be possible to restore it.
        for frequency in (0, 50, 90, 110):
            moco.sub_crossover = frequency
            moco.renderingControl.SetEQ.assert_called_with(
                [
                    ("InstanceID", 0),
                    ("EQType", "SubCrossover"),
                    ("DesiredValue", frequency),
                ]
            )
    else:
        moco.renderingControl.GetEQ.assert_not_called()
        with pytest.raises(NotSupportedException):
            moco.sub_crossover = 90
        moco.renderingControl.SetEQ.assert_not_called()


def test_requires_feature():
    """A flag can be absent or change after refreshing the description."""

    class Player:
        @requires(feature="HEIGHT_CHANNEL_TUNING")
        @property
        def level(self):
            """Current height level."""
            return self._level

        @level.setter
        @requires(feature="HEIGHT_CHANNEL_TUNING")
        def level(self, value):
            self._level = value

    player = Player()
    for flag in (None, False):
        player.features = {"HEIGHT_CHANNEL_TUNING": flag}
        assert player.level is None
        with pytest.raises(NotSupportedException, match="does not support level"):
            player.level = 5
        assert not hasattr(player, "_level")

    player.features["HEIGHT_CHANNEL_TUNING"] = True
    player.level = 5
    assert player.level == 5
    assert Player.level.__doc__ == "Current height level."


def test_requires_subwoofer(moco):
    """Recheck the room topology on every read and write."""
    with mock.patch.object(
        type(moco), "has_subwoofer", new_callable=mock.PropertyMock
    ) as has_sub:
        has_sub.return_value = False
        assert moco.sub_gain is None
        with pytest.raises(NotSupportedException, match="does not support sub_gain"):
            moco.sub_gain = 2
        moco.renderingControl.GetEQ.assert_not_called()
        moco.renderingControl.SetEQ.assert_not_called()

        has_sub.return_value = True
        moco.renderingControl.GetEQ.return_value = {"CurrentValue": "2"}
        assert moco.sub_gain == 2
        moco.sub_gain = 3
        moco.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SubGain"), ("DesiredValue", 3)]
        )


def test_requires_exactly_one_check():
    with pytest.raises(TypeError):
        requires()
    with pytest.raises(TypeError):
        requires("has_subwoofer", feature="SUB")
