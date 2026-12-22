"""Hardware capabilities advertised in the Sonos device description."""

from typing import NamedTuple

# Legacy descriptions without feature2.
SOUNDBARS = (
    "arc",
    "arc sl",
    "arc ultra",
    "beam",
    "beam sl",
    "beam ultra",
    "playbase",
    "playbar",
    "ray",
    "sonos amp",
)


class Capabilities(NamedTuple):
    """Immutable hardware snapshot available through :attr:`soco.SoCo.capabilities`.

    Pairing also depends on the other player and room configuration.
    Voice configuration, microphone state and Trueplay tuning are separate.
    """

    supports_hdmi: bool
    supports_earc: bool
    supports_fixed_output: bool
    supports_speaker_output: bool
    supports_sub_output: bool
    supports_usb_ethernet: bool
    supports_button_controls: bool
    is_subwoofer: bool
    is_home_theater_source: bool
    supports_voice: bool
    supports_ble: bool
    has_microphone: bool
    supports_stereo_pair: bool
    supports_satellite: bool
    can_be_surround: bool
    supports_eq_balance: bool
    is_portable: bool
    supports_speaker_detection: bool
    supports_self_trueplay: bool
    has_status_led: bool
    has_mute_led: bool
    supports_height_channel_tuning: bool
    supports_dual_mono: bool
    supports_dolby_atmos: bool
    is_wakeable: bool
    supports_flex_surrounds: bool


def _word(device, name):
    """Read a decimal or hexadecimal word and distinguish absence from zero."""
    if device is None:
        return None
    value = device.findtext("{urn:schemas-upnp-org:device-1-0}" + name)
    if value:
        try:
            result = int(value, 0)
            if 0 <= result <= 0xFFFFFFFF:
                return result
        except ValueError:
            pass
    return None


def _parse_capabilities(device, model_name):
    """Decode the controller's device flags, retaining legacy model fallbacks."""
    f1 = _word(device, "feature1")
    f2 = _word(device, "feature2")
    f3 = _word(device, "feature3") or 0
    zone_type = _word(device, "zoneType")
    model = (model_name or "").lower()
    # Keep missing words distinct from explicit zero values.
    sub_output = model.endswith("sonos amp") if f1 is None else bool(f1 & (1 << 26))
    theater = model.endswith(SOUNDBARS) if f2 is None else bool(f2 & (1 << 21))
    f1 = f1 or 0
    f2 = f2 or 0
    is_sub = bool(f2 & (1 << 20))
    return Capabilities(
        supports_hdmi=bool(f1 & 0x6000),
        supports_earc=bool(f1 & (1 << 13)),
        supports_fixed_output=bool(f1 & (1 << 16)),
        supports_speaker_output=bool(f1 & (1 << 24)),
        supports_sub_output=sub_output,
        supports_usb_ethernet=bool(f2 & (1 << 11)),
        supports_button_controls=bool(f2 & 0x15000),
        is_subwoofer=is_sub,
        is_home_theater_source=theater,
        supports_voice=bool(f2 & (1 << 23)),
        supports_ble=bool(f2 & (1 << 24)),
        has_microphone=bool(f2 & (1 << 26)),
        supports_stereo_pair=bool(f3 & (1 << 1)),
        supports_satellite=bool(f3 & 0x44),
        can_be_surround=bool(zone_type == 7 or (not is_sub and f3 & (1 << 2))),
        supports_eq_balance=bool(f3 & (1 << 5)),
        is_portable=bool(f3 & (1 << 7)),
        supports_speaker_detection=bool(f3 & (1 << 9)),
        supports_self_trueplay=bool(f3 & (1 << 10)),
        has_status_led=bool(f3 & (1 << 16)),
        has_mute_led=bool(f3 & (1 << 17)),
        supports_height_channel_tuning=bool(f3 & (1 << 20)),
        supports_dual_mono=bool(f3 & (1 << 21)),
        supports_dolby_atmos=bool(f3 & (1 << 23)),
        is_wakeable=bool(f3 & (1 << 25)),
        supports_flex_surrounds=bool(f3 & (1 << 30)),
    )
