"""Tests for the music_service module."""

from unittest import mock
import pytest

from soco.exceptions import MusicServiceAuthException, MusicServiceException
from soco.music_services.descriptor import ServiceDescriptor
from soco.music_services.token_store import JsonFileTokenStore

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
    """Load provider descriptors without network discovery."""
    monkeypatch.setattr(
        ServiceDescriptor,
        "_get_music_services_data_xml",
        mock.Mock(return_value=SERVICES_DESCRIPTOR_LIST),
    )


def test_initialise_services():
    data = ServiceDescriptor.services()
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
    assert deezer["StringsUri"] == "http://static.deezer.sonos-ws-us.com/strings.xml"
    assert deezer["ServiceType"] == "519"


def test_desktop_logo_catalog_uses_service_types_and_placements(monkeypatch):
    response = mock.Mock(
        content=(
            b'<images><sized><service id="3079">'
            b'<image placement="square:small">https://example.com/small.png</image>'
            b'<image placement="square:medium">https://example.com/medium.png</image>'
            b"</service></sized></images>"
        )
    )
    get = mock.Mock(return_value=response)
    monkeypatch.setattr("soco.music_services.descriptor.requests.get", get)
    ServiceDescriptor.logo_catalog.cache_clear()
    try:
        assert ServiceDescriptor.logo_catalog() == {
            "3079": {
                "square:small": "https://example.com/small.png",
                "square:medium": "https://example.com/medium.png",
            }
        }
        assert ServiceDescriptor.logo_catalog()["3079"]["square:medium"].endswith(
            "medium.png"
        )
        get.assert_called_once_with(
            "https://update-services.sonos.com/services/mslogo.xml", timeout=10
        )
        response.raise_for_status.assert_called_once_with()
    finally:
        ServiceDescriptor.logo_catalog.cache_clear()


def test_get_data_for_name():
    s = ServiceDescriptor.get_data_for_name("Spotify")
    assert s["Name"] == "Spotify"
    assert s["Capabilities"] == "2563"


def test_get_names():
    names = ServiceDescriptor.get_all_music_services_names()
    assert len(names) == 6
    assert "Spotify" in names
    assert "Deezer" in names


def test_create_music_service():
    # Normal instantiation, default token store
    ms = ServiceDescriptor("Spotify")
    assert ms.service_name == "Spotify"
    assert isinstance(ms.token_store, JsonFileTokenStore)
    # Custom token store
    obj = object()
    ms = ServiceDescriptor("Spotify", token_store=obj)
    assert ms.token_store is obj


def test_tunein():
    """TuneIn is handled specially by MusicServices."""
    tunein = ServiceDescriptor("TuneIn")
    assert tunein
    assert tunein.service_id == "254"
    assert tunein.service_type == "65031"


def test_descriptor_does_not_open_linking_session_during_browse():
    descriptor = ServiceDescriptor("Spotify")
    assert descriptor._link_session is None
    assert descriptor._token_store is None


@pytest.mark.parametrize("serial", [-1, "3&sn=4", None, True, 1.5])
def test_invalid_account_serial(serial):
    from soco.music_services import ConfiguredMusicServiceAccount

    with pytest.raises(ValueError, match="serial_number"):
        ConfiguredMusicServiceAccount(9, serial, "account")


def test_desc():
    spotify = ServiceDescriptor("Spotify")
    assert spotify.desc == "SA_RINCON2311_X_#Svc2311-0-Token"
    spreaker = ServiceDescriptor("Spreaker")
    assert spreaker.desc == "SA_RINCON41735_"


@pytest.mark.parametrize("auth", ["AppLink", "DeviceLink"])
def test_link_with_shared_smapi_transport(auth, monkeypatch):
    device = mock.Mock(household_id="household")
    device.systemProperties.GetString.return_value = {"StringValue": "speaker"}
    store = mock.Mock()
    provider = ServiceDescriptor("Spotify", device=device, token_store=store)
    provider.auth_type = auth
    code = "<regUrl>https://example.org</regUrl><linkCode>code</linkCode>"
    action = "getDeviceLinkCode"
    if auth == "AppLink":
        action = "getAppLink"
        code = (
            f"<authorizeAccount><deviceLink>{code}"
            "<linkDeviceId>id</linkDeviceId></deviceLink></authorizeAccount>"
        )

    def reply(name, body):
        content = (
            f"<Envelope><Body><{name}Result>{body}</{name}Result></Body></Envelope>"
        )
        return mock.Mock(status_code=200, content=content.encode())

    post = mock.Mock(
        side_effect=[
            reply(action, code),
            reply(
                "getDeviceAuthToken",
                "<authToken>token</authToken><privateKey>key</privateKey>"
                "<userInfo><accountTier>paidLimited</accountTier></userInfo>",
            ),
        ]
    )
    monkeypatch.setattr("requests.Session.post", post)
    assert provider.begin_authentication() == "https://example.org"
    assert provider.complete_authentication().label == "paidLimited"
    store.save_token_pair.assert_called_once_with(
        provider.service_id, "household", ("token", "key")
    )
    request = post.call_args.kwargs["data"]
    assert b"<linkCode>code</linkCode>" in request
    expected = b"id" if auth == "AppLink" else b"speaker"
    assert b"<linkDeviceId>" + expected + b"</linkDeviceId>" in request
    with pytest.raises(MusicServiceAuthException):
        provider.complete_authentication()


@pytest.mark.parametrize("status", [200, 500])
def test_link_failure_never_saves_tokens(monkeypatch, status):
    device = mock.Mock(household_id="household")
    device.systemProperties.GetString.return_value = {"StringValue": "speaker"}
    store = mock.Mock()
    provider = ServiceDescriptor("Spotify", device=device, token_store=store)
    response = mock.Mock(
        status_code=status,
        content=(
            b"<Envelope><Body><Fault><faultstring>Denied</faultstring>"
            b"</Fault></Body></Envelope>"
        ),
    )
    monkeypatch.setattr("requests.Session.post", mock.Mock(return_value=response))
    with pytest.raises(MusicServiceException, match="Denied"):
        provider.begin_authentication()
    store.save_token_pair.assert_not_called()


def test_plex_reads_native_service_descriptor(monkeypatch):
    from soco.plugins.plex import PlexPlugin

    xml = SERVICES_DESCRIPTOR_LIST.replace('Name="Spotify"', 'Name="Plex"')
    monkeypatch.setattr(
        ServiceDescriptor, "_get_music_services_data_xml", mock.Mock(return_value=xml)
    )
    plugin = PlexPlugin(mock.Mock())
    assert plugin.service_id == "9"
    assert plugin.service_type == "2311"


def test_token_store_bare_filename(tmp_path, monkeypatch):
    """A token store file without a folder is saved in the current directory."""
    monkeypatch.chdir(tmp_path)
    store = JsonFileTokenStore("token_store.json")
    store.save_token_pair("1", "household", ("token", "key"))
    reloaded = JsonFileTokenStore("token_store.json")
    assert reloaded.load_token_pair("1", "household") == ["token", "key"]
