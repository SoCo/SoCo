# pylint: disable=fixme, protected-access
"""The core module contains the SoCo class that implements
the main entry to the SoCo functionality
"""

import datetime
import ipaddress
import logging
import re
import socket
import urllib.parse
from functools import wraps
from typing import Dict, List, Literal, Optional, Set, Tuple, Union
from xml.parsers.expat import ExpatError
from xml.sax.saxutils import escape

import requests
import xmltodict
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ConnectTimeout, ReadTimeout

from . import config, update
from .data_structures import (
    DidlFavorite,
    DidlMusicTrack,
    DidlObject,
    DidlPlaylistContainer,
    DidlResource,
    Queue,
    SearchResult,
    playlist_track_from_queue,
    to_didl_string,
)
from .data_structures_entry import from_didl_string
from .device_features import get_device_features
from .exceptions import (
    DIDLMetadataError,
    NotSupportedException,
    SoCoException,
    SoCoNotVisibleException,
    SoCoSlaveException,
    SoCoUPnPException,
)
from .favorites import Favorites
from .groups import ZoneGroup
from .music_library import MusicLibrary
from .services import (
    AlarmClock,
    AudioIn,
    AVTransport,
    ContentDirectory,
    DeviceProperties,
    GroupManagement,
    GroupRenderingControl,
    HTControl,
    MR_ConnectionManager,
    MS_ConnectionManager,
    MusicServices,
    QPlay,
    RenderingControl,
    SystemProperties,
    VirtualLineIn,
    ZoneGroupTopology,
)
from .services import Queue as QueueService
from .uri import (  # noqa: F401  # pylint: disable=unused-import
    MUSIC_SRC_AIRPLAY,
    MUSIC_SRC_LIBRARY,
    MUSIC_SRC_LINE_IN,
    MUSIC_SRC_NONE,
    MUSIC_SRC_RADIO,
    MUSIC_SRC_SPOTIFY_CONNECT,
    MUSIC_SRC_TV,
    MUSIC_SRC_UNKNOWN,
    MUSIC_SRC_WEB_FILE,
    SOURCES,
    service_account_from_uri,
)
from .utils import (
    camel_to_underscore,
    really_utf8,
)
from .xml import XML
from .zonegroupstate import SUB_CHANNELS, ZoneGroupState, parse_channel_map

AUDIO_INPUT_FORMATS = {
    0: "No input connected",
    2: "Stereo",
    7: "Dolby 2.0",
    18: "Dolby 5.1",
    21: "No input",
    22: "No audio",
    59: "Dolby Atmos (DD+)",
    61: "Dolby Atmos (TrueHD)",
    63: "Dolby Atmos (MAT 2.0)",
    33554434: "PCM 2.0",
    33554454: "PCM 2.0 no audio",
    33554488: "Dolby 2.0",
    33554490: "Dolby Digital Plus 2.0",
    33554492: "Dolby TrueHD 2.0",
    33554494: "Dolby Multichannel PCM 2.0",
    84934658: "Multichannel PCM 5.1",
    84934713: "Dolby 5.1",
    84934714: "Dolby Digital Plus 5.1",
    84934716: "Dolby TrueHD 5.1",
    84934718: "Dolby Multichannel PCM 5.1",
    84934721: "DTS 5.1",
    118489090: "Multichannel PCM 7.1",
    118489146: "Dolby Digital Plus 7.1",
    118489148: "Dolby TrueHD 7.1",
}


# The low 16 bits of HTAudioIn identify the native stream format.
_AUDIO_INPUT_CODECS = {
    2: "PCM",
    # PCM that carries no audio, labelled as in AUDIO_INPUT_FORMATS
    22: "PCM",
    56: "Dolby",
    57: "Dolby",
    58: "Dolby Digital Plus",
    59: "Dolby Atmos (DD+)",
    60: "Dolby TrueHD",
    61: "Dolby Atmos (TrueHD)",
    62: "Dolby Multichannel PCM",
    63: "Dolby Atmos (MAT)",
    64: "MPEG AAC",
    65: "DTS",
    66: "DTS",
    67: "DTS",
}


def _decode_audio_input_format(format_code):
    """Decode a packed native home theater input format."""
    # Keep the existing format labels, including legacy unencoded values.
    if format_code in AUDIO_INPUT_FORMATS:
        return AUDIO_INPUT_FORMATS[format_code]

    codec = format_code & 0xFFFF
    ground_channels = format_code >> 24
    lfe_channels = (format_code >> 20) & 0xF
    height_channels = (format_code >> 16) & 0xF

    # Native firmware identifies these as non-audio input states.
    if codec in (0, 19, 20, 21):
        return "No input" if codec in (0, 21) else "No audio"
    if codec == 1 or 23 <= codec <= 55:
        return "Unsupported"

    if codec not in _AUDIO_INPUT_CODECS:
        message = f"Unknown audio input format: {format_code}"
        _LOG.debug(message)
        return message

    label = _AUDIO_INPUT_CODECS[codec]
    if codec in (2, 22) and ground_channels + lfe_channels + height_channels > 2:
        label = "Multichannel PCM"
    suffix = " no audio" if codec == 22 else ""

    if not (ground_channels or lfe_channels or height_channels):
        return label + suffix

    channels = f"{ground_channels}.{lfe_channels}"
    if height_channels:
        channels = f"{channels}.{height_channels}"
    return f"{label} {channels}{suffix}"


_LOG = logging.getLogger(__name__)


def _is_ipv6_address(address):
    """Return whether ``address`` is a valid IPv6 address string."""
    try:
        ipaddress.IPv6Address(address)
    except ValueError:
        return False
    return True


def _create_uri_didl_item(uri, title, mime_type):
    """Create a DIDL item for an HTTP media URI."""
    resource = DidlResource(uri=uri, protocol_info=f"http-get:*:{mime_type}:*")
    return DidlMusicTrack(
        title=title,
        parent_id="0",
        item_id="1",
        resources=[resource],
    )


class _ArgsSingleton(type):
    """A metaclass which permits only a single instance of each derived class
    sharing the same `_class_group` class attribute to exist for any given set
    of positional arguments.

    Attempts to instantiate a second instance of a derived class, or another
    class with the same `_class_group`, with the same args will return the
    existing instance.

    For example:

    >>> class ArgsSingletonBase(metaclass=_ArgsSingleton):
    ...     pass
    ...
    >>> class First(ArgsSingletonBase):
    ...     _class_group = "greeting"
    ...     def __init__(self, param):
    ...         pass
    ...
    >>> class Second(ArgsSingletonBase):
    ...     _class_group = "greeting"
    ...     def __init__(self, param):
    ...         pass
    >>> assert First('hi') is First('hi')
    >>> assert First('hi') is First('bye')
    AssertionError
    >>> assert First('hi') is Second('hi')
    """

    _instances = {}

    def __call__(cls, *args, **kwargs):
        key = cls._class_group if hasattr(cls, "_class_group") else cls
        if key not in cls._instances:
            cls._instances[key] = {}
        instance_key = args
        if hasattr(cls, "_singleton_key"):
            # Subclasses (e.g. via config.SOCO_CLASS) may have constructor
            # arguments that don't fit _singleton_key; fall back to args.
            try:
                instance_key = cls._singleton_key(*args, **kwargs)
            except (TypeError, ValueError):
                pass
        if instance_key not in cls._instances[key]:
            cls._instances[key][instance_key] = super().__call__(*args, **kwargs)
        return cls._instances[key][instance_key]


class _SocoSingletonBase(metaclass=_ArgsSingleton):
    """The base class for the SoCo class."""


def only_on_master(function):
    """Decorator that raises SoCoSlaveException on master call on slave."""

    @wraps(function)
    def inner_function(self, *args, **kwargs):
        """Master checking inner function."""
        if not self.is_coordinator:
            message = (
                'The method or property "{}" can only be called/used '
                "on the coordinator in a group".format(function.__name__)
            )
            raise SoCoSlaveException(message)
        return function(self, *args, **kwargs)

    return inner_function


def only_on_soundbars(function):
    """Decorator to raise an exception on soundbar property access on non-soundbars."""

    @wraps(function)
    def inner_function(self, *args, **kwargs):
        if not self.is_home_theater_source:
            raise NotSupportedException(
                "The device is not a soundbar and doesn't support %s."
                % function.__name__
            )

        return function(self, *args, **kwargs)

    return inner_function


def _format_channel_map(channels):
    """Format a dict of channels by player uid as a channel map string."""
    return ";".join(f"{uid}:{channel}" for uid, channel in channels.items())


class SoCo(_SocoSingletonBase):
    """A simple class for controlling a Sonos speaker.

    For any given set of arguments to __init__, only one instance of this class
    may be created. Subsequent attempts to create an instance with the same
    arguments will return the previously created instance. This means that all
    SoCo instances created with the same IP address and port are in fact the
    *same* SoCo instance, reflecting the real world player endpoint.

    ..  rubric:: Basic Methods
    ..  autosummary::

        play_from_queue
        play
        play_uri
        pause
        stop
        end_direct_control_session
        seek
        next
        previous
        mute
        volume
        play_mode
        shuffle
        repeat
        cross_fade
        ramp_to_volume
        set_relative_volume
        get_current_track_info
        get_current_media_info
        get_speaker_info
        get_current_transport_info

    ..  rubric:: Queue Management
    ..  autosummary::

        get_queue
        queue_size
        add_to_queue
        add_uri_to_queue
        add_multiple_to_queue
        remove_from_queue
        remove_range_from_queue
        clear_queue
        reorder_queue
        move_in_queue

    ..  rubric:: Group Management
    ..  autosummary::

        group
        partymode
        join
        unjoin
        all_groups
        all_zones
        visible_zones

    ..  rubric:: Player Identity and Settings
    ..  autosummary::

        player_name
        uid
        household_id
        muse_household_id
        customer_id
        is_visible
        is_bridge
        is_coordinator
        features
        is_home_theater_source
        is_soundbar
        is_satellite
        has_satellites
        has_ht_control
        supports_sub_crossover
        sub_crossover
        sub_enabled
        sub_gain
        sub_polarity
        is_subwoofer
        has_subwoofer
        channel
        bass
        treble
        loudness
        balance
        audio_delay
        height_channel_level
        surround_distance_left
        surround_distance_right
        night_mode
        dialog_mode
        ir_repeater_enabled
        ir_signal_light
        ir_remote_configured
        identify_ir_remote
        learn_ir_code
        commit_learned_ir_codes
        surround_enabled
        surround_full_volume_enabled
        surround_volume_tv
        surround_volume_music
        soundbar_audio_input_format
        supports_fixed_volume
        fixed_volume
        soundbar_audio_input_format_code
        trueplay
        status_light
        buttons_enabled
        voice_service_configured
        mic_enabled

    ..  rubric:: Playlists
    ..  autosummary::

        get_sonos_playlists
        create_sonos_playlist
        create_sonos_playlist_from_queue
        remove_sonos_playlist
        add_item_to_sonos_playlist
        reorder_sonos_playlist
        clear_sonos_playlist
        move_in_sonos_playlist
        remove_from_sonos_playlist
        get_sonos_playlist_by_attr

    ..  rubric:: Miscellaneous
    ..  autosummary::

        music_source
        music_source_from_uri
        is_playing_radio
        is_playing_tv
        is_playing_line_in
        switch_to_line_in
        switch_to_tv
        available_actions
        set_sleep_timer
        get_sleep_timer
        create_stereo_pair
        separate_stereo_pair
        add_subwoofer
        remove_subwoofer
        get_battery_info
        boot_seqnum

    .. warning::

        Properties on this object are not generally cached and may obtain
        information over the network, so may take longer than expected to set
        or return a value. It may be a good idea for you to cache the value in
        your own code.

    .. note::

        Since all methods/properties on this object will result in an UPnP
        request, they might result in an exception without it being mentioned
        in the Raises section.

        In most cases, the exception will be a
        :class:`soco.exceptions.SoCoUPnPException`
        (if the player returns an UPnP error code), but in special cases
        it might also be another :class:`soco.exceptions.SoCoException`
        or even a `requests` exception.

    """

    _class_group = "SoCo"
    zone_group_states = {}

    @staticmethod
    def _singleton_key(ip_address, port=1400):
        """Return the network endpoint used to identify a player instance."""
        return (ip_address, int(port))

    def __init__(self, ip_address: str, port: int = 1400) -> None:
        # Note: Creation of a SoCo instance should be as cheap and quick as
        # possible. Do not make any network calls here
        super().__init__()
        # Check if ip_address is a valid IPv4 representation.
        # Sonos does not (yet) support IPv6
        try:
            socket.inet_aton(ip_address)
        except OSError as error:
            if _is_ipv6_address(ip_address):
                raise ValueError(
                    f"SoCo does not support IPv6 addresses: {ip_address}"
                ) from error
            raise ValueError("Not a valid IP address string") from error
        #: The speaker's ip address
        self.ip_address = ip_address
        #: The speaker's UPnP port
        self.port = int(port)
        if not 1 <= self.port <= 65535:
            raise ValueError("Not a valid port")
        self.speaker_info = {}  # Stores information about the current speaker

        # The services which we use
        # pylint: disable=invalid-name
        self.groupManagement = GroupManagement(self)
        self.qPlay = QPlay(self)
        self.msConnectionManager = MS_ConnectionManager(self)
        self.mrConnectionManager = MR_ConnectionManager(self)
        self.queue = QueueService(self)
        self.virtualLineIn = VirtualLineIn(self)
        self.avTransport = AVTransport(self)
        self.contentDirectory = ContentDirectory(self)
        self.deviceProperties = DeviceProperties(self)
        self.renderingControl = RenderingControl(self)
        self.groupRenderingControl = GroupRenderingControl(self)
        self.zoneGroupTopology = ZoneGroupTopology(self)
        self.alarmClock = AlarmClock(self)
        self.systemProperties = SystemProperties(self)
        self.musicServices = MusicServices(self)
        self.audioIn = AudioIn(self)
        self.htControl = HTControl(self)

        self.music_library = MusicLibrary(self)

        self.favorites = Favorites(self)

        # Some private attributes
        self._features = None
        self._boot_seqnum = None
        self._channel_map = None
        self._ht_sat_chan_map = None
        self._is_bridge = None
        self._is_coordinator = False
        self._is_satellite = False
        self._has_satellites = False
        self._satellite_parent = None
        self._channel = None
        self._has_ht_control = None
        self._voice_config_state = None
        self._mic_enabled = None
        self._player_name = None
        self._uid = None
        self._household_id = None
        self._muse_household_id = None
        self._customer_id = None

        _LOG.debug("Created SoCo instance for ip: %s", ip_address)

    def __str__(self):
        return f"<{self.__class__.__name__} object at ip {self.ip_address}>"

    def __repr__(self):
        if self.port == 1400:
            return f'{self.__class__.__name__}("{self.ip_address}")'
        return f'{self.__class__.__name__}("{self.ip_address}", {self.port})'

    @property
    def base_url(self) -> str:
        """Return the base URL for this Sonos player."""
        return f"http://{self.ip_address}:{self.port}"

    @property
    def boot_seqnum(self) -> int:
        """int: The boot sequence number."""
        self.zone_group_state.poll(self)
        return int(self._boot_seqnum)

    @property
    def player_name(self) -> Optional[str]:
        """str: The speaker's name."""
        # We could get the name like this:
        # result = self.deviceProperties.GetZoneAttributes()
        # return result["CurrentZoneName"]
        # but it is probably quicker to get it from the group topology
        # and take advantage of any caching
        self.zone_group_state.poll(self)
        return self._player_name

    @player_name.setter
    def player_name(self, playername: str) -> None:
        """Set the speaker's name."""
        self.deviceProperties.SetZoneAttributes(
            [
                ("DesiredZoneName", playername),
                ("DesiredIcon", ""),
                ("DesiredConfiguration", ""),
            ]
        )

    @property
    def uid(self) -> Optional[str]:
        """str: A unique identifier.

        Looks like: ``'RINCON_000XXXXXXXXXX1400'``
        """
        # Since this does not change over time (?) check whether we already
        # know the answer. If so, there is no need to go further
        if self._uid is not None:
            return self._uid
        # if not, we have to get it from the zone topology, which
        # is probably quicker than any alternative, since the zgt is probably
        # cached. This will set self._uid for us for next time, so we won't
        # have to do this again
        self.zone_group_state.poll(self)
        return self._uid
        # An alternative way of getting the uid is as follows:
        # self.device_description_url = \
        #    'http://{0}:1400/xml/device_description.xml'.format(
        #     self.ip_address)
        # response = requests.get(self.device_description_url).text
        # tree = XML.fromstring(response.encode('utf-8'))
        # udn = tree.findtext('.//{urn:schemas-upnp-org:device-1-0}UDN')
        # # the udn has a "uuid:" prefix before the uid, so we need to strip it
        # self._uid = uid = udn[5:]
        # return uid

    @property
    def household_id(self) -> str:
        """str: A unique identifier for all players in a household.

        Looks like: ``'Sonos_asahHKgjgJGjgjGjggjJgjJG34'``
        """
        # Since this does not change over time (?) check whether we already
        # know the answer. If so, return the cached version
        if self._household_id is None:
            self._household_id = self.deviceProperties.GetHouseholdID()[
                "CurrentHouseholdID"
            ]
        return self._household_id

    @property
    def muse_household_id(self) -> Optional[str]:
        """str: A unique cloud identifier for all players in a household.

        The Muse HouseholdID is a superset of the Household ID, as it contains
        the Household ID along with a period and an additional 20 characters.

        Looks like: ``'Sonos_asahHKgjgJGjgjGjggjJgjJG34.MrEV2m1PksLuGfH03njh'``
        """
        if self._muse_household_id is None:
            self._muse_household_id = (
                self.zoneGroupTopology.GetZoneGroupAttributes().get(
                    "CurrentMuseHouseholdId"
                )
            )
        return self._muse_household_id

    @property
    def customer_id(self) -> str:
        """str: A unique identifier of the system owner of household.

        Also known as the ``sonos_account_id`` or simply ``account_id``.

        Privacy Note: This value is the identity of the owner's Sonos Account.
        Treat it as private and do not include it in logs or bug reports.

        SoCo debug logs include raw response. The ``customer_id`` will
        appear in the logs if debug logging is enabled.

        Looks like: ``'198765432'``
        """
        if self._customer_id is None:
            self._customer_id = self.systemProperties.GetString(
                [("VariableName", "R_CustomerID")]
            )["StringValue"]
        return self._customer_id

    @property
    def is_visible(self) -> bool:
        """bool: Is this zone visible?

        A zone might be invisible if, for example, it is a bridge, or the slave
        part of stereo pair.
        """
        # We could do this:
        # invisible = self.deviceProperties.GetInvisible()['CurrentInvisible']
        # but it is better to do it in the following way, which uses the
        # zone group topology, to capitalise on any caching.
        return self in self.visible_zones

    @property
    def is_bridge(self) -> Optional[bool]:
        """bool: Is this zone a bridge?"""
        # Since this does not change over time (?) check whether we already
        # know the answer. If so, there is no need to go further
        if self._is_bridge is not None:
            return self._is_bridge
        # if not, we have to get it from the zone topology. This will set
        # self._is_bridge for us for next time, so we won't have to do this
        # again
        self.zone_group_state.poll(self)
        return self._is_bridge

    @property
    def is_coordinator(self) -> bool:
        """bool: Is this zone a group coordinator?"""
        # We could do this:
        # invisible = self.deviceProperties.GetInvisible()['CurrentInvisible']
        # but it is better to do it in the following way, which uses the
        # zone group topology, to capitalise on any caching.
        self.zone_group_state.poll(self)
        return self._is_coordinator

    @property
    def is_satellite(self) -> bool:
        """bool: Is this zone a satellite in a home theater setup?"""
        self.zone_group_state.poll(self)
        return self._is_satellite

    @property
    def has_satellites(self) -> bool:
        """bool: Is this zone configured with satellites in a home theater setup?

        Will only return True on the primary device in a home theater configuration.
        """
        self.zone_group_state.poll(self)
        return self._has_satellites

    @property
    def is_subwoofer(self) -> bool:
        """bool: Is this player a Sonos Sub?"""
        # Check the topology first: it avoids fetching the device description.
        return self.channel == "SW" or bool(self.features["SUB"])

    @property
    def has_subwoofer(self) -> bool:
        """bool: Is this zone configured with a subwoofer?

        Only provides reliable results when called on the soundbar
        or subwoofer devices if configured in a home theater setup.

        Players with a wired subwoofer output always report True,
        regardless of whether a subwoofer is connected.
        """
        if self._feature_or_model("SUB_OUT", "sonos amp"):
            return True

        self.zone_group_state.poll(self)
        channel_map = self._channel_map or self._ht_sat_chan_map
        if not channel_map:
            return False

        if ":SW" in channel_map:  # pylint: disable=E1135
            return True
        return False

    @property
    def channel(self) -> Optional[str]:
        """str: Location of this zone in a home theater or paired configuration.

        Can be one of "LF,RF", "LF", "RF", "LR", "RR", "SW", or None.
        """
        self.zone_group_state.poll(self)
        # Omit repeated channel entries (e.g., "RF,RF" -> "RF")
        if self._channel:
            channels = set(self._channel.split(","))
            if len(channels) == 1:
                return channels.pop()
        return self._channel

    @property
    def features(self) -> Dict[str, Optional[bool]]:
        """dict: Named feature flags from the device description.

        True or False indicates whether a reported flag is set. None
        indicates the corresponding feature word is missing or invalid.
        Refresh with :meth:`get_speaker_info` using ``refresh=True``.
        """
        if self._features is None:
            self.get_speaker_info(refresh=bool(self.speaker_info))
        return self._features.copy()

    def _feature_or_model(self, feature, models):
        """Use the feature flag, or a legacy model check when unavailable."""
        supported = self.features[feature]
        if supported is not None:
            return supported
        return (self.speaker_info.get("model_name") or "").lower().endswith(models)

    @property
    def is_home_theater_source(self) -> bool:
        """bool: Is this player a home theater source (including Amp)?"""
        return self._feature_or_model("HT_SOURCE", SOUNDBARS)

    @property
    def is_soundbar(self) -> bool:
        """bool: Is this a home theater source (historically including Amp)?"""
        return self.is_home_theater_source

    @property
    def has_ht_control(self) -> Optional[bool]:
        """bool: Whether the player advertises the home theater control service."""
        if self._has_ht_control is None:
            self.get_speaker_info(refresh=True)
        return self._has_ht_control

    @property
    def is_arc_ultra_soundbar(self) -> bool:
        """bool: Is this zone an arc ultra sound bar?"""
        if not self.speaker_info:
            self.get_speaker_info()

        return self.speaker_info["model_name"].lower().endswith(ARC_ULTRA_PRODUCT_NAME)

    @property
    def is_ultra_soundbar(self) -> bool:
        """bool: Is this zone an Ultra sound bar (Arc Ultra, Beam Ultra)?

        Ultra sound bars expose a 5-level dialog level and a separate
        speech enhancement on/off switch.
        """
        if not self.speaker_info:
            self.get_speaker_info()

        return self.speaker_info["model_name"].lower().endswith(ULTRA_SOUNDBARS)

    @property
    def supports_multilevel_speech_enhancement(self) -> bool:
        """bool: Supports a separate speech enhancement switch and level.

        Sonos controllers identify this support by hardware model number.
        The presence of the EQ fields alone does not establish support.
        """
        if not self.speaker_info:
            self.get_speaker_info()
        return self.speaker_info.get("model_number") in ("S45", "S59")

    @property
    def play_mode(self) -> str:
        """str: The queue's play mode.

        Case-insensitive options are:

        *   ``'NORMAL'`` -- Turns off shuffle and repeat.
        *   ``'REPEAT_ALL'`` -- Turns on repeat and turns off shuffle.
        *   ``'SHUFFLE'`` -- Turns on shuffle *and* repeat. (It's
            strange, I know.)
        *   ``'SHUFFLE_NOREPEAT'`` -- Turns on shuffle and turns off
            repeat.
        *   ``'REPEAT_ONE'`` -- Turns on repeat one and turns off shuffle.
        *   ``'SHUFFLE_REPEAT_ONE'`` -- Turns on shuffle *and* repeat one. (It's
            strange, I know.)

        """
        result = self.avTransport.GetTransportSettings(
            [
                ("InstanceID", 0),
            ]
        )
        return result["PlayMode"]

    @play_mode.setter
    def play_mode(self, playmode: str) -> None:
        """Set the speaker's mode."""
        playmode = playmode.upper()
        if playmode not in PLAY_MODES:
            raise KeyError("'%s' is not a valid play mode" % playmode)

        self.avTransport.SetPlayMode([("InstanceID", 0), ("NewPlayMode", playmode)])

    @property
    def shuffle(self) -> bool:
        """bool: The queue's shuffle option.

        True if enabled, False otherwise.
        """
        return PLAY_MODES[self.play_mode][0]

    @shuffle.setter
    def shuffle(self, shuffle: bool) -> None:
        """Set the queue's shuffle option."""
        repeat = self.repeat
        self.play_mode = PLAY_MODE_BY_MEANING[(shuffle, repeat)]

    @property
    def repeat(self) -> Union[bool, Literal["ONE"]]:
        """bool: The queue's repeat option.

        True if enabled, False otherwise.

        Can also be the string ``'ONE'`` for play mode
        ``'REPEAT_ONE'``.
        """
        return PLAY_MODES[self.play_mode][1]

    @repeat.setter
    def repeat(self, repeat: Union[bool, Literal["ONE"]]) -> None:
        """Set the queue's repeat option"""
        shuffle = self.shuffle
        self.play_mode = PLAY_MODE_BY_MEANING[(shuffle, repeat)]

    @property
    @only_on_master  # Only for symmetry with the setter
    def cross_fade(self) -> bool:
        """bool: The speaker's cross fade state.

        True if enabled, False otherwise
        """

        response = self.avTransport.GetCrossfadeMode(
            [
                ("InstanceID", 0),
            ]
        )
        cross_fade_state = response["CrossfadeMode"]
        return bool(int(cross_fade_state))

    @cross_fade.setter
    @only_on_master
    def cross_fade(self, crossfade: bool) -> None:
        """Set the speaker's cross fade state."""
        crossfade_value = "1" if crossfade else "0"
        self.avTransport.SetCrossfadeMode(
            [("InstanceID", 0), ("CrossfadeMode", crossfade_value)]
        )

    def ramp_to_volume(
        self, volume: int, ramp_type: str = "SLEEP_TIMER_RAMP_TYPE"
    ) -> int:
        """Smoothly change the volume.

        There are three ramp types available:

            * ``'SLEEP_TIMER_RAMP_TYPE'`` (default): Linear ramp from the
              current volume up or down to the new volume. The ramp rate is
              1.25 steps per second. For example: To change from volume 50 to
              volume 30 would take 16 seconds.
            * ``'ALARM_RAMP_TYPE'``: Resets the volume to zero, waits for about
              30 seconds, and then ramps the volume up to the desired value at
              a rate of 2.5 steps per second. For example: Volume 30 would take
              12 seconds for the ramp up (not considering the wait time).
            * ``'AUTOPLAY_RAMP_TYPE'``: Resets the volume to zero and then
              quickly ramps up at a rate of 50 steps per second. For example:
              Volume 30 will take only 0.6 seconds.

        The ramp rate is selected by Sonos based on the chosen ramp type and
        the resulting transition time returned.
        This method is non blocking and has no network overhead once sent.

        Args:
            volume (int): The new volume.
            ramp_type (str, optional): The desired ramp type, as described
                above.

        Returns:
            int: The ramp time in seconds, rounded down. Note that this does
            not include the wait time.
        """
        response = self.renderingControl.RampToVolume(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
                ("RampType", ramp_type),
                ("DesiredVolume", volume),
                ("ResetVolumeAfter", False),
                ("ProgramURI", ""),
            ]
        )
        return int(response["RampTime"])

    def set_relative_volume(self, relative_volume: int) -> int:
        """Adjust the volume up or down by a relative amount.

        If the adjustment causes the volume to overshoot the maximum value
        of 100, the volume will be set to 100. If the adjustment causes the
        volume to undershoot the minimum value of 0, the volume will be set
        to 0.

        Note that this method is an alternative to using addition and
        subtraction assignment operators (+=, -=) on the `volume` property
        of a `SoCo` instance. These operators perform the same function as
        `set_relative_volume` but require two network calls per operation
        instead of one.

        Args:
            relative_volume (int): The relative volume adjustment. Can be
                positive or negative.

        Returns:
            int: The new volume setting.

        Raises:
            ValueError: If ``relative_volume`` cannot be cast as an integer.
        """
        relative_volume = int(relative_volume)
        # Sonos will automatically handle out-of-range adjustments
        response = self.renderingControl.SetRelativeVolume(
            [("InstanceID", 0), ("Channel", "Master"), ("Adjustment", relative_volume)]
        )
        return int(response["NewVolume"])

    @only_on_master
    def play_from_queue(self, index: int, start: bool = True) -> None:
        """Play a track from the queue by index.

        The index number is required as an argument, where the first index
        is 0.

        Args:
            index (int): 0-based index of the track to play
            start (bool): If the item that has been set should start playing
        """
        # Grab the speaker's information if we haven't already since we'll need
        # it in the next step.
        if not self.speaker_info:
            self.get_speaker_info()

        # first, set the queue itself as the source URI
        uri = f"x-rincon-queue:{self.uid}#0"
        self.avTransport.SetAVTransportURI(
            [("InstanceID", 0), ("CurrentURI", uri), ("CurrentURIMetaData", "")]
        )

        # second, set the track number with a seek command
        self.avTransport.Seek(
            [("InstanceID", 0), ("Unit", "TRACK_NR"), ("Target", index + 1)]
        )

        # finally, just play what's set if needed
        if start:
            self.play()

    @only_on_master
    def play(self, **kwargs: object) -> None:
        """Play the currently selected track.

        Args:
            kwargs: additional arguments such as timeout."""
        self.avTransport.Play([("InstanceID", 0), ("Speed", 1)], **kwargs)

    @only_on_master
    def play_uri(
        self,
        uri="",
        meta="",
        title="",
        start=True,
        force_radio=False,
        mime_type=None,
        **kwargs,
    ):
        """Play a URI or a DIDL object.

        For a DIDL object, use its first resource URI and the object's
        metadata unless explicit ``meta`` is supplied. Tracks, radio stations
        and favorites that play directly can be used. Add albums, playlists
        and queueable favorites to the queue instead.

        Playing a URI will replace what was playing with the stream
        given by the URI. For some streams at least a title is
        required as metadata.  This can be provided using the ``meta``
        argument or the ``title`` argument.  If the ``title`` argument
        is provided minimal metadata will be generated.  If ``meta``
        argument is provided the ``title`` argument is ignored.

        Args:
            uri (str or DidlObject): Stream URI or playable DIDL object.
            meta (str): The metadata to show in the player, DIDL format.
            title (str): The title to show in the player (if no meta).
            start (bool): If the URI that has been set should start playing.
            force_radio (bool): Forces a URI to play as a radio stream. Cannot
                be used together with ``mime_type``.
            mime_type (str): The MIME type of the media. If provided without
                explicit metadata, track-style DIDL metadata with the
                corresponding protocol info is generated. Cannot be used
                together with ``force_radio=True``. Explicit metadata takes
                precedence.
            kwargs: additional arguments such as timeout.

        Raises:
            ValueError: If ``mime_type`` and ``force_radio=True`` are both
                provided, or a DIDL object has no URI.

        On a Sonos controller music is shown with one of the following display
        formats and controls:

        * Radio format: Shows the name of the radio station and other available
          data. No seek, next, previous, or voting capability.
          Examples: TuneIn, radioPup
        * Smart Radio:  Shows track name, artist, and album. Limited seek, next
          and sometimes voting capability depending on the Music Service.
          Examples: Amazon Prime Stations, Pandora Radio Stations.
        * Track format: Shows track name, artist, and album the same as when
          playing from a queue. Full seek, next and previous capabilities.
          Examples: Spotify, Napster, Rhapsody.

        How it is displayed is determined by the URI prefix:
        ``x-sonosapi-stream:``, ``x-sonosapi-radio:``,
        ``x-rincon-mp3radio:``, ``hls-radio:`` default to radio or
        smart radio format depending on the stream. Others default to
        track format: ``x-file-cifs:``, ``aac:``, ``http:``,
        ``https:``, ``x-sonos-spotify:`` (used by Spotify),
        ``x-sonosapi-hls-static:`` (Amazon Prime), ``x-sonos-http:``
        (Google Play & Napster).

        Some URIs that default to track format could be radio streams,
        typically ``http:``, ``https:`` or ``aac:``.  To force display
        and controls to Radio format set ``force_radio=True``

        .. note:: Other URI prefixes exist but are less common.
           If you have information on these please add to this doc string.

        .. note:: A change in Sonos® (as of at least version 6.4.2)
           means that the devices no longer accept ordinary ``http:``
           and ``https:`` URIs for radio stations. This method has the
           option to replace these prefixes with the one that Sonos®
           expects: ``x-rincon-mp3radio:`` by using the
           "force_radio=True" parameter.  A few streams may fail if
           not forced to Radio format.

        """
        if mime_type and force_radio:
            raise ValueError("mime_type cannot be used with force_radio=True")

        if isinstance(uri, DidlObject):
            if not uri.resources:
                raise ValueError(f"'{uri.title}' has no URI to play")
            if meta == "":
                # A favorite stores the metadata of the item it refers to
                if isinstance(uri, DidlFavorite):
                    meta = getattr(uri, "resource_meta_data", "")
                else:
                    meta = to_didl_string(uri)
            uri = uri.get_uri()

        if meta == "" and mime_type:
            meta = to_didl_string(_create_uri_didl_item(uri, title, mime_type))
        elif meta == "" and title != "":
            meta_template = (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements'
                '/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<item id="R:0/0/0" parentID="R:0/0" restricted="true">'
                "<dc:title>{title}</dc:title><upnp:class>"
                "object.item.audioItem.audioBroadcast</upnp:class><desc "
                'id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:'
                'metadata-1-0/">{service}</desc></item></DIDL-Lite>'
            )
            tunein_service = "SA_RINCON65031_"
            # Radio stations need to have at least a title to play
            meta = meta_template.format(title=escape(title), service=tunein_service)

        # change uri prefix to force radio style display and commands
        if force_radio:
            colon = uri.find(":")
            if colon > 0:
                uri = f"x-rincon-mp3radio{uri[colon:]}"

        self.avTransport.SetAVTransportURI(
            [("InstanceID", 0), ("CurrentURI", uri), ("CurrentURIMetaData", meta)]
        )
        # The track is enqueued, now play it if needed
        if start:
            return self.play(**kwargs)
        return False

    @only_on_master
    def pause(self) -> None:
        """Pause the currently playing track.

        Raises:
            SoCoUPnPException: UPnP Error 701 (Transition not available) if
                there is nothing to pause, e.g. the speaker is stopped. See
                :ref:`upnp_errors`.
        """
        self.avTransport.Pause([("InstanceID", 0), ("Speed", 1)])

    @only_on_master
    def stop(self) -> None:
        """Stop the currently playing track."""
        self.avTransport.Stop([("InstanceID", 0), ("Speed", 1)])

    @only_on_master
    def end_direct_control_session(self) -> None:
        """Ends all third-party controlled streaming sessions."""
        self.avTransport.EndDirectControlSession([("InstanceID", 0)])

    @only_on_master
    def seek(self, position: Optional[str] = None, track: Optional[int] = None) -> None:
        """Seek to a given position.

        You can seek both a relative position in the current track and a track
        number in the queue.
        It is even possible to seek to a tuple or dict containing the absolute
        position (relative pos. and track nr.)::

            t = ('0:00:00', 0)
            player.seek(*t)
            d = {'position': '0:00:00', 'track': 0}
            player.seek(**d)

        Args:
            position (str): The desired timestamp in the current track,
                specified in the format of HH:MM:SS or H:MM:SS
            track (int): The (zero-based) track index in the queue

        Raises:
            ValueError: If neither position nor track are specified.
            SoCoUPnPException: UPnP Error 701 if seeking is not supported,
                UPnP Error 711 if the target is invalid.

        Note:
            The 'track' parameter can only be used if the queue is currently
            playing. If not, use :py:meth:`play_from_queue`.

        This is currently faster than :py:meth:`play_from_queue` if already
        using the queue, as it does not reinstate the queue.

        If speaker is already playing it will continue to play after
        seek. If paused it will remain paused.
        """

        if track is None and position is None:
            raise ValueError("No position or track information given")

        if track is not None:
            self.avTransport.Seek(
                [("InstanceID", 0), ("Unit", "TRACK_NR"), ("Target", track + 1)]
            )

        if position is not None:
            if not re.match(r"^[0-9][0-9]?:[0-9][0-9]:[0-9][0-9]$", position):
                raise ValueError("invalid timestamp, use HH:MM:SS format")

            self.avTransport.Seek(
                [("InstanceID", 0), ("Unit", "REL_TIME"), ("Target", position)]
            )

    @only_on_master
    def next(self) -> None:
        """Go to the next track.

        Keep in mind that next() can return errors
        for a variety of reasons. For example, if the Sonos is streaming
        Pandora and you call next() several times in quick succession an error
        code will likely be returned (since Pandora has limits on how many
        songs can be skipped).
        """
        self.avTransport.Next([("InstanceID", 0), ("Speed", 1)])

    @only_on_master
    def previous(self) -> None:
        """Go back to the previously played track.

        Keep in mind that previous() can return errors
        for a variety of reasons. For example, previous() will return an error
        code (error code 701) if the Sonos is streaming Pandora since you can't
        go back on tracks.
        """
        self.avTransport.Previous([("InstanceID", 0), ("Speed", 1)])

    @property
    def mute(self) -> bool:
        """bool: The speaker's mute state.

        True if muted, False otherwise.
        """

        response = self.renderingControl.GetMute(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        mute_state = response["CurrentMute"]
        return bool(int(mute_state))

    @mute.setter
    def mute(self, mute: bool) -> None:
        """Mute (or unmute) the speaker."""
        mute_value = "1" if mute else "0"
        self.renderingControl.SetMute(
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredMute", mute_value)]
        )

    @property
    def volume(self) -> int:
        """int: The speaker's volume.

        An integer between 0 and 100.
        """

        response = self.renderingControl.GetVolume(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
            ]
        )
        volume = response["CurrentVolume"]
        return int(volume)

    @volume.setter
    def volume(self, volume: int) -> None:
        """Set the speaker's volume."""
        volume = int(volume)
        volume = max(0, min(volume, 100))  # Coerce in range
        self.renderingControl.SetVolume(
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredVolume", volume)]
        )

    @property
    def volume_limit(self) -> int:
        """int: The speaker's volume limit as a percentage.

        An integer between 1 and 100, where 100 means no limit.

        The limit applies to the whole room, so on a bonded set (such as a
        stereo pair) setting it on one speaker sets it for all of them. It
        does not change the values reported by `volume`.
        """
        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "VolumeScalingFactor")]
        )
        return int(response["CurrentValue"])

    @volume_limit.setter
    def volume_limit(self, limit: int) -> None:
        """Set the speaker's volume limit (1 to 100)."""
        if not 1 <= limit <= 100:
            raise ValueError("Value must be [1, 100]")

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "VolumeScalingFactor"),
                ("DesiredValue", int(limit)),
            ]
        )

    @property
    def bass(self) -> int:
        """int: The speaker's bass EQ.

        An integer between -10 and 10.
        """

        response = self.renderingControl.GetBass(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
            ]
        )
        bass = response["CurrentBass"]
        return int(bass)

    @bass.setter
    def bass(self, bass: int) -> None:
        """Set the speaker's bass."""
        bass = int(bass)
        bass = max(-10, min(bass, 10))  # Coerce in range
        self.renderingControl.SetBass([("InstanceID", 0), ("DesiredBass", bass)])

    @property
    def treble(self) -> int:
        """int: The speaker's treble EQ.

        An integer between -10 and 10.
        """

        response = self.renderingControl.GetTreble(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
            ]
        )
        treble = response["CurrentTreble"]
        return int(treble)

    @treble.setter
    def treble(self, treble: int) -> None:
        """Set the speaker's treble."""
        treble = int(treble)
        treble = max(-10, min(treble, 10))  # Coerce in range
        self.renderingControl.SetTreble([("InstanceID", 0), ("DesiredTreble", treble)])

    @property
    def loudness(self) -> bool:
        """bool: The speaker's loudness compensation.

        True if on, False otherwise.

        Loudness is a complicated topic. You can read about it on
        Wikipedia: https://en.wikipedia.org/wiki/Loudness

        """
        response = self.renderingControl.GetLoudness(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
            ]
        )
        loudness = response["CurrentLoudness"]
        return bool(int(loudness))

    @loudness.setter
    def loudness(self, loudness: bool) -> None:
        """Switch on/off the speaker's loudness compensation."""
        loudness_value = "1" if loudness else "0"
        self.renderingControl.SetLoudness(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
                ("DesiredLoudness", loudness_value),
            ]
        )

    def reset_basic_eq(self) -> Dict[str, Union[int, Tuple[int, int]]]:
        """Reset bass, treble, loudness and left/right balance to defaults.

        The reset applies to the whole room, so on a bonded set (such as a
        stereo pair) it resets all of its speakers.

        Returns:
            dict: The values after the reset, in the same form as the
            corresponding properties, e.g. ``{"bass": 0, "treble": 0,
            "loudness": True, "balance": (100, 100)}``.
        """
        response = self.renderingControl.ResetBasicEQ([("InstanceID", 0)])
        return {
            "bass": int(response["Bass"]),
            "treble": int(response["Treble"]),
            "loudness": response["Loudness"] == "1",
            "balance": (int(response["LeftVolume"]), int(response["RightVolume"])),
        }

    def reset_extended_eq(self, eq_type: str) -> None:
        """Reset an extended EQ category to defaults.

        Categories include ``Sub``, ``HT_Dialog``, ``HT_Surround`` and
        ``HT_HeightChannel``. Supported categories depend on the speaker.

        Raises:
            SoCoUPnPException: if the speaker does not support ``eq_type``.
        """
        self.renderingControl.ResetExtEQ([("InstanceID", 0), ("EQType", eq_type)])

    def _get_eq(self, eq_type):
        """Read an integer RenderingControl EQ setting."""
        response = self.renderingControl.GetEQ([("InstanceID", 0), ("EQType", eq_type)])
        return int(response["CurrentValue"])

    def _set_eq(self, eq_type, value):
        """Write one RenderingControl EQ setting."""
        self.renderingControl.SetEQ(
            [("InstanceID", 0), ("EQType", eq_type), ("DesiredValue", value)]
        )

    @property
    def height_channel_level(self) -> Optional[int]:
        """int: Height channel level from -10 to 10, or None if unsupported.

        Only available on players advertising height channel tuning.
        """
        if not self.features["HEIGHT_CHANNEL_TUNING"]:
            return None
        return self._get_eq("HeightChannelLevel")

    @height_channel_level.setter
    def height_channel_level(self, level: int) -> None:
        if not self.features["HEIGHT_CHANNEL_TUNING"]:
            raise NotSupportedException("This player does not support height tuning")
        if (
            isinstance(level, bool)
            or not isinstance(level, int)
            or not -10 <= level <= 10
        ):
            raise ValueError("Height channel level must be an integer from -10 to 10")
        self._set_eq("HeightChannelLevel", level)

    @property
    def surround_distance_left(self) -> Optional[int]:
        """int: Left rear speaker distance from the listening position.

        Set on the home theater source. The presets are 0 (over 10 ft),
        1 (2 to 10 ft), and 2 (under 2 ft). Returns None on other players.
        """
        if not self.is_home_theater_source:
            return None
        return self._get_eq("AudioDelayLeftRear")

    @surround_distance_left.setter
    @only_on_soundbars
    def surround_distance_left(self, distance: int) -> None:
        self._set_surround_distance("AudioDelayLeftRear", distance)

    @property
    def surround_distance_right(self) -> Optional[int]:
        """int: Right rear speaker distance from the listening position.

        Uses the same presets as :attr:`surround_distance_left`.
        Returns None unless the player is a home theater source.
        """
        if not self.is_home_theater_source:
            return None
        return self._get_eq("AudioDelayRightRear")

    @surround_distance_right.setter
    @only_on_soundbars
    def surround_distance_right(self, distance: int) -> None:
        self._set_surround_distance("AudioDelayRightRear", distance)

    def _set_surround_distance(self, eq_type, distance):
        if (
            isinstance(distance, bool)
            or not isinstance(distance, int)
            or distance not in (0, 1, 2)
        ):
            raise ValueError("Surround distance must be 0, 1 or 2")
        self._set_eq(eq_type, distance)

    @property
    def surround_enabled(self) -> Optional[bool]:
        """bool: Reports if the home theater surround speakers are enabled.

        Should only be called on the primary device in a home theater setup.

        True if on, False if off, None if not supported.
        """
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SurroundEnable")]
        )
        return bool(int(response["CurrentValue"]))

    @surround_enabled.setter
    @only_on_soundbars
    def surround_enabled(self, enable: bool) -> None:
        """Enable/disable the connected surround speakers.

        :param enable: Enable or disable surround speakers
        :type enable: bool
        """
        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SurroundEnable"),
                ("DesiredValue", int(enable)),
            ]
        )

    @property
    def supports_sub_crossover(self) -> bool:
        """bool: Does this player support tunable subwoofer crossover?"""
        return self._feature_or_model("TUNABLE_CROSSOVER", "sonos amp")

    @property
    def sub_crossover(self) -> Optional[int]:
        """int: Reports the current subwoofer crossover frequency in Hz.

        Only supported on players with tunable crossover. A Sub can report
        0, which is outside the usual 50-110 Hz range.
        """
        if not self.supports_sub_crossover:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SubCrossover")]
        )
        return int(response["CurrentValue"])

    @sub_crossover.setter
    def sub_crossover(self, frequency: int) -> None:
        """Set the subwoofer crossover frequency on a supported player.

        :param frequency: Desired subwoofer crossover frequency in Hz
            (50 to 110), or 0 to restore the value that a Sub can report
        :type frequency: int
        """
        if not self.supports_sub_crossover:
            message = "Subwoofer crossover not supported on this device."
            raise NotSupportedException(message)

        if frequency != 0 and not 50 <= frequency <= 110:
            raise ValueError(
                "Invalid value, must be 0 or an integer between 50 and 110 inclusive"
            )

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SubCrossover"),
                ("DesiredValue", int(frequency)),
            ]
        )

    @property
    def sub_enabled(self) -> Optional[bool]:
        """bool: Reports if the subwoofer is enabled.

        True if on, False if off, None if not supported.
        """
        if not self.has_subwoofer:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SubEnable")]
        )
        return bool(int(response["CurrentValue"]))

    @sub_enabled.setter
    def sub_enabled(self, enable: bool) -> None:
        """Enable/disable the connected subwoofer.

        :param enable: Enable or disable the subwoofer
        :type enable: bool
        """
        if not self.has_subwoofer:
            message = "This group does not have a subwoofer"
            raise NotSupportedException(message)

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SubEnable"),
                ("DesiredValue", int(enable)),
            ]
        )

    @property
    def sub_gain(self) -> Optional[int]:
        """int: The current subwoofer gain level.

        Returns the current value or None if not supported.
        """
        if not self.has_subwoofer:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SubGain")]
        )
        return int(response["CurrentValue"])

    @sub_gain.setter
    def sub_gain(self, level: int) -> None:
        """Set the subwoofer gain level.

        :param level: Desired subwoofer gain level (-15 to 15)
        :type level: int
        """
        if not self.has_subwoofer:
            raise NotSupportedException("This group does not have a subwoofer")

        if not -15 <= level <= 15:
            raise ValueError(
                "Invalid value, must be integer between -15 and 15 inclusive"
            )

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SubGain"),
                ("DesiredValue", int(level)),
            ]
        )

    @property
    def sub_polarity(self) -> Optional[bool]:
        """bool: True for inverted (180°) or False for normal (0°) Sub phase.

        Returns None if the room has no Sub or wired subwoofer output.
        Trueplay sets the phase automatically when enabled.
        """
        if not self.has_subwoofer:
            return None
        return bool(self._get_eq("SubPolarity"))

    @sub_polarity.setter
    def sub_polarity(self, inverted: bool) -> None:
        if not self.has_subwoofer:
            raise NotSupportedException("This group does not have a subwoofer")
        if not isinstance(inverted, bool):
            raise ValueError("Sub polarity must be True or False")
        if self.trueplay:
            raise NotSupportedException("Trueplay controls Sub phase while enabled")
        self._set_eq("SubPolarity", int(inverted))

    @property
    def balance(self) -> Tuple[int, int]:
        """The left/right balance for the speaker(s).

        Returns:
            tuple: A 2-tuple (left_channel, right_channel) of integers
            between 0 and 100, representing the volume of each channel.
            E.g., (100, 100) represents full volume to both channels,
            whereas (100, 0) represents left channel at full volume,
            right channel at zero volume.
        """

        response_lf = self.renderingControl.GetVolume(
            [
                ("InstanceID", 0),
                ("Channel", "LF"),
            ]
        )
        response_rf = self.renderingControl.GetVolume(
            [
                ("InstanceID", 0),
                ("Channel", "RF"),
            ]
        )
        volume_lf = response_lf["CurrentVolume"]
        volume_rf = response_rf["CurrentVolume"]
        return int(volume_lf), int(volume_rf)

    @balance.setter
    def balance(self, left_right_tuple: Tuple[int, int]) -> None:
        """Set the left/right balance for the speaker(s)."""
        left, right = left_right_tuple
        left = int(left)
        right = int(right)
        left = max(0, min(left, 100))  # Coerce in range
        right = max(0, min(right, 100))  # Coerce in range
        self.renderingControl.SetVolume(
            [("InstanceID", 0), ("Channel", "LF"), ("DesiredVolume", left)]
        )
        self.renderingControl.SetVolume(
            [("InstanceID", 0), ("Channel", "RF"), ("DesiredVolume", right)]
        )

    @property
    def audio_delay(self) -> Optional[int]:
        """int: The TV Dialog Sync audio delay.

        Returns the current value or None if not supported.
        """
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "AudioDelay")]
        )
        return int(response["CurrentValue"])

    @audio_delay.setter
    def audio_delay(self, delay: int) -> None:
        """Control the delay added to incoming audio sources. Also called
        TV Dialog Sync in Home Theater settings.

        :param delay: Delay to apply to audio in the range of 0 to 5
        :type delay: int
        :raises NotSupportedException: If device does not support audio delay.
        :raises ValueError: If provided delay is not an acceptable value.
        """
        if not self.is_home_theater_source:
            message = "This device does not support audio delay"
            raise NotSupportedException(message)

        if not 0 <= delay <= 5:
            raise ValueError("invalid value, must be integer between 0 and 5 inclusive")

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "AudioDelay"),
                ("DesiredValue", int(delay)),
            ]
        )

    @property
    def night_mode(self) -> Optional[bool]:
        """bool: The speaker's night mode.

        True if on, False if off, None if not supported.
        """
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "NightMode")]
        )
        return bool(int(response["CurrentValue"]))

    @night_mode.setter
    @only_on_soundbars
    def night_mode(self, night_mode: bool) -> None:
        """Switch on/off the speaker's night mode.

        :param night_mode: Enable or disable night mode
        :type night_mode: bool
        :raises NotSupportedException: If the device does not support
        night mode.
        """
        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "NightMode"),
                ("DesiredValue", int(night_mode)),
            ]
        )

    @property
    def dialog_mode(self) -> Optional[bool]:
        """bool: The speaker's dialog mode.

        True if on, False if off, None if not supported.
        """
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "DialogLevel")]
        )
        return bool(int(response["CurrentValue"]))

    @dialog_mode.setter
    @only_on_soundbars
    def dialog_mode(self, dialog_mode: bool) -> None:
        """Switch on/off the speaker's dialog mode.

        :param dialog_mode: Enable or disable dialog mode
        :type dialog_mode: bool
        :raises NotSupportedException: If the device does not support
        dialog mode.
        """
        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "DialogLevel"),
                ("DesiredValue", int(dialog_mode)),
            ]
        )

    @property
    def ir_repeater_enabled(self) -> Optional[bool]:
        """bool: Whether the home theater infrared repeater is enabled.

        Returns None if the player does not advertise HTControl or reports
        that the repeater is disabled (rather than switched off). A disabled
        repeater rejects attempts to change its state.
        """
        if not self.has_ht_control:
            return None

        state = self.htControl.GetIRRepeaterState([])["CurrentIRRepeaterState"]
        return {"On": True, "Off": False, "Disabled": None}[state]

    @ir_repeater_enabled.setter
    def ir_repeater_enabled(self, enabled: bool) -> None:
        """Switch the infrared repeater on or off.

        Raises NotSupportedException if the player does not advertise HTControl.
        """
        if not self.has_ht_control:
            raise NotSupportedException("This device does not support HTControl")

        self.htControl.SetIRRepeaterState(
            [("DesiredIRRepeaterState", "On" if enabled else "Off")]
        )

    @property
    def ir_signal_light(self) -> Optional[bool]:
        """bool: Whether the infrared remote signal feedback light is enabled.

        Returns None if the player does not advertise HTControl.
        """
        if not self.has_ht_control:
            return None

        state = self.htControl.GetLEDFeedbackState([])["LEDFeedbackState"]
        return {"On": True, "Off": False}[state]

    @ir_signal_light.setter
    def ir_signal_light(self, enabled: bool) -> None:
        """Switch the infrared remote signal feedback light on or off."""
        if not self.has_ht_control:
            raise NotSupportedException("This device does not support HTControl")

        self.htControl.SetLEDFeedbackState(
            [("LEDFeedbackState", "On" if enabled else "Off")]
        )

    @property
    def ir_remote_configured(self) -> Optional[bool]:
        """bool: Whether an infrared remote is configured for the player.

        Returns None if the player does not advertise HTControl.
        """
        if not self.has_ht_control:
            return None

        return bool(int(self.htControl.IsRemoteConfigured([])["RemoteConfigured"]))

    def identify_ir_remote(self, timeout_ms: int = 0) -> bool:
        """Identify and configure an infrared remote from a volume-up press.

        The player attempts to match the captured signal against its infrared
        code database. A successful match configures the remote directly.

        Args:
            timeout_ms (int): Capture timeout in milliseconds (0 to 60000).
                Zero uses the player's default of 10000 milliseconds.

        Returns:
            bool: True on success.

        Raises:
            NotSupportedException: If the player does not advertise HTControl.
            SoCoUPnPException: On failure, including 801 (timeout) or 802
                (no matching code). If no code matches, learn the individual
                buttons with :meth:`learn_ir_code`.
        """
        if not self.has_ht_control:
            raise NotSupportedException("This device does not support HTControl")

        return self.htControl.IdentifyIRRemote(
            [("Timeout", timeout_ms)],
            timeout=self.htControl.learning_request_timeout(timeout_ms),
        )

    def learn_ir_code(self, code: str, timeout_ms: int = 0) -> bool:
        """Learn an individual infrared remote button.

        Call once for each of ``VolUp``, ``VolDown`` and ``VolMute``. During
        each call, press the corresponding button three times.
        Save the learned codes using :meth:`commit_learned_ir_codes`. Do not
        overlap learning calls for the same player.

        Args:
            code (str): The native infrared button name.
            timeout_ms (int): Capture timeout in milliseconds (0 to 60000).
                Zero uses the player's default of 10000 milliseconds.

        Returns:
            bool: True on success.

        Raises:
            NotSupportedException: If the player does not advertise HTControl.
            ValueError: If code is not one of the three supported button names.
            SoCoUPnPException: Error 801 can indicate a timeout or inconsistent
                signals, for example if different buttons were pressed.
        """
        if not self.has_ht_control:
            raise NotSupportedException("This device does not support HTControl")

        # An unknown code can leave the speaker learning the previous button.
        if code not in ("VolUp", "VolDown", "VolMute"):
            raise ValueError("IR code must be VolUp, VolDown or VolMute")

        return self.htControl.LearnIRCode(
            [("IRCode", code), ("Timeout", timeout_ms)],
            timeout=self.htControl.learning_request_timeout(timeout_ms),
        )

    def commit_learned_ir_codes(self, name: str) -> bool:
        """Install and save the infrared codes learned on this player.

        The player can install the remote locally before submitting the
        learned codes to Sonos. A submission failure does not establish
        whether the new configuration persisted.

        Args:
            name (str): Nonempty name for the remote (the player stores
                at most 32 bytes).

        Returns:
            bool: True on success.

        Raises:
            NotSupportedException: If the player does not advertise HTControl.
            SoCoUPnPException: On failure, including 801 (submission failed)
                or 803 (missing learned codes).
        """
        if not self.has_ht_control:
            raise NotSupportedException("This device does not support HTControl")

        return self.htControl.CommitLearnedIRCodes([("Name", name)])

    @property
    def surround_full_volume_enabled(self) -> Optional[int]:
        """Return True if surround full volume is enabled for surround music
        playback.

        If False, playback on surround speakers uses ambient volume.

        Note: does not apply to TV playback.
        """
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SurroundMode")]
        )
        return int(response["CurrentValue"])

    @surround_full_volume_enabled.setter
    @only_on_soundbars
    def surround_full_volume_enabled(self, value: int) -> None:
        """Toggle surround music playback mode.

        True = full volume, False = ambient mode.

        Note: this does not apply to TV playback.
        """
        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SurroundMode"),
                ("DesiredValue", int(value)),
            ]
        )

    @property
    def surround_mode(self) -> Optional[int]:
        """Convenience surround_full_volume_enabled getter to match raw Sonos API."""
        return self.surround_full_volume_enabled

    @surround_mode.setter
    def surround_mode(self, value: int) -> None:
        """Convenience surround_full_volume_enabled setter to match raw Sonos API."""
        self.surround_full_volume_enabled = value

    @property
    def surround_volume_tv(self) -> Optional[int]:
        """Get the relative volume for surround speakers in TV
        playback mode. Ranges from -15 to +15."""
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SurroundLevel")]
        )
        return int(response["CurrentValue"])

    @surround_volume_tv.setter
    @only_on_soundbars
    def surround_volume_tv(self, relative_volume: int) -> None:
        """Set the relative volume for surround speakers in TV playback mode,
        in the range -15 to +15.
        """
        if not -15 <= relative_volume <= 15:
            raise ValueError("Value must be [-15, 15]")

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SurroundLevel"),
                ("DesiredValue", relative_volume),
            ]
        )

    @property
    def surround_level(self) -> Optional[int]:
        """Convenience getter for surround_volume_tv to match raw Sonos API."""
        return self.surround_volume_tv

    @surround_level.setter
    def surround_level(self, relative_volume: int) -> None:
        """Convenience setter for surround_volume_tv to match raw Sonos API."""
        self.surround_volume_tv = relative_volume

    @property
    def surround_volume_music(self) -> Optional[int]:
        """Return the relative volume for surround speakers in music mode,
        in the range -15 to +15.
        """
        if not self.is_home_theater_source:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "MusicSurroundLevel")]
        )
        return int(response["CurrentValue"])

    @surround_volume_music.setter
    @only_on_soundbars
    def surround_volume_music(self, relative_volume: int) -> None:
        """Set the relative volume for surround speakers in music mode,
        in the range -15 to +15."""
        if not -15 <= relative_volume <= 15:
            raise ValueError("Value must be [-15, 15]")

        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "MusicSurroundLevel"),
                ("DesiredValue", relative_volume),
            ]
        )

    @property
    def music_surround_level(self) -> Optional[int]:
        """Convenience getter for surround_volume_music to match raw Sonos API."""
        return self.surround_volume_music

    @music_surround_level.setter
    def music_surround_level(self, relative_volume: int) -> None:
        """Convenience setter for surround_volume_music to match raw Sonos API."""
        self.surround_volume_music = relative_volume

    @property
    def dialog_level(self) -> Optional[bool]:
        """Convenience wrapper for dialog_mode getter to match raw Sonos API."""
        return self.dialog_mode

    @dialog_level.setter
    def dialog_level(self, dialog_level: bool) -> None:
        """Convenience wrapper for dialog_mode setter to match raw Sonos API."""
        self.dialog_mode = dialog_level

    @property
    def speech_enhance_enabled(self) -> Optional[bool]:
        """bool: The speaker's speech enhancement mode.

        True if on, False if off, None if not supported.
        """
        if not self.supports_multilevel_speech_enhancement:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "SpeechEnhanceEnabled")]
        )
        return bool(int(response["CurrentValue"]))

    @speech_enhance_enabled.setter
    def speech_enhance_enabled(self, speech_mode: bool) -> None:
        """Switch on/off the Ultra soundbar speech enhancement.

        :param speech_mode: Enable or disable speech enhancement
        :type speech_mode: bool
        :raises NotSupportedException: If the device does not support
        speech enhancement.
        """
        if not self.supports_multilevel_speech_enhancement:
            raise NotSupportedException(
                "The device does not support speech_enhance_enabled."
            )
        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "SpeechEnhanceEnabled"),
                ("DesiredValue", int(speech_mode)),
            ]
        )

    @property
    def speech_enhance_level(self) -> Optional[int]:
        """int: The Ultra soundbar speech enhancement level.

        Ranges from 0 (off) to 4 (max). None if not supported.

        Unlike `dialog_level`, which returns a bool, this returns the raw
        ``DialogLevel`` value so levels above 1 are preserved.
        Note that setting `dialog_mode` or `dialog_level` to True sets
        this level to 1.
        """
        if not self.supports_multilevel_speech_enhancement:
            return None

        response = self.renderingControl.GetEQ(
            [("InstanceID", 0), ("EQType", "DialogLevel")]
        )
        return int(response["CurrentValue"])

    @speech_enhance_level.setter
    def speech_enhance_level(self, level: int) -> None:
        """Set the Ultra soundbar speech enhancement level.

        :param level: Speech enhancement level, 0 (off) to 4 (max)
        :type level: int
        :raises NotSupportedException: If the device does not support
        speech enhancement levels.
        :raises ValueError: If the level is out of range.
        """
        if not self.supports_multilevel_speech_enhancement:
            raise NotSupportedException(
                "The device does not support speech_enhance_level."
            )
        if not 0 <= level <= 4:
            raise ValueError("Value must be [0, 4]")
        self.renderingControl.SetEQ(
            [
                ("InstanceID", 0),
                ("EQType", "DialogLevel"),
                ("DesiredValue", level),
            ]
        )

    @property
    def trueplay(self) -> Optional[bool]:
        """bool: Whether Trueplay is enabled on this device.
        True if on, False if off.

        Devices that do not support Trueplay, or which do not have
        a current Trueplay calibration, will return `None` on getting
        the property, and raise a `NotSupportedException` when
        setting the property.

        Can only be set on visible devices. Attempting to set on non-visible
        devices will raise a `SoCoNotVisibleException`.
        """
        response = self.renderingControl.GetRoomCalibrationStatus([("InstanceID", 0)])
        if response["RoomCalibrationAvailable"] == "0":
            return None
        else:
            return response["RoomCalibrationEnabled"] == "1"

    @trueplay.setter
    def trueplay(self, trueplay: bool) -> None:
        """Toggle the device's Trueplay setting. Only available to
        Sonos speakers, not the Connect, Amp, etc., and only available to
        speakers that have a current Trueplay calibration.

        :param trueplay: Enable or disable Trueplay.
        :type trueplay: bool
        :raises NotSupportedException: If the device does not support
        Trueplay or doesn't have a current calibration.
        :raises SoCoNotVisibleException: If the device is not visible.
        """
        response = self.renderingControl.GetRoomCalibrationStatus([("InstanceID", 0)])
        if response["RoomCalibrationAvailable"] == "0":
            raise NotSupportedException

        if not self.is_visible:
            raise SoCoNotVisibleException

        trueplay_value = "1" if trueplay else "0"
        self.renderingControl.SetRoomCalibrationStatus(
            [
                ("InstanceID", 0),
                ("RoomCalibrationEnabled", trueplay_value),
            ]
        )

    @property
    def soundbar_audio_input_format_code(self) -> Optional[int]:
        """Return audio input format code as reported by the device.

        Returns None when the device is not a soundbar.

        While the variable is available on non-soundbar devices,
        it is likely always 0 for devices without audio inputs.

        See also :func:`soundbar_audio_input_format` for obtaining a
        human-readable description of the format.
        """
        if not self.is_home_theater_source:
            return None

        response = self.deviceProperties.GetZoneInfo()

        return int(response["HTAudioIn"])

    @property
    def soundbar_audio_input_format(self) -> Optional[str]:
        """Return a string presentation of the audio input format.

        Returns None when the device is not a soundbar.
        Otherwise, this will return the string presentation of the currently
        active sound format (e.g., "Dolby 5.1" or "No input")

        See also :func:`soundbar_audio_input_format_code` for the raw value.
        """
        if not self.is_home_theater_source:
            return None

        format_code = self.soundbar_audio_input_format_code

        return _decode_audio_input_format(format_code)

    @property
    def supports_fixed_volume(self) -> bool:
        """bool: Whether the device supports fixed volume output."""

        response = self.renderingControl.GetSupportsOutputFixed([("InstanceID", 0)])
        return response["CurrentSupportsFixed"] == "1"

    @property
    def fixed_volume(self) -> bool:
        """bool: The device's fixed volume output setting.

        True if on, False if off. Only applicable to certain
        Sonos devices (Connect and Port at the time of writing).
        All other devices always return False.

        Attempting to set this property for a non-applicable
        device will raise a `NotSupportedException`.
        """

        response = self.renderingControl.GetOutputFixed([("InstanceID", 0)])
        return response["CurrentFixed"] == "1"

    @fixed_volume.setter
    def fixed_volume(self, fixed_volume: bool) -> None:
        """Switch on/off the device's fixed volume output setting.

        Only applicable to certain Sonos devices.

        :param fixed_volume: Enable or disable fixed volume output mode.
        :type fixed_volume: bool
        :raises NotSupportedException: If the device does not support
        fixed volume output mode.
        """

        try:
            self.renderingControl.SetOutputFixed(
                [
                    ("InstanceID", 0),
                    ("DesiredFixed", "1" if fixed_volume else "0"),
                ]
            )
        except SoCoUPnPException as error:
            raise NotSupportedException from error

    @property
    def zone_group_state(self) -> ZoneGroupState:
        """Return the associated ZoneGroupState instance."""
        zgs = self.zone_group_states.get(self.household_id)
        if not zgs:
            zgs = self.zone_group_states[self.household_id] = ZoneGroupState()
        return zgs

    @property
    def all_groups(self) -> Set[ZoneGroup]:
        """set of :class:`soco.groups.ZoneGroup`: All available groups."""
        return self.zone_group_state.get_groups(self)

    @property
    def group(self) -> Optional[ZoneGroup]:
        """:class:`soco.groups.ZoneGroup`: The Zone Group of which this device
        is a member.

        None if this zone is a slave in a stereo pair.
        """

        for group in self.all_groups:
            if self in group:
                return group
        return None

        # To get the group directly from the network, try the code below
        # though it is probably slower than that above
        # current_group_id = self.zoneGroupTopology.GetZoneGroupAttributes()[
        #     'CurrentZoneGroupID']
        # if current_group_id:
        #     for group in self.all_groups:
        #         if group.uid == current_group_id:
        #             return group
        # else:
        #     return None

    @property
    def all_zones(self) -> Set["SoCo"]:
        """set of :class:`soco.groups.ZoneGroup`: All available zones."""
        return self.zone_group_state.get_all_zones(self)

    @property
    def visible_zones(self) -> Set["SoCo"]:
        """set of :class:`soco.groups.ZoneGroup`: All visible zones."""
        return self.zone_group_state.get_visible_zones(self)

    def partymode(self) -> None:
        """Put all the speakers in the network in the same group, a.k.a. Party
        Mode.

        This blog shows the initial research responsible for this:
        http://blog.travelmarx.com/2010/06/exploring-sonos-via-upnp.html

        Every visible zone that is not already in this zone's group is told to
        join the group's coordinator. Zones that are already in the group are
        left alone, so calling this when all zones are already grouped does
        nothing.
        """
        group = self.group
        if group is None:
            # A stereo pair slave has no group of its own
            coordinator, members = self, {self}
        else:
            coordinator, members = group.coordinator, group.members
        for zone in self.visible_zones:
            if zone not in members:
                zone.join(coordinator)

    def join(self, master: "SoCo", **kwargs: object) -> None:
        """Join this speaker to another "master" speaker."""

        self.avTransport.SetAVTransportURI(
            [
                ("InstanceID", 0),
                ("CurrentURI", f"x-rincon:{master.uid}"),
                ("CurrentURIMetaData", ""),
            ],
            **kwargs,
        )
        self.zone_group_state.clear_cache()

    def unjoin(self, **kwargs: object) -> None:
        """Remove this speaker from a group.

        Seems to work ok even if you remove what was previously the group
        master from its own group. If the speaker was not in a group also
        returns ok.

        Args:
            kwargs: additional arguments such as timeout.
        """

        self.avTransport.BecomeCoordinatorOfStandaloneGroup(
            [("InstanceID", 0)], **kwargs
        )
        self.zone_group_state.clear_cache()

    def create_stereo_pair(self, rh_slave_speaker: "SoCo") -> None:
        """Create a stereo pair.

        This speaker becomes the master, left-hand speaker of the stereo
        pair. The ``rh_slave_speaker`` becomes the right-hand speaker.
        Note that this operation will succeed on dissimilar speakers, unlike
        when using the official Sonos apps.

        Args:
            rh_slave_speaker (SoCo): The speaker that will be added as
                the right-hand, slave speaker of the stereo pair.

        Raises:
            SoCoUPnPException: if either speaker is already part of a
                stereo pair.
        """
        # The pairing operation must be applied to the speaker that will
        # become the master (the left-hand speaker of the pair).
        # Note that if either speaker is part of a group, the call will
        # succeed.
        param = self.uid + ":LF,LF;" + rh_slave_speaker.uid + ":RF,RF"
        self.deviceProperties.AddBondedZones([("ChannelMapSet", param)])
        self.zone_group_state.clear_cache()

    def separate_stereo_pair(self) -> None:
        """Separate a stereo pair.

        This can be called on either the master (left-hand) speaker, or on the
        slave (right-hand) speaker, to create two independent zones.

        Raises:
            SoCoUPnPException: if the speaker is not a member of a stereo pair.
        """
        self.deviceProperties.RemoveBondedZones(
            [("ChannelMapSet", ""), ("KeepGrouped", "0")]
        )
        self.zone_group_state.clear_cache()

    def _room_channels(self):
        """Return how this room is bonded, checking this is its primary player.

        Returns:
            tuple: Whether the room uses home theater bonding, and a dict of
            the channels assigned to each player's uid.
        """
        self.zone_group_state.poll(self)
        theater = self.is_home_theater_source
        channels = parse_channel_map(
            self._ht_sat_chan_map if theater else self._channel_map
        )
        primary_channels = ("LF,RF", "LF,LF", "CC") if theater else ("LF,RF", "LF,LF")
        if (
            self._is_satellite
            or self.is_subwoofer
            or (channels and channels.get(self.uid) not in primary_channels)
        ):
            raise NotSupportedException(
                "Call this on the room's primary player (left in a stereo pair)"
            )
        return theater, channels

    def add_subwoofer(self, subwoofer: "SoCo") -> None:
        """Bond an unpaired Sonos Sub to this room.

        Call this on the room's primary player, which is the left-hand speaker
        of a stereo pair. Existing stereo pairs and surrounds are kept. The Sub
        must already be set up in the same household. To move a Sub, first call
        `remove_subwoofer` on its current room, then wait for `channel` on the
        Sub to become `None`.

        Adding a second Sub to a room is not supported.

        Warning:
            This can reset the Trueplay tuning for the room.

        Args:
            subwoofer (SoCo): The Sub to add.

        Raises:
            NotSupportedException: if this is not the room's primary player, or
                the room already has a Sub.
            ValueError: if ``subwoofer`` is not an unpaired Sub in the same
                household.
        """
        theater, channels = self._room_channels()
        if any(channel in SUB_CHANNELS for channel in channels.values()):
            raise NotSupportedException("The room already has a Sub")
        if subwoofer.household_id != self.household_id:
            raise ValueError("The Sub is not in the same household")
        if subwoofer.channel or subwoofer.is_satellite or not subwoofer.is_subwoofer:
            raise ValueError("Expected an unpaired Sub")

        channels.setdefault(self.uid, "LF,RF")
        if theater:
            channels[subwoofer.uid] = "SW"
            self._set_satellite_mapping(_format_channel_map(channels))
        else:
            # Outside home theater, both audio channels are assigned to the Sub
            channels[subwoofer.uid] = "SW,SW"
            self.deviceProperties.AddBondedZones(
                [("ChannelMapSet", _format_channel_map(channels))]
            )
            self.zone_group_state.clear_cache()

    def remove_subwoofer(self, subwoofer: "SoCo") -> None:
        """Unbond a Sonos Sub from this room.

        Call this on the room's primary player, which is the left-hand speaker
        of a stereo pair. Existing stereo pairs and surrounds are kept.

        Warning:
            This can reset the Trueplay tuning for the room.

        Args:
            subwoofer (SoCo): The Sub to remove.

        Raises:
            NotSupportedException: if this is not the room's primary player.
            ValueError: if ``subwoofer`` is not bonded to this room.
        """
        theater, channels = self._room_channels()
        if channels.get(subwoofer.uid) not in SUB_CHANNELS:
            raise ValueError("The Sub is not bonded to this room")

        if theater:
            self.deviceProperties.RemoveHTSatellite([("SatRoomUUID", subwoofer.uid)])
        else:
            del channels[subwoofer.uid]
            # An empty map leaves a single player on its own
            remaining = _format_channel_map(channels) if len(channels) > 1 else ""
            self.deviceProperties.RemoveBondedZones(
                [("ChannelMapSet", remaining), ("KeepGrouped", "0")]
            )
        self.zone_group_state.clear_cache()

    @only_on_soundbars
    def _set_satellite_mapping(self, channel_map):
        """Set the satellite channel mapping for this soundbar.

        This is used internally by :meth:`add_satellite_speakers` and
        :meth:`add_subwoofer`. The channel-map string format is:
        ``RINCON_<soundbar>:LF,RF;RINCON_<right>:RR;RINCON_<left>:LR``

        Channel abbreviations:
        - LF = left front
        - RF = right front
        - LR = left rear
        - RR = right rear
        - SW = subwoofer

        Args:
            channel_map (str): The channel mapping string.
        """
        self.deviceProperties.AddHTSatellite([("HTSatChanMapSet", channel_map)])
        self.zone_group_state.clear_cache()

    @only_on_soundbars
    def add_satellite_speakers(self, left_rear: "SoCo", right_rear: "SoCo") -> None:
        """Add or replace this soundbar's rear satellite speakers.

        Any Sub or front speakers are kept.

        Args:
            left_rear (SoCo): The speaker to use as the left rear satellite.
            right_rear (SoCo): The speaker to use as the right rear satellite.

        Raises:
            NotSupportedException: If this device is not a soundbar.
        """
        self.zone_group_state.poll(self)
        existing = parse_channel_map(self._ht_sat_chan_map)
        channels = {
            self.uid: existing.get(self.uid, "LF,RF"),
            right_rear.uid: "RR",
            left_rear.uid: "LR",
        }
        # Keep everything else in the room, such as a Sub or front speakers
        for uid, channel in existing.items():
            if channel not in ("LR", "RR"):
                channels.setdefault(uid, channel)
        self._set_satellite_mapping(_format_channel_map(channels))

    @only_on_soundbars
    def separate_satellite_speakers(self) -> None:
        """Remove all satellite speakers from this soundbar, keeping any Sub.

        Use `remove_subwoofer` to remove a Sub.

        Warning:
            This will reset the Trueplay tuning for the device.

        Raises:
            NotSupportedException: If this device is not a soundbar.
        """
        self.zone_group_state.poll(self)
        for uid, channel in parse_channel_map(self._ht_sat_chan_map).items():
            if uid != self.uid and channel not in SUB_CHANNELS:
                _LOG.debug("Removing satellite %s from %s", uid, self.uid)
                self.deviceProperties.RemoveHTSatellite([("SatRoomUUID", uid)])
        self.zone_group_state.clear_cache()

    def switch_to_line_in(self, source: Optional["SoCo"] = None) -> None:
        """Switch the speaker's input to line-in.

        Args:
            source (SoCo): The speaker whose line-in should be played.
                Default is line-in from the speaker itself.
        """
        if source:
            uid = source.uid
        else:
            uid = self.uid

        self.avTransport.SetAVTransportURI(
            [
                ("InstanceID", 0),
                ("CurrentURI", f"x-rincon-stream:{uid}"),
                ("CurrentURIMetaData", ""),
            ]
        )

    @property
    def line_in_level(self) -> Tuple[int, int]:
        """tuple: Left and right line-in gain levels.

        Each level is an integer from 0 to 12. Setting a level outside that
        range raises `ValueError`.

        Only players with a line-in input support this. On other players
        the request fails, for example with a connection error or an
        `UnknownSoCoException`.
        """
        response = self.audioIn.GetLineInLevel()
        return (
            int(response["CurrentLeftLineInLevel"]),
            int(response["CurrentRightLineInLevel"]),
        )

    @line_in_level.setter
    def line_in_level(self, levels: Tuple[int, int]) -> None:
        """Set the left and right line-in gain levels (0 to 12)."""
        left, right = levels
        if not (0 <= left <= 12 and 0 <= right <= 12):
            raise ValueError("Line-in levels must be between 0 and 12")
        self.audioIn.SetLineInLevel(
            [
                ("DesiredLeftLineInLevel", int(left)),
                ("DesiredRightLineInLevel", int(right)),
            ]
        )

    @property
    def line_in_attributes(self) -> Tuple[str, str]:
        """tuple: The line-in source name and icon.

        Only players with a line-in input support this. On other players
        the request fails, for example with a connection error or an
        `UnknownSoCoException`.
        """
        response = self.audioIn.GetAudioInputAttributes()
        return response["CurrentName"], response["CurrentIcon"]

    @line_in_attributes.setter
    def line_in_attributes(self, attributes: Tuple[str, str]) -> None:
        """Set the line-in source name and icon together."""
        name, icon = attributes
        self.audioIn.SetAudioInputAttributes(
            [("DesiredName", name), ("DesiredIcon", icon)]
        )

    def get_autoplay_room_uuid(self, source: str) -> str:
        """Get the autoplay target room UUID, or an empty string if disabled.

        Pass "Line" for line-in or "TV" for television audio. Some players
        also support individual input identifiers such as "RCA", "LINEIN0"
        and "LINEIN1". The player may not reject a source it does not have:
        on S1, "TV" on a player without a TV input gave the same values as
        "Line".
        """
        response = self.deviceProperties.GetAutoplayRoomUUID([("Source", source)])
        return response["RoomUUID"]

    def set_autoplay_room_uuid(self, source: str, room_uuid: str) -> None:
        """Set the autoplay target room UUID, or use "" to disable autoplay."""
        self.deviceProperties.SetAutoplayRoomUUID(
            [("RoomUUID", room_uuid), ("Source", source)]
        )

    def get_autoplay_linked_zones(self, source: str) -> bool:
        """Return whether autoplay includes rooms grouped with the target room.

        When enabled, autoplay plays through the target's existing group.
        When disabled, autoplay can separate the target from its current
        group so that only that room plays.
        """
        response = self.deviceProperties.GetAutoplayLinkedZones([("Source", source)])
        return bool(int(response["IncludeLinkedZones"]))

    def set_autoplay_linked_zones(self, source: str, enabled: bool) -> None:
        """Set whether autoplay includes rooms grouped with the target room.

        This changes the behavior when the input next triggers autoplay;
        it does not immediately change room grouping.
        """
        self.deviceProperties.SetAutoplayLinkedZones(
            [("IncludeLinkedZones", int(enabled)), ("Source", source)]
        )

    def get_autoplay_volume(self, source: str) -> int:
        """Get the configured autoplay volume (0 to 100).

        When this volume is enabled and linked rooms are included, autoplay
        applies it to each room in the group.
        """
        response = self.deviceProperties.GetAutoplayVolume([("Source", source)])
        return int(response["CurrentVolume"])

    def set_autoplay_volume(self, source: str, volume: int) -> None:
        """Set the autoplay volume (0 to 100)."""
        volume = max(0, min(int(volume), 100))
        self.deviceProperties.SetAutoplayVolume(
            [("Volume", volume), ("Source", source)]
        )

    def get_use_autoplay_volume(self, source: str) -> bool:
        """Return whether autoplay uses its configured volume."""
        response = self.deviceProperties.GetUseAutoplayVolume([("Source", source)])
        return bool(int(response["UseVolume"]))

    def set_use_autoplay_volume(self, source: str, enabled: bool) -> None:
        """Set whether autoplay uses its configured volume."""
        self.deviceProperties.SetUseAutoplayVolume(
            [("UseVolume", int(enabled)), ("Source", source)]
        )

    @property
    def is_playing_radio(self) -> bool:
        """bool: Is the speaker playing radio?"""
        return self.music_source == MUSIC_SRC_RADIO

    @property
    def is_playing_line_in(self) -> bool:
        """bool: Is the speaker playing line-in?"""
        return self.music_source == MUSIC_SRC_LINE_IN

    @property
    def is_playing_tv(self) -> bool:
        """bool: Is the playbar speaker input from TV?"""
        return self.music_source == MUSIC_SRC_TV

    @staticmethod
    def music_source_from_uri(uri: str) -> str:
        """Determine a music source from a URI.

        Arguments:
            uri (str): The URI representing the music source

        Returns:
            str: The current source of music.

        Possible return values are:

        *   ``'NONE'`` -- speaker has no music to play.
        *   ``'LIBRARY'`` -- speaker is playing queued titles from the music
            library.
        *   ``'RADIO'`` -- speaker is playing radio.
        *   ``'WEB_FILE'`` -- speaker is playing a music file via http/https.
        *   ``'LINE_IN'`` -- speaker is playing music from line-in.
        *   ``'TV'`` -- speaker is playing input from TV.
        *   ``'AIRPLAY'`` -- speaker is playing from AirPlay.
        *   ``'UNKNOWN'`` -- any other input.

        The strings above can be imported as ``MUSIC_SRC_LIBRARY``,
        ``MUSIC_SRC_RADIO``, etc.
        """
        for regex, source in SOURCES.items():
            if re.match(regex, uri) is not None:
                return source
        return MUSIC_SRC_UNKNOWN

    @property
    def music_source(self) -> str:
        """str: The current music source (radio, TV, line-in, etc.).

        Possible return values are the same as used in `music_source_from_uri()`.
        """
        response = self.avTransport.GetPositionInfo(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        return self.music_source_from_uri(response["TrackURI"])

    def switch_to_tv(self) -> None:
        """Switch the playbar speaker's input to TV."""

        self.avTransport.SetAVTransportURI(
            [
                ("InstanceID", 0),
                ("CurrentURI", f"x-sonos-htastream:{self.uid}:spdif"),
                ("CurrentURIMetaData", ""),
            ]
        )

    @property
    def status_light(self) -> bool:
        """bool: The white Sonos status light between the mute button and the
        volume up button on the speaker.

        True if on, otherwise False.
        """
        result = self.deviceProperties.GetLEDState()
        LEDState = result["CurrentLEDState"]  # pylint: disable=invalid-name
        return LEDState == "On"

    @status_light.setter
    def status_light(self, led_on: bool) -> None:
        """Switch on/off the speaker's status light."""
        led_state = "On" if led_on else "Off"
        self.deviceProperties.SetLEDState(
            [
                ("DesiredLEDState", led_state),
            ]
        )

    @property
    def buttons_enabled(self) -> bool:
        """bool: Whether the control buttons on the device are enabled.

        `True` if the control buttons are enabled, `False` if disabled.

        This property can only be set on visible speakers, and will enable
        or disable the buttons for all speakers in any bonded set (e.g., a
        stereo pair). Attempting to set it on invisible speakers
        (e.g., the RH speaker of a stereo pair) will raise a
        `SoCoNotVisibleException`.
        """
        lock_state = self.deviceProperties.GetButtonLockState()[
            "CurrentButtonLockState"
        ]
        return lock_state == "Off"

    @buttons_enabled.setter
    def buttons_enabled(self, enabled: bool) -> None:
        """Enable or disable the device's control buttons.

        Args:
            enabled (bool): True to enable the buttons, False to disable.

        Raises:
            SoCoNotVisibleException: If the speaker is not visible.
        """
        if not self.is_visible:
            raise SoCoNotVisibleException
        lock_state = "Off" if enabled else "On"
        self.deviceProperties.SetButtonLockState(
            [
                ("DesiredButtonLockState", lock_state),
            ]
        )

    @property
    def voice_service_configured(self) -> Optional[bool]:
        """bool: Is a voice service configured on this device?"""
        self.zone_group_state.poll(self)
        if self._voice_config_state is None:
            return None
        return bool(int(self._voice_config_state))

    @property
    def mic_enabled(self) -> Optional[bool]:
        """bool: Is the device's microphone enabled?

        .. note:: Returns None if the device does not have a microphone
            or if a voice service is not configured.

        """
        self.zone_group_state.poll(self)
        if not self.voice_service_configured:
            return None
        return bool(int(self._mic_enabled))

    def get_current_track_info(self) -> Dict[str, str]:
        """Get information about the currently playing track.

        Returns:
            dict: A dictionary containing information about the currently
            playing track: playlist_position, duration, title, artist, album,
            position, uri, metadata, album_art, service_id and account_serial.
            ``playlist_position`` is the 1-based position of the track in the
            queue, as a string. Convert it with ``int()`` and subtract one
            before passing it to `play_from_queue`, which takes a 0-based index.

        If we're unable to return data for a field, we'll return an empty
        string. This can happen for all kinds of reasons so be sure to check
        values. For example, a track may not have complete metadata and be
        missing an album name. In this case track['album'] will be an empty
        string.

        .. note:: Calling this method on a slave in a group will not
            return the track the group is playing, but the last track
            this speaker was playing.

        """
        response = self.avTransport.GetPositionInfo(
            [("InstanceID", 0), ("Channel", "Master")]
        )

        track = {
            "title": "",
            "artist": "",
            "album": "",
            "album_art": "",
            "position": "",
        }
        track["playlist_position"] = response["Track"]
        track["duration"] = response["TrackDuration"]
        track["uri"] = response["TrackURI"]
        service_id, serial = service_account_from_uri(track["uri"])
        track["service_id"] = str(service_id) if service_id is not None else ""
        track["account_serial"] = str(serial) if serial is not None else ""
        track["position"] = response["RelTime"]

        metadata = response["TrackMetaData"]
        # Store the entire Metadata entry in the track, this can then be
        # used if needed by the client to restart a given URI
        track["metadata"] = metadata

        def _title_in_uri(title):
            """Returns True if the title contains URI components
            and the track title is repeated inside the track URI.

            Used to avoid using invalid values in title metadata.
            """
            if not title:
                return False

            source = self.music_source_from_uri(track["uri"])
            if source == MUSIC_SRC_LIBRARY:
                return False

            # HTTP files can have a zero duration (notably Ogg on S2).
            # A tag matching part of the filename is still a valid title.
            if source == MUSIC_SRC_WEB_FILE:
                path = urllib.parse.urlsplit(track["uri"]).path
                filename = urllib.parse.unquote(path.rsplit("/", 1)[-1])
                stem, _, extension = filename.rpartition(".")
                if extension and title in stem:
                    return False

            return title in track["uri"] or title in urllib.parse.unquote(track["uri"])

        def _parse_radio_metadata(metadata):
            """Try to parse trackinfo from radio metadata."""
            radio_track = {}
            trackinfo = (
                metadata.findtext(
                    ".//{urn:schemas-rinconnetworks-com:metadata-1-0/}streamContent"
                )
                or ""
            )
            index = trackinfo.find(" - ")

            if "TYPE=SNG|" in trackinfo:
                # Examples from services:
                #  Apple Music radio:
                #   "TYPE=SNG|TITLE Couleurs|ARTIST M83|ALBUM Saturdays = Youth"
                #  SiriusXM:
                #   "BR P|TYPE=SNG|TITLE 7.15.17 LA|ARTIST Eagles|ALBUM "
                tags = dict([p.split(" ", 1) for p in trackinfo.split("|") if " " in p])
                if tags.get("TITLE"):
                    radio_track["title"] = tags["TITLE"]
                if tags.get("ARTIST"):
                    radio_track["artist"] = tags["ARTIST"]
                if tags.get("ALBUM"):
                    radio_track["album"] = tags["ALBUM"]
            elif index > -1:
                radio_track["artist"] = trackinfo[:index].strip()
                radio_track["title"] = trackinfo[index + 3 :].strip()
            else:
                # Might find some kind of title anyway in metadata
                title = metadata.findtext(".//{http://purl.org/dc/elements/1.1/}title")
                # Avoid using URIs as the title
                if _title_in_uri(title):
                    radio_track["title"] = trackinfo
                else:
                    radio_track["title"] = title

            return radio_track

        # If the speaker is playing from the line-in source, querying for track
        # metadata will return "NOT_IMPLEMENTED".
        if metadata in ("", "NOT_IMPLEMENTED", None):
            return track

        metadata = XML.fromstring(really_utf8(metadata))

        # Duration seems to be '0:00:00' when listening to radio
        if track["duration"] == "0:00:00":
            track.update(_parse_radio_metadata(metadata))

        # Track may have been processed as radio, but metadata may still be incomplete.
        # This is necessary on Sonos Radio as it encodes metadata as a "regular" track.
        if not track["artist"]:
            # Track metadata is returned in DIDL-Lite format
            md_title = metadata.findtext(".//{http://purl.org/dc/elements/1.1/}title")
            if _title_in_uri(md_title):
                md_title = None
            md_artist = metadata.findtext(
                ".//{http://purl.org/dc/elements/1.1/}creator"
            )
            md_album = metadata.findtext(
                ".//{urn:schemas-upnp-org:metadata-1-0/upnp/}album"
            )

            # Preserve existing values if already processed
            track["title"] = track["title"] or md_title or ""
            track["artist"] = track["artist"] or md_artist or ""
            track["album"] = track["album"] or md_album or ""

        album_art_url = metadata.findtext(
            ".//{urn:schemas-upnp-org:metadata-1-0/upnp/}albumArtURI"
        )
        if album_art_url:
            track["album_art"] = self.music_library.build_album_art_full_uri(
                album_art_url
            )

        return track

    def get_current_media_info(self) -> Dict[str, str]:
        """Get information about the currently playing media.

        Returns:
            dict: A dictionary containing information about the currently
            playing media: uri, channel, channel_art (an absolute artwork
            URI, for example a radio station logo).

        If we're unable to return data for a field, we'll return an empty
        string.
        """
        response = self.avTransport.GetMediaInfo([("InstanceID", 0)])
        media = {"uri": "", "channel": "", "channel_art": ""}

        media["uri"] = response["CurrentURI"]

        metadata = response.get("CurrentURIMetaData")
        if metadata not in ("", "NOT_IMPLEMENTED", None):
            try:
                items = from_didl_string(metadata)
            except DIDLMetadataError:
                # Other controllers may set metadata that is not valid DIDL,
                # e.g. with no upnp:class. Fall back to just the title.
                items = None
                md_title = XML.fromstring(really_utf8(metadata)).findtext(
                    ".//{http://purl.org/dc/elements/1.1/}title"
                )
                media["channel"] = md_title or ""
            if items:
                item = items[0]
                media["channel"] = item.title or ""

                if artwork := getattr(item, "album_art_uri", None):
                    media["channel_art"] = self.music_library.build_album_art_full_uri(
                        artwork
                    )

        return media

    def get_speaker_info(
        self,
        refresh: bool = False,
        timeout: Optional[Union[float, Tuple[float, float]]] = None,
    ) -> Optional[Dict[str, Optional[str]]]:
        """Get information about the Sonos speaker.

        Arguments:
            refresh (bool): Refresh the speaker info and feature caches.
            timeout: How long to wait for the server to send
                data before giving up, as a float, or a
                ``(connect timeout, read timeout)`` tuple
                e.g. (3, 5). Default is no timeout.

        Returns:
            dict: Information about the Sonos speaker, such as the UID,
            MAC Address, and Zone Name.
        """
        if self.speaker_info and refresh is False:
            return self.speaker_info
        else:
            response = requests.get(
                self.base_url + "/xml/device_description.xml", timeout=timeout
            )
            dom = XML.fromstring(response.content)

        device = dom.find("{urn:schemas-upnp-org:device-1-0}device")
        if device is not None:
            service_types = device.findall(
                "{urn:schemas-upnp-org:device-1-0}serviceList/"
                "{urn:schemas-upnp-org:device-1-0}service/"
                "{urn:schemas-upnp-org:device-1-0}serviceType"
            )
            self._has_ht_control = any(
                service.text == "urn:schemas-upnp-org:service:HTControl:1"
                for service in service_types
            )
            self.speaker_info["zone_name"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}roomName"
            )

            # no zone icon in device_description.xml -> player icon
            self.speaker_info["player_icon"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}iconList/"
                "{urn:schemas-upnp-org:device-1-0}icon/"
                "{urn:schemas-upnp-org:device-1-0}url"
            )

            self.speaker_info["uid"] = self.uid
            self.speaker_info["serial_number"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}serialNum"
            )
            self.speaker_info["software_version"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}softwareVersion"
            )
            self.speaker_info["hardware_version"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}hardwareVersion"
            )
            self.speaker_info["model_number"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}modelNumber"
            )
            self.speaker_info["model_name"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}modelName"
            )
            self.speaker_info["display_version"] = device.findtext(
                "{urn:schemas-upnp-org:device-1-0}displayVersion"
            )

            # no mac address - extract from serial number
            mac = self.speaker_info["serial_number"].split(":")[0]
            self.speaker_info["mac_address"] = mac

            self._features = get_device_features(device)
            return self.speaker_info
        self._features = get_device_features(None)
        return None

    def get_current_transport_info(self) -> Dict[str, str]:
        """Get the current playback state.

        Returns:
            dict: The following information about the
            speaker's playing state:

            *   current_transport_state (``PLAYING``, ``TRANSITIONING``,
                ``PAUSED_PLAYBACK``, ``STOPPED``)
            *   current_transport_status (OK, ?)
            *   current_transport_speed (1, ?)

        This allows us to know if speaker is playing or not. Don't know other
        states of CurrentTransportStatus and CurrentSpeed.
        """
        response = self.avTransport.GetTransportInfo(
            [
                ("InstanceID", 0),
            ]
        )

        playstate = {
            "current_transport_status": "",
            "current_transport_state": "",
            "current_transport_speed": "",
        }

        playstate["current_transport_state"] = response["CurrentTransportState"]
        playstate["current_transport_status"] = response["CurrentTransportStatus"]
        playstate["current_transport_speed"] = response["CurrentSpeed"]

        return playstate

    @property
    @only_on_master
    def available_actions(self) -> List[str]:
        """The transport actions that are currently available on the
        speaker.

        :returns: list: A list of strings representing the available actions, such as
                    ['Set', 'Stop', 'Play'].

        Possible list items are: 'Set', 'Stop', 'Pause', 'Play',
        'Next', 'Previous', 'SeekTime', 'SeekTrackNr'.
        """
        result = self.avTransport.GetCurrentTransportActions([("InstanceID", 0)])
        actions = result["Actions"]
        # The actions might look like 'X_DLNA_SeekTime', but we only want the
        # last part
        return [action.split("_")[-1] for action in actions.split(", ")]

    def get_queue(
        self, start: int = 0, max_items: int = 100, full_album_art_uri: bool = False
    ) -> Queue:
        """Get information about the queue.

        :param start: Starting number of returned matches
        :param max_items: Maximum number of returned matches
        :param full_album_art_uri: If the album art URI should include the
            IP address
        :returns: A :py:class:`~.soco.data_structures.Queue` object

        This method is heavily based on Sam Soffes (aka soffes) ruby
        implementation
        """
        queue = []
        response = self.contentDirectory.Browse(
            [
                ("ObjectID", "Q:0"),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", start),
                ("RequestedCount", max_items),
                ("SortCriteria", ""),
            ]
        )
        result = response["Result"]

        metadata = {}
        for tag in ["NumberReturned", "TotalMatches", "UpdateID"]:
            metadata[camel_to_underscore(tag)] = int(response[tag])

        # Speakers return a DIDL-Lite document even for an empty queue, but a
        # blank result can't be parsed, so treat it as empty too.
        if not result:
            return Queue(queue, **metadata)

        items = from_didl_string(result)
        for item in items:
            # Check if the album art URI should be fully qualified
            if full_album_art_uri:
                self.music_library._update_album_art_to_full_uri(item)
            queue.append(item)

        return Queue(queue, **metadata)

    @property
    def queue_size(self) -> Optional[int]:
        """int: Size of the queue."""
        return self.get_queue_info()["queue_size"]

    def get_queue_info(self) -> Dict[str, Optional[int]]:
        """Return queue_size and update_id without loading track metadata."""
        response = self.contentDirectory.Browse(
            [
                ("ObjectID", "Q:0"),
                ("BrowseFlag", "BrowseMetadata"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 1),
                ("SortCriteria", ""),
            ]
        )
        dom = XML.fromstring(really_utf8(response["Result"]))

        queue_size = None
        container = dom.find("{urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/}container")
        if container is not None:
            child_count = container.get("childCount")
            if child_count is not None:
                queue_size = int(child_count)

        return {"queue_size": queue_size, "update_id": int(response["UpdateID"])}

    def get_sonos_playlists(self, *args, **kwargs) -> SearchResult:
        """Convenience method for calling
        ``soco.music_library.get_music_library_information('sonos_playlists')``

        Refer to the docstring for that method: `get_music_library_information`

        """
        args = tuple(["sonos_playlists"] + list(args))
        return self.music_library.get_music_library_information(*args, **kwargs)

    @only_on_master
    def add_uri_to_queue(
        self,
        uri: str,
        position: int = 0,
        as_next: bool = False,
        title: str = "",
        mime_type: Optional[str] = None,
        **kwargs: object,
    ) -> int:
        """Add the URI to the queue.

        Args:
            uri (str): URI of the media to add.
            position (int): The index (1-based) at which the URI should be
                added. Default is 0 (add URI at the end of the queue).
            as_next (bool): Whether this URI should be played as the next
                track in shuffle mode.
            title (str): The title to show in the player.
            mime_type (str): The MIME type of the media. If provided, the
                corresponding HTTP protocol info is included in the DIDL
                metadata.
            kwargs: additional arguments such as timeout.

        Returns:
            int: The 1-based position of the new item in the queue. Subtract
            one before passing it to `play_from_queue`, which takes a
            0-based index.
        """
        if mime_type:
            item = _create_uri_didl_item(uri, title, mime_type)
        else:
            res = [DidlResource(uri=uri, protocol_info="x-rincon-playlist:*:*:*")]
            item = DidlObject(resources=res, title=title, parent_id="", item_id="")
        return self.add_to_queue(item, position, as_next, **kwargs)

    @only_on_master
    def add_to_queue(
        self,
        queueable_item,
        position: int = 0,
        as_next: bool = False,
        **kwargs: object,
    ) -> int:
        """Add a queueable item to the queue.

        Args:
            queueable_item (DidlObject or MusicServiceItem): The item to be
                added to the queue
            position (int): The index (1-based) at which the URI should be
                added. Default is 0 (add URI at the end of the queue).
            as_next (bool): Whether this URI should be played as the next
                track in shuffle mode. This only works if ``play_mode=SHUFFLE``.

        Returns:
            int: The 1-based position of the new item in the queue. Subtract
            one before passing it to `play_from_queue`, which takes a
            0-based index.
        """
        metadata = to_didl_string(queueable_item)
        response = self.avTransport.AddURIToQueue(
            [
                ("InstanceID", 0),
                ("EnqueuedURI", queueable_item.resources[0].uri),
                ("EnqueuedURIMetaData", metadata),
                ("DesiredFirstTrackNumberEnqueued", position),
                ("EnqueueAsNext", int(as_next)),
            ],
            **kwargs,
        )
        qnumber = response["FirstTrackNumberEnqueued"]
        return int(qnumber)

    def add_multiple_to_queue(
        self,
        items,
        container: Optional[DidlObject] = None,
        **kwargs: object,
    ) -> None:
        """Add a sequence of items to the queue.

        Args:
            items (list): A sequence of items to be added to the queue
            container (DidlObject, optional): A container object which
                includes the items.
        """
        if container is not None:
            container_uri = container.resources[0].uri
            container_metadata = to_didl_string(container)
        else:
            container_uri = ""  # Sonos seems to accept this as well
            container_metadata = ""

        chunk_size = 16  # With each request, we can only add 16 items
        item_list = list(items)  # List for slicing
        for index in range(0, len(item_list), chunk_size):
            chunk = item_list[index : index + chunk_size]
            uris = " ".join([item.resources[0].uri for item in chunk])
            uri_metadata = " ".join([to_didl_string(item) for item in chunk])
            self.avTransport.AddMultipleURIsToQueue(
                [
                    ("InstanceID", 0),
                    ("UpdateID", 0),
                    ("NumberOfURIs", len(chunk)),
                    ("EnqueuedURIs", uris),
                    ("EnqueuedURIsMetaData", uri_metadata),
                    ("ContainerURI", container_uri),
                    ("ContainerMetaData", container_metadata),
                    ("DesiredFirstTrackNumberEnqueued", 0),
                    ("EnqueueAsNext", 0),
                ],
                **kwargs,
            )

    @only_on_master
    def remove_from_queue(self, index: int) -> None:
        """Remove a track from the queue by index. The index number is
        required as an argument, where the first index is 0.

        Args:
            index (int): The (0-based) index of the track to remove
        """
        # TODO: what do these parameters actually do?
        updid = "0"
        objid = "Q:0/" + str(index + 1)
        self.avTransport.RemoveTrackFromQueue(
            [
                ("InstanceID", 0),
                ("ObjectID", objid),
                ("UpdateID", updid),
            ]
        )

    @only_on_master
    def clear_queue(self) -> None:
        """Remove all tracks from the queue."""
        self.avTransport.RemoveAllTracksFromQueue(
            [
                ("InstanceID", 0),
            ]
        )

    @only_on_master
    def remove_range_from_queue(
        self, start: int, num_tracks: int, update_id: int = 0
    ) -> int:
        """Remove a block of tracks from the queue.

        Args:
            start (int): The 0-based index of the first track to remove.
            num_tracks (int): The number of tracks to remove.
            update_id (int): The queue update id to operate on, or 0 for
                the current queue state.

        Returns:
            int: The new queue update id.

        Raises:
            ValueError: If ``start`` is negative or ``num_tracks`` is less
                than 1. A range beyond the end of the queue is rejected by
                the speaker.
        """
        if start < 0 or num_tracks <= 0:
            raise ValueError("Invalid start or num_tracks")
        response = self.avTransport.RemoveTrackRangeFromQueue(
            [
                ("InstanceID", 0),
                ("UpdateID", update_id),
                ("StartingIndex", start + 1),  # Sonos indices are 1-based
                ("NumberOfTracks", num_tracks),
            ]
        )
        return int(response["NewUpdateID"])

    @only_on_master
    def reorder_queue(self, start: int, num_tracks: int, insert_before: int) -> None:
        """Move a block of tracks within the queue.

        ``insert_before`` is evaluated against the queue before the move;
        pass the queue length (or more) to move the block to the end.

        Args:
            start (int): The 0-based index of the first track to move.
            num_tracks (int): The number of tracks to move.
            insert_before (int): The 0-based index before which to insert
                the block.

        Raises:
            ValueError: If the arguments are out of range, or
                ``insert_before`` falls inside the moved block.
        """
        self._reorder_queue(start, num_tracks, insert_before, self.queue_size)

    def _reorder_queue(self, start, num_tracks, insert_before, queue_length):
        """Move a block of tracks within a queue of the given length.

        See :py:meth:`reorder_queue`.
        """
        if (
            start < 0
            or num_tracks <= 0
            or insert_before < 0
            or start + num_tracks > queue_length
            or start < insert_before < start + num_tracks
        ):
            raise ValueError(
                "Invalid start, num_tracks or insert_before for queue of "
                "length %d" % queue_length
            )
        # Anything past the end of the queue means "move to the end"
        insert_before = min(insert_before, queue_length)
        if insert_before in (start, start + num_tracks):
            return  # Already in position
        self.avTransport.ReorderTracksInQueue(
            [
                ("InstanceID", 0),
                ("StartingIndex", start + 1),
                ("NumberOfTracks", num_tracks),
                ("InsertBefore", insert_before + 1),
                ("UpdateID", 0),
            ]
        )

    @only_on_master
    def move_in_queue(self, start: int, new_pos: int) -> None:
        """Move a single track to a new position in the queue.

        This is a convenience method for :py:meth:`reorder_queue`. As with
        :py:meth:`move_in_sonos_playlist`, ``new_pos`` is the position of the
        track after the move, as when moving an item within a Python list.

        Example::

            # Swap the first two tracks
            device.move_in_queue(0, 1)

        Args:
            start (int): The 0-based index of the track to move.
            new_pos (int): The 0-based index the track should have after the
                move.

        Raises:
            ValueError: If ``start`` or ``new_pos`` is out of range.
        """
        queue_length = self.queue_size
        if not 0 <= new_pos < queue_length:
            raise ValueError(
                "Invalid new_pos %d for queue of length %d" % (new_pos, queue_length)
            )
        # reorder_queue inserts before an index in the queue as it was before
        # the move, so moving a track later needs the index after new_pos
        insert_before = new_pos + 1 if new_pos > start else new_pos
        self._reorder_queue(start, 1, insert_before, queue_length)

    def create_sonos_playlist(self, title: str) -> DidlPlaylistContainer:
        """Create a new empty Sonos playlist.

        Args:
            title: Name of the playlist

        :rtype: :py:class:`~.soco.data_structures.DidlPlaylistContainer`
        """
        response = self.avTransport.CreateSavedQueue(
            [
                ("InstanceID", 0),
                ("Title", title),
                ("EnqueuedURI", ""),
                ("EnqueuedURIMetaData", ""),
            ]
        )

        item_id = response["AssignedObjectID"]
        obj_id = item_id.split(":", 2)[1]
        uri = f"file:///jffs/settings/savedqueues.rsq#{obj_id}"

        res = [DidlResource(uri=uri, protocol_info="x-rincon-playlist:*:*:*")]
        return DidlPlaylistContainer(
            resources=res, title=title, parent_id="SQ:", item_id=item_id
        )

    @only_on_master
    def create_sonos_playlist_from_queue(self, title: str) -> DidlPlaylistContainer:
        """Create a new Sonos playlist from the current queue.

        Args:
            title: Name of the playlist

        :rtype: :py:class:`~.soco.data_structures.DidlPlaylistContainer`
        """
        # Note: probably same as Queue service method SaveAsSonosPlaylist
        # but this has not been tested.  This method is what the
        # controller uses.
        response = self.avTransport.SaveQueue(
            [("InstanceID", 0), ("Title", title), ("ObjectID", "")]
        )
        item_id = response["AssignedObjectID"]
        obj_id = item_id.split(":", 2)[1]
        uri = f"file:///jffs/settings/savedqueues.rsq#{obj_id}"
        res = [DidlResource(uri=uri, protocol_info="x-rincon-playlist:*:*:*")]
        return DidlPlaylistContainer(
            resources=res, title=title, parent_id="SQ:", item_id=item_id
        )

    @only_on_master
    def remove_sonos_playlist(
        self, sonos_playlist: Union[DidlPlaylistContainer, str]
    ) -> bool:
        """Remove a Sonos playlist.

        Args:
            sonos_playlist (DidlPlaylistContainer): Sonos playlist to remove
                or the item_id (str).

        Returns:
            bool: True if successful, False otherwise

        Raises:
            SoCoUPnPException: If sonos_playlist does not point to a valid
                object.

        """
        object_id = getattr(sonos_playlist, "item_id", sonos_playlist)
        return self.contentDirectory.DestroyObject([("ObjectID", object_id)])

    def add_item_to_sonos_playlist(
        self, queueable_item: DidlObject, sonos_playlist: DidlPlaylistContainer
    ) -> None:
        """Adds a queueable item to a Sonos' playlist.

        Args:
            queueable_item (DidlObject): the item to add to the Sonos' playlist
            sonos_playlist (DidlPlaylistContainer): the Sonos' playlist to
                which the item should be added
        """
        # Get the update_id for the playlist
        response, _ = self.music_library._music_lib_search(sonos_playlist.item_id, 0, 1)
        update_id = response["UpdateID"]

        # Form the metadata for queueable_item
        metadata = to_didl_string(
            playlist_track_from_queue(queueable_item, sonos_playlist.item_id)
        )

        # Make the request
        self.avTransport.AddURIToSavedQueue(
            [
                ("InstanceID", 0),
                ("UpdateID", update_id),
                ("ObjectID", sonos_playlist.item_id),
                ("EnqueuedURI", queueable_item.resources[0].uri),
                ("EnqueuedURIMetaData", metadata),
                # 2 ** 32 - 1 = 4294967295, this field has always this value. Most
                # likely, playlist positions are represented as a 32 bit uint and
                # this is therefore the largest index possible. Asking to add at
                # this index therefore probably amounts to adding it "at the end"
                ("AddAtIndex", 4294967295),
            ]
        )

    @only_on_master
    def set_sleep_timer(self, sleep_time_seconds: Optional[int]) -> None:
        """Sets the sleep timer.

        Args:
            sleep_time_seconds (int or NoneType): How long to wait before
                turning off speaker in seconds, None to cancel a sleep timer.
                Maximum value of 86399

        Raises:
            SoCoException: Upon errors interacting with Sonos controller
            ValueError: Argument/Syntax errors

        """
        # Note: A value of None for sleep_time_seconds is valid, and needs to
        # be preserved distinctly separate from 0. 0 means go to sleep now,
        # which will immediately start the sound tapering, and could be a
        # useful feature, while None means cancel the current timer
        try:
            if sleep_time_seconds is None:
                sleep_time = ""
            else:
                sleep_time = format(datetime.timedelta(seconds=int(sleep_time_seconds)))
            self.avTransport.ConfigureSleepTimer(
                [
                    ("InstanceID", 0),
                    ("NewSleepTimerDuration", sleep_time),
                ]
            )
        except SoCoUPnPException as err:
            if "Error 402 received" in str(err):
                raise ValueError(
                    "invalid sleep_time_seconds, must be integer \
                    value between 0 and 86399 inclusive or None"
                ) from err
            raise
        except ValueError as error:
            raise ValueError(
                "invalid sleep_time_seconds, must be integer \
                value between 0 and 86399 inclusive or None"
            ) from error

    @only_on_master
    def get_sleep_timer(self) -> Optional[int]:
        """Retrieves remaining sleep time, if any

        Returns:
            int or NoneType: Number of seconds left in timer. If there is no
                sleep timer currently set it will return None.
        """
        resp = self.avTransport.GetRemainingSleepTimerDuration(
            [
                ("InstanceID", 0),
            ]
        )
        if resp["RemainingSleepTimerDuration"]:
            times = resp["RemainingSleepTimerDuration"].split(":")
            return int(times[0]) * 3600 + int(times[1]) * 60 + int(times[2])
        else:
            return None

    def check_for_update(
        self, timeout: Optional[float] = None, cached_only: bool = False
    ) -> Optional[update.UpdateStatus]:
        """Check whether a software update is available for this speaker.

        The speaker asks the update server for the household's update
        manifest, and the target version for this speaker is looked up in it.

        Args:
            timeout: How long to wait for the speaker and the manifest
                download, in seconds. Defaults to
                :data:`~soco.config.REQUEST_TIMEOUT`.
            cached_only (bool): If `True`, the speaker reports the update
                manifest it already knows about instead of asking the update
                server for the latest one. The manifest itself is still
                downloaded from its URL. Defaults to `False`.

        Returns:
            ~soco.update.UpdateStatus: The installed and latest versions, or
            `None` if the speaker doesn't offer an update manifest.

        Raises:
            SoCoException: If the speaker's hardware version can't be parsed.
            ~soco.update.UnsupportedModelError: If the update manifest has no
                target for the speaker's model. A subclass of
                :class:`~soco.exceptions.SoCoException`.
        """
        if timeout is None:
            timeout = config.REQUEST_TIMEOUT
        response = self.zoneGroupTopology.CheckForUpdate(
            [
                ("UpdateType", "Software"),
                ("CachedOnly", "1" if cached_only else "0"),
                ("Version", ""),
            ],
            timeout=timeout,
        )
        item = update.parse_update_item(response.get("UpdateItem"))
        if item is None or not item.manifest_url:
            return None
        info = self.get_speaker_info(refresh=True, timeout=timeout)
        hardware = update.parse_hardware_version(info.get("hardware_version"))
        if hardware is None:
            raise SoCoException(
                "Unexpected hardware version: {}".format(info.get("hardware_version"))
            )
        model, submodel = hardware
        manifest = update.UpdateManifest.fetch(item.manifest_url, timeout=timeout)
        target = manifest.target(model, submodel, info["software_version"])
        if target is None:
            raise update.UnsupportedModelError(model, submodel, item.manifest_url)
        version, url = target
        return update.UpdateStatus(
            info["software_version"], version, url, item.software_generation
        )

    def begin_software_update(
        self, update_url: str, flags: int = update.FLAG_PROGRESS_MONITORED
    ) -> None:
        """Start a software update of this speaker.

        Only this speaker is updated. Use :func:`soco.update.monitor_update`
        to follow its progress when the
        :data:`~soco.update.FLAG_PROGRESS_MONITORED` flag is set. S1 speakers
        install the update but don't report progress, see
        :attr:`~soco.update.UpdateStatus.supports_progress`.

        Args:
            update_url (str): The ``update_url`` from :meth:`check_for_update`.
            flags (int): ``BeginSoftwareUpdate`` flags.
        """
        self.zoneGroupTopology.BeginSoftwareUpdate(
            [("UpdateURL", update_url), ("Flags", flags), ("ExtraOptions", "")]
        )

    @only_on_master
    def reorder_sonos_playlist(self, sonos_playlist, tracks, new_pos, update_id=0):
        """Reorder and/or remove tracks in a Sonos playlist.

        The underlying call is quite complex as it can both move a track
        within the list or delete a track from the playlist.  All of this
        depends on what tracks and new_pos specify.

        If a list is specified for tracks, then a list must be used for
        new_pos. Each list element is a discrete modification and the next
        list operation must anticipate the new state of the playlist.

        If a comma formatted string to tracks is specified, then use
        a similar string to specify new_pos. Those operations should be
        ordered from the end of the list to the beginning

        See the helper methods
        :py:meth:`clear_sonos_playlist`, :py:meth:`move_in_sonos_playlist`,
        :py:meth:`remove_from_sonos_playlist` for simplified usage.

        update_id - If you have a series of operations, tracking the update_id
        and setting it, will save a lookup operation.

        Examples:
          To reorder the first two tracks::

            # sonos_playlist specified by the DidlPlaylistContainer object
            sonos_playlist = device.get_sonos_playlists()[0]
            device.reorder_sonos_playlist(sonos_playlist,
                                          tracks=[0, ], new_pos=[1, ])
            # OR specified by the item_id
            device.reorder_sonos_playlist('SQ:0', tracks=[0, ], new_pos=[1, ])

          To delete the second track::

            # tracks/new_pos are a list of int
            device.reorder_sonos_playlist(sonos_playlist,
                                          tracks=[1, ], new_pos=[None, ])
            # OR tracks/new_pos are a list of int-like
            device.reorder_sonos_playlist(sonos_playlist,
                                          tracks=['1', ], new_pos=['', ])
            # OR tracks/new_pos are strings - no transform is done
            device.reorder_sonos_playlist(sonos_playlist, tracks='1',
                                          new_pos='')

          To reverse the order of a playlist with 4 items::

            device.reorder_sonos_playlist(sonos_playlist, tracks='3,2,1,0',
                                          new_pos='0,1,2,3')

        Args:
            sonos_playlist
                (:py:class:`~.soco.data_structures.DidlPlaylistContainer`): The
                Sonos playlist object or the item_id (str) of the Sonos
                playlist.
            tracks (list): list of track indices(int) to reorder. May also be
                a list of int like things. i.e. ``['0', '1',]`` OR it may be a
                str of comma separated int like things. ``"0,1"``.  Tracks are
                **0**-based. Meaning the first track is track 0, just like
                indexing into a Python list.
            new_pos (list): list of new positions (int|None)
                corresponding to track_list. MUST be the same type as
                ``tracks``. **0**-based, see tracks above. ``None`` is the
                indicator to remove the track. If using a list of strings,
                then a remove is indicated by an empty string.
            update_id (int): operation id (default: 0) If set to 0, a lookup
                is done to find the correct value.

        Returns:
            dict: Which contains 3 elements: change, length and update_id.
            Change in size between original playlist and the resulting
            playlist, the length of resulting playlist, and the new
            update_id.

        Raises:
            SoCoUPnPException: If playlist does not exist or if your tracks
                and/or new_pos arguments are invalid.
        """
        # allow either a string 'SQ:10' or an object with item_id attribute.
        object_id = getattr(sonos_playlist, "item_id", sonos_playlist)

        if isinstance(tracks, str):
            track_list = [
                tracks,
            ]
            position_list = [
                new_pos,
            ]
        elif isinstance(tracks, int):
            track_list = [
                tracks,
            ]
            if new_pos is None:
                new_pos = ""
            position_list = [
                new_pos,
            ]
        else:
            track_list = [str(x) for x in tracks]
            position_list = [str(x) if x is not None else "" for x in new_pos]
        # track_list = ','.join(track_list)
        # position_list = ','.join(position_list)
        length = None
        if update_id == 0:  # retrieve the update id for the object
            _, metadata = self.music_library._music_lib_search(object_id, 0, 1)
            update_id = metadata["update_id"]
            length = metadata["total_matches"]
        change = 0

        for track, position in zip(track_list, position_list):
            if track == position:  # there is no move, a no-op
                continue
            response = self.avTransport.ReorderTracksInSavedQueue(
                [
                    ("InstanceID", 0),
                    ("ObjectID", object_id),
                    ("UpdateID", update_id),
                    ("TrackList", track),
                    ("NewPositionList", position),
                ]
            )
            change += int(response["QueueLengthChange"])
            update_id = int(response["NewUpdateID"])
            length = int(response["NewQueueLength"])
        if length is None:
            # Every requested move was a no-op, so the playlist is unchanged
            _, metadata = self.music_library._music_lib_search(object_id, 0, 1)
            update_id = metadata["update_id"]
            length = metadata["total_matches"]
        response = {"change": change, "update_id": update_id, "length": length}
        return response

    @only_on_master
    def clear_sonos_playlist(
        self, sonos_playlist: Union[DidlPlaylistContainer, str], update_id: int = 0
    ) -> Dict[str, int]:
        """Clear all tracks from a Sonos playlist.
        This is a convenience method for :py:meth:`reorder_sonos_playlist`.

        Example::

            device.clear_sonos_playlist(sonos_playlist)

        Args:
            sonos_playlist
                (:py:class:`~.soco.data_structures.DidlPlaylistContainer`):
                Sonos playlist object or the item_id (str) of the Sonos
                playlist.
            update_id (int): Optional update counter for the object. If left
                at the default of 0, it will be looked up.

        Returns:
            dict: See :py:meth:`reorder_sonos_playlist`

        Raises:
            ValueError: If sonos_playlist specified by string and is not found.
            SoCoUPnPException: See :py:meth:`reorder_sonos_playlist`
        """
        if not isinstance(sonos_playlist, DidlPlaylistContainer):
            sonos_playlist = self.get_sonos_playlist_by_attr("item_id", sonos_playlist)
        count = self.music_library.browse(ml_item=sonos_playlist).total_matches
        tracks = ",".join([str(x) for x in range(count)])
        if tracks:
            return self.reorder_sonos_playlist(
                sonos_playlist, tracks=tracks, new_pos="", update_id=update_id
            )
        else:
            return {"change": 0, "update_id": update_id, "length": count}

    @only_on_master
    def move_in_sonos_playlist(
        self,
        sonos_playlist: Union[DidlPlaylistContainer, str],
        track: int,
        new_pos: int,
        update_id: int = 0,
    ) -> Dict[str, int]:
        """Move a track to a new position within a Sonos Playlist.
        This is a convenience method for :py:meth:`reorder_sonos_playlist`.

        Example::

            device.move_in_sonos_playlist(sonos_playlist, track=0, new_pos=1)

        Args:
            sonos_playlist
                (:py:class:`~.soco.data_structures.DidlPlaylistContainer`):
                Sonos playlist object or the item_id (str) of the Sonos
                playlist.
            track (int): **0**-based position of the track to move. The first
                track is track 0, just like indexing into a Python list.
            new_pos (int): **0**-based location to move the track.
            update_id (int): Optional update counter for the object. If left
                at the default of 0, it will be looked up.

        Returns:
            dict: See :py:meth:`reorder_sonos_playlist`

        Raises:
            SoCoUPnPException: See :py:meth:`reorder_sonos_playlist`
        """
        return self.reorder_sonos_playlist(
            sonos_playlist, int(track), int(new_pos), update_id
        )

    @only_on_master
    def remove_from_sonos_playlist(
        self,
        sonos_playlist: Union[DidlPlaylistContainer, str],
        track: int,
        update_id: int = 0,
    ) -> Dict[str, int]:
        """Remove a track from a Sonos Playlist.
        This is a convenience method for :py:meth:`reorder_sonos_playlist`.

        Example::

            device.remove_from_sonos_playlist(sonos_playlist, track=0)

        Args:
            sonos_playlist
                (:py:class:`~.soco.data_structures.DidlPlaylistContainer`):
                Sonos playlist object or the item_id (str) of the Sonos
                playlist.
            track (int): **0**-based position of the track to remove. The first
                track is track 0, just like indexing into a Python list.
            update_id (int): Optional update counter for the object. If left
                at the default of 0, it will be looked up.

        Returns:
            dict: See :py:meth:`reorder_sonos_playlist`

        Raises:
            SoCoUPnPException: See :py:meth:`reorder_sonos_playlist`
        """
        return self.reorder_sonos_playlist(sonos_playlist, int(track), None, update_id)

    @only_on_master
    def get_sonos_playlist_by_attr(
        self, attr_name: str, match: str
    ) -> DidlPlaylistContainer:
        """Return the first Sonos Playlist DidlPlaylistContainer that
        matches the attribute specified.

        Args:
            attr_name (str): DidlPlaylistContainer attribute to compare. The
                most useful being: 'title' and 'item_id'.
            match (str): Value to match.

        Returns:
            (:class:`~.soco.data_structures.DidlPlaylistContainer`): The
                first matching playlist object.

        Raises:
            (AttributeError): If indicated attribute name does not exist.
            (ValueError): If a match can not be found.

        Example::

            device.get_sonos_playlist_by_attr('title', 'Foo')
            device.get_sonos_playlist_by_attr('item_id', 'SQ:3')

        """
        for sonos_playlist in self.get_sonos_playlists(complete_result=True):
            if getattr(sonos_playlist, attr_name) == match:
                return sonos_playlist
        raise ValueError(f'No match on "{attr_name}" for value "{match}"')

    def get_battery_info(
        self, timeout: Optional[float] = 3.0
    ) -> Dict[str, Union[str, int]]:
        """Get battery information for a Sonos speaker.

        Obtains battery information for Sonos speakers that report it. This only
        applies to Sonos Move speakers at the time of writing.

        This method may only work on Sonos 'S2' systems.

        Args:
            timeout (float, optional): The timeout to use when making the
                HTTP request.

        Returns:
            dict: A `dict` containing battery status data.

            Example return value::

                {'Health': 'GREEN',
                 'Level': 100,
                 'Temperature': 'NORMAL',
                 'PowerSource': 'SONOS_CHARGING_RING'}

        Raises:
            NotSupportedException: If the speaker does not report battery
                information.
            ConnectionError: If the HTTP connection failed, or returned an
                unsuccessful status code.
            TimeoutError: If making the HTTP connection, or reading the
                response, timed out.
        """

        # Retrieve information from the speaker's status URL
        try:
            response = requests.get(
                self.base_url + "/status/batterystatus", timeout=timeout
            )
        except (ConnectTimeout, ReadTimeout) as error:
            raise TimeoutError from error
        except RequestsConnectionError as error:
            raise ConnectionError from error

        if response.status_code != 200:
            raise ConnectionError

        # Convert the XML response and traverse to obtain the battery information
        battery_info = {}
        try:
            zp_info = xmltodict.parse(response.text)["ZPSupportInfo"]
            for info_item in zp_info["LocalBatteryStatus"]["Data"]:
                battery_info[info_item["@name"]] = info_item["#text"]
            try:
                battery_info["Level"] = int(battery_info["Level"])
            except (KeyError, ValueError):
                pass
        except (KeyError, ExpatError, TypeError) as error:
            # Battery information not supported
            raise NotSupportedException from error

        return battery_info


def soco_reset() -> None:
    """Reset the SoCo module.

    Clears out the singleton instance cache and the zone group states. Use
    this to reset SoCo state, for example when testing. Note that this does
    not close any open connections or release other resources. This function
    is not thread-safe and must not be called while the API is in use from
    other threads. Unsubscribe from events before calling it, because the
    zone group states track active subscriptions.
    """
    _ArgsSingleton._instances.clear()
    # Zone group states hold instances created before the reset
    SoCo.zone_group_states.clear()


# definition section

NS = {
    "dc": "{http://purl.org/dc/elements/1.1/}",
    "upnp": "{urn:schemas-upnp-org:metadata-1-0/upnp/}",
    "": "{urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/}",
}

# Valid play modes and their meanings as (shuffle, repeat) tuples
PLAY_MODES: Dict[str, Tuple[bool, Union[bool, Literal["ONE"]]]] = {
    "NORMAL": (False, False),
    "SHUFFLE_NOREPEAT": (True, False),
    "SHUFFLE": (True, True),
    "REPEAT_ALL": (False, True),
    "SHUFFLE_REPEAT_ONE": (True, "ONE"),
    "REPEAT_ONE": (False, "ONE"),
}
# Inverse mapping of PLAY_MODES
PLAY_MODE_BY_MEANING = {meaning: mode for mode, meaning in PLAY_MODES.items()}

# Soundbar product names
SOUNDBARS = (
    "arc",
    "arc sl",
    "arc ultra",
    "beam",
    "beam ultra",
    "playbase",
    "playbar",
    "ray",
    "sonos amp",
)

ARC_ULTRA_PRODUCT_NAME = "arc ultra"
BEAM_ULTRA_PRODUCT_NAME = "beam ultra"
ULTRA_SOUNDBARS = (ARC_ULTRA_PRODUCT_NAME, BEAM_ULTRA_PRODUCT_NAME)

if config.SOCO_CLASS is None:
    config.SOCO_CLASS = SoCo
