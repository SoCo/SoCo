"""Tests for the music_service module."""

import logging
from time import time
from unittest import mock
from xml.etree import ElementTree

import pytest
import requests

import soco.soap
from soco.cache import TimedCache
from soco.exceptions import MusicServiceException
from soco.music_services.accounts import Account
from soco.music_services.data_structures import form_uri, get_class
from soco.music_services.music_service import MusicService

# Typical account data from http://{Sonos-ip}:1400/status/accounts
from soco.music_services.token_store import JsonFileTokenStore

# Keep a reference to the real method, which the autouse fixture patches out
_REAL_GET_ACCOUNT_XML = Account._get_account_xml

ACCOUNT_DATA = """<?xml version="1.0" ?>
<ZPSupportInfo type="User">
    <Accounts
    LastUpdateDevice="RINCON_000XXXXXXXX400" Version="8" NextSerialNum="5">
    <Account Type="2311" SerialNum="1">
        <UN>12345678</UN>
        <MD>1</MD>
        <NN>mysonos</NN>
        <OADevID>12345</OADevID>
        <Key></Key>
    </Account>
    <Account Type="41735" SerialNum="3">
        <UN></UN>
        <MD>1</MD>
        <NN></NN>
        <OADevID></OADevID>
        <Key></Key>
    </Account>
    <Account Type="519" SerialNum="4" Deleted="1">
        <UN>email@example.com</UN>
        <MD>1</MD>
        <NN>myservice</NN>
        <OADevID></OADevID>
        <Key></Key>
    </Account>
    <Account Type="41479" SerialNum="2">
    <UN></UN>
    <MD>1</MD>
    <NN></NN>
    <OADevID></OADevID>
    <Key></Key></Account></Accounts>
</ZPSupportInfo>"""

# Typical service descriptor list
# available_services = device.musicServices.ListAvailableServices()
# descriptor_list_xml = available_services['AvailableServiceDescriptorList']
# The list has been edited to include services represented in ACCOUNT_DATA
SERVICES_DESCRIPTOR_LIST = (
    """<?xml version="1.0"?>
<Services
    SchemaVersion="1">
    <Service
        Id="163"
        Name="Spreaker"
        Version="1.1"
        Uri="http://sonos.spreaker.com/sonos/service/v1"
        SecureUri="https://sonos.spreaker.com/sonos/service/v1"
        ContainerType="MService"
        Capabilities="513"
        MaxMessagingChars="0">
        <Policy
            Auth="Anonymous"
            PollInterval="30" />
        <Presentation>
            <Strings
                Version="1"
                Uri="https://www.spreaker.com/sonos/string_table.xml" />
            <PresentationMap
                Version="2"
                Uri="https://www.spreaker.com/sonos/presentation_map.xml" />
        </Presentation>
    </Service>
    <Service
        Id="162"
        Name="radioPup"
        Version="1.1"
        Uri="http://sonos.townsquaremedia.com/index.php"
        SecureUri="https://sonos.townsquaremedia.com/index.php"
        ContainerType="MService"
        Capabilities="513"
        MaxMessagingChars="0">
        <Policy
            Auth="Anonymous"
            PollInterval="3600" />
        <Presentation>
            <Strings
                Version="1"
                Uri="http://sonos.townsquaremedia.com/strings.xml" />
            <PresentationMap
                Version="1"
                Uri="http://sonos.townsquaremedia.com/pmap.xml" />
        </Presentation>
    </Service>
    <Service
        Id="9"
        Name="Spotify"
        Version="1.1"
        Uri="https://spotify.ws.sonos.com/smapi"
        SecureUri="https://spotify.ws.sonos.com/smapi"
        ContainerType="MService"
        Capabilities="2563"
        MaxMessagingChars="0">
        <Policy
            Auth="DeviceLink"
            PollInterval="30" />
        <Presentation>
            <Strings
                Version="11"
                Uri="http://spotify-static-resources.s3.amazonaws.com/strings.xml" />
            <PresentationMap
                Version="8"
                Uri="http://sonos-pmap.ws.sonos.com/spotify_pmap.8.xml" />
        </Presentation>
    </Service>
    <Service
        Id="2"
        Name="Deezer"
        Version="1.1"
        Uri="http://deezer.ws.sonos.com/services/smapi"
        SecureUri="https://deezer.ws.sonos.com/services/smapi"
        ContainerType="MService"
        Capabilities="563"
        MaxMessagingChars="0">
        <Policy
            Auth="UserId"
            PollInterval="300" />
        <Presentation>
            <Strings
                Version="5"
                Uri="http://static.deezer.sonos-ws-us.com/strings.xml" />
            <PresentationMap
                Version="4"
                Uri="http://sonos-pmap.ws.sonos.com/deezer_pmap.4.xml" />
        </Presentation>
    </Service>
    <Service
        Id="254"
        Name="TuneIn" Version="1.1"
        Uri="http://legato.radiotime.com/Radio.asmx"
        SecureUri="http://legato.radiotime.com/Radio.asmx"
        ContainerType="MService"
        Capabilities="0"
        MaxMessagingChars="0">
        <Policy
            Auth="Anonymous"
            PollInterval="0"/>
        <Presentation>
        </Presentation>
    </Service>
    <Service
        Id="160"
        Name="SoundCloud"
        Version="1.1"
        Uri="https://soundcloud.ws.sonos.com/smapi"
        SecureUri="https://soundcloud.ws.sonos.com/smapi"
        ContainerType="MService"
        Capabilities="515"
        MaxMessagingChars="0">
        <Policy
            Auth="DeviceLink"
            PollInterval="30"/>
        <Presentation>
            <Strings Version="11" Uri="http://"""
    """soundcloud-static.ws.sonos.com/strings.xml"/>
            <PresentationMap Version="11" Uri="http://"""
    """soundcloud-static.ws.sonos.com/pmap.xml"/>
        </Presentation>
    </Service>
</Services>
"""
)


@pytest.fixture(autouse=True)
def patch_music_services(monkeypatch):
    """Patch MusicService, Account and SoapMessage to avoid network requests
    and use dummy data."""
    monkeypatch.setattr(
        MusicService,
        "_get_music_services_data_xml",
        mock.Mock(return_value=SERVICES_DESCRIPTOR_LIST),
    )
    monkeypatch.setattr(soco.soap, "SoapMessage", mock.Mock())
    monkeypatch.setattr(
        soco.music_services.music_service, "MusicServiceSoapClient", mock.Mock()
    )
    monkeypatch.setattr(
        Account, "_get_account_xml", mock.Mock(return_value=ACCOUNT_DATA)
    )


def test_initialise_account():
    assert len(Account._all_accounts) == 0
    accounts = Account.get_accounts()
    assert len(accounts) == 4  # TuneIn account is added automatically
    assert accounts["0"].service_type == "65031"  # TuneIn
    assert accounts["1"].username == "12345678"
    assert accounts["1"].service_type == "2311"
    assert accounts["1"].deleted is False
    assert accounts["1"].nickname == "mysonos"
    assert accounts.get("4") is None


def test_get_all_accounts():
    a = Account.get_accounts()
    assert len(a) == 4  # Including TuneIn


def test_get_accounts_for_service():
    a = Account.get_accounts_for_service("2311")
    assert len(a) == 1
    assert a[0].username == "12345678"


def test_initialise_services():
    assert MusicService._music_services_data is None
    data = MusicService._get_music_services_data()
    assert len(data) == 6
    deezer = data["519"]
    assert deezer["Name"] == "Deezer"
    assert deezer["Capabilities"] == "563"
    assert deezer["Auth"] == "UserId"
    assert deezer["Version"] == "1.1"
    assert deezer["ContainerType"] == "MService"
    assert deezer["Id"] == "2"
    assert (
        deezer["PresentationMapUri"]
        == "http://sonos-pmap.ws.sonos.com/deezer_pmap.4.xml"
    )
    assert deezer["ServiceType"] == "519"


@pytest.fixture
def logo_catalog(requests_mock, request):
    MusicService._logo_cache.clear()
    request.addfinalizer(MusicService._logo_cache.clear)
    return requests_mock


def test_service_logos(logo_catalog):
    catalog = logo_catalog.get(
        "https://update-services.sonos.com/services/mslogo.xml",
        text="""<images>
          <sized>
            <service id="3079">
              <image placement="square">https://example.com/icon.svg</image>
              <image placement="square">https://example.com/icon.png</image>
              <image placement="square:small">https://example.com/small.png</image>
            </service>
            <service id="2311">
              <image placement="square">https://example.com/other.png</image>
            </service>
          </sized>
          <presentationmap>
            <service id="3079">
              <image placement="AttributionFullLogo">https://example.com/a.svg</image>
            </service>
          </presentationmap>
        </images>""",
    )
    logos = MusicService.get_service_logos()
    assert logos == {
        "3079": {
            "square": ["https://example.com/icon.svg", "https://example.com/icon.png"],
            "square:small": ["https://example.com/small.png"],
            "AttributionFullLogo": ["https://example.com/a.svg"],
        },
        "2311": {"square": ["https://example.com/other.png"]},
    }
    logos["3079"]["square"].clear()
    assert len(MusicService.get_service_logos()["3079"]["square"]) == 2
    assert catalog.call_count == 1
    with mock.patch("soco.cache.time", return_value=time() + 301):
        MusicService.get_service_logos()
    assert catalog.call_count == 2


def test_logo_placement(logo_catalog):
    logo_catalog.get(
        "https://update-services.sonos.com/services/mslogo.xml",
        text="""<images><sized><service id="2311">
          <image placement="square">base.png</image>
          <image placement="square:medium">first.svg</image>
          <image placement="square:medium">second.png</image>
          <image placement="BrandLogo-v2:small">small.svg</image>
          <image placement="BrandLogo-v2" priority="1">brand.svg</image>
        </service></sized></images>""",
    )
    service = MusicService("Spotify")
    assert service.get_logo_url() == "base.png"
    assert service.get_logo_url("square:medium") == "first.svg"
    assert service.get_logo_url("square:x-large") == "base.png"
    assert service.get_logo_url("BrandLogo-v2:small") == "brand.svg"
    assert service.get_logo_url("AttributionBrandmark") is None


def test_service_logos_retry_after_http_error(requests_mock):
    cache = TimedCache(default_timeout=60)
    url = "https://update-services.sonos.com/services/mslogo.xml"
    requests_mock.get(url, [{"status_code": 503}, {"text": "<images/>"}])
    with pytest.raises(requests.HTTPError):
        MusicService.get_service_logos(cache=cache)
    assert cache.get(url) is None
    assert MusicService.get_service_logos(cache=cache) == {}
    assert cache.get(url) == {}


def test_get_data_for_name():
    s = MusicService.get_data_for_name("Spotify")
    assert s["Name"] == "Spotify"
    assert s["Capabilities"] == "2563"


def test_get_names():
    names = MusicService.get_all_music_services_names()
    assert len(names) == 6
    assert "Spotify" in names
    assert "Deezer" in names


def test_create_music_service():
    # Normal instantiation, default token store
    ms = MusicService("Spotify")
    assert ms.service_name == "Spotify"
    assert isinstance(ms.token_store, JsonFileTokenStore)
    # Custom token store
    obj = object()
    ms = MusicService("Spotify", token_store=obj)
    assert ms.token_store is obj


def test_tunein():
    """TuneIn is handled specially by MusicServices."""
    tunein = MusicService("TuneIn")
    assert tunein
    assert tunein.service_id == "254"
    assert tunein.service_type == "65031"


def test_search():
    spotify = MusicService("Spotify")
    # Set up dummy search categories
    spotify._get_search_prefix_map = lambda: {
        "stations": "search:station",
        "shows": "search:show",
        "hosts": "search:host",
    }
    categories = spotify.available_search_categories
    assert len(categories) == 3
    assert set(categories) == {"stations", "shows", "hosts"}
    with pytest.raises(MusicServiceException) as excinfo:
        spotify.search("badcategory")
    assert "support the 'badcategory' search category" in str(excinfo.value)


def test_search_categories_fetched_again_after_failure():
    service = MusicService("Spotify")
    service.presentation_map_uri = "http://example.invalid/pmap.xml"
    presentation_map = mock.Mock(
        content=b'<Presentation><SearchCategories><Category id="artists" '
        b'mappedId="artist"/></SearchCategories></Presentation>'
    )
    with mock.patch(
        "requests.get", side_effect=[OSError("timed out"), presentation_map]
    ):
        with pytest.raises(OSError):
            _ = service.available_search_categories
        assert service.available_search_categories == ["artists"]


def test_sonos_uri_from_id():
    spotify = MusicService("Spotify")
    track = "spotify:track:2qs5ZcLByNTctJKbhAZ9JE"
    assert (
        spotify.sonos_uri_from_id(track)
        == "soco://spotify%3Atrack%3A2qs5ZcLByNTctJKbhAZ9JE?sid=9&sn=0"
    )
    # Check for escaping with a few difficult characters
    track = "spotify: track\2qc%ünicøde?"
    assert (
        spotify.sonos_uri_from_id(track)
        == "soco://spotify%3A%20track%02qc%25%C3%BCnic%C3%B8de%3F?sid=9&sn=0"
    )
    # and a different service
    spreaker = MusicService("Spreaker")
    track = "spreaker12345678"
    assert spreaker.sonos_uri_from_id(track) == "soco://spreaker12345678?sid=163&sn=0"


@pytest.mark.parametrize("serial", [3, "3"])
def test_playback_account(serial):
    spotify = MusicService("Spotify", account_serial=serial)
    assert form_uri("track", spotify, True) == "soco://track?sid=9&sn=3"
    assert form_uri("album", spotify, False) == "x-rincon-cpcontainer:album?sid=9&sn=3"
    default = MusicService("Spotify")
    assert form_uri("album", default, False) == "x-rincon-cpcontainer:album"
    assert form_uri("track", default, True) == "soco://track?sid=9&sn=0"


@pytest.mark.parametrize("serial", [-1, "3&sn=4", None, True, 1.5])
def test_invalid_account_serial(serial):
    with pytest.raises(ValueError, match="account_serial"):
        MusicService("Spotify", account_serial=serial)


@pytest.mark.parametrize("kind", ["MediaCollectionAlbum", "MediaMetadataTrack"])
def test_queue_playback_account(moco, kind):
    """The request URI and its DIDL resource must agree on the account."""
    service = MusicService("Spotify", account_serial=3)
    item = get_class(kind).from_music_service(service, {"id": "abc", "title": "Test"})
    enqueue = moco.avTransport.AddURIToQueue
    enqueue.return_value = {"FirstTrackNumberEnqueued": "1"}
    moco.add_to_queue(item)
    args = dict(enqueue.call_args[0][0])
    assert args["EnqueuedURI"].endswith("?sid=9&sn=3")
    metadata = ElementTree.fromstring(args["EnqueuedURIMetaData"])
    resource = metadata.findtext(".//{urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/}res")
    assert resource == args["EnqueuedURI"]


def test_desc():
    spotify = MusicService("Spotify")
    assert spotify.desc == "SA_RINCON2311_X_#Svc2311-0-Token"
    spreaker = MusicService("Spreaker")
    assert spreaker.desc == "SA_RINCON41735_"


# def test_desc_from_uri():
#     URI = "x-sonos-http:track%3a3402413.mp3?sid=2&amp;flags=32&amp;sn=1"
#     assert desc_from_uri(URI) == "SA_RINCON2311_12345678"
#     SID_ONLY = "x-sonos-http:track%3a3402413.mp3?sid=9&amp;flags=32"
#     assert desc_from_uri(SID_ONLY) == "SA_RINCON2311_12345678"
#     TUNEIN_URI = "x-sonosapi-stream:s49815?sid=254&amp;flags=8224&amp;sn=0"
#     assert desc_from_uri(TUNEIN_URI) == "SA_RINCON65031_"
#     UNKNOWN_AC_WITH_SID = (
#         "x-sonos-http:track%3a3402413.mp3?sid=9&amp;flags=32&amp;sn=400"
#     )
#     assert desc_from_uri(UNKNOWN_AC_WITH_SID) == "SA_RINCON2311_12345678"
#     NO_DATA = "x-sonos-http:track%3a3402413.mp3?flags=32"
#     assert desc_from_uri(NO_DATA) == "RINCON_AssociatedZPUDN"
#     HTTP = "http://archive.org/download/TenD/TenD2005-07-16t10Wonderboy_64kb.mp3"
#     assert desc_from_uri(HTTP) == "RINCON_AssociatedZPUDN"


def test_get_account_xml_does_not_log_content(caplog):
    """The account data may contain credentials, so it must not be logged."""
    device = mock.Mock()
    device.base_url = "http://192.168.1.100:1400"
    response = mock.Mock()
    response.content = b"<Accounts><Key>secret-key-value</Key></Accounts>"
    with mock.patch(
        "soco.music_services.accounts.requests.get", return_value=response
    ), caplog.at_level(logging.DEBUG, logger="soco.music_services.accounts"):
        assert _REAL_GET_ACCOUNT_XML(device) == response.content
    assert "Account data:" in caplog.text
    assert "secret-key-value" not in caplog.text


def test_token_store_bare_filename(tmp_path, monkeypatch):
    """A token store file without a folder is saved in the current directory."""
    monkeypatch.chdir(tmp_path)
    store = JsonFileTokenStore("token_store.json")
    store.save_token_pair("1", "household", ("token", "key"))
    reloaded = JsonFileTokenStore("token_store.json")
    assert reloaded.load_token_pair("1", "household") == ["token", "key"]
