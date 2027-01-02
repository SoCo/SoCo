from unittest import mock
from urllib.parse import quote

import pytest
import requests_mock
from conftest import IP_ADDR

from soco import SoCo
from soco.core import AUDIO_INPUT_FORMATS, _decode_audio_input_format
from soco.data_structures import (
    DidlAudioBroadcast,
    DidlFavorite,
    DidlMusicTrack,
    DidlPlaylistContainer,
    DidlResource,
    Queue,
    playlist_track_from_queue,
    to_didl_string,
)
from soco.data_structures_entry import from_didl_string
from soco.exceptions import (
    NotSupportedException,
    SoCoNotVisibleException,
    SoCoSlaveException,
    SoCoUPnPException,
)
from soco.groups import ZoneGroup
from soco.xml import XML
from soco.zonegroupstate import parse_channel_map


@pytest.fixture()
def moco_only_on_master():
    """A mock soco with fake services.

    Allows calls to services to be tracked. Should not cause any network
    access
    """
    services = (
        "AVTransport",
        "RenderingControl",
        "DeviceProperties",
        "ContentDirectory",
        "ZoneGroupTopology",
        "GroupRenderingControl",
    )
    patchers = [mock.patch(f"soco.core.{service}") for service in services]
    for patch in patchers:
        patch.start()
    yield SoCo(IP_ADDR)
    for patch in reversed(patchers):
        patch.stop()


ZGS = (
    """<ZoneGroupState>
      <ZoneGroups>
        <ZoneGroup Coordinator="RINCON_000XXX1400" ID="RINCON_000E5876A0E801400:210">
          <ZoneGroupMember
              UUID="RINCON_000XXX1400"
              Location="http://192.168.1.101:1400/xml/device_description.xml"
              ZoneName="Kitchen"
              Icon="x-rincon-roomicon:kitchen"
              Configuration="1"
              SoftwareVersion="49.2-64250"
              MinCompatibleVersion="48.0-00000"
              LegacyCompatibleVersion="36.0-00000"
              BootSeq="162"
              TVConfigurationError="0"
              HdmiCecAvailable="0"
              WirelessMode="0"
              WirelessLeafOnly="0"
              HasConfiguredSSID="1"
              ChannelFreq="2437"
              BehindWifiExtender="0"
              WifiEnabled="1"
              Orientation="0"
              RoomCalibrationState="4"
              SecureRegState="3"
              VoiceConfigState="0"
              MicEnabled="0"
              AirPlayEnabled="0"
              IdleState="1"
              MoreInfo=""/>
          <ZoneGroupMember
              UUID="RINCON_B8E93781F3EA01400"
              Location="http://192.168.1.31:1400/xml/device_description.xml"
              ZoneName="Living Room"
              Icon="x-rincon-roomicon:masterbedroom"
              Configuration="1"
              SoftwareVersion="49.2-64250"
              MinCompatibleVersion="48.0-00000"
              LegacyCompatibleVersion="36.0-00000"
              BootSeq="226"
              TVConfigurationError="0"
              HdmiCecAvailable="0"
              WirelessMode="0"
              WirelessLeafOnly="0"
              HasConfiguredSSID="1"
              ChannelFreq="2437"
              BehindWifiExtender="0"
              WifiEnabled="1"
              Orientation="0"
              RoomCalibrationState="4"
              SecureRegState="3"
              VoiceConfigState="0"
              MicEnabled="0"
              AirPlayEnabled="0"
              IdleState="1"
              MoreInfo=""/>
        </ZoneGroup>
        <ZoneGroup Coordinator="RINCON_000E58A53FAE01400" """
    """ID="RINCON_000E58A53FAE01400:107">
          <ZoneGroupMember
              UUID="RINCON_000E58A53FAE01400"
              Location="http://192.168.1.173:1400/xml/device_description.xml"
              ZoneName="Stue"
              Icon="x-rincon-roomicon:living"
              Configuration="1"
              SoftwareVersion="49.2-64250"
              MinCompatibleVersion="48.0-00000"
              LegacyCompatibleVersion="36.0-00000"
              BootSeq="1777"
              TVConfigurationError="0"
              HdmiCecAvailable="0"
              WirelessMode="0"
              WirelessLeafOnly="0"
              HasConfiguredSSID="0"
              ChannelFreq="2437"
              BehindWifiExtender="0"
              WifiEnabled="1"
              Orientation="0"
              RoomCalibrationState="4"
              SecureRegState="3"
              VoiceConfigState="2"
              MicEnabled="0"
              AirPlayEnabled="0"
              IdleState="1"
              MoreInfo=""/>
        </ZoneGroup>
        <ZoneGroup Coordinator="RINCON_000E5884455C01400" """
    """ID="RINCON_000E5884455C01400:114">
          <ZoneGroupMember
              UUID="RINCON_000E5884455C01400"
              Location="http://192.168.1.197:1400/xml/device_description.xml"
              ZoneName="Kontor"
              Icon="x-rincon-roomicon:office"
              Configuration="1"
              SoftwareVersion="49.2-64250"
              MinCompatibleVersion="48.0-00000"
              LegacyCompatibleVersion="36.0-00000"
              BootSeq="196"
              TVConfigurationError="0"
              HdmiCecAvailable="0"
              WirelessMode="0"
              WirelessLeafOnly="0"
              HasConfiguredSSID="1"
              ChannelFreq="2437"
              BehindWifiExtender="0"
              WifiEnabled="1"
              Orientation="0"
              RoomCalibrationState="4"
              SecureRegState="3"
              VoiceConfigState="2"
              MicEnabled="1"
              AirPlayEnabled="0"
              IdleState="0"
              MoreInfo=""/>
        </ZoneGroup>
      </ZoneGroups>
      <VanishedDevices></VanishedDevices>
    </ZoneGroupState>"""
)

AMP_MULTI_ZGS = """<ZoneGroupState>
  <ZoneGroups>
    <ZoneGroup Coordinator="RINCON_00112233445501400" ID="RINCON_00112233445501400:1">
      <ZoneGroupMember UUID="RINCON_00112233445501400"
        Location="http://192.0.2.10:1400/xml/device_description.xml"
        ZoneName="Zone 1"/>
    </ZoneGroup>
    <ZoneGroup Coordinator="RINCON_00112233445501500" ID="RINCON_00112233445501500:2">
      <ZoneGroupMember UUID="RINCON_00112233445501500"
        Location="http://192.0.2.10:1500/xml/device_description.xml"
        ZoneName="Zone 2"/>
    </ZoneGroup>
    <ZoneGroup Coordinator="RINCON_00112233445501600" ID="RINCON_00112233445501600:3">
      <ZoneGroupMember UUID="RINCON_00112233445501600"
        Location="http://192.0.2.10:1600/xml/device_description.xml"
        ZoneName="Zone 3"/>
    </ZoneGroup>
    <ZoneGroup Coordinator="RINCON_00112233445501700" ID="RINCON_00112233445501700:4">
      <ZoneGroupMember UUID="RINCON_00112233445501700"
        Location="http://192.0.2.10:1700/xml/device_description.xml"
        ZoneName="Zone 4"/>
    </ZoneGroup>
  </ZoneGroups>
  <VanishedDevices/>
</ZoneGroupState>"""


BONDED_ZGS = """<ZoneGroupState>
  <ZoneGroups>
    <ZoneGroup Coordinator="RINCON_00000000000A01400" ID="RINCON_00000000000A01400:1">
      <ZoneGroupMember UUID="RINCON_00000000000A01400" ZoneName="Living Room"
        Location="http://192.0.2.10:1400/xml/device_description.xml">
        <Satellite UUID="RINCON_00000000000B01400" ZoneName="Living Room" Invisible="1"
          Location="http://192.0.2.11:1400/xml/device_description.xml"/>
        <Satellite UUID="RINCON_00000000000C01400" ZoneName="Living Room" Invisible="1"
          Location="http://192.0.2.12:1400/xml/device_description.xml"/>
      </ZoneGroupMember>
      <ZoneGroupMember UUID="RINCON_00000000000D01400" ZoneName="Kitchen"
        Location="http://192.0.2.13:1400/xml/device_description.xml"/>
      <ZoneGroupMember UUID="RINCON_00000000000E01400" ZoneName="Kitchen" Invisible="1"
        Location="http://192.0.2.14:1400/xml/device_description.xml"/>
    </ZoneGroup>
    <ZoneGroup Coordinator="RINCON_00000000000F01400" ID="RINCON_00000000000F01400:2">
      <ZoneGroupMember UUID="RINCON_00000000000F01400" ZoneName="Office"
        Location="http://192.0.2.15:1400/xml/device_description.xml"/>
      <ZoneGroupMember UUID="RINCON_00000000001001400" ZoneName="Office" Invisible="1"
        Location="http://192.0.2.16:1400/xml/device_description.xml"/>
    </ZoneGroup>
    <ZoneGroup Coordinator="RINCON_00000000001101400" ID="RINCON_00000000001101400:3">
      <ZoneGroupMember UUID="RINCON_00000000001101400" ZoneName="BRIDGE"
        Invisible="1" IsZoneBridge="1"
        Location="http://192.0.2.17:1400/xml/device_description.xml"/>
    </ZoneGroup>
  </ZoneGroups>
  <VanishedDevices/>
</ZoneGroupState>"""


@pytest.fixture()
def moco_zgs(moco):
    """A mock soco with zone group state."""
    moco.zoneGroupTopology.GetZoneGroupState.return_value = {"ZoneGroupState": ZGS}
    yield moco


class TestSoco:
    device_description = (
        """<?xml version="1.0" encoding="utf-8" ?>
        <root xmlns="urn:schemas-upnp-org:device-1-0">
          <specVersion>
            <major>1</major>
            <minor>0</minor>
          </specVersion>
          <device>
            <deviceType>urn:schemas-upnp-org:device:ZonePlayer:1</deviceType>
            <friendlyName>"""
        + IP_ADDR
        + """ - Sonos Play:5</friendlyName>
            <manufacturer>Sonos, Inc.</manufacturer>
            <manufacturerURL>http://www.sonos.com</manufacturerURL>
            <modelNumber>S3</modelNumber>
            <modelDescription>Sonos Play:5</modelDescription>
            <modelName>Sonos Play:3</modelName>
            <modelURL>http://www.sonos.com/products/zoneplayers/S5</modelURL>
            <softwareVersion>49.2-64250</softwareVersion>
            <hardwareVersion>1.8.1.2-2</hardwareVersion>
            <serialNum>00-11-22-33-44-55:E</serialNum>
            <UDN>uuid:RINCON_000E5884455C01400</UDN>
            <iconList>
              <icon>
                <id>0</id>
                <mimetype>image/png</mimetype>
                <width>48</width>
                <height>48</height>
                <depth>24</depth>
                <url>/img/icon-S3.png</url>
              </icon>
            </iconList>
            <minCompatibleVersion>48.0-00000</minCompatibleVersion>
            <legacyCompatibleVersion>36.0-00000</legacyCompatibleVersion>
            <apiVersion>1.11.1</apiVersion>
            <minApiVersion>1.1.0</minApiVersion>
            <displayVersion>10.1.2</displayVersion>
            <extraVersion>OTP: 1.1.1(1-16-4-zp5s-0.5)</extraVersion>
            <roomName>Room</roomName>
            <displayName>Play:5</displayName>
            <zoneType>5</zoneType>
            <feature1>0x02000002</feature1>
            <feature2>0x00006172</feature2>
            <feature3>0x0003002a</feature3>
            <seriesid>P100</seriesid>
            <variant>0</variant>
            <internalSpeakerSize>3</internalSpeakerSize>
            <bassExtension>0.000</bassExtension>
            <satGainOffset>0.000</satGainOffset>
            <memory>32</memory>
            <flash>32</flash>
            <flashRepartitioned>1</flashRepartitioned>
            <ampOnTime>425</ampOnTime>
            <retailMode>0</retailMode>
            <serviceList>
              <service>
                <serviceType>urn:schemas-upnp-org:service:AlarmClock:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:AlarmClock</serviceId>
                <controlURL>/AlarmClock/Control</controlURL>
                <eventSubURL>/AlarmClock/Event</eventSubURL>
                <SCPDURL>/xml/AlarmClock1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:MusicServices:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:MusicServices</serviceId>
                <controlURL>/MusicServices/Control</controlURL>
                <eventSubURL>/MusicServices/Event</eventSubURL>
                <SCPDURL>/xml/MusicServices1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:AudioIn:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:AudioIn</serviceId>
                <controlURL>/AudioIn/Control</controlURL>
                <eventSubURL>/AudioIn/Event</eventSubURL>
                <SCPDURL>/xml/AudioIn1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:DeviceProperties:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:DeviceProperties</serviceId>
                <controlURL>/DeviceProperties/Control</controlURL>
                <eventSubURL>/DeviceProperties/Event</eventSubURL>
                <SCPDURL>/xml/DeviceProperties1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:SystemProperties:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:SystemProperties</serviceId>
                <controlURL>/SystemProperties/Control</controlURL>
                <eventSubURL>/SystemProperties/Event</eventSubURL>
                <SCPDURL>/xml/SystemProperties1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:ZoneGroupTopology:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:ZoneGroupTopology</serviceId>
                <controlURL>/ZoneGroupTopology/Control</controlURL>
                <eventSubURL>/ZoneGroupTopology/Event</eventSubURL>
                <SCPDURL>/xml/ZoneGroupTopology1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:GroupManagement:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:GroupManagement</serviceId>
                <controlURL>/GroupManagement/Control</controlURL>
                <eventSubURL>/GroupManagement/Event</eventSubURL>
                <SCPDURL>/xml/GroupManagement1.xml</SCPDURL>
              </service>
              <service>
                <serviceType>urn:schemas-tencent-com:service:QPlay:1</serviceType>
                <serviceId>urn:tencent-com:serviceId:QPlay</serviceId>
                <controlURL>/QPlay/Control</controlURL>
                <eventSubURL>/QPlay/Event</eventSubURL>
                <SCPDURL>/xml/QPlay1.xml</SCPDURL>
              </service>
            </serviceList>
            <deviceList>
              <device>
          <deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>
          <friendlyName>192.168.1.197 - Sonos Play:5 Media Server</friendlyName>
          <manufacturer>Sonos, Inc.</manufacturer>
          <manufacturerURL>http://www.sonos.com</manufacturerURL>
          <modelNumber>S5</modelNumber>
          <modelDescription>Sonos Play:5 Media Server</modelDescription>
          <modelName>Sonos Play:5</modelName>
          <modelURL>http://www.sonos.com/products/zoneplayers/S5</modelURL>
          <UDN>uuid:RINCON_000E5884455C01400_MS</UDN>
          <serviceList>
            <service>
              <serviceType>urn:schemas-upnp-org:service:ContentDirectory:1</serviceType>
              <serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId>
              <controlURL>/MediaServer/ContentDirectory/Control</controlURL>
              <eventSubURL>/MediaServer/ContentDirectory/Event</eventSubURL>
              <SCPDURL>/xml/ContentDirectory1.xml</SCPDURL>
            </service>
            <service>
              <serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType>
                    <serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>
                    <controlURL>/MediaServer/ConnectionManager/Control</controlURL>
                    <eventSubURL>/MediaServer/ConnectionManager/Event</eventSubURL>
                    <SCPDURL>/xml/ConnectionManager1.xml</SCPDURL>
                  </service>
                </serviceList>
              </device>
              <device>
                <deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
          <friendlyName>Kontor - Sonos Play:5 Media Renderer</friendlyName>
          <manufacturer>Sonos, Inc.</manufacturer>
          <manufacturerURL>http://www.sonos.com</manufacturerURL>
          <modelNumber>S5</modelNumber>
          <modelDescription>Sonos Play:5 Media Renderer</modelDescription>
          <modelName>Sonos Play:5</modelName>
          <modelURL>http://www.sonos.com/products/zoneplayers/S5</modelURL>
                <UDN>uuid:RINCON_000E5884455C01400_MR</UDN>
                <serviceList>
                  <service>
                    <serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
                    <serviceId>urn:upnp-org:serviceId:RenderingControl</serviceId>
                    <controlURL>/MediaRenderer/RenderingControl/Control</controlURL>
                    <eventSubURL>/MediaRenderer/RenderingControl/Event</eventSubURL>
                    <SCPDURL>/xml/RenderingControl1.xml</SCPDURL>
                  </service>
                  <service>
                    <serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType>
                    <serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>
                    <controlURL>/MediaRenderer/ConnectionManager/Control</controlURL>
                    <eventSubURL>/MediaRenderer/ConnectionManager/Event</eventSubURL>
                    <SCPDURL>/xml/ConnectionManager1.xml</SCPDURL>
                  </service>
                  <service>
                    <serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
                    <serviceId>urn:upnp-org:serviceId:AVTransport</serviceId>
                    <controlURL>/MediaRenderer/AVTransport/Control</controlURL>
                    <eventSubURL>/MediaRenderer/AVTransport/Event</eventSubURL>
                    <SCPDURL>/xml/AVTransport1.xml</SCPDURL>
                  </service>
                  <service>
                    <serviceType>urn:schemas-sonos-com:service:Queue:1</serviceType>
                    <serviceId>urn:sonos-com:serviceId:Queue</serviceId>
                    <controlURL>/MediaRenderer/Queue/Control</controlURL>
                    <eventSubURL>/MediaRenderer/Queue/Event</eventSubURL>
                    <SCPDURL>/xml/Queue1.xml</SCPDURL>
                  </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:GroupRenderingControl:1</serviceType>
                <serviceId>urn:upnp-org:serviceId:GroupRenderingControl</serviceId>
                <controlURL>/MediaRenderer/GroupRenderingControl/Control</controlURL>
                <eventSubURL>/MediaRenderer/GroupRenderingControl/Event</eventSubURL>
                <SCPDURL>/xml/GroupRenderingControl1.xml</SCPDURL>
              </service>
                </serviceList>
                <X_Rhapsody-Extension """
        """xmlns="http://www.real.com/rhapsody/xmlns/upnp-1-0">
                  <deviceID>urn:rhapsody-real-com:device-id-1-0:"""
        """sonos_1:RINCON_000E5884455C01400</deviceID>
                    <deviceCapabilities>
                      <interactionPattern type="real-rhapsody-upnp-1-0"/>
                    </deviceCapabilities>
                </X_Rhapsody-Extension>
                <qq:X_QPlay_SoftwareCapability xmlns:qq="http://www.tencent.com">"""
        """QPlay:2</qq:X_QPlay_SoftwareCapability>
                <iconList>
                  <icon>
                    <mimetype>image/png</mimetype>
                    <width>48</width>
                    <height>48</height>
                    <depth>24</depth>
                    <url>/img/icon-S5.png</url>
                  </icon>
                </iconList>
              </device>
            </deviceList>
          </device>
        </root>
    """
    )

    @pytest.mark.parametrize(
        "bad_ip_addr", ["not_ip", "555.555.555.555", "2001:db8::1!", "::g"]
    )
    def test_soco_bad_ip(self, bad_ip_addr):
        with pytest.raises(ValueError, match="Not a valid IP address string"):
            _ = SoCo(bad_ip_addr)

    @pytest.mark.parametrize(
        "ipv6_addr", ["2001:db8::1", "fe80::1", "::1", "::ffff:192.168.1.101"]
    )
    def test_soco_ipv6_not_supported(self, ipv6_addr):
        with pytest.raises(ValueError, match="does not support IPv6") as excinfo:
            _ = SoCo(ipv6_addr)
        assert ipv6_addr in str(excinfo.value)

    def test_soco_init(self, moco):
        assert moco.ip_address == IP_ADDR
        assert moco.speaker_info == {}

    def test_soco_str(self, moco):
        assert str(moco) == f"<SoCo object at ip {IP_ADDR}>"

    def test_soco_repr(self, moco):
        assert repr(moco) == f'SoCo("{IP_ADDR}")'

    @pytest.mark.parametrize(
        "model_name",
        (
            ("Play:5", False),
            ("Sonos One", False),
            ("PLAYBAR", True),
            ("Sonos Beam", True),
            ("Sonos Playbar", True),
            ("Sonos Playbase", True),
            ("Sonos Arc", True),
            ("Sonos Arc SL", True),
            ("Sonos Arc Ultra", True),
            ("Sonos Beam Ultra", True),
            ("Sonos Amp", True),
        ),
    )
    def test_soco_is_soundbar(self, moco, model_name):
        moco._features = {"HT_SOURCE": None}
        moco.speaker_info["model_name"] = model_name[0]
        assert moco.is_soundbar == model_name[1]

    @mock.patch("soco.core.requests")
    @pytest.mark.parametrize("refresh", [None, False, True])
    def test_soco_get_speaker_info_speaker_not_set_refresh(
        self, mocr, moco_zgs, refresh
    ):
        """Internal speaker_info not set; Refresh all values (default, False,
        True)

        => should update
        """
        response = mock.MagicMock()
        mocr.get.return_value = response
        response.content = self.device_description
        # save old state
        old = moco_zgs.speaker_info
        moco_zgs.speaker_info = {}
        if refresh is None:
            res = moco_zgs.get_speaker_info()
        else:
            res = moco_zgs.get_speaker_info(refresh)
        # restore original value
        moco_zgs.speaker_info = old
        mocr.get.assert_called_once_with(
            "http://" + IP_ADDR + ":1400/xml/device_description.xml",
            timeout=None,
        )
        should = {
            "zone_name": "Room",
            "player_icon": "/img/icon-S3.png",
            "uid": "RINCON_000XXX1400",
            "serial_number": "00-11-22-33-44-55:E",
            "software_version": "49.2-64250",
            "hardware_version": "1.8.1.2-2",
            "model_number": "S3",
            "model_name": "Sonos Play:3",
            "display_version": "10.1.2",
            "mac_address": "00-11-22-33-44-55",
        }
        assert should == res

    @mock.patch("soco.core.requests")
    @pytest.mark.parametrize("refresh", [None, False])
    def test_soco_get_speaker_info_speaker_set_no_refresh(
        self, mocr, moco_zgs, refresh
    ):
        """Internal speaker_info set; No refresh (default, False)

        => should not update
        """
        should = {"info": "yes"}
        # save old state
        old = moco_zgs.speaker_info
        moco_zgs.speaker_info = should
        if refresh is None:
            res = moco_zgs.get_speaker_info()
        else:
            res = moco_zgs.get_speaker_info(refresh)
        # restore original value
        moco_zgs.speaker_info = old
        # got 'should' returned
        assert res is should
        # no network request performed
        assert not mocr.get.called

    @mock.patch("soco.core.requests")
    @pytest.mark.parametrize("should", [{}, {"info": "yes"}])
    def test_soco_get_speaker_info_speaker_set_refresh(self, mocr, moco_zgs, should):
        """Internal speaker_info not set/set; Refresh True.

        => should update
        """
        response = mock.MagicMock()
        mocr.get.return_value = response
        response.content = self.device_description
        # save old state
        old = moco_zgs.speaker_info
        moco_zgs.speaker_info = should
        res = moco_zgs.get_speaker_info(True)
        # restore original value
        moco_zgs.speaker_info = old
        mocr.get.assert_called_once_with(
            "http://" + IP_ADDR + ":1400/xml/device_description.xml",
            timeout=None,
        )
        # get_speaker_info only updates internal speaker_info and does not
        # replace it
        should.update(
            {
                "zone_name": "Room",
                "player_icon": "/img/icon-S3.png",
                "uid": "RINCON_000XXX1400",
                "serial_number": "00-11-22-33-44-55:E",
                "software_version": "29.5-91030",
                "hardware_version": "1.8.1.2-2",
                "model_number": "S3",
                "model_name": "Sonos Play:3",
                "display_version": "10.1.2",
                "mac_address": "00-11-22-33-44-55",
            }
        )
        assert should == res

    @mock.patch("soco.core.requests")
    def test_soco_speech_enhance_mode(self, mocr, moco_zgs):
        moco_zgs.renderingControl.GetEQ.reset_mock()
        response = mock.MagicMock()
        mocr.get.return_value = response
        response.content = self.device_description

        # Data is available only when an arc ultra soundbar. Test not a soundbar first
        assert moco_zgs.speech_enhance_enabled is None
        assert moco_zgs.renderingControl.GetEQ.call_count == 0
        with pytest.raises(NotSupportedException):
            moco_zgs.speech_enhance_enabled = 1

        # Data should be available when an arc ultra soundbar
        moco_zgs.speaker_info["model_number"] = "S45"
        moco_zgs.renderingControl.GetEQ.return_value = {"CurrentValue": "1"}
        assert moco_zgs.speech_enhance_enabled == 1
        moco_zgs.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SpeechEnhanceEnabled")]
        )
        moco_zgs.renderingControl.GetEQ.return_value = {"CurrentValue": "0"}
        assert moco_zgs.speech_enhance_enabled == 0

        moco_zgs.renderingControl.SetEQ.reset_mock()
        moco_zgs.speech_enhance_enabled = 1
        moco_zgs.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SpeechEnhanceEnabled"), ("DesiredValue", 1)]
        )

        # Beam Ultra exposes the same speech enhancement switch
        moco_zgs.speaker_info["model_number"] = "S59"
        moco_zgs.renderingControl.GetEQ.reset_mock()
        moco_zgs.renderingControl.GetEQ.return_value = {"CurrentValue": "1"}
        assert moco_zgs.speech_enhance_enabled == 1
        moco_zgs.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SpeechEnhanceEnabled")]
        )

        moco_zgs.renderingControl.SetEQ.reset_mock()
        moco_zgs.speech_enhance_enabled = 0
        moco_zgs.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SpeechEnhanceEnabled"), ("DesiredValue", 0)]
        )

    @pytest.mark.parametrize(
        "model_number, expected",
        [("S45", True), ("S59", True), ("S19", False), ("S36", False), (None, False)],
    )
    def test_supports_multilevel_speech_enhancement(self, moco, model_number, expected):
        moco.speaker_info["model_name"] = "Sonos Arc Ultra"
        if model_number is not None:
            moco.speaker_info["model_number"] = model_number
        assert moco.supports_multilevel_speech_enhancement is expected
        if not expected:
            assert moco.speech_enhance_enabled is None
            assert moco.speech_enhance_level is None
            with pytest.raises(NotSupportedException):
                moco.speech_enhance_enabled = True
            with pytest.raises(NotSupportedException):
                moco.speech_enhance_level = 2
        moco.renderingControl.GetEQ.assert_not_called()
        moco.renderingControl.SetEQ.assert_not_called()

    def test_soco_speech_enhance_level_not_supported(self, moco_zgs):
        moco_zgs.renderingControl.GetEQ.reset_mock()
        moco_zgs.renderingControl.SetEQ.reset_mock()
        moco_zgs.speaker_info.update(model_number="S19", model_name="Sonos Arc Ultra")

        assert moco_zgs.speech_enhance_level is None
        assert moco_zgs.renderingControl.GetEQ.call_count == 0
        with pytest.raises(NotSupportedException):
            moco_zgs.speech_enhance_level = 2
        assert moco_zgs.renderingControl.SetEQ.call_count == 0

    @pytest.mark.parametrize("model_number", ["S45", "S59"])
    def test_soco_speech_enhance_level(self, moco_zgs, model_number):
        moco_zgs.renderingControl.GetEQ.reset_mock()
        moco_zgs.renderingControl.SetEQ.reset_mock()
        moco_zgs.speaker_info.update(
            model_number=model_number, model_name="Unfamiliar name"
        )

        moco_zgs.renderingControl.GetEQ.return_value = {"CurrentValue": "3"}
        assert moco_zgs.speech_enhance_level == 3
        moco_zgs.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "DialogLevel")]
        )

        moco_zgs.speech_enhance_level = 4
        moco_zgs.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "DialogLevel"), ("DesiredValue", 4)]
        )
        with pytest.raises(ValueError):
            moco_zgs.speech_enhance_level = 5

    def test_muse_household_id(self, moco):
        muse_id = "Sonos_abcdefghijklmnopqrstuvwxyz.ABCDEFGHIJKLMNOPQRST"
        moco.zoneGroupTopology.GetZoneGroupAttributes.return_value = {
            "CurrentZoneGroupName": "Kitchen",
            "CurrentZoneGroupID": "RINCON_000E58A8F7A001400:1",
            "CurrentZonePlayerUUIDsInGroup": "RINCON_000E58A8F7A001400",
            "CurrentMuseHouseholdId": muse_id,
        }
        assert moco.muse_household_id == muse_id
        assert moco.muse_household_id == muse_id  # cached: no second request
        moco.zoneGroupTopology.GetZoneGroupAttributes.assert_called_once_with()

    def test_customer_id(self, moco):
        moco.systemProperties = mock.Mock()
        moco.systemProperties.GetString.return_value = {"StringValue": "123456789"}
        assert moco.customer_id == "123456789"
        assert moco.customer_id == "123456789"  # cached: no second request
        moco.systemProperties.GetString.assert_called_once_with(
            [("VariableName", "R_CustomerID")]
        )


class TestAVTransport:
    @pytest.fixture
    def moco_queue_3(self, moco):
        """A moco with a mocked 3-track queue."""
        with mock.patch.object(
            SoCo, "queue_size", new_callable=mock.PropertyMock, return_value=3
        ):
            yield moco

    @pytest.mark.parametrize(
        "playmode",
        [
            "NORMAL",
            "SHUFFLE_NOREPEAT",
            "SHUFFLE",
            "REPEAT_ALL",
            "SHUFFLE_REPEAT_ONE",
            "REPEAT_ONE",
        ],
    )
    def test_soco_play_mode_values(self, moco, playmode):
        moco.avTransport.GetTransportSettings.return_value = {"PlayMode": playmode}
        assert moco.play_mode == playmode
        moco.avTransport.GetTransportSettings.assert_called_once_with(
            [("InstanceID", 0)]
        )
        moco.avTransport.reset_mock()

    def test_soco_play_mode_bad_value(self, moco):
        with pytest.raises(KeyError):
            moco.play_mode = "BAD_VALUE"
        assert not moco.avTransport.SetPlayMode.called

    def test_soco_play_mode_lowercase(self, moco):
        moco.play_mode = "normal"
        moco.avTransport.SetPlayMode.assert_called_once_with(
            [("InstanceID", 0), ("NewPlayMode", "NORMAL")]
        )

    def test_available_actions(self, moco):
        moco.avTransport.GetCurrentTransportActions.return_value = {
            "Actions": "Set, Stop, Pause, Play, X_DLNA_SeekTime, X_DLNA_SeekTrackNr"
        }
        assert moco.available_actions == [
            "Set",
            "Stop",
            "Pause",
            "Play",
            "SeekTime",
            "SeekTrackNr",
        ]
        moco.avTransport.GetCurrentTransportActions.assert_called_once_with(
            [("InstanceID", 0)]
        )

    def test_soco_cross_fade2(self, moco):
        moco.avTransport.GetCrossfadeMode.return_value = {"CrossfadeMode": "1"}
        assert moco.cross_fade
        moco.avTransport.GetCrossfadeMode.return_value = {"CrossfadeMode": "0"}
        assert not moco.cross_fade
        moco.avTransport.GetCrossfadeMode.assert_called_with([("InstanceID", 0)])
        moco.cross_fade = True
        moco.avTransport.SetCrossfadeMode.assert_called_once_with(
            [("InstanceID", 0), ("CrossfadeMode", "1")]
        )

    def test_soco_play(self, moco):
        moco.play()
        moco.avTransport.Play.assert_called_once_with([("InstanceID", 0), ("Speed", 1)])

    # Test that URIs are forced to radio-style display and controls when
    # force_radio is True: the URI prefix is replaced with
    # "x-rincon-mp3radio://". The first set of tests uses no forcing, the
    # second set uses force_radio=True.

    # No forcing
    @pytest.mark.parametrize(
        "uri_in, uri_passed",
        [
            (
                "x-file-cifs://server/MyNiceRing.mp3",
                "x-file-cifs://server/MyNiceRing.mp3",
            ),
            (
                "http://archive.org/download/TenD2005-07-16t_64kb.mp3",
                "http://archive.org/download/TenD2005-07-16t_64kb.mp3",
            ),
            (
                "x-sonosapi-radio:station%3a%3aps.147077612?sid=203&flags=76&sn=2",
                "x-sonosapi-radio:station%3a%3aps.147077612?sid=203&flags=76&sn=2",
            ),
        ],
    )
    def test_soco_play_uri(self, moco, uri_in, uri_passed):
        moco.play_uri(uri_in)
        moco.avTransport.SetAVTransportURI.assert_called_once_with(
            [("InstanceID", 0), ("CurrentURI", uri_passed), ("CurrentURIMetaData", "")]
        )
        moco.avTransport.reset_mock()

    # with force_radio=True
    @pytest.mark.parametrize(
        "uri_in, uri_passed",
        [
            (
                "http://archive.org/download/TenD2005-07-16t_64kb.mp3",
                "x-rincon-mp3radio://archive.org/download/TenD2005-07-16t_64kb.mp3",
            ),
            (
                "https://archive.org/download/TenD2005-07-16t_64kb.mp3",
                "x-rincon-mp3radio://archive.org/download/TenD2005-07-16t_64kb.mp3",
            ),
            (
                "aac://icy-e-bz-04-cr.sharp-stream.com/magic1054.aac?amsparams="
                "playerid:BMUK_tunein;skey:1483570441&awparams=loggedin:false",
                "x-rincon-mp3radio://icy-e-bz-04-cr.sharp-stream.com/magic1054.aac?"
                "amsparams=playerid:BMUK_tunein;skey:1483570441&awparams=loggedin:"
                "false",
            ),
        ],
    )
    def test_soco_play_uri_force_radio(self, moco, uri_in, uri_passed):
        moco.play_uri(uri_in, force_radio=True)
        moco.avTransport.SetAVTransportURI.assert_called_once_with(
            [("InstanceID", 0), ("CurrentURI", uri_passed), ("CurrentURIMetaData", "")]
        )
        moco.avTransport.reset_mock()

    def test_soco_play_uri_calls_play(self, moco):
        uri = (
            "http://archive.org/download/tend2005-07-16.flac16/"
            "tend2005-07-16t10wonderboy_64kb.mp3"
        )
        moco.play_uri(uri)

        moco.avTransport.Play.assert_called_with([("InstanceID", 0), ("Speed", 1)])

    def test_soco_play_uri_timeout(self, moco):
        """Test play_uri accepts timeout."""
        uri = (
            "http://archive.org/download/tend2005-07-16.flac16/"
            "tend2005-07-16t10wonderboy_64kb.mp3"
        )
        moco.play_uri(uri, timeout=300)
        moco.avTransport.Play.assert_called_with(
            [
                ("InstanceID", 0),
                ("Speed", 1),
            ],
            timeout=300,
        )

    def test_soco_play_uri_with_title(self, moco):
        uri = (
            "http://archive.org/download/tend2005-07-16.flac16/"
            "tend2005-07-16t10wonderboy_64kb.mp3"
        )
        moco.play_uri(uri, title="<Fast & Loose>")

        moco.avTransport.SetAVTransportURI.assert_called_with(
            [
                ("InstanceID", 0),
                ("CurrentURI", uri),
                (
                    "CurrentURIMetaData",
                    '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                    'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                    'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                    'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                    '<item id="R:0/0/0" parentID="R:0/0" restricted="true">'
                    "<dc:title>&lt;Fast &amp; Loose&gt;</dc:title>"
                    "<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>"
                    '<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:'
                    'metadata-1-0/">SA_RINCON65031_</desc></item></DIDL-Lite>',
                ),
            ]
        )

    def test_play_uri_with_radio_station(self, moco):
        station = DidlAudioBroadcast(
            "Rock & Roll", "R:0/0", "R:0/0/1", desc="SA_RINCON65031_"
        )
        station.set_uri("x-sonosapi-stream:s123?sid=254&flags=32&sn=0")

        moco.play_uri(station, start=False)

        args = dict(moco.avTransport.SetAVTransportURI.call_args.args[0])
        assert args["CurrentURI"] == station.get_uri()
        (metadata,) = from_didl_string(args["CurrentURIMetaData"])
        assert isinstance(metadata, DidlAudioBroadcast)
        assert metadata.title == station.title
        assert metadata.desc == station.desc
        assert metadata.get_uri() == station.get_uri()
        moco.avTransport.Play.assert_not_called()

    def test_play_uri_with_track_and_explicit_metadata(self, moco):
        track = DidlMusicTrack("Song", "0", "1")
        track.set_uri("https://example.com/song.mp3")

        moco.play_uri(track, meta="<DIDL-Lite />")

        args = dict(moco.avTransport.SetAVTransportURI.call_args.args[0])
        assert args["CurrentURI"] == track.get_uri()
        assert args["CurrentURIMetaData"] == "<DIDL-Lite />"
        moco.avTransport.Play.assert_called_once()

    def test_play_uri_with_favorite(self, moco):
        """A favorite is played with the metadata of the item it refers to."""
        station = DidlAudioBroadcast(
            "Rock & Roll", "R:0/0", "R:0/0/1", desc="SA_RINCON65031_"
        )
        station.set_uri("x-sonosapi-stream:s123?sid=254&flags=32&sn=0")
        favorite = DidlFavorite("My favorite", "FV:2", "FV:2/1")
        favorite.reference = station

        moco.play_uri(favorite, start=False)

        args = dict(moco.avTransport.SetAVTransportURI.call_args.args[0])
        assert args["CurrentURI"] == station.get_uri()
        assert args["CurrentURIMetaData"] == favorite.resource_meta_data

    def test_play_uri_with_object_without_uri(self, moco):
        with pytest.raises(ValueError, match="no URI to play"):
            moco.play_uri(DidlFavorite("Artist", "FV:2", "FV:2/2"))
        moco.avTransport.SetAVTransportURI.assert_not_called()

    def test_soco_play_uri_with_mime_type(self, moco):
        uri = "https://example.com/audio/stream"

        moco.play_uri(uri, title="Example track", mime_type="audio/mpeg")

        arguments = moco.avTransport.SetAVTransportURI.call_args.args[0]
        metadata = dict(arguments)["CurrentURIMetaData"]
        item = from_didl_string(metadata)[0]
        assert isinstance(item, DidlMusicTrack)
        assert item.title == "Example track"
        assert item.resources[0].uri == uri
        assert item.resources[0].protocol_info == "http-get:*:audio/mpeg:*"

    def test_soco_play_uri_explicit_metadata_takes_precedence(self, moco):
        metadata = "<DIDL-Lite />"

        moco.play_uri(
            "https://example.com/audio/stream",
            meta=metadata,
            mime_type="audio/mpeg",
        )

        arguments = moco.avTransport.SetAVTransportURI.call_args.args[0]
        assert dict(arguments)["CurrentURIMetaData"] == metadata

    def test_soco_play_uri_rejects_mime_type_with_force_radio(self, moco):
        with pytest.raises(
            ValueError, match="mime_type cannot be used with force_radio=True"
        ):
            moco.play_uri(
                "https://example.com/audio/stream",
                mime_type="audio/mpeg",
                force_radio=True,
            )

        moco.avTransport.SetAVTransportURI.assert_not_called()

    def test_soco_play_uri_ignores_empty_mime_type(self, moco):
        uri = "https://example.com/audio/stream"

        moco.play_uri(uri, mime_type="")

        arguments = moco.avTransport.SetAVTransportURI.call_args.args[0]
        assert dict(arguments)["CurrentURIMetaData"] == ""

    def test_soco_add_uri_to_queue_with_mime_type(self, moco):
        uri = "https://example.com/audio/stream"
        moco.avTransport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "1"}

        position = moco.add_uri_to_queue(
            uri, title="Example track", mime_type="audio/mpeg"
        )

        arguments = moco.avTransport.AddURIToQueue.call_args.args[0]
        assert dict(arguments)["EnqueuedURI"] == uri
        item = from_didl_string(dict(arguments)["EnqueuedURIMetaData"])[0]
        assert isinstance(item, DidlMusicTrack)
        assert item.title == "Example track"
        assert item.resources[0].uri == uri
        assert item.resources[0].protocol_info == "http-get:*:audio/mpeg:*"
        assert position == 1

    def test_soco_add_uri_to_queue_with_title_and_empty_mime_type(self, moco):
        uri = "https://example.com/audio/stream"
        moco.avTransport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "1"}

        moco.add_uri_to_queue(uri, title="Example track", mime_type="")

        arguments = moco.avTransport.AddURIToQueue.call_args.args[0]
        item = from_didl_string(dict(arguments)["EnqueuedURIMetaData"])[0]
        assert item.title == "Example track"
        assert item.resources[0].protocol_info == "x-rincon-playlist:*:*:*"

    def test_soco_pause(self, moco):
        moco.pause()
        moco.avTransport.Pause.assert_called_once_with(
            [("InstanceID", 0), ("Speed", 1)]
        )

    def test_soco_stop(self, moco):
        moco.stop()
        moco.avTransport.Stop.assert_called_once_with([("InstanceID", 0), ("Speed", 1)])

    def test_soco_end_direct_control_session(self, moco):
        moco.end_direct_control_session()
        moco.avTransport.EndDirectControlSession.assert_called_once_with(
            [("InstanceID", 0)]
        )

    def test_soco_next(self, moco):
        moco.next()
        moco.avTransport.Next.assert_called_once_with([("InstanceID", 0), ("Speed", 1)])

    def test_soco_previous(self, moco):
        moco.previous()
        moco.avTransport.Previous.assert_called_once_with(
            [("InstanceID", 0), ("Speed", 1)]
        )

    @pytest.mark.parametrize(
        "bad_timestamp", ["NOT_VALID", "12:34:56:78", "99", "12:3:4"]
    )
    def test_soco_seek_invalid(self, moco, bad_timestamp):
        with pytest.raises(ValueError):
            moco.seek(bad_timestamp)
        assert not moco.avTransport.Seek.called

    @pytest.mark.parametrize(
        "timestamp",
        [
            # '12:34', # Should this be valid?
            "1:23:45",
            "10:23:45",
            "12:78:78",  # Should this really be valid?
        ],
    )
    def test_soco_seek_valid(self, moco, timestamp):
        moco.seek(timestamp)
        moco.avTransport.Seek.assert_called_once_with(
            [("InstanceID", 0), ("Unit", "REL_TIME"), ("Target", timestamp)]
        )
        moco.avTransport.reset_mock()

    def test_soco_current_transport_info(self, moco):
        moco.avTransport.GetTransportInfo.return_value = {
            "CurrentTransportState": "PLAYING",
            "CurrentTransportStatus": "OK",
            "CurrentSpeed": "1",
        }
        playstate = moco.get_current_transport_info()
        moco.avTransport.GetTransportInfo.assert_called_once_with([("InstanceID", 0)])
        assert playstate["current_transport_state"] == "PLAYING"
        assert playstate["current_transport_status"] == "OK"
        assert playstate["current_transport_speed"] == "1"

    def test_soco_get_queue(self, moco):
        moco.contentDirectory.Browse.return_value = {
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<item id="Q:0/1" parentID="Q:0" restricted="true">'
                '<res protocolInfo="fake.com-fake-direct:*:audio/mp3:*" '
                'duration="0:02:32">radea:Tra.12345678.mp3</res>'
                "<upnp:albumArtURI>/getaa?r=1&amp;u=radea%3aTra.12345678.mp3"
                "</upnp:albumArtURI><dc:title>Item 1 Title</dc:title>"
                "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
                "<dc:creator>Item 1 Creator</dc:creator>"
                "<upnp:album>Item 1 Album</upnp:album></item></DIDL-Lite>"
            ),
            "NumberReturned": "1",
            "TotalMatches": "10",
            "UpdateID": "1",
        }
        queue = moco.get_queue(start=8, max_items=32)
        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", "Q:0"),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 8),
                ("RequestedCount", 32),
                ("SortCriteria", ""),
            ]
        )
        assert queue is not None
        assert len(queue) == 1
        moco.contentDirectory.reset_mock()

    @pytest.mark.parametrize(
        "start, total_matches, update_id",
        [(0, 0, 125), (1, 1, 66), (2, 1, 66)],
    )
    def test_get_queue_empty_page(self, moco, start, total_matches, update_id):
        # An empty Playbar queue and reads at or beyond the end of a Play:1
        # queue returned the same DIDL-Lite document from Browse("Q:0").
        moco.contentDirectory.Browse.return_value = {
            "Result": (
                "<DIDL-Lite "
                'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"></DIDL-Lite>'
            ),
            "NumberReturned": "0",
            "TotalMatches": str(total_matches),
            "UpdateID": str(update_id),
        }

        queue = moco.get_queue(start=start)

        assert isinstance(queue, Queue)
        assert len(queue) == 0
        assert queue.number_returned == 0
        assert queue.total_matches == total_matches
        assert queue.update_id == update_id

    def test_get_queue_blank_result(self, moco):
        """A blank result is treated as an empty queue."""
        moco.contentDirectory.Browse.return_value = {
            "Result": "",
            "NumberReturned": "0",
            "TotalMatches": "0",
            "UpdateID": "1",
        }
        queue = moco.get_queue()
        assert isinstance(queue, Queue)
        assert len(queue) == 0

    def test_soco_queue_size(self, moco):
        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "1",
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<container id="Q:0" parentID="Q:" restricted="true" childCount="384">'
                "<dc:title>Queue Instance 0</dc:title><upnp:class>"
                "object.container.playlistContainer</upnp:class>"
                '<res protocolInfo="x-rincon-queue:*:*:*">'
                "x-rincon-queue:RINCON_00012345678901400#0</res>"
                "</container></DIDL-Lite>"
            ),
            "TotalMatches": "1",
            "UpdateID": "1",
        }
        queue_size = moco.queue_size
        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", "Q:0"),
                ("BrowseFlag", "BrowseMetadata"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 1),
                ("SortCriteria", ""),
            ]
        )
        assert queue_size == 384
        moco.contentDirectory.reset_mock()

    def test_soco_reorder_queue(self, moco_queue_3):
        """ReorderTracksInQueue uses 1-based indices and update id 0."""
        moco_queue_3.reorder_queue(1, 1, 0)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("StartingIndex", 2),
                ("NumberOfTracks", 1),
                ("InsertBefore", 1),
                ("UpdateID", 0),
            ]
        )

    def test_soco_reorder_queue_block(self, moco_queue_3):
        """A block move passes through as a single native call."""
        moco_queue_3.reorder_queue(1, 2, 0)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("StartingIndex", 2),
                ("NumberOfTracks", 2),
                ("InsertBefore", 1),
                ("UpdateID", 0),
            ]
        )

    def test_soco_reorder_queue_to_end(self, moco_queue_3):
        """Moving to the end uses queue_length + 1 as InsertBefore."""
        moco_queue_3.reorder_queue(0, 1, 3)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("StartingIndex", 1),
                ("NumberOfTracks", 1),
                ("InsertBefore", 4),
                ("UpdateID", 0),
            ]
        )

    def test_soco_reorder_queue_noop_positions(self, moco_queue_3):
        moco_queue_3.reorder_queue(1, 1, 1)
        moco_queue_3.reorder_queue(1, 1, 2)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_not_called()

    def test_soco_reorder_queue_invalid_args(self, moco_queue_3):
        for args in [(-1, 1, 0), (1, 3, 0), (0, 0, 0), (0, 1, -1), (0, 2, 1)]:
            with pytest.raises(ValueError):
                moco_queue_3.reorder_queue(*args)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_not_called()

    def test_soco_reorder_queue_past_end(self, moco_queue_3):
        """An insert_before past the end of the queue moves to the end."""
        moco_queue_3.reorder_queue(0, 1, 10)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("StartingIndex", 1),
                ("NumberOfTracks", 1),
                ("InsertBefore", 4),
                ("UpdateID", 0),
            ]
        )
        moco_queue_3.avTransport.reset_mock()
        # The last track is already at the end
        moco_queue_3.reorder_queue(2, 1, 10)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_not_called()

    @pytest.mark.parametrize(
        "start, new_pos, insert_before",
        [
            (2, 0, 1),  # [A, B, C] -> [C, A, B]
            (0, 1, 3),  # [A, B, C] -> [B, A, C]
            (0, 2, 4),  # [A, B, C] -> [B, C, A]
            (1, 0, 1),  # [A, B, C] -> [B, A, C]
        ],
    )
    def test_soco_move_in_queue(self, moco_queue_3, start, new_pos, insert_before):
        """new_pos is the track's position after the move, as for a list."""
        moco_queue_3.move_in_queue(start, new_pos)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("StartingIndex", start + 1),
                ("NumberOfTracks", 1),
                ("InsertBefore", insert_before),
                ("UpdateID", 0),
            ]
        )

    def test_soco_move_in_queue_same_position(self, moco_queue_3):
        moco_queue_3.move_in_queue(1, 1)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_not_called()

    def test_soco_move_in_queue_invalid_args(self, moco_queue_3):
        for args in [(0, 3), (0, -1), (3, 0), (-1, 0)]:
            with pytest.raises(ValueError):
                moco_queue_3.move_in_queue(*args)
        moco_queue_3.avTransport.ReorderTracksInQueue.assert_not_called()

    def test_soco_remove_range_from_queue(self, moco):
        """RemoveTrackRangeFromQueue uses a 1-based starting index."""
        moco.avTransport.RemoveTrackRangeFromQueue.return_value = {"NewUpdateID": "9"}
        result = moco.remove_range_from_queue(2, 3, update_id=5)
        moco.avTransport.RemoveTrackRangeFromQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("UpdateID", 5),
                ("StartingIndex", 3),
                ("NumberOfTracks", 3),
            ]
        )
        assert result == 9
        moco.avTransport.reset_mock()

    def test_soco_remove_range_from_queue_invalid_args(self, moco):
        for args in [(-1, 1), (0, 0)]:
            with pytest.raises(ValueError):
                moco.remove_range_from_queue(*args)
        moco.avTransport.RemoveTrackRangeFromQueue.assert_not_called()

    def test_join(self, moco_zgs):
        moco2 = mock.Mock()
        moco2.uid = "RINCON_000XXX1400"
        moco_zgs.join(moco2)
        moco_zgs.avTransport.SetAVTransportURI.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("CurrentURI", "x-rincon:RINCON_000XXX1400"),
                ("CurrentURIMetaData", ""),
            ]
        )

    def test_join_timeout(self, moco_zgs):
        """Test join accepts timeout."""
        moco2 = mock.Mock()
        moco2.uid = "RINCON_000XXX1400"
        moco_zgs.avTransport.SetAVTransportURI.reset_mock()
        moco_zgs.join(moco2, timeout=300)
        moco_zgs.avTransport.SetAVTransportURI.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("CurrentURI", "x-rincon:RINCON_000XXX1400"),
                ("CurrentURIMetaData", ""),
            ],
            timeout=300,
        )

    @staticmethod
    def _partymode_setup(monkeypatch, moco, group, zones):
        monkeypatch.setattr(
            SoCo, "group", mock.PropertyMock(return_value=group), raising=True
        )
        monkeypatch.setattr(
            SoCo, "visible_zones", mock.PropertyMock(return_value=zones), raising=True
        )

    def test_partymode_joins_ungrouped_zones(self, moco, monkeypatch):
        """Zones outside the group join the group's coordinator"""
        other1, other2 = mock.Mock(), mock.Mock()
        group = mock.Mock(coordinator=moco, members={moco})
        self._partymode_setup(monkeypatch, moco, group, {moco, other1, other2})
        moco.partymode()
        other1.join.assert_called_once_with(moco)
        other2.join.assert_called_once_with(moco)

    def test_partymode_skips_zones_already_in_group(self, moco, monkeypatch):
        """Zones already in the group are not asked to join again (#394)"""
        member, outsider = mock.Mock(), mock.Mock()
        group = mock.Mock(coordinator=moco, members={moco, member})
        self._partymode_setup(monkeypatch, moco, group, {moco, member, outsider})
        moco.partymode()
        member.join.assert_not_called()
        outsider.join.assert_called_once_with(moco)

    def test_partymode_all_grouped_does_nothing(self, moco, monkeypatch):
        """No joins when every visible zone is already in the group"""
        member = mock.Mock()
        group = mock.Mock(coordinator=moco, members={moco, member})
        self._partymode_setup(monkeypatch, moco, group, {moco, member})
        moco.partymode()
        member.join.assert_not_called()
        moco.avTransport.SetAVTransportURI.assert_not_called()

    def test_partymode_from_group_member_joins_coordinator(self, moco, monkeypatch):
        """Called on a non-coordinator, zones join the group's coordinator"""
        coordinator, outsider = mock.Mock(), mock.Mock()
        group = mock.Mock(coordinator=coordinator, members={moco, coordinator})
        self._partymode_setup(monkeypatch, moco, group, {moco, coordinator, outsider})
        moco.partymode()
        outsider.join.assert_called_once_with(coordinator)
        coordinator.join.assert_not_called()
        moco.avTransport.SetAVTransportURI.assert_not_called()

    def test_partymode_without_group(self, moco, monkeypatch):
        """With no group (stereo pair slave), other zones join this zone"""
        other = mock.Mock()
        self._partymode_setup(monkeypatch, moco, None, {moco, other})
        moco.partymode()
        other.join.assert_called_once_with(moco)

    def test_unjoin(self, moco_zgs):
        moco_zgs.unjoin()
        moco_zgs.avTransport.BecomeCoordinatorOfStandaloneGroup.assert_called_once_with(
            [("InstanceID", 0)]
        )

    def test_unjoin_timeout(self, moco_zgs):
        """Test unjoin accepts timeout."""
        moco_zgs.avTransport.BecomeCoordinatorOfStandaloneGroup.reset_mock()
        moco_zgs.unjoin(timeout=300)
        moco_zgs.avTransport.BecomeCoordinatorOfStandaloneGroup.assert_called_once_with(
            [
                ("InstanceID", 0),
            ],
            timeout=300,
        )

    def test_switch_to_line_in(self, moco_zgs):
        moco_zgs.avTransport.reset_mock()
        moco_zgs.switch_to_line_in()
        moco_zgs.avTransport.SetAVTransportURI.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("CurrentURI", "x-rincon-stream:RINCON_000XXX1400"),
                ("CurrentURIMetaData", ""),
            ]
        )

        moco_zgs.avTransport.reset_mock()
        moco2 = mock.Mock()
        moco2.uid = "RINCON_000YYY1400"
        moco_zgs.switch_to_line_in(moco2)
        moco_zgs.avTransport.SetAVTransportURI.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("CurrentURI", "x-rincon-stream:RINCON_000YYY1400"),
                ("CurrentURIMetaData", ""),
            ]
        )

    def test_switch_to_tv(self, moco_zgs):
        moco_zgs.avTransport.reset_mock()
        moco_zgs.switch_to_tv()
        moco_zgs.avTransport.SetAVTransportURI.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("CurrentURI", "x-sonos-htastream:RINCON_000XXX1400:spdif"),
                ("CurrentURIMetaData", ""),
            ]
        )

    def test_is_playing_tv(self, moco):
        moco.avTransport.reset_mock()
        moco.avTransport.GetPositionInfo.return_value = {
            "TrackURI": "x-sonos-htastream:RINCON_00012345678901234:spdif"
        }
        playing_tv = moco.is_playing_tv
        assert playing_tv
        moco.avTransport.GetPositionInfo.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )

        moco.avTransport.GetPositionInfo.return_value = {
            "TrackURI": "not-tv",
        }
        playing_tv = moco.is_playing_tv
        assert not playing_tv

    def test_is_playing_radio(self, moco):
        moco.avTransport.reset_mock()
        moco.avTransport.GetPositionInfo.return_value = {
            "TrackURI": "x-rincon-mp3radio://example.com:80/myradio"
        }
        playing_tv = moco.is_playing_radio
        assert playing_tv
        moco.avTransport.GetPositionInfo.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )

        moco.avTransport.GetPositionInfo.return_value = {
            "TrackURI": "not-radio",
        }
        playing_tv = moco.is_playing_radio
        assert not playing_tv

    def test_is_playing_line_in(self, moco):
        moco.avTransport.reset_mock()
        moco.avTransport.GetPositionInfo.return_value = {
            "TrackURI": "x-rincon-stream:blah-blah"
        }
        playing_tv = moco.is_playing_line_in
        assert playing_tv
        moco.avTransport.GetPositionInfo.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )

        moco.avTransport.GetPositionInfo.return_value = {
            "TrackURI": "not-line-in",
        }
        playing_tv = moco.is_playing_line_in
        assert not playing_tv

    @pytest.mark.parametrize(
        "art_uri,expected",
        [
            ("", ""),
            ("/getaa?u=station&amp;v=1", f"http://{IP_ADDR}:1400/getaa?u=station&v=1"),
            ("https://example.com/station.jpg", "https://example.com/station.jpg"),
        ],
    )
    def test_get_current_media_info_channel_art(self, moco, art_uri, expected):
        """Return media artwork independently of the current track metadata."""
        uri = "x-sonosapi-stream:station"
        art = f"<upnp:albumArtURI>{art_uri}</upnp:albumArtURI>" if art_uri else ""
        moco.avTransport.GetMediaInfo.return_value = {
            "CurrentURI": uri,
            "CurrentURIMetaData": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<item id="station" parentID="0" restricted="true">'
                "<dc:title>Example Radio</dc:title>"
                "<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>"
                f"{art}</item></DIDL-Lite>"
            ),
        }

        assert moco.get_current_media_info() == {
            "uri": uri,
            "channel": "Example Radio",
            "channel_art": expected,
        }
        moco.avTransport.GetMediaInfo.assert_called_once_with([("InstanceID", 0)])
        moco.avTransport.GetPositionInfo.assert_not_called()

    @pytest.mark.parametrize(
        "metadata",
        [
            None,
            "",
            "NOT_IMPLEMENTED",
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"/>',
        ],
    )
    def test_get_current_media_info_channel_art_no_metadata(self, moco, metadata):
        moco.avTransport.GetMediaInfo.return_value = {
            "CurrentURI": "",
            "CurrentURIMetaData": metadata,
        }
        assert moco.get_current_media_info() == {
            "uri": "",
            "channel": "",
            "channel_art": "",
        }

    def test_get_current_media_info_without_upnp_class(self, moco):
        """Metadata without a upnp:class (as other controllers may set) still
        gives the channel title, but no artwork."""
        moco.avTransport.GetMediaInfo.return_value = {
            "CurrentURI": "http://example.com/stream.mp3",
            "CurrentURIMetaData": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<item id="station" parentID="0" restricted="true">'
                "<dc:title>Example Radio</dc:title>"
                "<upnp:albumArtURI>/getaa?u=station</upnp:albumArtURI>"
                "</item></DIDL-Lite>"
            ),
        }
        assert moco.get_current_media_info() == {
            "uri": "http://example.com/stream.mp3",
            "channel": "Example Radio",
            "channel_art": "",
        }

    def test_create_sonos_playlist(self, moco):
        playlist_name = "cool music"
        playlist_id = 1
        moco.avTransport.CreateSavedQueue.return_value = {
            "AssignedObjectID": f"SQ:{playlist_id}"
        }
        playlist = moco.create_sonos_playlist(playlist_name)
        moco.avTransport.CreateSavedQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("Title", playlist_name),
                ("EnqueuedURI", ""),
                ("EnqueuedURIMetaData", ""),
            ]
        )
        assert playlist.title == playlist_name
        expected_uri = f"file:///jffs/settings/savedqueues.rsq#{playlist_id}"
        assert playlist.resources[0].uri == expected_uri
        assert playlist.parent_id == "SQ:"

    def test_get_sonos_playlist_by_attr_beyond_100(self, moco):
        playlists = [
            DidlPlaylistContainer(f"p{i}", "SQ:", f"SQ:{i}") for i in range(150)
        ]

        def browse(args):
            args = dict(args)
            start = args["StartingIndex"]
            chunk = playlists[start : start + min(args["RequestedCount"], 100)]
            return {
                "Result": to_didl_string(*chunk),
                "NumberReturned": str(len(chunk)),
                "TotalMatches": str(len(playlists)),
                "UpdateID": "1",
            }

        moco.contentDirectory.Browse.side_effect = browse
        playlist = moco.get_sonos_playlist_by_attr("item_id", "SQ:149")
        assert playlist.title == "p149"
        with pytest.raises(ValueError):
            moco.get_sonos_playlist_by_attr("title", "unknown")

    def test_create_sonos_playlist_from_queue(self, moco):
        playlist_name = "saved queue"
        playlist_id = 1
        moco.avTransport.SaveQueue.return_value = {
            "AssignedObjectID": f"SQ:{playlist_id}"
        }
        playlist = moco.create_sonos_playlist_from_queue(playlist_name)
        moco.avTransport.SaveQueue.assert_called_once_with(
            [("InstanceID", 0), ("Title", playlist_name), ("ObjectID", "")]
        )
        assert playlist.title == playlist_name
        expected_uri = f"file:///jffs/settings/savedqueues.rsq#{playlist_id}"
        assert playlist.resources[0].uri == expected_uri
        assert playlist.parent_id == "SQ:"

    @pytest.mark.parametrize(
        "uri",
        [
            "x-sonos-http:librarytrack%3ai.abc.mp4?sid=204&flags=8232&sn=2",
            "x-sonos-http:song%3a123.mp4?sid=204&flags=8232&sn=1",
            "X-Sonos-Http:Song.mp4?sid=204&sn=1",
            "x-sonos-http:server:4:15308:track.mp4?sid=212&flags=24616&sn=9",
            "x-sonos-spotify:spotify%3atrack%3aabc?sid=9&flags=8224&sn=3",
            "x-sonosapi-hls-static:song%3a1814436323?sid=204&flags=8232&sn=5",
        ],
    )
    def test_save_queue_track(self, moco, uri):
        track = DidlMusicTrack(
            "A & B: 雪",
            "Q:0",
            "Q:0/6",
            desc=None,
            creator="Artist, Guest",
            album=r"One\Two",
            resources=[
                DidlResource(uri, "sonos.com-http:*:audio/mp4:*", duration="1:03:37")
            ],
        )
        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "0",
            "TotalMatches": "0",
            "UpdateID": "1",
        }
        moco.add_item_to_sonos_playlist(track, mock.Mock(item_id="SQ:1"))
        add = moco.avTransport.AddURIToSavedQueue
        add.assert_called_once()
        args = dict(add.call_args[0][0])
        saved = from_didl_string(args["EnqueuedURIMetaData"])[0]
        assert saved.parent_id == "SQ:1"
        assert saved.item_id.startswith(f"SQ:1/{quote(uri, safe='')}:")
        assert saved.item_id.endswith(
            ":AA%20%26%20B%3A%20%E9%9B%AA,Artist%5C,%20Guest,One%5C%5CTwo,0000003817,0"
        )
        assert args["EnqueuedURI"] == saved.get_uri() == uri
        assert (track.item_id, track.parent_id, track.desc) == ("Q:0/6", "Q:0", None)

    def test_playlist_append_error(self, moco):
        track = DidlMusicTrack(
            "Song",
            "Q:0",
            "Q:0/1",
            resources=[
                DidlResource(
                    "x-sonos-http:librarytrack%3ai.abc.mp4?sid=204&flags=8232&sn=2",
                    "sonos.com-http:*:audio/mp4:*",
                )
            ],
        )
        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "0",
            "TotalMatches": "0",
            "UpdateID": "42",
        }
        add = moco.avTransport.AddURIToSavedQueue
        add.side_effect = SoCoUPnPException("Rejected", "814", "")
        with pytest.raises(SoCoUPnPException):
            moco.add_item_to_sonos_playlist(track, mock.Mock(item_id="SQ:1"))
        add.assert_called_once()

    def test_playlist_track_missing_fields(self):
        track = DidlMusicTrack(
            "Song",
            "Q:0",
            "Q:0/1",
            resources=[
                DidlResource(
                    "x-sonos-http:song%3a1.mp4", "sonos.com-http:*:audio/mp4:*"
                )
            ],
        )
        saved = playlist_track_from_queue(track, "SQ:2")
        assert (
            saved.item_id == "SQ:2/x-sonos-http%3Asong%253a1.mp4:ASong,,,0000000000,0"
        )
        assert saved.desc is None
        assert playlist_track_from_queue(saved, "SQ:3") is saved

    def test_playlist_track_limits_and_tags(self):
        uri = "x-sonos-http:" + "a" * 300 + ".mp4?sid=204"
        track = DidlMusicTrack(
            "雪" * 34,
            "Q:0",
            "Q:0/1",
            creator="é" * 39,
            album="界" * 31,
            tags="13",
            resources=[DidlResource(uri, "sonos.com-http:*:audio/mp4:*")],
        )
        queued = from_didl_string(to_didl_string(track))[0]
        saved = playlist_track_from_queue(queued, "SQ:2")
        assert saved.get_uri() == uri
        assert saved.item_id == (
            "SQ:2/:A"
            + "%E9%9B%AA" * 33
            + ","
            + "%C3%A9" * 38
            + ","
            + "%E7%95%8C" * 30
            + ",0000000000,13"
        )
        assert len(saved.item_id) <= 1024

    @pytest.mark.parametrize(
        "uri",
        [
            "x-file-cifs://nas/track.mp3",
            "x-sonosapi-hls:station?sid=1",
            "x-sonosapi-stream:station?sid=1",
            "x-sonosapi-hls-static",
            "x-sonosapi-hls-static-other:track",
            "http://[bad/x",
        ],
    )
    def test_playlist_unhandled_uri(self, uri):
        track = DidlMusicTrack(
            "Song",
            "Q:0",
            "Q:0/1",
            resources=[DidlResource(uri, "file:*:audio/mpeg:*")],
        )
        assert playlist_track_from_queue(track, "SQ:1") is track

    def test_add_item_to_sonos_playlist(self, moco):
        moco.contentDirectory.reset_mock()

        playlist = mock.Mock()
        playlist.item_id = 7

        ressource = mock.Mock()
        ressource.uri = "fake_uri"
        track = mock.Mock()
        track.resources = [ressource]
        track.uri = "fake_uri"
        track.to_element.return_value = XML.Element("a")

        update_id = 100

        moco.contentDirectory.Browse.return_value = {
            "NumberReturned": "0",
            "Result": (
                '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" '
                'xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"></DIDL-Lite>'
            ),
            "TotalMatches": "0",
            "UpdateID": update_id,
        }

        moco.add_item_to_sonos_playlist(track, playlist)
        moco.contentDirectory.Browse.assert_called_once_with(
            [
                ("ObjectID", playlist.item_id),
                ("BrowseFlag", "BrowseDirectChildren"),
                ("Filter", "*"),
                ("StartingIndex", 0),
                ("RequestedCount", 1),
                ("SortCriteria", ""),
            ]
        )
        moco.avTransport.AddURIToSavedQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("UpdateID", update_id),
                ("ObjectID", playlist.item_id),
                ("EnqueuedURI", track.uri),
                ("EnqueuedURIMetaData", to_didl_string(track)),
                ("AddAtIndex", 4294967295),
            ]
        )

    def test_soco_cross_fade(self, moco):
        moco.avTransport.GetCrossfadeMode.return_value = {"CrossfadeMode": "1"}
        assert moco.cross_fade
        moco.avTransport.GetCrossfadeMode.assert_called_once_with([("InstanceID", 0)])
        moco.cross_fade = False
        moco.avTransport.SetCrossfadeMode.assert_called_once_with(
            [("InstanceID", 0), ("CrossfadeMode", "0")]
        )

    def test_shuffle(self, moco):
        moco.avTransport.GetTransportSettings.return_value = {"PlayMode": "NORMAL"}
        assert moco.shuffle is False
        moco.avTransport.GetTransportSettings.assert_called_once_with(
            [("InstanceID", 0)]
        )
        moco.shuffle = True
        moco.avTransport.SetPlayMode.assert_called_once_with(
            [("InstanceID", 0), ("NewPlayMode", "SHUFFLE_NOREPEAT")]
        )

        moco.avTransport.GetTransportSettings.return_value = {
            "PlayMode": "SHUFFLE_NOREPEAT"
        }
        assert moco.shuffle is True
        moco.avTransport.GetTransportSettings.assert_called_with([("InstanceID", 0)])
        moco.shuffle = False
        moco.avTransport.SetPlayMode.assert_called_with(
            [("InstanceID", 0), ("NewPlayMode", "NORMAL")]
        )

    def test_repeat(self, moco):
        moco.avTransport.GetTransportSettings.return_value = {"PlayMode": "NORMAL"}
        assert moco.repeat is False
        moco.avTransport.GetTransportSettings.assert_called_with([("InstanceID", 0)])
        moco.repeat = True
        moco.avTransport.SetPlayMode.assert_called_with(
            [("InstanceID", 0), ("NewPlayMode", "REPEAT_ALL")]
        )

        moco.avTransport.GetTransportSettings.return_value = {"PlayMode": "REPEAT_ALL"}
        assert moco.repeat is True
        moco.avTransport.GetTransportSettings.assert_called_with([("InstanceID", 0)])
        moco.repeat = False
        moco.avTransport.SetPlayMode.assert_called_with(
            [("InstanceID", 0), ("NewPlayMode", "NORMAL")]
        )

        moco.avTransport.GetTransportSettings.return_value = {"PlayMode": "REPEAT_ONE"}
        assert moco.repeat == "ONE"
        moco.avTransport.GetTransportSettings.assert_called_with([("InstanceID", 0)])
        moco.repeat = "ONE"
        moco.avTransport.SetPlayMode.assert_called_with(
            [("InstanceID", 0), ("NewPlayMode", "REPEAT_ONE")]
        )

    def test_set_sleep_timer(self, moco):
        moco.avTransport.reset_mock()
        moco.avTransport.ConfigureSleepTimer.return_value = None
        result = moco.set_sleep_timer(None)
        assert result is None
        moco.avTransport.ConfigureSleepTimer.assert_called_once_with(
            [("InstanceID", 0), ("NewSleepTimerDuration", "")]
        )

        moco.avTransport.reset_mock()
        moco.avTransport.ConfigureSleepTimer.return_value = None
        result = moco.set_sleep_timer(7200)
        assert result is None
        moco.avTransport.ConfigureSleepTimer.assert_called_once_with(
            [("InstanceID", 0), ("NewSleepTimerDuration", "2:00:00")]
        )

        moco.avTransport.reset_mock()
        moco.avTransport.ConfigureSleepTimer.return_value = None
        result = moco.set_sleep_timer(0)
        assert result is None
        moco.avTransport.ConfigureSleepTimer.assert_called_once_with(
            [("InstanceID", 0), ("NewSleepTimerDuration", "0:00:00")]
        )

    @pytest.mark.parametrize("bad_sleep_time", ["BadTime", "00:43:23", "4200s", ""])
    def test_set_sleep_timer_bad_sleep_time(self, moco, bad_sleep_time):
        with pytest.raises(ValueError):
            _ = moco.set_sleep_timer(bad_sleep_time)

    def test_get_sleep_timer(self, moco):
        moco.avTransport.reset_mock()
        moco.avTransport.GetRemainingSleepTimerDuration.return_value = {
            "RemainingSleepTimerDuration": "02:00:00",
            "CurrentSleepTimerGeneration": "3",
        }
        result = moco.get_sleep_timer()
        assert result == 7200

        moco.avTransport.reset_mock()
        moco.avTransport.GetRemainingSleepTimerDuration.return_value = {
            "RemainingSleepTimerDuration": "",
            "CurrentSleepTimerGeneration": "0",
        }
        result = moco.get_sleep_timer()
        assert result is None

    @staticmethod
    def _set_sonos_playlist_browse(moco, total_matches, update_id):
        moco.contentDirectory.reset_mock()
        moco.contentDirectory.Browse.return_value = {
            "Result": "",
            "NumberReturned": "1",
            "TotalMatches": str(total_matches),
            "UpdateID": str(update_id),
        }

    def test_reorder_sonos_playlist(self, moco):
        moco.avTransport.reset_mock()
        self._set_sonos_playlist_browse(moco, total_matches=3, update_id=5)
        moco.avTransport.ReorderTracksInSavedQueue.return_value = {
            "QueueLengthChange": "0",
            "NewQueueLength": "3",
            "NewUpdateID": "6",
        }
        result = moco.move_in_sonos_playlist("SQ:1", 0, 1, update_id=5)
        moco.avTransport.ReorderTracksInSavedQueue.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("ObjectID", "SQ:1"),
                ("UpdateID", 5),
                ("TrackList", 0),
                ("NewPositionList", 1),
            ]
        )
        assert result == {"change": 0, "update_id": 6, "length": 3}

    def test_reorder_sonos_playlist_noop(self, moco):
        moco.avTransport.reset_mock()
        self._set_sonos_playlist_browse(moco, total_matches=3, update_id=5)
        result = moco.move_in_sonos_playlist("SQ:1", 1, 1)
        moco.avTransport.ReorderTracksInSavedQueue.assert_not_called()
        assert result == {"change": 0, "update_id": 5, "length": 3}

    def test_reorder_sonos_playlist_noop_with_update_id(self, moco):
        moco.avTransport.reset_mock()
        self._set_sonos_playlist_browse(moco, total_matches=3, update_id=5)
        result = moco.reorder_sonos_playlist(
            "SQ:1", tracks="0,1", new_pos="0,1", update_id=7
        )
        moco.avTransport.ReorderTracksInSavedQueue.assert_not_called()
        assert result == {"change": 0, "update_id": 5, "length": 3}


class TestContentDirectory:
    def test_remove_sonos_playlist_success(self, moco):
        moco.contentDirectory.reset_mock()
        moco.contentDirectory.return_value = True
        result = moco.remove_sonos_playlist("SQ:10")
        moco.contentDirectory.DestroyObject.assert_called_once_with(
            [("ObjectID", "SQ:10")]
        )
        assert result


class TestRenderingControl:
    def test_soco_mute(self, moco):
        moco.renderingControl.GetMute.return_value = {"CurrentMute": "1"}
        assert moco.mute
        moco.renderingControl.reset_mock()
        moco.renderingControl.GetMute.return_value = {"CurrentMute": "0"}
        assert not moco.mute
        moco.renderingControl.GetMute.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        moco.mute = False
        moco.renderingControl.SetMute.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredMute", "0")]
        )
        moco.renderingControl.reset_mock()
        moco.mute = True
        moco.renderingControl.SetMute.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredMute", "1")]
        )

    @pytest.mark.parametrize("volume", [1, 4, 10, 100])
    def test_soco_volume(self, moco, volume):
        moco.renderingControl.GetVolume.return_value = {"CurrentVolume": volume}
        assert moco.volume == volume
        moco.renderingControl.GetVolume.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        moco.renderingControl.reset_mock()

    @pytest.mark.parametrize(
        "vol_set, vol_called",
        [
            (-120, 0),
            (-10, 0),
            (0, 0),
            (5, 5),
            (99, 99),
            (100, 100),
            (110, 100),
            (300, 100),
        ],
    )
    def soco_volume_set(self, moco, vol_set, vol_called):
        moco.volume = vol_set
        moco.renderingControl.SetVolume.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredVolume", vol_called)]
        )

    @pytest.mark.parametrize("limit", [1, 50, 100])
    def test_soco_volume_limit(self, moco, limit):
        moco.renderingControl.GetEQ.return_value = {"CurrentValue": str(limit)}
        assert moco.volume_limit == limit
        moco.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "VolumeScalingFactor")]
        )

        moco.volume_limit = limit
        moco.renderingControl.SetEQ.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("EQType", "VolumeScalingFactor"),
                ("DesiredValue", limit),
            ]
        )

    @pytest.mark.parametrize("limit", [0, -1, 101])
    def test_soco_volume_limit_invalid(self, moco, limit):
        with pytest.raises(ValueError):
            moco.volume_limit = limit
        moco.renderingControl.SetEQ.assert_not_called()

    def test_soco_ramp_to_volume(self, moco):
        moco.renderingControl.RampToVolume.return_value = {"RampTime": "12"}
        ramp_time = moco.ramp_to_volume(15)
        moco.renderingControl.RampToVolume.assert_called_once_with(
            [
                ("InstanceID", 0),
                ("Channel", "Master"),
                ("RampType", "SLEEP_TIMER_RAMP_TYPE"),
                ("DesiredVolume", 15),
                ("ResetVolumeAfter", False),
                ("ProgramURI", ""),
            ]
        )
        assert ramp_time == 12

    def test_set_relative_volume(self, moco):
        moco.renderingControl.SetRelativeVolume.return_value = {"NewVolume": "75"}
        new_volume = moco.set_relative_volume(25)
        moco.renderingControl.SetRelativeVolume.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master"), ("Adjustment", 25)]
        )
        assert new_volume == 75

    def test_soco_treble(self, moco):
        moco.renderingControl.GetTreble.return_value = {"CurrentTreble": "15"}
        assert moco.treble == 15
        moco.renderingControl.GetTreble.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        moco.treble = "10"
        moco.renderingControl.SetTreble.assert_called_once_with(
            [("InstanceID", 0), ("DesiredTreble", 10)]
        )

    def test_soco_loudness(self, moco):
        moco.renderingControl.GetLoudness.return_value = {"CurrentLoudness": "1"}
        assert moco.loudness
        moco.renderingControl.GetLoudness.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master")]
        )
        moco.loudness = False
        moco.renderingControl.SetLoudness.assert_called_once_with(
            [("InstanceID", 0), ("Channel", "Master"), ("DesiredLoudness", "0")]
        )

    def test_reset_basic_eq(self, moco):
        moco.renderingControl.ResetBasicEQ.return_value = {
            "Bass": "0",
            "Treble": "0",
            "Loudness": "1",
            "LeftVolume": "100",
            "RightVolume": "100",
        }
        assert moco.reset_basic_eq() == {
            "bass": 0,
            "treble": 0,
            "loudness": True,
            "balance": (100, 100),
        }
        moco.renderingControl.ResetBasicEQ.assert_called_once_with([("InstanceID", 0)])

    def test_reset_basic_eq_non_default_values(self, moco):
        moco.renderingControl.ResetBasicEQ.return_value = {
            "Bass": "-3",
            "Treble": "2",
            "Loudness": "0",
            "LeftVolume": "100",
            "RightVolume": "80",
        }
        assert moco.reset_basic_eq() == {
            "bass": -3,
            "treble": 2,
            "loudness": False,
            "balance": (100, 80),
        }

    @pytest.mark.parametrize(
        "eq_type", ["Sub", "HT_Dialog", "HT_Surround", "HT_HeightChannel"]
    )
    def test_reset_extended_eq(self, moco, eq_type):
        moco.reset_extended_eq(eq_type)
        moco.renderingControl.ResetExtEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", eq_type)]
        )

    def test_soco_trueplay(self, moco):
        moco.renderingControl.GetRoomCalibrationStatus.return_value = {
            "RoomCalibrationAvailable": "0",
            "RoomCalibrationEnabled": "0",
        }
        assert moco.trueplay is None
        moco.renderingControl.GetRoomCalibrationStatus.assert_called_with(
            [("InstanceID", 0)]
        )
        moco.renderingControl.GetRoomCalibrationStatus.return_value = {
            "RoomCalibrationAvailable": "1",
            "RoomCalibrationEnabled": "1",
        }
        assert moco.trueplay
        moco.renderingControl.GetRoomCalibrationStatus.assert_called_with(
            [("InstanceID", 0)]
        )
        # Setter tests for 'is_visible' property, so this needs to be
        # mocked.
        with mock.patch(
            "soco.SoCo.is_visible", new_callable=mock.PropertyMock
        ) as mock_is_visible:
            mock_is_visible.return_value = True
            moco.trueplay = False
            moco.renderingControl.SetRoomCalibrationStatus.assert_called_with(
                [
                    ("InstanceID", 0),
                    ("RoomCalibrationEnabled", "0"),
                ]
            )
            moco.trueplay = True
            moco.renderingControl.SetRoomCalibrationStatus.assert_called_with(
                [
                    ("InstanceID", 0),
                    ("RoomCalibrationEnabled", "1"),
                ]
            )
            # Check for exception if attempt to set the property on a
            # non-visible speaker.
            mock_is_visible.return_value = False
            with pytest.raises(SoCoNotVisibleException):
                moco.trueplay = True

    def test_soco_soundbar_audio_input_format(self, moco):
        moco._features = {"HT_SOURCE": True}
        moco.deviceProperties.GetZoneInfo.return_value = {"HTAudioIn": "0"}
        assert moco.soundbar_audio_input_format_code == 0
        assert moco.soundbar_audio_input_format == "No input connected"

        moco.deviceProperties.GetZoneInfo.assert_called_with()

        moco.deviceProperties.GetZoneInfo.return_value = {"HTAudioIn": "118489148"}
        assert moco.soundbar_audio_input_format_code == 118489148
        assert moco.soundbar_audio_input_format == "Dolby TrueHD 7.1"

        moco.deviceProperties.GetZoneInfo.return_value = {"HTAudioIn": "12345"}
        assert "Unknown audio input format: 12345" in moco.soundbar_audio_input_format

        moco._features = {"HT_SOURCE": False}
        assert moco.soundbar_audio_input_format_code is None
        assert moco.soundbar_audio_input_format is None

    @pytest.mark.parametrize(
        "code, expected",
        [
            (0, "No input connected"),
            (2, "Stereo"),
            (7, "Dolby 2.0"),
            (18, "Dolby 5.1"),
            (21, "No input"),
            (22, "No audio"),
            (59, "Dolby Atmos (DD+)"),
            (61, "Dolby Atmos (TrueHD)"),
            (63, "Dolby Atmos (MAT 2.0)"),
            (33554434, "PCM 2.0"),
            (33554454, "PCM 2.0 no audio"),
            (33554488, "Dolby 2.0"),
            (33554490, "Dolby Digital Plus 2.0"),
            (33554492, "Dolby TrueHD 2.0"),
            (33554494, "Dolby Multichannel PCM 2.0"),
            (84934658, "Multichannel PCM 5.1"),
            (84934713, "Dolby 5.1"),
            (84934714, "Dolby Digital Plus 5.1"),
            (84934716, "Dolby TrueHD 5.1"),
            (84934718, "Dolby Multichannel PCM 5.1"),
            (84934721, "DTS 5.1"),
            (118489090, "Multichannel PCM 7.1"),
            (118489146, "Dolby Digital Plus 7.1"),
            (118489148, "Dolby TrueHD 7.1"),
            # Reported by Home Assistant issue #61580, missing from the old map.
            (84934678, "Multichannel PCM 5.1 no audio"),
            (0x07100016, "Multichannel PCM 7.1 no audio"),
            # Native codec and channel fields from the firmware decoder.
            (0x07100041, "DTS 7.1"),
            (0x0512003B, "Dolby Atmos (DD+) 5.1.2"),
            (0x0714003D, "Dolby Atmos (TrueHD) 7.1.4"),
            (0x02000040, "MPEG AAC 2.0"),
            (0x04000002, "Multichannel PCM 4.0"),
            (0x0510003F, "Dolby Atmos (MAT) 5.1"),
            (0x05100001, "Unsupported"),
            (0x05100015, "No input"),
            (0x05100014, "No audio"),
            (0x05100007, "Unknown audio input format: 84934663"),
            (12345, "Unknown audio input format: 12345"),
        ],
    )
    def test_audio_input_format_decoding(self, moco, code, expected):
        moco._features = {"HT_SOURCE": True}
        moco.deviceProperties.GetZoneInfo.return_value = {"HTAudioIn": str(code)}
        assert moco.soundbar_audio_input_format == expected
        moco.deviceProperties.GetZoneInfo.assert_called_once_with()

    @pytest.mark.parametrize(
        "code",
        [code for code in AUDIO_INPUT_FORMATS if code > 0xFFFF],
    )
    def test_audio_input_format_decoder_matches_table(self, code):
        """The decoder gives the table's label for every packed code."""
        with mock.patch.dict(AUDIO_INPUT_FORMATS, clear=True):
            decoded = _decode_audio_input_format(code)
        assert decoded == AUDIO_INPUT_FORMATS[code]

    @pytest.mark.parametrize("code, logged", [(12345, True), (84934678, False)])
    def test_audio_input_format_logging(self, moco, caplog, code, logged):
        moco._features = {"HT_SOURCE": True}
        moco.deviceProperties.GetZoneInfo.return_value = {"HTAudioIn": str(code)}
        with caplog.at_level("DEBUG", logger="soco.core"):
            audio_format = moco.soundbar_audio_input_format
        assert (audio_format in caplog.messages) is logged

    def test_soco_audio_delay(self, moco):
        moco._features = {"HT_SOURCE": False}
        assert moco.audio_delay is None
        assert not moco.renderingControl.GetEQ.called

        with pytest.raises(NotSupportedException):
            moco.audio_delay = 1

        moco._features = {"HT_SOURCE": True}

        with pytest.raises(ValueError):
            moco.audio_delay = 6

        moco.renderingControl.GetEQ.return_value = {"CurrentValue": "2"}
        assert moco.audio_delay == 2
        moco.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "AudioDelay")]
        )
        moco.audio_delay = 1
        moco.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "AudioDelay"), ("DesiredValue", 1)]
        )

    def test_soco_fixed_volume(self, moco):
        moco.renderingControl.GetSupportsOutputFixed.return_value = {
            "CurrentSupportsFixed": "1"
        }
        assert moco.supports_fixed_volume
        moco.renderingControl.GetSupportsOutputFixed.assert_called_with(
            [("InstanceID", 0)]
        )
        moco.renderingControl.GetSupportsOutputFixed.return_value = {
            "CurrentSupportsFixed": "0"
        }
        assert not moco.supports_fixed_volume
        moco.renderingControl.GetSupportsOutputFixed.assert_called_with(
            [("InstanceID", 0)]
        )
        moco.renderingControl.GetOutputFixed.return_value = {"CurrentFixed": "1"}
        assert moco.fixed_volume
        moco.renderingControl.GetOutputFixed.assert_called_once_with(
            [("InstanceID", 0)]
        )
        moco.fixed_volume = False
        moco.renderingControl.SetOutputFixed.assert_called_once_with(
            [("InstanceID", 0), ("DesiredFixed", "0")]
        )
        moco.renderingControl.SetOutputFixed.side_effect = SoCoUPnPException(
            None, None, None
        )
        with pytest.raises(NotSupportedException):
            moco.fixed_volume = True

    def test_soco_balance(self, moco):
        # GetVolume is called twice, once for each of the left
        # and right channels
        moco.renderingControl.GetVolume.return_value = {"CurrentVolume": "100"}
        assert moco.balance == (100, 100)
        moco.renderingControl.GetVolume.assert_any_call(
            [("InstanceID", 0), ("Channel", "LF")]
        )
        moco.renderingControl.GetVolume.assert_any_call(
            [
                ("InstanceID", 0),
                ("Channel", "RF"),
            ]
        )
        # SetVolume is called twice, once for each of the left
        # and right channels
        moco.balance = (0, 100)
        moco.renderingControl.SetVolume.assert_any_call(
            [("InstanceID", 0), ("Channel", "LF"), ("DesiredVolume", 0)]
        )
        moco.renderingControl.SetVolume.assert_any_call(
            [("InstanceID", 0), ("Channel", "RF"), ("DesiredVolume", 100)]
        )

    @pytest.mark.parametrize(
        "prop,variable,type,min,max",
        [
            ("surround_enabled", "SurroundEnable", bool, None, None),
            ("surround_full_volume_enabled", "SurroundMode", bool, None, None),
            ("surround_volume_tv", "SurroundLevel", int, -15, 15),
            ("surround_volume_music", "MusicSurroundLevel", int, -15, 15),
        ],
    )
    def test_soco_surround_settings(self, moco, prop, variable, type, min, max):
        """Test the surround settings.

        This performs the following checks:
        * For boolean values, check toggling and payloads
        * For ranged int values, check the ranges and payloads.
        """

        def _assert_seteq_call(prop, variable, value, type):
            desired_value = value
            setattr(moco, prop, value)

            moco.renderingControl.SetEQ.assert_any_call(
                [
                    ("InstanceID", 0),
                    ("EQType", variable),
                    ("DesiredValue", int(desired_value)),
                ]
            )

            moco.renderingControl.GetEQ.return_value = {
                "CurrentValue": int(desired_value)
            }
            if type == bool:
                assert getattr(moco, prop) == bool(value)
            elif type == int:
                assert getattr(moco, prop) == value

            moco.renderingControl.GetEQ.assert_any_call(
                [("InstanceID", 0), ("EQType", variable)]
            )
            moco.renderingControl.SetEQ.reset_mock()
            moco.renderingControl.GetEQ.reset_mock()

        with mock.patch(
            "soco.SoCo.is_home_theater_source", new_callable=mock.PropertyMock
        ) as mock_is_home_theater_source:
            mock_is_home_theater_source.return_value = True

            if type == bool:
                for target in [True, False]:
                    _assert_seteq_call(prop, variable, target, type)

            elif type == int:
                for target in [min, max]:
                    _assert_seteq_call(prop, variable, target, type)

                for target in [min - 5, max + 5]:
                    with pytest.raises(ValueError):
                        setattr(moco, prop, target)

            else:
                raise Exception("unhandled type %s" % type)

    @pytest.mark.parametrize(
        "prop,eq_type,values,invalid",
        [
            ("surround_distance_left", "AudioDelayLeftRear", (0, 1, 2), (-1, 3)),
            ("surround_distance_right", "AudioDelayRightRear", (0, 1, 2), (-1, 3)),
            ("height_channel_level", "HeightChannelLevel", (-10, 0, 10), (-11, 11)),
        ],
    )
    def test_home_theater_eq(self, moco, prop, eq_type, values, invalid):
        """Check independent rear channels, signed height and valid presets."""
        moco._features = {
            "HT_SOURCE": prop.startswith("surround_"),
            "HEIGHT_CHANNEL_TUNING": prop == "height_channel_level",
        }
        rc = moco.renderingControl
        args = [("InstanceID", 0), ("EQType", eq_type)]
        for value in (*invalid, None, True, 1.0, "1"):
            with pytest.raises(ValueError):
                setattr(moco, prop, value)
        rc.SetEQ.assert_not_called()
        for value in values:
            setattr(moco, prop, value)
            rc.SetEQ.assert_called_with(args + [("DesiredValue", value)])
            rc.GetEQ.return_value = {"CurrentValue": str(value)}
            assert getattr(moco, prop) == value
            rc.GetEQ.assert_called_with(args)

    @pytest.mark.parametrize(
        "prop,value",
        [
            ("surround_distance_left", 0),
            ("surround_distance_right", 2),
            ("height_channel_level", 1),
            ("sub_polarity", True),
        ],
    )
    def test_unsupported_home_theater_eq(self, moco, prop, value):
        """An EQ read can return a default on unsupported speakers."""
        moco._features = {
            "HT_SOURCE": prop == "height_channel_level",
            "HEIGHT_CHANNEL_TUNING": None,
        }
        with mock.patch.object(SoCo, "has_subwoofer", False):
            assert getattr(moco, prop) is None
            with pytest.raises(NotSupportedException):
                setattr(moco, prop, value)
        moco.renderingControl.GetEQ.assert_not_called()
        moco.renderingControl.SetEQ.assert_not_called()

    def test_sub_polarity(self, moco):
        """Trueplay manages phase, but the current setting can still be read."""
        rc = moco.renderingControl
        args = [("InstanceID", 0), ("EQType", "SubPolarity")]
        with mock.patch.object(SoCo, "has_subwoofer", True):
            rc.GetRoomCalibrationStatus.return_value = {
                "RoomCalibrationAvailable": "1",
                "RoomCalibrationEnabled": "1",
            }
            rc.GetEQ.return_value = {"CurrentValue": "1"}
            assert moco.sub_polarity is True
            rc.GetEQ.assert_called_once_with(args)
            with pytest.raises(NotSupportedException):
                moco.sub_polarity = False
            rc.GetRoomCalibrationStatus.return_value["RoomCalibrationEnabled"] = "0"
            for invalid in ("0", 180, None):
                with pytest.raises(ValueError):
                    moco.sub_polarity = invalid
            rc.SetEQ.assert_not_called()
            for inverted in (True, False):
                moco.sub_polarity = inverted
                rc.SetEQ.assert_called_with(args + [("DesiredValue", int(inverted))])
                rc.GetEQ.return_value = {"CurrentValue": str(int(inverted))}
                assert moco.sub_polarity is inverted


class TestDeviceProperties:
    @pytest.mark.parametrize("source", ["Line", "TV", "RCA", "LINEIN0", "LINEIN1"])
    @pytest.mark.parametrize("room_uuid", ["", "RINCON_TEST01400"])
    def test_autoplay_room_uuid(self, moco, source, room_uuid):
        moco.deviceProperties.GetAutoplayRoomUUID.return_value = {"RoomUUID": room_uuid}
        assert moco.get_autoplay_room_uuid(source) == room_uuid
        moco.deviceProperties.GetAutoplayRoomUUID.assert_called_once_with(
            [("Source", source)]
        )
        moco.set_autoplay_room_uuid(source, room_uuid)
        moco.deviceProperties.SetAutoplayRoomUUID.assert_called_once_with(
            [("RoomUUID", room_uuid), ("Source", source)]
        )

    @pytest.mark.parametrize("source", ["Line", "TV"])
    @pytest.mark.parametrize("enabled", [False, True])
    def test_autoplay_linked_zones(self, moco, source, enabled):
        moco.deviceProperties.GetAutoplayLinkedZones.return_value = {
            "IncludeLinkedZones": str(int(enabled))
        }
        assert moco.get_autoplay_linked_zones(source) is enabled
        moco.deviceProperties.GetAutoplayLinkedZones.assert_called_once_with(
            [("Source", source)]
        )
        moco.set_autoplay_linked_zones(source, enabled)
        moco.deviceProperties.SetAutoplayLinkedZones.assert_called_once_with(
            [("IncludeLinkedZones", int(enabled)), ("Source", source)]
        )

    @pytest.mark.parametrize("source", ["Line", "TV"])
    @pytest.mark.parametrize("volume", [0, 50, 100])
    def test_autoplay_volume(self, moco, source, volume):
        moco.deviceProperties.GetAutoplayVolume.return_value = {
            "CurrentVolume": str(volume)
        }
        assert moco.get_autoplay_volume(source) == volume
        moco.deviceProperties.GetAutoplayVolume.assert_called_once_with(
            [("Source", source)]
        )
        moco.set_autoplay_volume(source, volume)
        moco.deviceProperties.SetAutoplayVolume.assert_called_once_with(
            [("Volume", volume), ("Source", source)]
        )

    @pytest.mark.parametrize("source", ["Line", "TV"])
    @pytest.mark.parametrize("enabled", [False, True])
    def test_use_autoplay_volume(self, moco, source, enabled):
        moco.deviceProperties.GetUseAutoplayVolume.return_value = {
            "UseVolume": str(int(enabled))
        }
        assert moco.get_use_autoplay_volume(source) is enabled
        moco.deviceProperties.GetUseAutoplayVolume.assert_called_once_with(
            [("Source", source)]
        )
        moco.set_use_autoplay_volume(source, enabled)
        moco.deviceProperties.SetUseAutoplayVolume.assert_called_once_with(
            [("UseVolume", int(enabled)), ("Source", source)]
        )

    def test_line_in_level(self, moco):
        moco.audioIn = mock.Mock()
        moco.audioIn.GetLineInLevel.return_value = {
            "CurrentLeftLineInLevel": "1",
            "CurrentRightLineInLevel": "4",
        }
        assert moco.line_in_level == (1, 4)
        moco.audioIn.GetLineInLevel.assert_called_once_with()
        moco.line_in_level = (2, 5)
        moco.audioIn.SetLineInLevel.assert_called_once_with(
            [("DesiredLeftLineInLevel", 2), ("DesiredRightLineInLevel", 5)]
        )

    @pytest.mark.parametrize("levels", [(0, 0), (12, 12), (3, 8)])
    def test_line_in_level_range(self, moco, levels):
        moco.audioIn = mock.Mock()
        moco.line_in_level = levels
        moco.audioIn.SetLineInLevel.assert_called_once_with(
            [
                ("DesiredLeftLineInLevel", levels[0]),
                ("DesiredRightLineInLevel", levels[1]),
            ]
        )

    @pytest.mark.parametrize("levels", [(-1, 0), (0, -1), (13, 0), (0, 13)])
    def test_line_in_level_invalid(self, moco, levels):
        moco.audioIn = mock.Mock()
        with pytest.raises(ValueError):
            moco.line_in_level = levels
        moco.audioIn.SetLineInLevel.assert_not_called()

    def test_line_in_attributes(self, moco):
        moco.audioIn = mock.Mock()
        moco.audioIn.GetAudioInputAttributes.return_value = {
            "CurrentName": "Turntable",
            "CurrentIcon": "icon",
        }
        assert moco.line_in_attributes == ("Turntable", "icon")
        moco.audioIn.GetAudioInputAttributes.assert_called_once_with()
        moco.line_in_attributes = ("CD", "")
        moco.audioIn.SetAudioInputAttributes.assert_called_once_with(
            [("DesiredName", "CD"), ("DesiredIcon", "")]
        )

    def test_soco_status_light(self, moco):
        moco.deviceProperties.GetLEDState.return_value = {"CurrentLEDState": "On"}
        assert moco.status_light
        moco.deviceProperties.GetLEDState.return_value = {"CurrentLEDState": "Off"}
        assert not moco.status_light
        moco.deviceProperties.GetLEDState.assert_called_with()
        moco.status_light = False
        moco.deviceProperties.SetLEDState.assert_called_once_with(
            [("DesiredLEDState", "Off")]
        )
        moco.status_light = True
        moco.deviceProperties.SetLEDState.assert_called_with(
            [("DesiredLEDState", "On")]
        )

    def test_buttons_enabled(self, moco):
        moco.deviceProperties.GetButtonLockState.return_value = {
            "CurrentButtonLockState": "On"
        }
        assert not moco.buttons_enabled
        moco.deviceProperties.GetButtonLockState.return_value = {
            "CurrentButtonLockState": "Off"
        }
        assert moco.buttons_enabled
        moco.deviceProperties.GetButtonLockState.assert_called_with()
        # Setter tests for 'is_visible' property, so this needs to be
        # mocked.
        with mock.patch(
            "soco.SoCo.is_visible", new_callable=mock.PropertyMock
        ) as mock_is_visible:
            mock_is_visible.return_value = True
            moco.buttons_enabled = False
            moco.deviceProperties.SetButtonLockState.assert_called_once_with(
                [("DesiredButtonLockState", "On")]
            )
            moco.buttons_enabled = True
            moco.deviceProperties.SetButtonLockState.assert_called_with(
                [("DesiredButtonLockState", "Off")]
            )
            # Check for exception if attempt to set the property on a
            # non-visible speaker.
            mock_is_visible.return_value = False
            with pytest.raises(SoCoNotVisibleException):
                moco.buttons_enabled = True

    def test_soco_set_player_name(self, moco):
        moco.player_name = "μИⅠℂ☺ΔЄ💋"
        moco.deviceProperties.SetZoneAttributes.assert_called_once_with(
            [
                ("DesiredZoneName", "μИⅠℂ☺ΔЄ💋"),
                ("DesiredIcon", ""),
                ("DesiredConfiguration", ""),
            ]
        )

    def test_create_stereo_pair(self, moco):
        """Tests for a well-formed call to create a stereo pair.

        Creates a SoCo object for the slave (RH) speaker, and
        checks for the correct call with the correct parameters.
        """
        moco._uid = "RINCON_000XXX1400"
        moco2 = mock.Mock()
        moco2.uid = "RINCON_000XXY1400"
        moco.create_stereo_pair(moco2)
        moco.deviceProperties.AddBondedZones.assert_called_once_with(
            [("ChannelMapSet", "RINCON_000XXX1400:LF,LF;RINCON_000XXY1400:RF,RF")]
        )

    def test_separate_stereo_pair(self, moco):
        """Tests for a well-formed call to separate a stereo pair."""
        moco.separate_stereo_pair()
        moco.deviceProperties.RemoveBondedZones.assert_called_once_with(
            [("ChannelMapSet", ""), ("KeepGrouped", "0")]
        )

    @staticmethod
    def _set_room(moco, theater, channel_map):
        """Make moco the player "P" in a room with the given channel map."""
        moco._uid = "P"
        moco._household_id = "Sonos_household"
        moco._features = {"HT_SOURCE": theater, "SUB": False, "SUB_OUT": False}
        moco._channel_map = None if theater else channel_map
        moco._ht_sat_chan_map = channel_map if theater else None
        moco._channel = parse_channel_map(channel_map).get("P")
        moco.zone_group_state.poll = mock.Mock()
        moco.zone_group_state.clear_cache = mock.Mock()

    @staticmethod
    def _make_sub(**kwargs):
        """Make an unpaired Sub "S", overriding any given attributes."""
        attributes = {
            "uid": "S",
            "household_id": "Sonos_household",
            "channel": None,
            "is_satellite": False,
            "is_subwoofer": True,
        }
        return mock.Mock(**{**attributes, **kwargs})

    SUB_ROOMS = [
        (False, None, "P:LF,RF;S:SW,SW"),
        (False, "P:LF,LF;R:RF,RF", "P:LF,LF;R:RF,RF;S:SW,SW"),
        (True, None, "P:LF,RF;S:SW"),
        (True, "P:LF,RF;B:RR;A:LR", "P:LF,RF;B:RR;A:LR;S:SW"),
        (True, "P:CC;B:RR;A:LR", "P:CC;B:RR;A:LR;S:SW"),
    ]

    @pytest.mark.parametrize("theater, without_sub, with_sub", SUB_ROOMS)
    def test_add_subwoofer(self, moco, theater, without_sub, with_sub):
        """The Sub is added to the room's existing channels."""
        self._set_room(moco, theater, without_sub)
        moco.add_subwoofer(self._make_sub())
        service = moco.deviceProperties
        if theater:
            service.AddHTSatellite.assert_called_once_with(
                [("HTSatChanMapSet", with_sub)]
            )
            service.AddBondedZones.assert_not_called()
        else:
            service.AddBondedZones.assert_called_once_with(
                [("ChannelMapSet", with_sub)]
            )
            service.AddHTSatellite.assert_not_called()
        moco.zone_group_state.clear_cache.assert_called_once_with()

    @pytest.mark.parametrize("theater, without_sub, with_sub", SUB_ROOMS)
    def test_remove_subwoofer(self, moco, theater, without_sub, with_sub):
        """Only the Sub is removed from the room's channels."""
        self._set_room(moco, theater, with_sub)
        assert moco.has_subwoofer
        moco.remove_subwoofer(self._make_sub())
        service = moco.deviceProperties
        if theater:
            service.RemoveHTSatellite.assert_called_once_with([("SatRoomUUID", "S")])
            service.RemoveBondedZones.assert_not_called()
        else:
            service.RemoveBondedZones.assert_called_once_with(
                [("ChannelMapSet", without_sub or ""), ("KeepGrouped", "0")]
            )
            service.RemoveHTSatellite.assert_not_called()
        moco.zone_group_state.clear_cache.assert_called_once_with()

    @pytest.mark.parametrize(
        "attributes",
        [
            {"household_id": "Sonos_other"},
            {"channel": "SW"},
            {"is_satellite": True},
            {"is_subwoofer": False},
        ],
    )
    def test_add_subwoofer_rejects_invalid_sub(self, moco, attributes):
        """Only an unpaired Sub in the same household can be added."""
        self._set_room(moco, False, None)
        with pytest.raises(ValueError):
            moco.add_subwoofer(self._make_sub(**attributes))
        moco.deviceProperties.AddBondedZones.assert_not_called()

    @pytest.mark.parametrize(
        "theater, channel_map",
        [(False, "P:LF,RF;T:SW,SW"), (True, "P:LF,RF;T:SW")],
    )
    def test_add_subwoofer_rejects_second_sub(self, moco, theater, channel_map):
        self._set_room(moco, theater, channel_map)
        with pytest.raises(NotSupportedException, match="already has a Sub"):
            moco.add_subwoofer(self._make_sub())
        moco.deviceProperties.AddBondedZones.assert_not_called()
        moco.deviceProperties.AddHTSatellite.assert_not_called()

    @pytest.mark.parametrize("method", ["add_subwoofer", "remove_subwoofer"])
    @pytest.mark.parametrize(
        "channel_map, satellite",
        [
            ("L:LF,LF;P:RF,RF;S:SW,SW", False),
            ("L:LF,RF;P:SW,SW", False),
            (None, True),
        ],
    )
    def test_subwoofer_needs_primary_player(self, moco, method, channel_map, satellite):
        """A right-hand speaker, a Sub or a satellite is not the primary."""
        self._set_room(moco, False, channel_map)
        moco._is_satellite = satellite
        with pytest.raises(NotSupportedException, match="primary player"):
            getattr(moco, method)(self._make_sub())
        moco.deviceProperties.AddBondedZones.assert_not_called()
        moco.deviceProperties.RemoveBondedZones.assert_not_called()

    @pytest.mark.parametrize("channel_map", [None, "P:LF,LF;R:RF,RF;T:SW,SW"])
    @pytest.mark.parametrize("uid", ["S", "R"])
    def test_remove_subwoofer_rejects_other_players(self, moco, channel_map, uid):
        """A Sub in another room, or a speaker in this one, is not removed."""
        self._set_room(moco, False, channel_map)
        with pytest.raises(ValueError, match="not bonded to this room"):
            moco.remove_subwoofer(self._make_sub(uid=uid))
        moco.deviceProperties.RemoveBondedZones.assert_not_called()

    @pytest.mark.parametrize(
        "original, expected",
        [
            (None, "P:LF,RF;B:RR;A:LR"),
            ("P:LF,RF;S:SW", "P:LF,RF;B:RR;A:LR;S:SW"),
            ("P:LF,RF;X:RR;Y:LR;S:SW", "P:LF,RF;B:RR;A:LR;S:SW"),
            ("P:CC;F:LF,RF;S:SW", "P:CC;B:RR;A:LR;F:LF,RF;S:SW"),
        ],
    )
    def test_add_satellite_speakers(self, moco, original, expected):
        """Test add_satellite_speakers sends the correct HTSatChanMapSet.

        AddHTSatellite's argument is HTSatChanMapSet in the DeviceProperties
        service description. ChannelMapSet belongs to AddBondedZones.
        """
        self._set_room(moco, True, original)
        moco.add_satellite_speakers(mock.Mock(uid="A"), mock.Mock(uid="B"))
        moco.deviceProperties.AddHTSatellite.assert_called_once_with(
            [("HTSatChanMapSet", expected)]
        )

    def test_add_satellite_speakers_not_soundbar(self, moco):
        """Test add_satellite_speakers raises NotSupportedException on non-soundbars."""
        moco._features = {"HT_SOURCE": False}
        with pytest.raises(NotSupportedException):
            moco.add_satellite_speakers(mock.Mock(), mock.Mock())

    def test_separate_satellite_speakers(self, moco):
        """Every satellite in this room is removed, except the Sub."""
        self._set_room(moco, True, "P:LF,RF;B:RR;A:LR;S:SW")
        moco.separate_satellite_speakers()
        assert moco.deviceProperties.RemoveHTSatellite.call_args_list == [
            mock.call([("SatRoomUUID", "B")]),
            mock.call([("SatRoomUUID", "A")]),
        ]

    def test_separate_satellite_speakers_not_soundbar(self, moco):
        """Test separate_satellite_speakers raises NotSupportedException on non-soundbars."""
        moco._features = {"HT_SOURCE": False}
        with pytest.raises(NotSupportedException):
            moco.separate_satellite_speakers()

    def test_get_battery_info(self, moco):
        url = "http://" + moco.ip_address + ":1400/status/batterystatus"

        # A speaker that returns battery information
        with requests_mock.Mocker() as m:
            response_text = (
                '<?xml version="1.0" ?>\n<?xml-stylesheet type="text/xsl"'
                + 'href="/xml/review.xsl"?><ZPSupportInfo><LocalBatteryStatus>\n'
                + '<Data name="Health">GREEN</Data>\n<Data name="Level">100</Data>\n'
                + '<Data name="Temperature">NORMAL</Data>\n'
                + '<Data name="PowerSource">SONOS_CHARGING_RING</Data>\n'
                + "</LocalBatteryStatus></ZPSupportInfo>"
            )
            m.get(url, text=response_text)
            assert moco.get_battery_info() == {
                "Health": "GREEN",
                "Level": 100,
                "Temperature": "NORMAL",
                "PowerSource": "SONOS_CHARGING_RING",
            }

        # A speaker that doesn't have battery information
        with requests_mock.Mocker() as m:
            response_text = (
                '<?xml version="1.0" ?>\n'
                + '<?xml-stylesheet type="text/xsl" href="/xml/review.xsl"?>'
                + "<ZPSupportInfo></ZPSupportInfo>"
            )
            m.get(url, text=response_text)
            with pytest.raises(NotSupportedException):
                moco.get_battery_info()

        # A network request that fails
        with requests_mock.Mocker() as m:
            m.get(url, status_code=404)
            with pytest.raises(ConnectionError):
                moco.get_battery_info()


class TestZoneGroupTopology:
    def test_soco_uid(self, moco_zgs):
        assert moco_zgs.uid == "RINCON_000XXX1400"

    def test_soco_is_visible(self, moco_zgs):
        assert moco_zgs.is_visible

    def test_soco_is_bridge(self, moco_zgs):
        assert not moco_zgs.is_bridge

    def test_soco_is_coordinator(self, moco_zgs):
        assert moco_zgs.is_coordinator

    def test_boot_seqnum(self, moco_zgs):
        assert moco_zgs.boot_seqnum == 162

    def test_all_groups(self, moco_zgs):
        groups = moco_zgs.all_groups
        assert len(groups) == 3
        # Check 3 unique groups
        assert len(set(groups)) == 3
        for group in groups:
            assert isinstance(group, ZoneGroup)

    def test_all_groups_have_coordinator(self, moco_zgs):
        for group in moco_zgs.all_groups:
            print("GROUP", group.coordinator)
            print(group)
            assert group.coordinator is not None

    def test_group(self, moco_zgs):
        assert isinstance(moco_zgs.group, ZoneGroup)
        assert moco_zgs in moco_zgs.group

    def test_all_zones(selfself, moco_zgs):
        zones = moco_zgs.all_zones
        assert len(zones) == 4
        assert len(set(zones)) == 4
        for zone in zones:
            assert isinstance(zone, SoCo)
        assert moco_zgs in zones

    def test_visible_zones(selfself, moco_zgs):
        zones = moco_zgs.visible_zones
        assert len(zones) == 4
        assert len(set(zones)) == 4
        for zone in zones:
            assert isinstance(zone, SoCo)
        assert moco_zgs in zones

    def test_multi_zone_device_with_shared_ip(self, moco):
        """Each advertised port represents a distinct virtual player."""
        moco.zoneGroupTopology.GetZoneGroupState.return_value = {
            "ZoneGroupState": AMP_MULTI_ZGS
        }

        zones = moco.visible_zones

        assert {
            (zone.ip_address, zone.port, zone.uid, zone.player_name) for zone in zones
        } == {
            ("192.0.2.10", 1400, "RINCON_00112233445501400", "Zone 1"),
            ("192.0.2.10", 1500, "RINCON_00112233445501500", "Zone 2"),
            ("192.0.2.10", 1600, "RINCON_00112233445501600", "Zone 3"),
            ("192.0.2.10", 1700, "RINCON_00112233445501700", "Zone 4"),
        }
        assert {zone.base_url for zone in zones} == {
            "http://192.0.2.10:1400",
            "http://192.0.2.10:1500",
            "http://192.0.2.10:1600",
            "http://192.0.2.10:1700",
        }

    def test_multi_zone_device_with_portless_soco_class(self, moco):
        """A custom SOCO_CLASS without a port argument doesn't break parsing."""

        class PortlessSoCo(SoCo):
            def __init__(self, ip_address):
                super().__init__(ip_address)

        moco.zoneGroupTopology.GetZoneGroupState.return_value = {
            "ZoneGroupState": AMP_MULTI_ZGS
        }
        with mock.patch("soco.config.SOCO_CLASS", PortlessSoCo):
            zones = moco.visible_zones

        assert {(zone.ip_address, zone.port) for zone in zones} == {
            ("192.0.2.10", 1400)
        }

    def test_group_label(selfself, moco_zgs):
        g = moco_zgs.group
        # Have to mock out group members zone group state here since
        # g.members is parsed from the XML.
        for speaker in g.members:
            speaker.zoneGroupTopology.GetZoneGroupState.return_value = {
                "ZoneGroupState": ZGS
            }
        assert g.label == "Kitchen, Living Room"

    def test_group_short_label(selfself, moco_zgs):
        g = moco_zgs.group
        # Have to mock out group members zone group state here since
        # g.members is parsed from the XML.
        for speaker in g.members:
            speaker.zoneGroupTopology.GetZoneGroupState.return_value = {
                "ZoneGroupState": ZGS
            }
        assert g.short_label == "Kitchen + 1"

    def test_group_labels_with_bonded_players(self, moco):
        """The hidden players of a room aren't counted as further rooms."""
        moco.zoneGroupTopology.GetZoneGroupState.return_value = {
            "ZoneGroupState": BONDED_ZGS
        }
        groups = moco.all_groups

        assert {g.label for g in groups} == {"Kitchen, Living Room", "Office", "BRIDGE"}
        assert {g.short_label for g in groups} == {"Kitchen + 1", "Office", "BRIDGE"}

    def test_group_volume(self, moco_zgs):
        g = moco_zgs.group
        c = moco_zgs.group.coordinator
        c.groupRenderingControl.GetGroupVolume.return_value = {"CurrentVolume": 50}
        assert g.volume == 50
        c.groupRenderingControl.SnapshotGroupVolume.assert_called_with(
            [("InstanceID", 0)]
        )
        c.groupRenderingControl.GetGroupVolume.assert_called_once_with(
            [("InstanceID", 0)]
        )
        g.volume = 75
        c.groupRenderingControl.SnapshotGroupVolume.assert_called_with(
            [("InstanceID", 0)]
        )
        c.groupRenderingControl.SetGroupVolume.assert_called_once_with(
            [("InstanceID", 0), ("DesiredVolume", 75)]
        )

    def test_group_mute(self, moco_zgs):
        g = moco_zgs.group
        c = moco_zgs.group.coordinator
        c.groupRenderingControl.GetGroupMute.return_value = {"CurrentMute": "0"}
        assert g.mute is False
        c.groupRenderingControl.GetGroupMute.assert_called_once_with(
            [("InstanceID", 0)]
        )
        g.mute = True
        c.groupRenderingControl.SetGroupMute.assert_called_once_with(
            [("InstanceID", 0), ("DesiredMute", "1")]
        )

    def test_set_relative_group_volume(self, moco_zgs):
        g = moco_zgs.group
        c = moco_zgs.group.coordinator
        c.groupRenderingControl.SetRelativeGroupVolume.return_value = {
            "NewVolume": "75"
        }
        new_volume = g.set_relative_volume(25)
        c.groupRenderingControl.SnapshotGroupVolume.assert_called_with(
            [("InstanceID", 0)]
        )
        c.groupRenderingControl.SetRelativeGroupVolume.assert_called_once_with(
            [("InstanceID", 0), ("Adjustment", 25)]
        )
        assert new_volume == 75

    def test_mic_enabled(self, moco_zgs):
        for zone in moco_zgs.all_zones:
            if zone.uid == "RINCON_000E58A53FAE01400":
                assert zone.mic_enabled is False
            elif zone.uid == "RINCON_000E5884455C01400":
                assert zone.mic_enabled is True
            else:
                assert zone.mic_enabled is None


def test_only_on_master_true(moco_only_on_master):
    with mock.patch(
        "soco.SoCo.is_coordinator", new_callable=mock.PropertyMock
    ) as is_coord:
        is_coord.return_value = True
        moco_only_on_master.play()
        is_coord.assert_called_once_with()


def test_not_on_master_false(moco_only_on_master):
    with mock.patch(
        "soco.SoCo.is_coordinator", new_callable=mock.PropertyMock
    ) as is_coord:
        is_coord.return_value = False
        with pytest.raises(SoCoSlaveException):
            moco_only_on_master.play()
        is_coord.assert_called_once_with()
