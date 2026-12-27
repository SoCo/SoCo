"""Tests for configured music-service browsing."""

import json
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from soco.exceptions import (
    MusicServiceAuthException,
    MusicServiceException,
)
from soco.music_services import music_service as browser
from soco.music_services import (
    ConfiguredMusicServiceAccount,
    MusicServiceBrowseItem,
    MusicService,
)
from soco.music_services.music_service import is_disabled_service
from soco.music_services.catalog import (
    parse_presentation_map,
    parse_string_tables,
)
from soco.music_services.content import _content_item
from soco.music_services import ServiceDescriptor, PresentationMap, StringTables
from soco.xml import XML

SMAPI_METADATA = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
      <getMetadataResult>
        <index>0</index><count>2</count><total>2</total>
        <mediaCollection>
          <id>library</id><itemType>container</itemType><title>Library</title>
          <canEnumerate>true</canEnumerate>
          <albumArtURI>https://img/${width}/${height}</albumArtURI>
        </mediaCollection>
        <mediaCollection>
          <id>upsell-banner/foo</id><itemType>container</itemType><title>Upgrade</title>
          <canPlay>true</canPlay>
        </mediaCollection>
      </getMetadataResult>
    </getMetadataResponse>
  </s:Body>
</s:Envelope>
"""

SEARCH_RESPONSE = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <searchResponse xmlns="http://www.sonos.com/Services/1.1">
      <searchResult>
        <count>1</count><total>1</total>
        <mediaMetadata>
          <id>track:1</id><itemType>track</itemType><title>Result</title>
          <trackMetadata><artist>Artist</artist></trackMetadata>
        </mediaMetadata>
      </searchResult>
    </searchResponse>
  </s:Body>
</s:Envelope>
"""

MEDIA_METADATA = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getMediaMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
      <getMediaMetadataResult>
        <id>track:1</id><itemType>track</itemType><title>Result</title>
        <trackMetadata><albumArtURI>https://img/cover.jpg</albumArtURI></trackMetadata>
      </getMediaMetadataResult>
    </getMediaMetadataResponse>
  </s:Body>
</s:Envelope>
"""


class FakeResponse:
    """Small requests.Response stand-in used by transport tests."""

    def __init__(self, status_code=200, content=b"", json_value=None):
        self.status_code = status_code
        self.content = content
        self._json_value = json_value

    def json(self):
        if isinstance(self._json_value, Exception):
            raise self._json_value
        if self._json_value is None:
            return json.loads(self.content.decode("utf-8"))
        return self._json_value

    def raise_for_status(self):
        if self.status_code >= 400:
            response = SimpleNamespace(status_code=self.status_code)
            error = browser.requests.HTTPError("HTTP {}".format(self.status_code))
            error.response = response
            raise error


class FakeSession:
    """Record HTTP calls and return queued responses."""

    def __init__(self, get_responses=None, post_responses=None):
        self.get_responses = list(get_responses or [])
        self.post_responses = list(post_responses or [])
        self.get_calls = []
        self.post_calls = []

    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        return self.get_responses.pop(0)

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        return self.post_responses.pop(0)


class FakeService:
    """MusicService-compatible descriptor used without network discovery."""

    def __init__(
        self,
        name="Example",
        service_id="204",
        auth_type="AppLink",
        capabilities="0",
        manifest_uri=None,
        presentation_map_uri=None,
        strings_uri=None,
        search_variants=None,
    ):
        self.service_name = name
        self.service_id = service_id
        self.service_type = "MusicService"
        self.auth_type = auth_type
        self.capabilities = capabilities
        self.version = "1.0"
        self.container_type = "MusicService"
        self.uri = "http://example.invalid/smapi"
        self.secure_uri = "https://example.invalid/smapi"
        self.presentation_map_uri = presentation_map_uri
        self.strings_uri = strings_uri
        self.manifest_uri = manifest_uri
        if search_variants is None:
            search_variants = {"tracks": [("default", "search:track")]}
        self.search_defaults = {}
        for category, routes in search_variants.items():
            for name, mapped_id in routes:
                self.search_defaults.setdefault(name, []).append(
                    {"id": category, "mapped_id": mapped_id}
                )


class FakeSystemProperties:
    def GetString(self, args):  # pylint: disable=invalid-name
        assert args == [("VariableName", "R_TrialZPSerial")]
        return {"StringValue": "player-device-id"}


class FakeDevice:
    """The small SoCo surface the browser needs."""

    household_id = "Sonos_household"
    uid = "RINCON_000000000001400"
    systemProperties = FakeSystemProperties()


def make_account():
    return ConfiguredMusicServiceAccount(
        204,
        3,
        "SA_RINCON52231_X_#Svc204-00abcdef-Token",
        token="token-value",
        key="key-value",
        nickname="Personal",
    )


def test_credential_provider_callable_and_object(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    account = make_account()
    seen = {}

    def provider(device=None, timeout=8):
        seen["device"] = device
        seen["timeout"] = timeout
        return [account]

    device = FakeDevice()
    music_browser = MusicService(
        "Example", device=device, session=FakeSession(), credential_provider=provider
    )
    assert music_browser.account is account
    assert seen == {"device": device, "timeout": 8}

    class Provider:
        def get_accounts(self, device=None, timeout=8):
            return [account]

    assert MusicService.get_accounts(
        device=device, timeout=4, credential_provider=Provider()
    ) == [account]


def test_get_accounts_requires_credential_provider():
    with pytest.raises(MusicServiceAuthException, match="credential_provider"):
        MusicService.get_accounts(device=FakeDevice())


def test_get_accounts_does_not_require_discovery(monkeypatch):
    def fail_discovery():
        raise AssertionError("discovery should not be called")

    monkeypatch.setattr(browser.discovery, "any_soco", fail_discovery)
    account = make_account()
    assert MusicService.get_accounts(
        credential_provider=lambda device=None, timeout=8: [account]
    ) == [account]


def test_non_anonymous_service_requires_account_or_provider(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)

    with pytest.raises(
        MusicServiceAuthException, match="account=.*credential_provider"
    ):
        MusicService("Example", device=FakeDevice(), session=FakeSession())


@pytest.mark.parametrize(
    ("uri", "secure_uri", "disabled"),
    [
        (
            "https://reaper.ws.sonos.com/smapi",
            "https://reaper.ws.sonos.com/smapi",
            True,
        ),
        (
            "HTTPS://REAPER.WS.SONOS.COM:443/smapi",
            "https://reaper.ws.sonos.com/smapi",
            True,
        ),
        (
            "http://reaper.ws.sonos.com/smapi",
            "https://reaper.ws.sonos.com/smapi",
            False,
        ),
        ("https://reaper.ws.sonos.com/smapi", "https://example.invalid/smapi", False),
        (
            "https://reaper.ws.sonos.com.evil.invalid/smapi",
            "https://reaper.ws.sonos.com/smapi",
            False,
        ),
        (
            "https://reaper.ws.sonos.com/smapi?x=1",
            "https://reaper.ws.sonos.com/smapi",
            False,
        ),
        (
            "https://reaper.ws.sonos.com/smapi/other",
            "https://reaper.ws.sonos.com/smapi",
            False,
        ),
        (None, "https://reaper.ws.sonos.com/smapi", False),
    ],
)
def test_disabled_service_requires_exact_reaper_pair(uri, secure_uri, disabled):
    assert is_disabled_service(uri, secure_uri) is disabled


def test_retirement_status_does_not_block_service(monkeypatch):
    service = FakeService()
    service.uri = service.secure_uri = "https://reaper.ws.sonos.com/smapi"
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    session = FakeSession()

    client = MusicService(
        "Example", device=FakeDevice(), session=session, account=make_account()
    )
    assert is_disabled_service(client.descriptor.uri, client.descriptor.secure_uri)
    assert session.get_calls == session.post_calls == []


def test_content_item_prefers_track_and_reads_content_type():

    item = _content_item(
        {
            "id": {"objectId": "track:1"},
            "content": {
                "track": {
                    "name": "Song",
                    "contentType": "track",
                    "canEnumerate": False,
                    "canPlay": True,
                    "canResume": False,
                    "isEphemeral": True,
                    "duration": 180,
                    "isFavorite": True,
                    "isExplicit": False,
                    "canSeek": True,
                    "canSkip": False,
                    "releaseDate": "2024-01-01",
                    "mimeType": "audio/mpeg",
                },
                "container": {"name": "Album", "contentType": "album"},
            },
        }
    )
    assert item.item_id == "track:1"
    assert item.title == "Song"
    assert item.item_type == "track"
    assert item.kind == "mediaMetadata"
    assert item.can_play is True
    assert item.can_resume is False
    assert item.is_ephemeral is True
    assert item.duration == 180
    assert item.is_favorite is True
    assert item.is_explicit is False
    assert item.can_seek is True
    assert item.can_skip is False
    assert item.release_date == "2024-01-01"
    assert item.mime_type == "audio/mpeg"

    container = _content_item(
        {
            "id": {"objectId": "album:1"},
            "content": {"container": {"name": "Album", "contentType": "album"}},
        }
    )
    assert container.item_type == "album"
    assert container.kind == "mediaCollection"


@pytest.mark.parametrize(
    "object_id, title, content_type",
    [
        (
            "episode-audio:3f90400c-4c73-1567-93f5-c5eb07405e4f",
            "Home for the Holidays: A Road Trip Radio Mixtape",
            "application/x-mpegURL",
        ),
        (
            "episode-podcast:76a90b1d-70ea-3515-a755-22430135871f",
            "This List Will Make Your Life Better in 2027",
            "audio/mpeg",
        ),
    ],
)
def test_content_track_content_type_can_be_mime_type(object_id, title, content_type):

    raw = {
        "id": {"objectId": object_id},
        "content": {
            "track": {
                "type": "track",
                "contentType": content_type,
                "name": title,
            }
        },
        "browsePolicies": {"canPlay": True},
    }
    item = _content_item(raw)
    assert item.item_id == object_id
    assert item.title == title
    assert item.item_type == "track"
    assert item.mime_type == content_type
    assert item.kind == "mediaMetadata"
    assert item.can_play is True
    assert item.raw == raw


def test_content_track_explicit_mime_and_semantic_type_remain_authoritative():

    item = _content_item(
        {
            "id": {"objectId": "chapter:1"},
            "content": {
                "track": {
                    "type": "chapter",
                    "contentType": "audio/mpeg",
                    "mimeType": "audio/aac",
                }
            },
        }
    )
    assert item.item_type == "chapter"
    assert item.mime_type == "audio/aac"


def test_content_item_reads_browse_policies_and_tags():

    item = _content_item(
        {
            "id": {"objectId": "album:1"},
            "content": {
                "container": {
                    "name": "Album",
                    "type": "album",
                    "tags": ["explicit"],
                }
            },
            "browsePolicies": {
                "canPlay": True,
                "canEnumerate": False,
                "canAddToFavorites": True,
                "isEphemeral": True,
                "isFavorite": False,
            },
        }
    )

    assert item.kind == "mediaCollection"
    assert item.can_play is True
    assert item.can_enumerate is False
    assert item.can_add_to_favorites is True
    assert item.is_ephemeral is True
    assert item.is_favorite is False
    assert item.is_explicit is True


@pytest.mark.parametrize("can_play", [None, True, False])
def test_content_station_wrapper_preserves_unknown_enumeration(can_play):

    # Live Apple and SiriusXM station cards are container-wrapped stream
    # resources; neither supplied canEnumerate. Child browsing both faulted.
    raw = {
        "id": {"objectId": "station:1"},
        "content": {"container": {"name": "Live station", "type": "station"}},
    }
    if can_play is not None:
        raw["browsePolicies"] = {"canPlay": can_play}
    item = _content_item(raw)
    assert item.kind == "mediaCollection"
    assert item.item_type == "station"
    assert item.can_enumerate is None
    assert item.can_play is can_play


def test_content_station_enumeration_policy_and_programs_are_preserved():
    from soco.music_services.models import MusicServiceBrowseItem

    raw = {
        "id": {"objectId": "station:1"},
        "content": {"container": {"name": "Live station", "type": "station"}},
    }
    for policy in (True, False):
        item = _content_item({**raw, "browsePolicies": {"canEnumerate": policy}})
        assert item.can_enumerate is policy
    program = _content_item(
        {
            **raw,
            "content": {"container": {"name": "Program", "type": "trackList.program"}},
        }
    )
    assert program.can_enumerate is None
    legacy = MusicServiceBrowseItem(
        "station:1", "Station", "mediaCollection", "station"
    )
    assert legacy.can_enumerate is None


def test_content_unknown_unnamed_placeholders_do_not_infer_browse_action():

    # Actual provider Replay root placeholder shape, with only the public
    # resource identity and artwork URL. No name or explicit browse policy.
    raw = {
        "displayType": "unknown",
        "id": {"objectId": "unknown:6444321639"},
        "content": {
            "container": {
                "imageUrl": (
                    "https://apps.mzstatic.com/content/static-resources/"
                    "sonos/v2/MainIconMyMusic-legacy.png"
                ),
                "type": "unknown",
            }
        },
    }
    item = _content_item(raw)
    assert item.title == ""
    assert item.item_id == "unknown:6444321639"
    assert item.item_type == "unknown"
    assert item.kind == "mediaCollection"
    assert item.can_enumerate is None
    assert item.can_play is None
    assert item.raw == raw


def test_content_unknown_placeholder_honors_policy_and_named_containers():
    from soco.music_services.models import MusicServiceBrowseItem

    raw = {
        "displayType": "unknown",
        "id": {"objectId": "unknown:1"},
        "content": {"container": {"type": "unknown"}},
    }
    explicit = _content_item({**raw, "browsePolicies": {"canEnumerate": True}})
    assert explicit.can_enumerate is True
    explicit_false = _content_item({**raw, "browsePolicies": {"canEnumerate": False}})
    assert explicit_false.can_enumerate is False
    named = _content_item(
        {
            **raw,
            "content": {"container": {"type": "unknown", "name": "Provider category"}},
        }
    )
    assert named.can_enumerate is None
    new_type = _content_item(
        {
            **raw,
            "content": {"container": {"type": "future-type"}},
        }
    )
    assert new_type.can_enumerate is None
    legacy = MusicServiceBrowseItem(
        "unknown:1", "unknown:1", "mediaCollection", "unknown"
    )
    assert legacy.can_enumerate is None


def testsmapi_item_normalizes_soap_policies_and_metadata():
    from soco.music_services.models import smapi_item

    item = smapi_item(
        {
            "id": "track:1",
            "itemType": "track",
            "title": "Song",
            "canPlay": "true",
            "canEnumerate": "false",
            "canSkip": "true",
            "canAddToFavorites": "true",
            "isExplicit": "false",
            "duration": "180",
            "releaseDate": "2024-01-01",
            "trackMetadata": {
                "artist": "Artist",
                "album": "Album",
                "albumArtist": "Album Artist",
                "artistId": "artist:1",
                "albumId": "album:1",
                "trackNumber": "3",
                "mimeType": "audio/mpeg",
            },
        }
    )

    assert item.can_play is True
    assert item.can_enumerate is False
    assert item.can_skip is True
    assert item.can_add_to_favorites is True
    assert item.is_explicit is False
    assert item.duration == "180"
    assert item.release_date == "2024-01-01"
    assert item.album_artist == "Album Artist"
    assert item.artist_id == "artist:1"
    assert item.album_id == "album:1"
    assert item.track_number == "3"
    assert item.mime_type == "audio/mpeg"


def test_smapi_get_metadata_preserves_provider_quirks_and_artwork():
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    descriptor = FakeService(capabilities=str(1 << 16))
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="America/Los_Angeles",
        session=session,
    )

    page = client.get_metadata()

    assert page.total_matches == 2
    assert page[0].kind == "mediaCollection"
    assert page[0].album_art_uri == "https://img/${width}/${height}"
    assert page[1].kind == "mediaCollection"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}timeZone") == "America/Los_Angeles"


def test_capability_eight_moves_token_to_bearer_header():
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    descriptor = FakeService(capabilities="8")
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    client.get_metadata()

    _url, request = session.post_calls[0]
    assert request["headers"]["Authorization"] == "Bearer token-value"
    envelope = XML.fromstring(request["data"])
    assert not envelope.findall(".//{*}token")
    assert envelope.findtext(".//{*}householdId") == "Sonos_household_abcdef"


def test_metadata_propagates_first_transient_fault():
    fault = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><s:Fault><faultcode>Server</faultcode><faultstring>Temporary</faultstring>
        <detail><SonosError>999</SonosError></detail></s:Fault></s:Body>
    </s:Envelope>
    """
    session = FakeSession(
        post_responses=[FakeResponse(500, fault), FakeResponse(content=SMAPI_METADATA)]
    )
    descriptor = FakeService()
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    with pytest.raises(MusicServiceException, match="Temporary"):
        client.get_metadata()
    assert len(session.post_calls) == 1


def test_expired_token_does_not_refresh_unless_enabled():
    fault = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><s:Fault><faultcode>Client.AuthTokenExpired</faultcode>
        <faultstring>Token Expired</faultstring><detail /></s:Fault></s:Body>
    </s:Envelope>
    """
    session = FakeSession(post_responses=[FakeResponse(500, fault)])
    descriptor = FakeService()
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        allow_credential_refresh=False,
        session=session,
    )

    with pytest.raises(MusicServiceAuthException, match="AuthTokenExpired"):
        client.get_metadata()


@pytest.mark.parametrize("image", ["", "https://img/section.png"])
def test_manifest_root_returns_sections_and_embedded_items(monkeypatch, image):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    page = {
        "views": [
            {
                "id": {"objectId": "library"},
                "displayType": "grid",
                "content": {"container": {"name": "Library", "imageUrl": image}},
                "total": 0,
                "items": [
                    {
                        "id": {"objectId": "album:1"},
                        "content": {
                            "container": {
                                "name": "Album",
                                "type": "album",
                                "canEnumerate": True,
                                "imageUrl": "https://img/${width}/${height}/${ratio}",
                            }
                        },
                    }
                ],
            }
        ]
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(json_value=page),
        ],
        post_responses=[FakeResponse(content=SMAPI_METADATA)],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)

    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    root = music_browser.get_metadata()
    library = root[0]
    subpage = music_browser.get_metadata(library)

    assert music_browser.root_transport == "content"
    assert root.transport == "content"
    assert root.provider_count is None
    assert len(root) == 1
    assert root[0].item_id == "library"
    assert root[0].items[0].item_id == "album:1"
    preview = root[0].items[0]
    assert root[0].total == 0
    assert library.album_art_uri == image
    assert preview.album_art_uri == "https://img/${width}/${height}/${ratio}"
    assert subpage.transport == "smapi"
    assert subpage[0].album_art_uri == "https://img/${width}/${height}"
    assert subpage[0].item_id == "library"
    assert len(subpage) == 2
    _soap_url, soap_request = session.post_calls[0]
    envelope = XML.fromstring(soap_request["data"])
    assert envelope.findtext(".//{*}id") == "library"
    _url, request = session.get_calls[1]
    assert request["headers"]["X-Sonos-Device-Id"] == "Sonos_household_abcdef"
    assert request["headers"]["Authorization"] == "Bearer token-value"


def test_content_child_switches_to_smapi_with_account_scoped_household(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    session = FakeSession(
        get_responses=[FakeResponse(json_value=manifest)],
        post_responses=[FakeResponse(content=SMAPI_METADATA)],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    content_item = MusicServiceBrowseItem(
        "library:albums", "Albums", "mediaCollection", source_transport="content"
    )

    child = music_browser.get_metadata(content_item)

    assert child.transport == "smapi"
    assert child[0].source_transport == "smapi"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}householdId") == ("Sonos_household_abcdef")


def test_manifest_without_browse_endpoint_falls_back_to_smapi(monkeypatch):
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value={"schemaVersion": "1.0", "endpoints": []})
        ],
        post_responses=[FakeResponse(content=SMAPI_METADATA)],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.get_metadata()

    assert music_browser.root_transport == "smapi"
    assert result.transport == "smapi"
    assert len(session.post_calls) == 1


def test_search_uses_existing_music_service_category_map(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SEARCH_RESPONSE)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.search("tracks", "hello")

    assert result[0].item_id == "track:1"
    assert result[0].artist == "Artist"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}id") == "search:track"
    assert envelope.findtext(".//{*}term") == "hello"
    # Search runs under the account's OAuth device identity, not the bare
    # household ID: Apple rejects SMAPI calls under the plain household
    # identity with InvalidTokenException.
    assert envelope.findtext(".//{*}householdId") == ("Sonos_household_abcdef")


def test_search_combines_all_variants_and_labels_items(monkeypatch):
    catalog_response = SEARCH_RESPONSE.replace(b"track:1", b"track:1")
    library_response = SEARCH_RESPONSE.replace(b"track:1", b"track:9")
    session = FakeSession(
        post_responses=[
            FakeResponse(content=catalog_response),
            FakeResponse(content=library_response),
        ]
    )
    service = FakeService(
        search_variants={
            "tracks": [
                ("SearchTitle", "search:track"),
                ("LibrarySearchTitle", "librarytrack"),
            ]
        }
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="Unknown search ID"):
        music_browser.search("tracks", "hello", mapped_id="invalid")
    assert not session.post_calls
    result = music_browser.search("tracks", "hello")

    assert [item.item_id for item in result] == ["track:1", "track:9"]
    assert result.total_matches == 2
    assert result[0].variant == "SearchTitle"
    assert result[1].variant == "LibrarySearchTitle"
    # Both variant searches run under the account-scoped identity
    assert len(session.post_calls) == 2
    for _url, request in session.post_calls:
        envelope = XML.fromstring(request["data"])
        assert envelope.findtext(".//{*}householdId") == ("Sonos_household_abcdef")
    _url, first = session.post_calls[0]
    _url, second = session.post_calls[1]
    first_envelope = XML.fromstring(first["data"])
    second_envelope = XML.fromstring(second["data"])
    assert first_envelope.findtext(".//{*}id") == "search:track"
    assert second_envelope.findtext(".//{*}id") == "librarytrack"


def test_search_single_variant_only(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SEARCH_RESPONSE)])
    service = FakeService(
        search_variants={
            "tracks": [
                ("SearchTitle", "search:track"),
                ("LibrarySearchTitle", "librarytrack"),
            ]
        }
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.search("tracks", "hello", variant="LibrarySearchTitle")

    assert result[0].item_id == "track:1"
    assert result[0].variant == "LibrarySearchTitle"
    assert len(session.post_calls) == 1
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}id") == "librarytrack"


def test_search_unknown_variant_raises(monkeypatch):
    session = FakeSession()
    service = FakeService(search_variants={"tracks": [("SearchTitle", "search:track")]})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="Unknown search variant"):
        music_browser.search("tracks", "hello", variant="nope")


def test_anonymous_browse_with_bare_udn_omits_household_id(monkeypatch):
    # Anonymous services (eg myTuner Radio) have a bare ``SA_RINCON…_`` UDN
    # with no account UID; scoping must not crash on it.
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    service = FakeService(auth_type="Anonymous")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    account = ConfiguredMusicServiceAccount(204, 0, "SA_RINCON68615_")
    music_browser = MusicService(
        "Example", account=account, device=FakeDevice(), session=session
    )

    result = music_browser.get_metadata()
    assert result.transport == "smapi"
    assert len(result) == 2
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    # No account-scoped householdId may be derived from a bare UDN.
    assert not envelope.findall(".//{*}householdId")


def test_anonymous_search_omits_household_id(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SEARCH_RESPONSE)])
    service = FakeService(auth_type="Anonymous")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example",
        device=FakeDevice(),
        session=session,
        credential_provider=lambda **_kwargs: [],
    )

    result = music_browser.search("tracks", "hello")

    assert result[0].item_id == "track:1"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    # Anonymous services carry no token, so no account-scoped householdId is
    # sent; the search runs through the shared plain client.
    assert not envelope.findall(".//{*}householdId")


@pytest.mark.parametrize(
    "item_id, display, total, preview",
    [
        ("list", "WORDCLOUD", 1, True),
        ("other", "WORDCLOUD", 1, False),
        ("list", "playlistItem", 1, False),
        ("list", "WORDCLOUD", 2, False),
    ],
)
def test_recursive_playlist_preview(monkeypatch, item_id, display, total, preview):
    response = f"""
    <Envelope><Body><getMetadataResponse><getMetadataResult>
      <index>0</index><count>1</count><total>{total}</total>
      <mediaCollection>
        <id>{item_id}</id><itemType>playlist</itemType>
        <displayType>{display}</displayType><title>Featured</title>
        <canPlay>true</canPlay>
      </mediaCollection>
    </getMetadataResult></getMetadataResponse></Body></Envelope>"""
    session = FakeSession(post_responses=[FakeResponse(content=response.encode())])
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: FakeService())
    client = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = client.get_metadata("list", recursive=True)

    assert result.is_preview_only is preview
    assert result[0].can_play is True


def test_playlist_and_standalone_track_permissions_are_independent(monkeypatch):
    listing = b"""<Envelope><Body><getMetadataResponse><getMetadataResult>
      <index>0</index><count>1</count><total>1</total>
      <mediaMetadata>
        <id>track:1</id><itemType>track</itemType><title>Result</title>
        <trackMetadata><canPlay>true</canPlay></trackMetadata>
      </mediaMetadata>
    </getMetadataResult></getMetadataResponse></Body></Envelope>"""
    standalone = MEDIA_METADATA.replace(
        b"<trackMetadata>", b"<trackMetadata><canPlay>false</canPlay>"
    )
    session = FakeSession(
        post_responses=[FakeResponse(content=listing), FakeResponse(content=standalone)]
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: FakeService())
    client = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    track = client.get_metadata("playlist")[0]
    single = client.get_media_metadata(track)

    assert track.item_id == single.item_id
    assert track.can_play is True
    assert single.can_play is False


def test_get_media_metadata_is_read_only(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=MEDIA_METADATA)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    metadata = music_browser.get_media_metadata("track:1")

    assert metadata.item_id == "track:1"
    assert metadata.album_art_uri == "https://img/cover.jpg"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findall(".//{*}getMediaMetadata")
    assert not envelope.findall(".//{*}AddAccountX")
    assert not envelope.findall(".//{*}AddOAuthAccountX")
    # SMAPI providers reject the plain household identity (InvalidToken);
    # get_media_metadata must use the account-scoped device identity.
    household = envelope.findall(".//{*}householdId")
    assert household and household[0].text == "Sonos_household_abcdef"


@pytest.mark.parametrize(
    "item_type, mime, scheme",
    [
        ("stream", "audio/mpeg", "x-sonosapi-stream:"),
        ("track", "audio/x-spotify", "x-sonos-spotify:"),
        ("track", "audio/mpeg", "x-sonos-http:"),
    ],
)
def test_uri_uses_metadata_for_opaque_ids(monkeypatch, item_type, mime, scheme):
    service = FakeService(service_id="204")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=FakeSession()
    )

    reply = f"""<getMediaMetadataResult><id>1234567890</id>
    <itemType>{item_type}</itemType><mimeType>{mime}</mimeType>
    </getMediaMetadataResult>"""
    music_browser.session.post_responses.append(FakeResponse(content=reply.encode()))
    uri = music_browser.get_media_metadata("1234567890").to_didl().get_uri()
    assert uri.startswith(scheme + "1234567890")
    assert "sid=204" in uri and uri.endswith("&sn=3")


def test_get_extended_metadata_parses_related_items_and_text(monkeypatch):
    extended = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body>
        <getExtendedMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
          <getExtendedMetadataResult>
            <index>0</index><count>1</count><total>1</total>
            <mediaCollection>
              <id>related:1</id><itemType>container</itemType><title>Related</title>
              <mediaMetadata>
                <id>track:2</id><itemType>track</itemType><title>Another Track</title>
                <trackMetadata><artist>Artist</artist></trackMetadata>
              </mediaMetadata>
            </mediaCollection>
            <relatedText>
              <type>ARTIST_BIO</type>
              <text>Some biography text</text>
            </relatedText>
            <relatedPlay>
              <id>radio:ra.1</id><itemType>program</itemType>
              <title>Artist Radio</title><canPlay>true</canPlay>
            </relatedPlay>
          </getExtendedMetadataResult>
        </getExtendedMetadataResponse>
      </s:Body>
    </s:Envelope>
    """
    session = FakeSession(post_responses=[FakeResponse(content=extended)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_extended_metadata("track:1")

    assert [item.title for item in data["items"]] == ["Another Track", "Artist Radio"]
    assert data["items"][0].item_id == "track:2"
    assert data["items"][1].item_id == "radio:ra.1"
    assert data["items"][1].kind == "mediaMetadata"
    assert data["text"] == [{"type": "ARTIST_BIO", "text": "Some biography text"}]
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findall(".//{*}getExtendedMetadata")
    assert envelope.findtext(".//{*}id") == "track:1"


def test_get_last_update_returns_change_timestamps(monkeypatch):
    last_update = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body>
        <getLastUpdateResponse xmlns="http://www.sonos.com/Services/1.1">
          <getLastUpdateResult>
            <catalog>2024-01-01T00:00:00</catalog>
            <favorites>2024-01-02T00:00:00</favorites>
          </getLastUpdateResult>
        </getLastUpdateResponse>
      </s:Body>
    </s:Envelope>
    """
    session = FakeSession(post_responses=[FakeResponse(content=last_update)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_last_update()

    assert data == {
        "catalog": "2024-01-01T00:00:00",
        "favorites": "2024-01-02T00:00:00",
    }
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findall(".//{*}getLastUpdate")


def test_available_search_variants_delegates_to_legacy(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=FakeSession()
    )

    assert music_browser.available_search_variants == {"tracks": ["default"]}


def test_device_link_without_token_uses_get_session_id():
    session_response = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body>
        <getSessionIdResponse xmlns="http://www.sonos.com/Services/1.1">
          <getSessionIdResult>session-123</getSessionIdResult>
        </getSessionIdResponse>
      </s:Body>
    </s:Envelope>
    """
    account = ConfiguredMusicServiceAccount(
        204,
        3,
        "SA_RINCON52231_X_#Svc204-00abcdef-Token",
        username="user",
        password="password",
    )
    session = FakeSession(
        post_responses=[
            FakeResponse(content=session_response),
            FakeResponse(content=SMAPI_METADATA),
        ]
    )
    descriptor = FakeService(auth_type="DeviceLink")
    client = MusicService(
        descriptor,
        account=account,
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    client.get_metadata()

    first = XML.fromstring(session.post_calls[0][1]["data"])
    second = XML.fromstring(session.post_calls[1][1]["data"])
    assert first.findall(".//{*}getSessionId")
    assert second.findtext(".//{*}sessionId") == "session-123"


def test_browser_reuses_scoped_device_link_session(monkeypatch):
    session_response = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body>
        <getSessionIdResponse xmlns="http://www.sonos.com/Services/1.1">
          <getSessionIdResult>session-123</getSessionIdResult>
        </getSessionIdResponse>
      </s:Body>
    </s:Envelope>
    """
    service = FakeService(auth_type="DeviceLink")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    account = ConfiguredMusicServiceAccount(
        204,
        3,
        "SA_RINCON52231_X_#Svc204-00abcdef-Token",
        username="user",
        password="password",
    )
    session = FakeSession(
        post_responses=[
            FakeResponse(content=session_response),
            FakeResponse(content=SMAPI_METADATA),
            FakeResponse(content=SMAPI_METADATA),
            FakeResponse(content=MEDIA_METADATA),
        ]
    )
    music_browser = MusicService(
        "Example", account=account, device=FakeDevice(), session=session
    )

    assert music_browser.get_metadata("library")
    assert music_browser.get_metadata("library")
    assert music_browser.get_media_metadata("track:1").item_id == "track:1"

    calls = [XML.fromstring(request["data"]) for _, request in session.post_calls]
    assert len(calls) == 4
    assert calls[0].findall(".//{*}getSessionId")
    assert all(call.findtext(".//{*}sessionId") == "session-123" for call in calls[1:])


def test_session_id_invalid_fault_triggers_device_link_retry():
    session = FakeSession(
        post_responses=[
            FakeResponse(content=b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body><s:Fault><faultcode>Client.SessionIdInvalid</faultcode>
  <faultstring>Session ID is invalid</faultstring></s:Fault></s:Body>
</s:Envelope>
"""),
            FakeResponse(content=SMAPI_METADATA),
        ]
    )
    descriptor = FakeService(auth_type="DeviceLink")
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    result = client.get_metadata()

    assert result
    assert len(session.post_calls) == 2


def test_device_cert_headers_and_credentials():
    account = ConfiguredMusicServiceAccount(
        204,
        3,
        "SA_RINCON52231_X_#Svc204-00abcdef-Token",
        token="token-value",
        key="key-value",
        device_cert="device-cert",
        ms_sig="ms-signature",
    )
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    descriptor = FakeService(capabilities=str(1 << 17 | 1 << 18))
    client = MusicService(
        descriptor,
        account=account,
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    client.get_metadata()

    _url, request = session.post_calls[0]
    assert request["headers"]["X-Sonos-DeviceCert"] == "device-cert"
    assert request["headers"]["X-Sonos-MS-Sig"] == "ms-signature"
    assert request["headers"]["Connection"] == "close"
    assert request["headers"]["Accept-Encoding"] == "gzip"
    assert request["headers"]["SOAPACTION"].startswith(
        '"http://www.sonos.com/Services/1.1#'
    )
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}deviceCert") == "device-cert"
    assert envelope.findtext(".//{*}zonePlayerId") == FakeDevice.uid


def test_get_session_id_omits_zone_player_id():
    session_response = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body>
        <getSessionIdResponse xmlns="http://www.sonos.com/Services/1.1">
          <getSessionIdResult>session-123</getSessionIdResult>
        </getSessionIdResponse>
      </s:Body>
    </s:Envelope>
    """
    account = ConfiguredMusicServiceAccount(
        204,
        3,
        "SA_RINCON52231_X_#Svc204-00abcdef-Token",
        username="user",
        password="password",
    )
    session = FakeSession(post_responses=[FakeResponse(content=session_response)])
    descriptor = FakeService(auth_type="DeviceLink", capabilities=str(1 << 18))
    client = MusicService(
        descriptor,
        account=account,
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    session.post_responses.append(FakeResponse(content=SMAPI_METADATA))
    client.get_metadata()

    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findall(".//{*}deviceId")
    assert not envelope.findall(".//{*}zonePlayerId")
    assert request["timeout"] == 40


def test_user_id_password_credentials_stay_in_soap():
    account = ConfiguredMusicServiceAccount(
        204,
        3,
        "SA_RINCON52231_X_#Svc204-00abcdef-Token",
        username="user",
        password="password",
    )
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    descriptor = FakeService(auth_type="UserIdPassword")
    client = MusicService(
        descriptor,
        account=account,
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    client.get_metadata()

    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}username") == "user"
    assert envelope.findtext(".//{*}password") == "password"
    assert "Authorization" not in request["headers"]


def test_embedded_refresh_credentials_are_accepted_only_when_enabled():
    refresh_fault = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><s:Fault>
        <faultcode>Client.TokenRefreshRequired</faultcode>
        <faultstring>Token Expired</faultstring>
        <detail>
          <RefreshAuthTokenResult xmlns="http://www.sonos.com/Services/1.1">
            <authToken>replacement-token</authToken>
            <privateKey>replacement-key</privateKey>
          </RefreshAuthTokenResult>
        </detail>
      </s:Fault></s:Body>
    </s:Envelope>
    """
    account = make_account()
    session = FakeSession(
        post_responses=[
            FakeResponse(500, refresh_fault),
            FakeResponse(content=SMAPI_METADATA),
        ]
    )
    descriptor = FakeService()
    client = MusicService(
        descriptor,
        account=account,
        device=FakeDevice(),
        time_zone="UTC",
        allow_credential_refresh=True,
        session=session,
    )

    client.get_metadata()

    assert account.token == "replacement-token"
    assert account.key == "replacement-key"
    assert len(session.post_calls) == 2


def test_malformed_sonos_radio_xsi_prefix_is_repaired():
    malformed = SMAPI_METADATA.replace(
        b"<index>0</index>", b'<index xsi:nil="true">0</index>'
    )
    session = FakeSession(post_responses=[FakeResponse(content=malformed)])
    descriptor = FakeService()
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    assert client.get_metadata().number_returned == 2


def test_plain_text_unauthorized_is_an_auth_fault_not_malformed_xml():
    # Sonos Radio answers with the literal text ``Unauthorized`` (HTTP 200)
    # when the token it is given is unusable.
    session = FakeSession(post_responses=[FakeResponse(content=b"Unauthorized")])
    # Refresh is on by default now; this test is about error classification,
    # so opt out to keep it focused on the plain-text fault surfacing.
    descriptor = FakeService()
    client = MusicService(
        descriptor,
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        allow_credential_refresh=False,
        session=session,
    )

    with pytest.raises(MusicServiceAuthException, match="Unauthorized"):
        client.get_metadata()


def test_multiple_configured_accounts_require_explicit_selection(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    first = make_account()
    second = make_account()
    second.serial_number = 4
    with pytest.raises(MusicServiceAuthException, match="Multiple Example accounts"):
        MusicService(
            "Example",
            device=FakeDevice(),
            session=FakeSession(),
            credential_provider=lambda **_kwargs: [first, second],
        )


def test_anonymous_service_uses_household_account_when_added(monkeypatch):
    # Anonymous services can be added to a household, which gives them a real
    # account (serial number + UDN) that playback URIs need.
    service = FakeService(auth_type="Anonymous")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    account = make_account()
    music_browser = MusicService(
        "Example",
        device=FakeDevice(),
        session=FakeSession(),
        credential_provider=lambda **_kwargs: [account],
    )

    assert music_browser.account is account


def test_anonymous_service_without_account_uses_synthetic(monkeypatch):
    service = FakeService(auth_type="Anonymous")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example",
        device=FakeDevice(),
        session=FakeSession(),
        credential_provider=lambda **_kwargs: [],
    )

    assert music_browser.account.serial_number == 0
    assert music_browser.account.token == ""


def test_content_http_401_does_not_refresh_when_disabled(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    session = FakeSession(
        get_responses=[FakeResponse(json_value=manifest), FakeResponse(status_code=401)]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example",
        account=make_account(),
        device=FakeDevice(),
        session=session,
        allow_credential_refresh=False,
    )

    with pytest.raises(MusicServiceAuthException, match="HTTP 401"):
        music_browser.get_metadata()

    assert len(session.get_calls) == 2


def test_content_http_401_refreshes_by_default(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    refresh_response = b"""\
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body>
        <refreshAuthTokenResponse xmlns="http://www.sonos.com/Services/1.1">
          <refreshAuthTokenResult>
            <authToken>new-token</authToken><privateKey>new-key</privateKey>
            <userInfo><accountTier>paidPremium</accountTier></userInfo>
          </refreshAuthTokenResult>
        </refreshAuthTokenResponse>
      </s:Body>
    </s:Envelope>
    """
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(status_code=401),
            FakeResponse(json_value={"views": []}),
        ],
        post_responses=[FakeResponse(content=refresh_response)],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    account = make_account()
    music_browser = MusicService(
        "Example", account=account, device=FakeDevice(), session=session
    )

    root = music_browser.get_metadata()

    assert root.transport == "content"
    assert account.token == "new-token"
    assert account.key == "new-key"
    assert account.tier.label == "paidPremium"
    # manifest + 401 + retried page
    assert len(session.get_calls) == 3
    assert len(session.post_calls) == 1
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findall(".//{*}refreshAuthToken")
    assert envelope.findtext(".//{*}householdId") == FakeDevice.household_id
    session.post_responses.append(FakeResponse(content=SMAPI_METADATA))
    music_browser.get_metadata("library")
    after = XML.fromstring(session.post_calls[-1][1]["data"])
    assert after.findtext(".//{*}householdId") == "Sonos_household_abcdef"
    assert after.findtext(".//{*}token") == "new-token"


def test_content_refresh_fault_raises_public_exception(monkeypatch):
    """A failed refreshAuthToken must surface as a public exception.

    A transient provider error (e.g. HTTP 504) during credential refresh
    raises the private _BrowseSoapFault internally; it must be translated to
    MusicServiceException so callers and tools only see public exceptions.
    """
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(status_code=401),
        ],
        post_responses=[FakeResponse(status_code=504, content=b"gateway timeout")],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="504"):
        music_browser.get_metadata()


def test_credential_refresh_is_enabled_by_default(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=FakeSession()
    )

    assert music_browser.allow_credential_refresh is True


PMAP_XML = b"""\
<Presentation>
    <BrowseOptions PageSize="100"/>
    <PresentationMap type="ArtWorkSizeMap">
        <Match><imageSizeMap>
            <sizeEntry size="40" substitution="40x40"/>
            <sizeEntry size="200" substitution="200x200"/>
        </imageSizeMap></Match>
    </PresentationMap>
    <PresentationMap type="BrowseIconSizeMap">
        <Match><browseIconSizeMap>
            <sizeEntry size="40" substitution="-40.png"/>
            <sizeEntry size="0" substitution="-legacy.png"/>
        </browseIconSizeMap></Match>
    </PresentationMap>
    <PresentationMap type="DisplayType">
        <RootNodeDisplayType><DisplayMode>BRAND</DisplayMode></RootNodeDisplayType>
        <DisplayType id="AlbumView">
            <Lines>
                <Line token="title"/>
                <Line token="artist"/>
                <Line token="summary"/>
            </Lines>
        </DisplayType>
        <DisplayType id="GridView"><DisplayMode>GRID</DisplayMode></DisplayType>
        <DisplayType id="TitleWithArtist">
            <Lines><Line token="title"/><Line stringId="Artist_And_Album"/></Lines>
            <ItemThumbnails source="albumArtUri"/>
        </DisplayType>
    </PresentationMap>
    <PresentationMap type="InfoView">
        <Match><MenuItemOverrides>
            <MenuItem StringId="StartStation" MenuItem="RelatedPlay"
                      PromptStringId="StartStation_PROMPT"
                      OnFailureStringId="StartStation_FAIL"
                      OnSkipLimitReachedStringId="StartStation_LIMIT"/>
        </MenuItemOverrides></Match>
    </PresentationMap>
    <PresentationMap type="Search">
        <Match>
            <SearchCategories stringId="SearchTitle">
                <Category id="artists" mappedId="artist"/>
                <Category id="tracks" mappedId="song"/>
                <CustomCategory stringId="radioShows" mappedId="radioshow"/>
            </SearchCategories>
            <SearchCategories stringId="LibrarySearchTitle">
                <Category id="artists" mappedId="libraryartist"/>
            </SearchCategories>
        </Match>
    </PresentationMap>
    <PresentationMap type="StreamQualityBadgeDictionary">
        <StreamQualityBadgeDictionary>
            <QualityBadgeMap id="16bit" text="Lossless"/>
        </StreamQualityBadgeDictionary>
    </PresentationMap>
    <PresentationMap type="NowPlayingRatings">
        <Match propname="vote" value="0">
            <Ratings>
                <Rating AutoSkip="NEVER" Id="1" StringId="VoteUp"
                        OnSuccessStringId="VoteUpSuccess">
                    <Icon Controller="acr" Uri="https://img/star-acr.png"/>
                    <Icon Controller="universal" Uri="https://img/star.svg"/>
                </Rating>
            </Ratings>
        </Match>
    </PresentationMap>
    <PresentationMap type="QuickSkips">
        <QuickSkip type="episode.podcast" forwardSeconds="45" backwardSeconds="10"/>
    </PresentationMap>
</Presentation>
"""


STRINGS_XML = b"""\
<?xml version="1.0" encoding="UTF-8"?>
<stringtables xmlns="http://sonos.com/sonosapi">
  <stringtable rev="1" xml:lang="en-US">
    <string stringId="StartStation">Start Station</string>
    <string stringId="StartStation_PROMPT">Start a station?</string>
    <string stringId="StartStation_SUCCESS">Station started</string>
    <string stringId="StartStation_FAILURE">Could not start</string>
    <string stringId="StartStation_DURING">Starting...</string>
    <string stringId="Artist_And_Album">{artist} - {album}</string>
  </stringtable>
  <stringtable rev="1" xml:lang="de-DE">
    <string stringId="StartStation">Sender starten</string>
    <string stringId="Artist_And_Album">{artist} - {album}</string>
  </stringtable>
</stringtables>
"""


def test_get_strings_parses_all_languages_and_caches(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "strings": {"uri": "https://content.invalid/strings.xml", "version": 484},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    strings = music_browser.get_strings()

    assert isinstance(strings, StringTables)
    assert strings.uri == "https://content.invalid/strings.xml"
    assert strings.version == 484
    assert strings.languages == ("en-US", "de-DE")
    assert strings.localized("en-US")["StartStation"] == "Start Station"
    assert strings.localized("de-DE")["StartStation"] == "Sender starten"
    assert strings.resolve("StartStation", "de-DE") == "Sender starten"
    assert strings.resolve("StartStation_FAILURE", "de-DE") == "StartStation_FAILURE"
    assert strings.resolve("missing", "en-US", default="?") == "?"
    assert strings.localized("fr-FR") == strings.localized("en-US")
    assert strings.localized("de-AT") == strings.localized("de-DE")
    # Cached: the second call performs no additional fetch.
    assert music_browser.get_strings() is strings
    assert len(session.get_calls) == 2


def test_get_strings_none_without_strings_uri(monkeypatch):
    session = FakeSession()
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_strings() is None
    assert music_browser.localized_strings() == {}
    assert len(session.get_calls) == 0


def test_get_strings_prefers_descriptor_uri(monkeypatch):
    session = FakeSession(get_responses=[FakeResponse(content=STRINGS_XML)])
    service = FakeService(strings_uri="https://content.invalid/strings.xml")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.strings_uri == "https://content.invalid/strings.xml"
    assert music_browser.get_strings() is not None
    assert len(session.get_calls) == 1


def test_presentation_map_resolves_string_ids(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {
            "uri": "https://content.invalid/pmap.xml",
            "version": 484,
        },
        "strings": {"uri": "https://content.invalid/strings.xml", "version": 484},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=PMAP_XML),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    pmap = music_browser.get_presentation_map()
    resolved = pmap.resolve_strings(music_browser.get_strings(), "en-US")

    # Each string-id attribute resolves into its own field: the entry
    # carries both a plain label and a prompt, so both are preserved.
    override = resolved["menu_item_overrides"][0]
    assert override["text"] == "Start Station"
    assert override["raw_StringId"] == "StartStation"
    assert override["prompt_text"] == "Start a station?"
    assert override["raw_PromptStringId"] == "StartStation_PROMPT"
    assert override["on_failure_text"] == "StartStation_FAIL"
    assert override["on_skip_limit_reached_text"] == "StartStation_LIMIT"
    # Display-type lines with string ids resolve; token lines are untouched.
    title_with_artist = resolved["display_types"]["TitleWithArtist"]["lines"]
    assert title_with_artist == [
        {"token": "title"},
        {
            "string_id": "Artist_And_Album",
            "text": "{artist} - {album}",
            "raw_id": "Artist_And_Album",
        },
    ]
    # Ratings carry both their label and success text (VoteUp/VoteUpSuccess
    # are not in the strings fixture, so each resolves to its own id).
    rating = resolved["now_playing_ratings"][0]["rating"]
    assert rating["text"] == "VoteUp"
    assert rating["raw_string_id"] == "VoteUp"
    assert rating["success_text"] == "VoteUpSuccess"
    assert rating["raw_on_success_string_id"] == "VoteUpSuccess"


def test_string_tables_preserve_locale_and_template():
    tables = StringTables(
        tables={
            "zh-CN": {"Greeting": "你好"},
            "en-US": {"Greeting": "Hello {name}", "Pair": "{artist} - {album}"},
        }
    )

    assert tables.localized("en-GB", fallback=False) == {}
    assert tables.localized("en-GB") == tables.localized("en-US")
    assert tables.localized("en-US")["Greeting"] == "Hello {name}"


def test_presentation_map_layout_for_item_resolves_lines_and_templates():
    pmap = parse_presentation_map(PMAP_XML)
    strings = parse_string_tables(STRINGS_XML)
    item = MusicServiceBrowseItem(
        "track:1",
        "So What",
        "mediaMetadata",
        artist="Miles Davis",
        album="Kind of Blue",
        display_type="TitleWithArtist",
    )

    layout = pmap.layout_for(item, strings, "en-US")

    assert layout["id"] == "TitleWithArtist"
    assert layout["display_mode"] == ""
    assert layout["item_thumbnails"] == "albumArtUri"
    assert layout["lines"][0] == {"token": "title", "value": "So What"}
    assert layout["lines"][1]["text"] == "Miles Davis - Kind of Blue"
    assert layout["lines"][1]["raw_id"] == "Artist_And_Album"


def test_presentation_map_search_categories_resolved_labels():
    pmap = parse_presentation_map(PMAP_XML)
    strings = StringTables(
        tables={
            "en-US": {
                "SearchTitle": "Apple Music",
                "LibrarySearchTitle": "My Library",
                "radioShows": "Radio Shows",
            }
        }
    )

    variants = pmap.search_categories_resolved(strings, "en-US")

    assert variants[0]["label"] == "Apple Music"
    assert variants[0]["categories"][0]["label"] is None
    assert variants[0]["categories"][2]["label"] == "Radio Shows"
    assert variants[1]["label"] == "My Library"


def test_attach_presentation_sets_item_and_result_layouts(monkeypatch):
    session = FakeSession(
        get_responses=[
            FakeResponse(content=PMAP_XML),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(
        presentation_map_uri="https://content.invalid/pmap.xml",
        strings_uri="https://content.invalid/strings.xml",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    item = MusicServiceBrowseItem(
        "track:1",
        "So What",
        "mediaMetadata",
        artist="Miles Davis",
        album="Kind of Blue",
        display_type="TitleWithArtist",
    )
    result = browser.MusicServiceBrowseResult([item], display_type="GridView")

    music_browser.attach_presentation(result)

    assert item.layout["lines"][1]["text"] == "Miles Davis - Kind of Blue"
    assert result.layout["display_mode"] == "GRID"
    assert result.presentation["page_size"] == 100
    assert (
        result.presentation["display_types"]["TitleWithArtist"]["lines"][1]["text"]
        == "{artist} - {album}"
    )


def test_attach_presentation_reports_strings_failure_and_recovers(monkeypatch):
    session = FakeSession(
        get_responses=[
            FakeResponse(content=PMAP_XML),
            FakeResponse(status_code=503),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(
        presentation_map_uri="https://content.invalid/pmap.xml",
        strings_uri="https://content.invalid/strings.xml",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    item = MusicServiceBrowseItem(
        "track:1", "So What", "mediaMetadata", display_type="TitleWithArtist"
    )
    result = browser.MusicServiceBrowseResult([item], display_type="GridView")

    music_browser.attach_presentation(result)
    assert result == [item]
    assert result.layout["display_mode"] == "GRID"
    assert result.presentation["page_size"] == 100
    assert "strings request failed" in result.presentation_error

    music_browser.attach_presentation(result)
    assert not result.presentation_error


def test_attach_presentation_without_advertised_strings_is_not_an_error(monkeypatch):
    session = FakeSession(get_responses=[FakeResponse(content=PMAP_XML)])
    service = FakeService(presentation_map_uri="https://content.invalid/pmap.xml")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    result = browser.MusicServiceBrowseResult([], display_type="GridView")
    music_browser.attach_presentation(result)
    assert result.layout["display_mode"] == "GRID"
    assert not result.presentation_error


def test_local_time_zone_uses_signed_offset():
    from soco.music_services.credentials import _local_time_zone

    assert re.fullmatch(r"[+-]\d{2}:\d{2}", _local_time_zone())


def test_attach_presentation_uses_root_node_for_modern_root(monkeypatch):
    session = FakeSession(
        get_responses=[
            FakeResponse(content=PMAP_XML),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(
        presentation_map_uri="https://content.invalid/pmap.xml",
        strings_uri="https://content.invalid/strings.xml",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    result = browser.MusicServiceBrowseResult(
        [],
        requested_id="root",
        transport="content",
        raw={"displayType": "displayRootBrowse", "views": []},
    )

    music_browser.attach_presentation(result)

    assert result.layout["id"] == "__root__"
    assert result.layout["display_mode"] == "BRAND"


def test_absent_presentation_uses_default_page_size(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=FakeSession()
    )
    assert music_browser.page_size == 100
    assert music_browser.get_presentation_data() is None
    assert music_browser.layout_for("grid") == {}


def test_get_presentation_data_returns_resolved_map(monkeypatch):
    session = FakeSession(
        get_responses=[
            FakeResponse(content=PMAP_XML),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(
        presentation_map_uri="https://content.invalid/pmap.xml",
        strings_uri="https://content.invalid/strings.xml",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_presentation_data()

    assert data["page_size"] == 100
    assert data["display_types"]["TitleWithArtist"]["lines"][1]["text"] == (
        "{artist} - {album}"
    )
    assert data["search_categories"][0]["id"] == "SearchTitle"
    assert music_browser.page_size == 100


def test_get_manifest_returns_parsed_json_and_caches(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {
            "uri": "https://content.invalid/pmap.xml",
            "version": 484,
        },
    }
    session = FakeSession(get_responses=[FakeResponse(json_value=manifest)])
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_manifest() == manifest
    assert music_browser.get_manifest() == manifest
    assert music_browser.root_transport == "content"
    # The manifest is fetched once on demand and cached afterwards.
    assert len(session.get_calls) == 1


def test_get_manifest_empty_without_manifest_uri(monkeypatch):
    session = FakeSession()
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_manifest() == {}
    assert music_browser.get_manifest() == {}
    assert len(session.get_calls) == 0


def test_get_presentation_map_parses_all_blocks(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {
            "uri": "https://content.invalid/pmap.xml",
            "version": 484,
        },
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=PMAP_XML),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    pmap = music_browser.get_presentation_map()

    assert isinstance(pmap, PresentationMap)
    assert pmap.uri == "https://content.invalid/pmap.xml"
    assert pmap.version == 484
    assert pmap.page_size == 100
    assert pmap.artwork_size_map == {40: "40x40", 200: "200x200"}
    assert pmap.browse_icon_size_map == {40: "-40.png", 0: "-legacy.png"}
    assert pmap.display_types["__root__"] == {"display_mode": "BRAND"}
    assert pmap.display_types["GridView"] == {"display_mode": "GRID"}
    assert pmap.display_types["AlbumView"]["lines"] == [
        {"token": "title"},
        {"token": "artist"},
        {"token": "summary"},
    ]
    assert pmap.display_types["TitleWithArtist"]["lines"] == [
        {"token": "title"},
        {"string_id": "Artist_And_Album"},
    ]
    assert pmap.display_types["TitleWithArtist"]["item_thumbnails"] == "albumArtUri"
    assert pmap.search_categories == {
        "SearchTitle": [
            {"id": "artists", "mapped_id": "artist", "custom": False},
            {"id": "tracks", "mapped_id": "song", "custom": False},
            {"id": "radioShows", "mapped_id": "radioshow", "custom": True},
        ],
        "LibrarySearchTitle": [
            {"id": "artists", "mapped_id": "libraryartist", "custom": False}
        ],
    }
    assert pmap.search_variants() == {
        "artists": [
            ("SearchTitle", "artist"),
            ("LibrarySearchTitle", "libraryartist"),
        ],
        "tracks": [("SearchTitle", "song")],
        "radioShows": [("SearchTitle", "radioshow")],
    }
    assert pmap.menu_item_overrides == [
        {
            "StringId": "StartStation",
            "MenuItem": "RelatedPlay",
            "PromptStringId": "StartStation_PROMPT",
            "OnFailureStringId": "StartStation_FAIL",
            "OnSkipLimitReachedStringId": "StartStation_LIMIT",
        }
    ]
    assert pmap.stream_quality_badges == {"16bit": "Lossless"}
    assert pmap.quality_badge_flags == {
        "16bit": {"track_enabled": None, "program_enabled": None}
    }
    assert pmap.now_playing_ratings == [
        {
            "propname": "vote",
            "value": "0",
            "type": None,
            "state": None,
            "rating": {
                "id": "1",
                "string_id": "VoteUp",
                "auto_skip": "NEVER",
                "on_success_string_id": "VoteUpSuccess",
                "on_failure_string_id": "",
                "on_skip_limit_reached_string_id": "",
                "type": None,
                "state": None,
                "icons": {
                    "acr": "https://img/star-acr.png",
                    "universal": "https://img/star.svg",
                },
            },
        }
    ]
    assert pmap.quick_skips == {
        "episode.podcast": {"forward_seconds": 45, "backward_seconds": 10}
    }
    # Cached: the second call performs no additional fetch.
    assert music_browser.get_presentation_map() is pmap
    assert len(session.get_calls) == 2


def test_get_presentation_map_prefers_descriptor_uri(monkeypatch):
    session = FakeSession(get_responses=[FakeResponse(content=PMAP_XML)])
    service = FakeService(presentation_map_uri="https://content.invalid/pmap.xml")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    pmap = music_browser.get_presentation_map()

    assert pmap.uri == "https://content.invalid/pmap.xml"
    assert pmap.version is None
    # No manifest fetch needed; only the descriptor-URI pmap is downloaded.
    assert len(session.get_calls) == 1


def test_get_presentation_map_returns_none_without_uri(monkeypatch):
    session = FakeSession()
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_presentation_map() is None
    assert len(session.get_calls) == 0


def test_get_presentation_map_raises_on_fetch_failure(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "presentationMap": {"uri": "https://content.invalid/pmap.xml"},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(status_code=500),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="presentation map request failed"):
        music_browser.get_presentation_map()


def test_get_presentation_map_raises_on_malformed_xml(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "presentationMap": {"uri": "https://content.invalid/pmap.xml"},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=b"<Presentation>"),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="not valid XML"):
        music_browser.get_presentation_map()


SCROLL_INDICES = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getScrollIndicesResponse xmlns="http://www.sonos.com/Services/1.1">
      <getScrollIndicesResult>
        <total>2</total>
        <index>
          <index>0</index><id>album:0</id><title>A</title>
        </index>
        <index>
          <index>100</index><id>album:100</id><title>B</title>
        </index>
      </getScrollIndicesResult>
    </getScrollIndicesResponse>
  </s:Body>
</s:Envelope>
"""


def test_get_scroll_indices_parses_jump_entries(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SCROLL_INDICES)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_scroll_indices("albums")

    assert data["total"] == 2
    assert data["indices"] == [
        {"index": "0", "id": "album:0", "title": "A"},
        {"index": "100", "id": "album:100", "title": "B"},
    ]
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findall(".//{*}getScrollIndices")
    assert envelope.findtext(".//{*}id") == "albums"


def test_get_scroll_indices_accepts_browse_item(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SCROLL_INDICES)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_scroll_indices(
        MusicServiceBrowseItem("albums", "Albums", "mediaCollection")
    )

    assert data["indices"][0]["id"] == "album:0"


def test_set_played_seconds_sends_progress(monkeypatch):
    session = FakeSession(
        post_responses=[
            FakeResponse(
                content=(
                    b'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
                    b"<s:Body><getSetPlayedSecondsResponse/>"
                    b"</s:Body></s:Envelope>"
                )
            )
        ]
    )
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.set_played_seconds("track:1", 42)

    assert result is None
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    op = envelope.find(".//{*}setPlayedSeconds")
    fields = {node.tag.rpartition("}")[2]: node.text or "" for node in op}
    assert fields == {"id": "track:1", "seconds": "42"}


def test_set_played_seconds_requires_integer_seconds(monkeypatch):
    session = FakeSession()
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(ValueError, match="invalid literal"):
        music_browser.set_played_seconds("track:1", "not-a-number")


def test_manifest_schema_version_accepts_live_1_0_manifest(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    session = FakeSession(get_responses=[FakeResponse(json_value=manifest)])
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_manifest() == manifest
    assert music_browser.root_transport == "content"


def test_manifest_artifact_uris_win_over_descriptor(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {"uri": "https://content.invalid/manifest-pmap.xml"},
        "strings": {"uri": "https://content.invalid/manifest-strings.xml"},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=PMAP_XML),
            FakeResponse(content=STRINGS_XML),
        ]
    )
    service = FakeService(
        manifest_uri="https://content.invalid/manifest.json",
        presentation_map_uri="https://content.invalid/legacy-pmap.xml",
        strings_uri="https://content.invalid/legacy-strings.xml",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.presentation_map_uri == (
        "https://content.invalid/manifest-pmap.xml"
    )
    assert music_browser.strings_uri == "https://content.invalid/manifest-strings.xml"
    assert music_browser.get_presentation_map().uri == (
        "https://content.invalid/manifest-pmap.xml"
    )
    assert music_browser.get_strings().uri == (
        "https://content.invalid/manifest-strings.xml"
    )
    assert [url for url, _kwargs in session.get_calls] == [
        "https://content.invalid/manifest.json",
        "https://content.invalid/manifest-pmap.xml",
        "https://content.invalid/manifest-strings.xml",
    ]


def test_line_string_id_wins_over_token():
    pmap = parse_presentation_map(b"""\
        <Presentation>
          <PresentationMap type="DisplayType">
            <DisplayType id="Both">
              <Lines><Line token="title" stringId="Artist_And_Album"/></Lines>
            </DisplayType>
          </PresentationMap>
        </Presentation>
        """)
    strings = parse_string_tables(STRINGS_XML)
    item = MusicServiceBrowseItem(
        "track:1",
        "Raw title",
        "mediaMetadata",
        artist="Miles Davis",
        album="Kind of Blue",
        display_type="Both",
    )

    layout = pmap.layout_for(item, strings, "en-US")

    assert layout["lines"] == [
        {
            "string_id": "Artist_And_Album",
            "text": "Miles Davis - Kind of Blue",
            "raw_id": "Artist_And_Album",
        }
    ]


EXTENDED_PRIMARY_TRACK = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getExtendedMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
      <getExtendedMetadataResult>
        <mediaMetadata>
          <id>track:1</id><itemType>track</itemType><title>Track</title>
          <dynamicProperty>rating-value</dynamicProperty>
        </mediaMetadata>
        <relatedBrowse>
          <id>related:1</id><type>ARTIST_BIO</type><title>Biography</title>
        </relatedBrowse>
        <relatedText>
          <id>artist:1</id><type>ARTIST_BIO</type><text></text>
        </relatedText>
      </getExtendedMetadataResult>
    </getExtendedMetadataResponse>
  </s:Body>
</s:Envelope>
"""

EXTENDED_TEXT = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getExtendedMetadataTextResponse xmlns="http://www.sonos.com/Services/1.1">
      <getExtendedMetadataTextResult>
        Artist biography body
      </getExtendedMetadataTextResult>
    </getExtendedMetadataTextResponse>
  </s:Body>
</s:Envelope>
"""


def test_get_extended_metadata_preserves_primary_and_typed_relations(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=EXTENDED_PRIMARY_TRACK)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_extended_metadata("track:1")

    assert data["primary"].item_id == "track:1"
    assert data["primary"].raw["dynamicProperty"] == "rating-value"
    assert data["items"] == []
    assert data["relations"]["browse"] == [
        {"id": "related:1", "type": "ARTIST_BIO", "title": "Biography"}
    ]
    assert data["relations"]["text"] == [
        {"id": "artist:1", "type": "ARTIST_BIO", "text": ""}
    ]
    assert data["text"] == [{"id": "artist:1", "type": "ARTIST_BIO", "text": ""}]


def test_get_extended_metadata_text_uses_declared_id_and_type(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=EXTENDED_TEXT)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    text = music_browser.get_extended_metadata_text("artist:1", "ARTIST_BIO")

    assert text == "Artist biography body"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    op = envelope.find(".//{*}getExtendedMetadataText")
    fields = {node.tag.rpartition("}")[2]: node.text or "" for node in op}
    assert fields == {"id": "artist:1", "type": "ARTIST_BIO"}


def test_get_extended_metadata_text_requires_type(monkeypatch):
    session = FakeSession()
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="metadata_type"):
        music_browser.get_extended_metadata_text("artist:1", "")


SCROLL_INDICES_TEXT = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getScrollIndicesResponse xmlns="http://www.sonos.com/Services/1.1">
      <getScrollIndicesResult>A,0,B,10,C,10</getScrollIndicesResult>
    </getScrollIndicesResponse>
  </s:Body>
</s:Envelope>
"""


def test_get_scroll_indices_parses_standard_text_pairs(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SCROLL_INDICES_TEXT)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    data = music_browser.get_scroll_indices("albums")

    assert data == {
        "total": 3,
        "indices": [
            {"title": "A", "index": "0"},
            {"title": "B", "index": "10"},
            {"title": "C", "index": "10"},
        ],
    }


def test_get_scroll_indices_rejects_malformed_text_pairs(monkeypatch):
    malformed = SCROLL_INDICES_TEXT.replace(b"A,0,B,10,C,10", b"A,0,B")
    session = FakeSession(post_responses=[FakeResponse(content=malformed)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="malformed"):
        music_browser.get_scroll_indices("albums")


def test_get_scroll_indices_distinguishes_empty_and_missing_result(monkeypatch):
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    empty = SCROLL_INDICES_TEXT.replace(b"A,0,B,10,C,10", b"")
    missing = empty.replace(b"<getScrollIndicesResult></getScrollIndicesResult>", b"")
    session = FakeSession(
        post_responses=[FakeResponse(content=empty), FakeResponse(content=missing)]
    )
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_scroll_indices("albums") == {
        "total": None,
        "indices": [],
    }
    with pytest.raises(MusicServiceException, match="did not contain a result"):
        music_browser.get_scroll_indices("albums")


def test_scroll_request_ignores_capability_hint(monkeypatch):
    session = FakeSession()
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    item = MusicServiceBrowseItem(
        "albums", "Albums", "mediaCollection", can_scroll=False
    )

    session.post_responses.append(FakeResponse(content=SCROLL_INDICES))
    music_browser.get_scroll_indices(item)
    envelope = XML.fromstring(session.post_calls[0][1]["data"])
    assert envelope.findtext(".//{*}id") == "albums"


def test_failed_manifest_does_not_freeze_content_endpoint(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    page = {"views": []}
    session = FakeSession(
        get_responses=[
            FakeResponse(status_code=500),
            FakeResponse(json_value=manifest),
            FakeResponse(json_value=page),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    with pytest.raises(MusicServiceException, match="manifest request failed"):
        music_browser.get_metadata()
    assert session.post_calls == []
    root = music_browser.get_metadata()
    assert music_browser.get_manifest() == manifest
    assert music_browser.root_transport == "content"
    assert root.transport == "content"
    assert len(session.get_calls) == 3


def test_section_enumeration_uses_smapi_in_both_modes(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    page = {
        "views": [
            {
                "id": {"objectId": "library"},
                "displayType": "grid",
                "content": {"container": {"name": "Library"}},
                "total": 1,
                "items": [
                    {
                        "id": {"objectId": "album:1"},
                        "content": {"container": {"name": "Album"}},
                    }
                ],
            }
        ]
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(json_value=page),
        ],
        post_responses=[
            FakeResponse(content=SMAPI_METADATA),
            FakeResponse(content=SMAPI_METADATA),
        ],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    root = music_browser.get_metadata()
    section = root[0]

    normal = music_browser.get_metadata(section)
    recursive = music_browser.get_metadata(section, recursive=True)

    assert normal.transport == "smapi"
    assert recursive.transport == "smapi"
    assert len(session.post_calls) == 2
    for recursive_expected, (_url, request) in zip((False, True), session.post_calls):
        envelope = XML.fromstring(request["data"])
        assert envelope.findtext(".//{*}id") == "library"
        assert bool(envelope.findall(".//{*}recursive")) == recursive_expected


def test_root_content_presentation_is_isolated_per_request(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {"uri": "https://content.invalid/pmap.xml"},
        "strings": {"uri": "https://content.invalid/strings.xml"},
    }
    page = {
        "views": [
            {
                "id": {"objectId": "library"},
                "displayType": "GreetingView",
                "content": {"container": {"name": "Library"}},
                "total": 1,
                "items": [
                    {
                        "id": {"objectId": "album:1"},
                        "displayType": "GreetingView",
                        "content": {"container": {"name": "Album"}},
                    }
                ],
            }
        ]
    }
    pmap = b"""\
    <Presentation>
      <PresentationMap type="DisplayType">
        <DisplayType id="GreetingView">
          <Lines><Line stringId="Greeting"/></Lines>
        </DisplayType>
      </PresentationMap>
    </Presentation>
    """
    strings = b"""\
    <stringtables xmlns="http://sonos.com/sonosapi">
      <stringtable xml:lang="en-US">
        <string stringId="Greeting">Hello</string>
      </stringtable>
      <stringtable xml:lang="de-DE">
        <string stringId="Greeting">Hallo</string>
      </stringtable>
    </stringtables>
    """
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(json_value=page),
            FakeResponse(content=pmap),
            FakeResponse(content=strings),
            FakeResponse(json_value=page),
            FakeResponse(json_value=page),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    english = music_browser.get_metadata(include_presentation=True, lang="en-US")
    plain = music_browser.get_metadata(include_presentation=False)
    german = music_browser.get_metadata(include_presentation=True, lang="de-DE")

    assert english[0].items[0].layout["lines"][0]["text"] == "Hello"
    assert plain[0].items[0].layout == {}
    assert german[0].items[0].layout["lines"][0]["text"] == "Hallo"
    assert english[0].items[0].layout["lines"][0]["text"] == "Hello"


def test_search_uses_presentation_map_variants(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {"uri": "https://content.invalid/pmap.xml"},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=PMAP_XML),
        ],
        post_responses=[FakeResponse(content=SEARCH_RESPONSE)],
    )
    service = FakeService(
        manifest_uri="https://content.invalid/manifest.json",
        search_variants={"tracks": [("Legacy", "legacy:track")]},
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.search("tracks", "hello")

    assert result[0].item_id == "track:1"
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}id") == "song"
    assert music_browser.available_search_categories == [
        "artists",
        "tracks",
        "radioShows",
    ]


def test_multi_variant_search_exposes_per_variant_pages(monkeypatch):
    session = FakeSession(
        post_responses=[
            FakeResponse(content=SEARCH_RESPONSE),
            FakeResponse(content=SEARCH_RESPONSE.replace(b"track:1", b"track:9")),
        ]
    )
    service = FakeService(
        search_variants={
            "tracks": [
                ("SearchTitle", "search:track"),
                ("LibrarySearchTitle", "librarytrack"),
            ]
        }
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.search("tracks", "hello", index=10, count=5, variant="all")

    assert [page["variant"] for page in result.variant_pages] == [
        "SearchTitle",
        "LibrarySearchTitle",
    ]
    assert [page["mapped_id"] for page in result.variant_pages] == [
        "search:track",
        "librarytrack",
    ]
    assert result.provider_count is None
    assert [page["count"] for page in result.variant_pages] == [1, 1]
    assert [page["total"] for page in result.variant_pages] == [1, 1]
    assert [
        item.item_id for page in result.variant_pages for item in page["items"]
    ] == ["track:1", "track:9"]


def test_invalidate_caches_refreshes_manifest_and_endpoint(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(json_value={"views": []}),
            FakeResponse(json_value=manifest),
            FakeResponse(json_value={"views": []}),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_metadata().transport == "content"
    music_browser.invalidate_caches()
    assert music_browser.get_metadata().transport == "content"
    assert music_browser.root_transport == "content"
    assert len(session.get_calls) == 4
    assert session.post_calls == []


CLASSIC_SEARCH_CATEGORIES = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
      <getMetadataResult>
        <index>0</index><count>3</count><total>3</total>
        <mediaCollection>
          <id>artist</id><title>Artist</title><itemType>search</itemType>
        </mediaCollection>
        <mediaCollection>
          <id>album</id><title>Album</title><itemType>search</itemType>
        </mediaCollection>
        <mediaCollection>
          <id>track</id><title>Track</title><itemType>search</itemType>
        </mediaCollection>
      </getMetadataResult>
    </getMetadataResponse>
  </s:Body>
</s:Envelope>
"""

EMPTY_METADATA = b"""\
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <getMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
      <getMetadataResult>
        <index>0</index><count>0</count><total>0</total>
      </getMetadataResult>
    </getMetadataResponse>
  </s:Body>
</s:Envelope>
"""


def test_classic_search_discovery_supplies_categories_and_mapped_ids(monkeypatch):
    category = "track"
    session = FakeSession(
        post_responses=[
            FakeResponse(content=CLASSIC_SEARCH_CATEGORIES),
            FakeResponse(content=SEARCH_RESPONSE),
        ]
    )
    service = FakeService(search_variants={})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.available_search_categories == [
        "artist",
        "album",
        "track",
    ]
    assert music_browser.search_categories == [
        {
            "id": "classic",
            "label": None,
            "categories": [
                {
                    "id": "artist",
                    "label": "Artist",
                    "mapped_id": "artist",
                    "custom": False,
                },
                {
                    "id": "album",
                    "label": "Album",
                    "mapped_id": "album",
                    "custom": False,
                },
                {
                    "id": "track",
                    "label": "Track",
                    "mapped_id": "track",
                    "custom": False,
                },
            ],
        }
    ]
    result = music_browser.search(category, "hello")
    assert result[0].item_id == "track:1"
    _url, request = session.post_calls[1]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}id") == "track"


def test_presentation_map_search_categories_win_when_both_sources_exist(monkeypatch):
    manifest = {
        "schemaVersion": "1.0",
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}],
        "presentationMap": {"uri": "https://content.invalid/pmap.xml"},
    }
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(content=PMAP_XML),
        ],
        post_responses=[FakeResponse(content=CLASSIC_SEARCH_CATEGORIES)],
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.available_search_categories == [
        "artists",
        "tracks",
        "radioShows",
    ]
    assert session.post_calls == []


def test_no_search_categories_are_not_fabricated(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=EMPTY_METADATA)])
    service = FakeService(search_variants={})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.available_search_categories == []
    assert music_browser.search_categories == []


def test_transport_search_preserves_requested_count_and_total(monkeypatch):
    response = SEARCH_RESPONSE.replace(
        b"<count>1</count><total>1</total>", b"<count>100</count><total>1500</total>"
    )
    session = FakeSession(post_responses=[FakeResponse(content=response)])
    service = FakeService()
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    client = MusicService(
        "Example",
        account=make_account(),
        device=FakeDevice(),
        time_zone="UTC",
        session=session,
    )

    result = client.search("tracks", "hello", index=950, count=100)

    assert result.total_matches == 1500
    _url, request = session.post_calls[0]
    envelope = XML.fromstring(request["data"])
    assert envelope.findtext(".//{*}count") == "100"
    assert envelope.findtext(".//{*}index") == "950"


def test_multi_variant_search_accepts_per_variant_indexes(monkeypatch):
    session = FakeSession(
        post_responses=[
            FakeResponse(content=SEARCH_RESPONSE),
            FakeResponse(content=SEARCH_RESPONSE.replace(b"track:1", b"track:9")),
        ]
    )
    service = FakeService(
        search_variants={
            "tracks": [
                ("SearchTitle", "search:track"),
                ("LibrarySearchTitle", "librarytrack"),
            ]
        }
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.search(
        "tracks",
        "hello",
        variant="all",
        count=50,
        variant_indices={
            '["SearchTitle","search:track"]': 0,
            '["LibrarySearchTitle","librarytrack"]': 100,
        },
    )

    assert [page["index"] for page in result.variant_pages] == [0, 100]
    for expected, (_url, request) in zip([0, 100], session.post_calls):
        envelope = XML.fromstring(request["data"])
        assert envelope.findtext(".//{*}index") == str(expected)


@pytest.mark.parametrize("version", ["1.0", "1.1", "2.0", None, "x.y"])
def test_manifest_reads_advertised_fields(monkeypatch, version):
    manifest = {
        "endpoints": [{"type": "browse", "uri": "https://content.invalid/browse/v1"}]
    }
    if version is not None:
        manifest["schemaVersion"] = version
    session = FakeSession(
        get_responses=[
            FakeResponse(json_value=manifest),
            FakeResponse(json_value=manifest),
        ]
    )
    service = FakeService(manifest_uri="https://content.invalid/manifest.json")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.get_manifest() == manifest
    assert music_browser.root_transport == "content"


def test_classic_discovery_does_not_advertise_non_search_containers(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    service = FakeService(search_variants={})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    assert music_browser.available_search_categories == []
    assert music_browser.search_categories == []
    assert len(session.post_calls) == 1


def test_legacy_search_groups_match_backend_and_keep_variant_ids(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse(content=SEARCH_RESPONSE)])
    service = FakeService(
        search_variants={
            "tracks": [
                ("catalog", "search:track"),
                ("library", "librarytrack"),
            ],
            "artists": [("catalog", "search:artist")],
        }
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    groups = music_browser.search_categories
    assert [group["id"] for group in groups] == ["catalog", "library"]
    assert [item["id"] for item in groups[0]["categories"]] == ["tracks", "artists"]
    assert music_browser.available_search_variants["tracks"] == ["catalog", "library"]
    assert session.post_calls == []
    result = music_browser.search("tracks", "hello", variant=groups[1]["id"])
    assert result[0].item_id == "track:1"
    envelope = XML.fromstring(session.post_calls[0][1]["data"])
    assert envelope.findtext(".//{*}id") == "librarytrack"


@pytest.mark.parametrize("source_transport", ["smapi", "content", "content-section"])
def test_browse_inherits_parent_layout_except_preview_sections(
    monkeypatch, source_transport
):
    session = FakeSession(
        get_responses=[FakeResponse(content=PMAP_XML)],
        post_responses=[FakeResponse(content=SMAPI_METADATA)],
    )
    service = FakeService(presentation_map_uri="https://content.invalid/pmap.xml")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    parent = MusicServiceBrowseItem(
        "library",
        "Library",
        "mediaCollection",
        source_transport=source_transport,
        display_type="GridView",
    )
    result = music_browser.get_metadata(parent, include_presentation=True)

    assert result.transport == "smapi"
    if source_transport == "content-section":
        assert result.layout == {}
    else:
        assert result.layout["display_mode"] == "GRID"


def test_same_variant_distinct_search_routes_have_independent_indexes(monkeypatch):
    pmap = PMAP_XML.replace(
        b'<Category id="tracks" mappedId="song"/>',
        b'<Category id="tracks" mappedId="song"/>'
        b'<Category id="tracks" mappedId="live_song"/>'
        b'<Category id="tracks" mappedId="song"/>',
    )
    session = FakeSession(
        get_responses=[FakeResponse(content=pmap)],
        post_responses=[
            FakeResponse(content=SEARCH_RESPONSE),
            FakeResponse(content=SEARCH_RESPONSE),
            FakeResponse(content=SEARCH_RESPONSE),
        ],
    )
    service = FakeService(presentation_map_uri="https://content.invalid/pmap.xml")
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_args, **_kwargs: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    offsets = {
        json.dumps(["SearchTitle", "song"], separators=(",", ":")): 0,
        json.dumps(["SearchTitle", "live_song"], separators=(",", ":")): 100,
    }
    result = music_browser.search(
        "tracks", "hello", variant="SearchTitle", variant_indices=offsets
    )

    assert [page["route_key"] for page in result.variant_pages] == list(offsets)
    assert [page["index"] for page in result.variant_pages] == [0, 100]
    assert len(session.post_calls) == 2
    for mapped_id, expected_index, (_url, request) in zip(
        ["song", "live_song"], [0, 100], session.post_calls
    ):
        envelope = XML.fromstring(request["data"])
        assert envelope.findtext(".//{*}id") == mapped_id
        assert envelope.findtext(".//{*}index") == str(expected_index)

    single = music_browser.search("tracks", "hello", mapped_id="live_song")
    assert [page["mapped_id"] for page in single.variant_pages] == ["live_song"]
    assert len(session.post_calls) == 3


@pytest.mark.parametrize(
    "flag, expected", [("1", True), ("0", False), ("unknown", None)]
)
def test_provider_policy_preserves_explicit_and_unknown_flags(flag, expected):
    from soco.music_services.models import smapi_item

    item = smapi_item({"id": "opaque", "canEnumerate": flag, "canPlay": flag})
    assert item.can_enumerate is expected
    assert item.can_play is expected
    assert item.title == ""


def test_presentation_map_resolves_background_color():
    payload = PMAP_XML.replace(
        b"<DisplayMode>GRID</DisplayMode>",
        b"<DisplayMode>GRID</DisplayMode><backgroundColor>#123456</backgroundColor>",
    )
    pmap = parse_presentation_map(payload)
    assert pmap.layout_for("GridView")["background_color"] == "#123456"
    assert pmap.to_dict()["display_types"]["GridView"]["background_color"] == "#123456"


def test_search_preserves_provider_returned_index(monkeypatch):
    response = SEARCH_RESPONSE.replace(
        b"<count>1</count><total>1</total>",
        b"<index>4</index><count>1</count><total>8</total>",
    )
    session = FakeSession(post_responses=[FakeResponse(content=response)])
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: FakeService())
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )

    result = music_browser.search("tracks", "hello", index=5)

    assert result.variant_pages[0]["index"] == 4
    assert result.index == 4
    envelope = XML.fromstring(session.post_calls[0][1]["data"])
    assert envelope.findtext(".//{*}index") == "5"


def _real_legacy_descriptor(**kwargs):
    """Real descriptor behavior with only synthetic local descriptor fields."""
    service = ServiceDescriptor.__new__(ServiceDescriptor)
    service.__dict__.update(vars(FakeService(**kwargs)))
    return service


@pytest.mark.parametrize(
    "failure", [FakeResponse(503), FakeResponse(content=b"<broken>")]
)
def test_search_map_failure_does_not_use_stale_descriptor(monkeypatch, failure):
    manifest_uri = "https://content.invalid/manifest"
    current_uri = "https://content.invalid/current-map"
    old_uri = "https://content.invalid/old-map"
    service = _real_legacy_descriptor(
        manifest_uri=manifest_uri, presentation_map_uri=old_uri
    )
    session = FakeSession(
        get_responses=[
            FakeResponse(
                json_value={
                    "schemaVersion": "1.0",
                    "presentationMap": {"uri": current_uri},
                }
            ),
            failure,
        ]
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: service)
    bypassed = []

    def old_fetch(url, **kwargs):
        bypassed.append(url)
        return FakeResponse(content=PMAP_XML)

    monkeypatch.setattr(browser.requests, "get", old_fetch)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    with pytest.raises(MusicServiceException, match="presentation map"):
        _ = music_browser.search_categories
    assert [url for url, _ in session.get_calls] == [manifest_uri, current_uri]
    session.get_responses.append(
        FakeResponse(
            content=b'<Presentation><SearchCategories><Category id="artists" '
            b'mappedId="artist"/></SearchCategories></Presentation>'
        )
    )
    assert music_browser.available_search_categories == ["artists"]
    assert session.get_calls[-1][0] == current_uri
    assert bypassed == []
    assert session.post_calls == []


@pytest.mark.parametrize("name", ["Example", "TuneIn"])
def test_manifest_without_map_does_not_refetch_for_classic_search(monkeypatch, name):
    manifest_uri = "https://content.invalid/manifest"
    service = _real_legacy_descriptor(name=name, manifest_uri=manifest_uri)
    session = FakeSession(
        get_responses=[FakeResponse(json_value={"schemaVersion": "1.0"})],
        post_responses=[FakeResponse(content=CLASSIC_SEARCH_CATEGORIES)],
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: service)
    bypassed = []

    def old_fetch(url, **kwargs):
        bypassed.append(url)
        return FakeResponse(json_value={"schemaVersion": "1.0"})

    monkeypatch.setattr(browser.requests, "get", old_fetch)
    music_browser = MusicService(
        name, account=make_account(), device=FakeDevice(), session=session
    )
    if name == "TuneIn":
        assert music_browser.available_search_categories == [
            "stations",
            "shows",
            "hosts",
        ]
        assert session.post_calls == []
    else:
        assert music_browser.available_search_categories == [
            "artist",
            "album",
            "track",
        ]
        assert len(session.post_calls) == 1
    assert [url for url, _ in session.get_calls] == [manifest_uri]
    assert bypassed == []


@pytest.mark.parametrize("fail_first_page", [False, True])
def test_classic_search_discovery_fault_does_not_report_empty_categories(
    monkeypatch, fail_first_page
):
    first_page = CLASSIC_SEARCH_CATEGORIES.replace(
        b"<index>0</index><count>3</count><total>3</total>",
        b"<index>0</index><count>3</count><total>6</total>",
    )
    fault = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><s:Fault><faultcode>Client</faultcode>
        <faultstring>Fixture provider failure</faultstring>
      </s:Fault></s:Body>
    </s:Envelope>"""
    successful = [] if fail_first_page else [FakeResponse(content=first_page)]
    session = FakeSession(
        post_responses=successful
        + [FakeResponse(500, fault)]
        + [FakeResponse(content=CLASSIC_SEARCH_CATEGORIES)]
    )
    service = FakeService(search_variants={})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: service)
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    with pytest.raises(MusicServiceException, match="Fixture provider failure"):
        _ = music_browser.available_search_categories

    expected_offsets = ["0"] if fail_first_page else ["0", "3"]
    actual_offsets = [
        XML.fromstring(request["data"]).findtext(".//{*}index")
        for _, request in session.post_calls
    ]
    assert actual_offsets == expected_offsets
    assert music_browser.available_search_categories == ["artist", "album", "track"]
    assert len(session.post_calls) == len(expected_offsets) + 1


def test_browse_preserves_nested_track_metadata_policies(monkeypatch):
    response = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><getMetadataResponse xmlns="http://www.sonos.com/Services/1.1">
        <getMetadataResult>
          <index>100</index><count>2</count><total>596</total>
          <mediaMetadata>
            <id>fixture:1</id><itemType>track</itemType><title>Unavailable</title>
            <trackMetadata><canPlay>false</canPlay><canSkip>true</canSkip>
              <canAddToFavorites>true</canAddToFavorites><isFavorite>false</isFavorite>
              <canResume>true</canResume><canSeek>false</canSeek>
            </trackMetadata>
          </mediaMetadata>
          <mediaMetadata>
            <id>fixture:2</id><itemType>track</itemType><title>Available</title>
            <trackMetadata><canPlay>true</canPlay><canSkip>false</canSkip>
              <canAddToFavorites>false</canAddToFavorites><isFavorite>true</isFavorite>
              <canResume>true</canResume>
            </trackMetadata>
          </mediaMetadata>
        </getMetadataResult>
      </getMetadataResponse></s:Body>
    </s:Envelope>"""
    session = FakeSession(post_responses=[FakeResponse(content=response)])
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: FakeService())
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    page = music_browser.get_metadata("songs", index=100, count=2)

    assert page.index == 100
    assert page.total_matches == 596
    assert [
        (item.can_play, item.can_skip, item.can_add_to_favorites, item.is_favorite)
        for item in page
    ] == [(False, True, True, False), (True, False, False, True)]
    assert [item.can_enumerate for item in page] == [None, None]
    assert [item.can_resume for item in page] == [True, True]
    assert [item.can_seek for item in page] == [False, None]


@pytest.mark.parametrize(
    "kind, top, nested, expected",
    [
        ("mediaMetadata", "true", "false", False),
        ("mediaCollection", "false", "true", False),
        ("mediaMetadata", "false", None, False),
        ("mediaCollection", None, "false", None),
        ("mediaMetadata", "false", "invalid", False),
        ("mediaCollection", "invalid", "false", None),
        ("mediaMetadata", None, None, None),
    ],
)
def test_legacy_track_policy_precedence(kind, top, nested, expected):
    from soco.music_services.models import smapi_item

    keys = (
        "canPlay",
        "canSkip",
        "canAddToFavorites",
        "isFavorite",
        "canResume",
        "canSeek",
    )
    record = {
        "kind": kind,
        "id": "fixture",
        "trackMetadata": {key: nested for key in keys if nested is not None},
        **{key: top for key in keys if top is not None},
    }
    item = smapi_item(record)
    assert (
        item.can_play,
        item.can_skip,
        item.can_add_to_favorites,
        item.is_favorite,
        item.can_resume,
        item.can_seek,
    ) == (expected,) * len(keys)


@pytest.mark.parametrize("operation", ["getMetadata", "search"])
@pytest.mark.parametrize(
    "wire_count, payload, visible_count",
    [
        (
            3,
            "<mediaMetadata><id>fixture:100</id></mediaMetadata>"
            "<mediaMetadata/>"
            "<mediaMetadata><id>fixture:102</id></mediaMetadata>",
            2,
        ),
        (1, "<mediaMetadata><id>fixture:100</id></mediaMetadata>", 1),
        (1, "<mediaMetadata/>", 0),
        (0, "", 0),
    ],
)
def test_smapi_page_reports_normalized_and_provider_count(
    monkeypatch, operation, wire_count, payload, visible_count
):
    response = f"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><{operation}Response xmlns="http://www.sonos.com/Services/1.1">
        <{operation}Result>
          <index>100</index><count>{wire_count}</count><total>596</total>
          {payload}
        </{operation}Result>
      </{operation}Response></s:Body>
    </s:Envelope>""".encode()
    session = FakeSession(post_responses=[FakeResponse(content=response)])
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *_a, **_kw: FakeService())
    music_browser = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    if operation == "search":
        result = music_browser.search("tracks", "test", index=100, count=3)
        assert result.variant_pages[0]["count"] == wire_count
    else:
        result = music_browser.get_metadata("songs", index=100, count=3)

    assert result.number_returned == visible_count
    assert result.provider_count == wire_count
    assert result.index + result.provider_count == 100 + wire_count
    assert result.total_matches == 596


def test_legacy_station_detail_preserves_current_show_and_description():
    from soco.music_services.models import smapi_item

    # Redacted shape from actual NRK and CBC station media metadata.
    nrk = smapi_item(
        {
            "id": "station:nrk",
            "itemType": "stream",
            "summary": "Station summary",
            "streamMetadata": {"currentShow": "NRK Nyheter 06:00"},
        }
    )
    assert nrk.current_show == "NRK Nyheter 06:00"
    assert nrk.summary == "Station summary"
    assert nrk.description == ""

    cbc = smapi_item(
        {
            "id": "station:cbc",
            "itemType": "stream",
            "streamMetadata": {"description": "Current program description"},
        }
    )
    assert cbc.current_show == ""
    assert cbc.description == "Current program description"
    assert cbc.summary == ""

    track = smapi_item({"id": "track:one", "trackMetadata": {}})
    assert track.current_show == track.description == ""


def test_implicit_collection_browse_and_explicit_override():
    for flag, expected in ((None, True), (True, True), (False, False)):
        item = MusicServiceBrowseItem(
            "id", "Name", "mediaCollection", can_enumerate=flag
        )
        assert item.can_browse is expected
        assert item.can_enumerate is flag
    assert not MusicServiceBrowseItem("id", "Name", "mediaMetadata").can_browse


def test_caller_selects_exact_artwork_size():
    pmap = PresentationMap(
        artwork_size_map={100: "album"}, browse_icon_size_map={100: "icon"}
    )
    template = "https://img/$" + "{width}/{height}/{ratio}"
    item = MusicServiceBrowseItem(
        "id", "Name", "mediaCollection", album_art_uri=template
    )
    assert pmap.artwork_uri(item, 100) == "https://img/100/100/album"
    assert pmap.artwork_uri(item, 100, browse_icon=True) == "https://img/100/100/icon"
    assert pmap.artwork_uri(item, 102) == "https://img/102/102/{ratio}"
    assert item.album_art_uri == template


def test_builtin_tunein_and_language(monkeypatch):
    service = FakeService(name="TuneIn", service_id="254", auth_type="Anonymous")
    service.service_type = "65031"
    service.desc = "SA_RINCON65031_"
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *a, **kw: service)
    session = FakeSession(post_responses=[FakeResponse(content=SMAPI_METADATA)])
    client = MusicService(
        "TuneIn", device=FakeDevice(), session=session, language="de-DE"
    )
    assert client.account.udn == service.desc
    assert client.account.serial_number == 0
    client.get_metadata()
    assert session.post_calls[0][1]["headers"]["Accept-Language"] == "de-DE"
    payload = session.post_calls[0][1]["data"]
    envelope = XML.fromstring(payload)
    assert envelope.tag == "{http://schemas.xmlsoap.org/soap/envelope/}Envelope"
    smapi = "{http://www.sonos.com/Services/1.1}"
    assert envelope.find(".//" + smapi + "credentials") is not None
    assert envelope.findtext(f".//{smapi}getMetadata/{smapi}id") == "root"
    assert client.artwork_uri("https://img/{width}", 72) == "https://img/72"
    assert not session.get_calls


def test_missing_classic_search_root(monkeypatch):
    fault = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
      <s:Body><s:Fault><faultcode>Client.ItemNotFound</faultcode>
        <faultstring>Item for ID Not Found Error</faultstring>
      </s:Fault></s:Body></s:Envelope>"""
    service = FakeService(search_variants={})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *a, **kw: service)
    session = FakeSession(
        post_responses=[FakeResponse(500, fault), FakeResponse(500, fault)]
    )
    client = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    with pytest.raises(MusicServiceException, match="ItemNotFound"):
        _ = client.available_search_categories
    with pytest.raises(MusicServiceException, match="ItemNotFound"):
        client.get_metadata("ordinary")


def test_literal_ampersand_in_provider_labels():
    payload = b"""<stringtables><stringtable xml:lang="en-US">
      <string stringId="promo">Music &amp; Podcasts & Video</string>
      <string stringId="raw"><![CDATA[A & B]]></string>
    </stringtable></stringtables>"""
    strings = parse_string_tables(payload)
    assert strings.resolve("promo") == "Music & Podcasts & Video"
    assert strings.resolve("raw") == "A & B"
    assert strings.raw_xml == payload.decode()
    with pytest.raises(XML.ParseError):
        parse_string_tables(b"<stringtables><broken>")


@pytest.mark.parametrize(
    "status, message", [(200, "empty getMetadata"), (404, "HTTP 404")]
)
def test_empty_search_response_reports_provider_failure(monkeypatch, status, message):
    service = FakeService(search_variants={})
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *a, **kw: service)
    session = FakeSession(post_responses=[FakeResponse(status, b"")])
    client = MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )
    with pytest.raises(MusicServiceException, match=message):
        _ = client.available_search_categories


def test_semantic_episode_preserves_transport_and_progress():
    item = browser.smapi_item(
        {
            "id": "opaque",
            "kind": "mediaMetadata",
            "itemType": "track",
            "semanticType": "episode.podcast",
            "trackMetadata": {
                "podcast": "Example",
                "podcastId": "pod:1",
                "positionInformation": {"offsetMillis": "0", "isCompleted": "0"},
            },
        }
    )
    assert item.item_type == "track"
    assert item.semantic_type == "episode.podcast"
    assert item.resource_type == "episode"
    assert (item.podcast, item.podcast_id) == ("Example", "pod:1")
    assert item.position_ms == 0 and item.is_completed is False
    assert item.can_shuffle is None


def test_content_resource_duration_and_flags():
    item = _content_item(
        {
            "id": {"objectId": "x"},
            "content": {
                "track": {"durationMillis": 1250, "semanticType": "episode.show"}
            },
            "browsePolicies": {"canShuffle": False},
        }
    )
    assert (item.duration_ms, item.duration) == (1250, 1.25)
    assert item.resource_type == "episode"
    assert item.can_shuffle is False
    playlist = browser.smapi_item(
        {
            "kind": "mediaCollection",
            "itemType": "playlist",
            "readOnly": "1",
            "renameable": "0",
            "userContent": "true",
        }
    )
    assert playlist.read_only and playlist.is_user_content
    assert playlist.renameable is False and playlist.can_play is None


def test_extended_metadata_localizes_titles_once(monkeypatch):
    payload = EXTENDED_PRIMARY_TRACK.replace(
        b"<relatedBrowse>",
        b"""
        <relatedActions><action>
          <title>UNKNOWN_ACTION</title><actionType>openUrl</actionType>
          <openUrlAction><url>https://example.org/info</url></openUrlAction>
        </action><action>
          <title>SAVE_ITEM</title><actionType>simpleHttpRequest</actionType>
          <simpleHttpRequestAction><url>https://example.org/save</url>
            <method>PUT</method></simpleHttpRequestAction>
          <successMessageStringId>OK</successMessageStringId>
        </action></relatedActions>
        <relatedPlay><id>radio</id><title>PLAY_RADIO</title></relatedPlay>
        <relatedText><title>UNKNOWN_TEXT</title></relatedText>
        <relatedBrowse>""",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *a, **kw: FakeService())
    client = MusicService(
        "Example",
        account=make_account(),
        device=FakeDevice(),
        session=FakeSession(post_responses=[FakeResponse(content=payload)]),
    )
    strings = Mock(
        return_value={"SAVE_ITEM": "Save", "OK": "Saved", "PLAY_RADIO": "Play radio"}
    )
    monkeypatch.setattr(client, "localized_strings", strings)

    data = client.get_extended_metadata("track:1")
    assert data["relations"]["browse"][0]["title"] == "Biography"
    assert data["relations"]["play"][0]["title"] == "Play radio"
    assert data["relations"]["text"][0]["title"] == "UNKNOWN_TEXT"
    assert "title" not in data["relations"]["text"][1]
    assert data["raw"]["relatedPlay"]["title"] == "PLAY_RADIO"

    link, save = client.get_provider_actions("track:1", data)
    assert link.title == "UNKNOWN_ACTION"
    assert save.title == "Save"
    assert save.success_message == "Saved"
    strings.assert_called_once_with()


def test_extended_actions_preserve_individual_visibility(monkeypatch):
    payload = EXTENDED_PRIMARY_TRACK.replace(
        b"<relatedBrowse>",
        b"""
        <relatedActions/>
        <relatedActions><action><title>First</title><showInBrowse>1</showInBrowse>
        <actionType>openUrl</actionType></action>
        <action><title>Second</title><showInBrowse>false</showInBrowse>
        <actionType>simpleHttpRequest</actionType>
        <simpleHttpRequestAction><refreshOnSuccess>true</refreshOnSuccess></simpleHttpRequestAction>
        <successMessageStringId>OK</successMessageStringId>
        <failureMessageStringId>FAILED</failureMessageStringId></action>
        </relatedActions><relatedActions><action><title>Third</title></action></relatedActions>
        <relatedBrowse>""",
    )
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *a, **kw: FakeService())
    client = MusicService(
        "Example",
        account=make_account(),
        device=FakeDevice(),
        session=FakeSession(post_responses=[FakeResponse(content=payload)]),
    )
    data = client.get_extended_metadata("track:1")
    assert len(data["relations"]["actions"]) == 3
    assert [(a["title"], a["show_in_browse"]) for a in data["actions"]] == [
        ("First", True),
        ("Second", False),
        ("Third", None),
    ]
    assert data["actions"][0]["action_type"] == "openUrl"
    assert data["actions"][0]["refresh_on_success"] is None
    assert data["actions"][1]["refresh_on_success"] is True
    assert data["actions"][1]["success_message_id"] == "OK"
    assert data["actions"][1]["failure_message_id"] == "FAILED"


def test_optional_presentation_and_exact_ratio(monkeypatch):
    client = object.__new__(MusicService)
    client.language = "en-US"

    def fail():
        raise MusicServiceException("unavailable")

    monkeypatch.setattr(client, "get_presentation_map", fail)
    assert client.page_size == 100
    assert client.layout_for("grid") == {}
    assert client.get_presentation_data() is None
    monkeypatch.setattr(client, "get_strings", fail)
    monkeypatch.setattr(
        client,
        "get_presentation_map",
        lambda: PresentationMap(
            artwork_size_map={200: "large", 100: "small"},
            browse_icon_size_map={48: "tile"},
        ),
    )
    assert client.artwork_sizes() == (100, 200)
    assert client.artwork_sizes(browse_icon=True) == (48,)
    assert client.artwork_uri("https://img/{ratio}", 101) == ""
    assert (
        client.artwork_uri("https://img/{ratio}", 48, browse_icon=True)
        == "https://img/tile"
    )
    assert client.get_presentation_data()["page_size"] is None


@pytest.mark.parametrize(
    "code,status",
    [
        ("Server", 503),
        ("Client.LoginUnsupported", 200),
        ("Server", 429),
    ],
)
def test_metadata_does_not_retry_faults(monkeypatch, code, status):
    fault = (
        f"<Envelope><Body><Fault><faultcode>{code}</faultcode>"
        "<faultstring>fault</faultstring></Fault></Body></Envelope>"
    )
    service = audit_browser(monkeypatch)
    service.session.post_responses.append(FakeResponse(status, fault.encode()))
    with pytest.raises(MusicServiceException) as error:
        service.get_metadata()
    assert not isinstance(error.value, MusicServiceAuthException)
    assert len(service.session.post_calls) == 1


def audit_browser(monkeypatch, *replies, **kwargs):
    service = FakeService(**kwargs)
    monkeypatch.setattr(browser, "ServiceDescriptor", lambda *a, **kw: service)
    session = FakeSession(post_responses=[FakeResponse(content=r) for r in replies])
    return MusicService(
        "Example", account=make_account(), device=FakeDevice(), session=session
    )


@pytest.mark.parametrize("operation", ["browse", "search"])
@pytest.mark.parametrize(
    "bad", [b"<unrelated/>", b"<count>-1</count>", b"<total>bad</total>"]
)
def test_bad_page_is_not_a_successful_empty_result(monkeypatch, operation, bad):
    xml = SMAPI_METADATA if operation == "browse" else SEARCH_RESPONSE
    if bad.startswith(b"<unrelated"):
        xml = bad
    else:
        xml = re.sub(rb"<(count|total)>[0-9]+</\1>", bad, xml, count=1)
    client = audit_browser(monkeypatch, xml)
    with pytest.raises(MusicServiceException):
        if operation == "browse":
            client.get_metadata()
        else:
            client.search("tracks")


def test_soap_fault_status_and_provider_code_are_independent(monkeypatch):
    client = audit_browser(
        monkeypatch,
        b"""<Envelope><Body><Fault>
      <faultcode>Client.ItemNotFound</faultcode><faultstring>unavailable</faultstring>
      <detail><SonosError>12</SonosError></detail></Fault></Body></Envelope>""",
    )
    with pytest.raises(MusicServiceException) as caught:
        client.get_metadata("station")
    assert caught.value.http_status == 200
    assert caught.value.fault_code == "Client.ItemNotFound"
    assert caught.value.sonos_error == "12"


def test_classic_search_stalled_page_is_not_cached(monkeypatch):
    stalled = SMAPI_METADATA.replace(b"<count>2", b"<count>0")
    client = audit_browser(monkeypatch, stalled, SMAPI_METADATA, search_variants={})
    with pytest.raises(MusicServiceException, match="pagination"):
        client.available_search_categories
    assert client.available_search_categories == []
    assert len(client.session.post_calls) == 2


def test_search_skips_exhausted_routes_and_preserves_order(monkeypatch):
    client = audit_browser(
        monkeypatch,
        SEARCH_RESPONSE,
        SEARCH_RESPONSE.replace(b"<total>1", b"<total>2"),
        SEARCH_RESPONSE.replace(b"track:1", b"track:2"),
        search_variants={"tracks": [("same", "a"), ("same", "b")]},
    )
    first = client.search("tracks")
    a, b = first.variant_pages
    assert first.next_variant_indices == {a["route_key"]: None, b["route_key"]: 1}
    second = client.search("tracks", variant_indices=first.next_variant_indices)
    assert [i.item_id for i in second] == ["track:2"]
    assert len(client.session.post_calls) == 3
    assert second.variant_pages[0]["mapped_id"] == "b"
    assert second.next_variant_indices == {a["route_key"]: None, b["route_key"]: None}


def test_search_exposes_provider_offset(monkeypatch):
    xml = SEARCH_RESPONSE.replace(b"<count>", b"<index>100</index><count>").replace(
        b"<total>1", b"<total>903"
    )
    result = audit_browser(monkeypatch, xml).search("tracks", index=81)
    assert result.index == 100
    assert list(result.next_variant_indices.values()) == [101]


def test_change_check_respects_disabled_and_partial_updates(monkeypatch):
    def reply(fields):
        return f"<getLastUpdateResult>{fields}</getLastUpdateResult>".encode()

    client = audit_browser(
        monkeypatch,
        CLASSIC_SEARCH_CATEGORIES,
        reply("<catalog>a</catalog><favorites>1</favorites>"),
        reply("<catalog>b</catalog><autoRefreshEnabled>false</autoRefreshEnabled>"),
        reply("<favorites>1</favorites>"),
        reply("<catalog>b</catalog>"),
        EMPTY_METADATA,
        reply("<favorites>2</favorites>"),
        search_variants={},
    )
    assert client.available_search_categories == ["artist", "album", "track"]
    assert not client.refresh_if_changed()
    assert not client.refresh_if_changed()
    assert not client.refresh_if_changed()
    assert client.available_search_categories == ["artist", "album", "track"]
    assert client.refresh_if_changed()
    assert client.available_search_categories == []
    assert client.refresh_if_changed()


@pytest.mark.parametrize(
    "kind", ["station.broadcast", "trackList.program", "stream", "program"]
)
def test_station_detail_does_not_imply_children(kind):
    for policy in [None, True, False]:
        item = MusicServiceBrowseItem(
            "x", "Example", "mediaCollection", kind, can_enumerate=policy
        )
        assert item.can_browse is (policy is True)
        assert item.can_enumerate is policy


def test_dynamic_properties_preserve_zero_and_multiple_values(monkeypatch):
    body = SMAPI_METADATA.replace(
        b"<title>Library</title>",
        b"""<title>Library</title>
      <dynamic><property><name>rating</name><value>0</value></property>
      <property><name>other</name><value>live</value></property></dynamic>""",
    )
    item = audit_browser(monkeypatch, body).get_metadata()[0]
    assert item.dynamic == {
        "property": [
            {"name": "rating", "value": "0"},
            {"name": "other", "value": "live"},
        ]
    }


def test_typed_section_named_root_uses_soap_and_keeps_identity(monkeypatch):
    view = {
        "id": {"objectId": "root"},
        "content": {"container": {"name": "Home collection"}},
        "browsePolicies": {"canEnumerate": True, "canPlay": False},
        "items": [{"id": {"objectId": "song"}, "content": {"track": {"name": "Song"}}}],
    }
    client = audit_browser(
        monkeypatch,
        SMAPI_METADATA,
        SMAPI_METADATA,
        manifest_uri="https://test.invalid/manifest",
    )
    client.session.get_responses.extend(
        [
            FakeResponse(
                json_value={
                    "schemaVersion": "1.0",
                    "endpoints": [
                        {"type": "browse", "uri": "https://test.invalid/home"}
                    ],
                }
            ),
            FakeResponse(json_value={"views": [view]}),
        ]
    )
    home = client.get_metadata()
    section = home[0]
    assert section.items[0].section == "root"
    assert section.can_play is False and len(home) == 1
    assert client.get_metadata(section).transport == "smapi"
    assert len(client.session.get_calls) == 2
    assert len(client.session.post_calls) == 1


def test_browse_retains_reported_display_type_and_missing_counts(monkeypatch):
    xml = SMAPI_METADATA.replace(
        b"<index>0</index><count>2</count><total>2</total>",
        b"<displayType>GridView</displayType>",
    )
    client = audit_browser(monkeypatch, xml)
    result = client.get_metadata("albums", index=3)
    assert result.raw["displayType"] == "GridView"
    assert result.raw["reported"] == {}
    assert result.number_returned == 2 and result.index == 3


@pytest.mark.parametrize("body", [b"", b"<getMetadataResponse/>"])
def test_empty_optional_search_response_only_on_first_page(monkeypatch, body):
    response = b"<Envelope><Body>" + body + b"</Body></Envelope>"
    client = audit_browser(
        monkeypatch, response, response, response, search_variants={}
    )
    assert client.available_search_categories == []
    with pytest.raises(MusicServiceException, match="result"):
        client.get_metadata("songs")
    with pytest.raises(MusicServiceException, match="result"):
        client.get_metadata("search", index=100)


def test_search_item_uses_one_resource_across_player_operations(monkeypatch, moco):
    response = SEARCH_RESPONSE.replace(
        b"<trackMetadata>", b"<mimeType>audio/mpeg</mimeType><trackMetadata>"
    )
    service = audit_browser(monkeypatch, response)
    track = service.search("tracks", "Result")[0]
    transport = moco.avTransport
    transport.AddURIToQueue.return_value = {"FirstTrackNumberEnqueued": "2"}
    assert moco.add_to_queue(track) == 2
    queued = dict(transport.AddURIToQueue.call_args.args[0])
    uri, metadata = queued["EnqueuedURI"], queued["EnqueuedURIMetaData"]
    assert "sid=204" in uri and "sn=3" in uri
    assert service.account.udn in metadata
    assert "token-value" not in metadata and "key-value" not in metadata
    moco.play_uri(track, start=False)
    direct = dict(transport.SetAVTransportURI.call_args.args[0])
    assert (direct["CurrentURI"], direct["CurrentURIMetaData"]) == (uri, metadata)
    moco.add_multiple_to_queue([track])
    bulk = dict(transport.AddMultipleURIsToQueue.call_args.args[0])
    assert (bulk["EnqueuedURIs"], bulk["EnqueuedURIsMetaData"]) == (uri, metadata)
    assert len(service.session.post_calls) == 1


def test_linked_account_uses_household_token_pair():
    descriptor = FakeService()
    descriptor.device = FakeDevice()

    def load_token_pair(service_id, household):
        assert (service_id, household) == ("204", descriptor.device.household_id)
        return "example-token", "example-key"

    descriptor.token_store = SimpleNamespace(load_token_pair=load_token_pair)
    service = MusicService.from_token_store(
        descriptor, serial_number=3, udn=make_account().udn
    )
    assert service.descriptor is descriptor
    assert service.account.token == "example-token"
    assert service.account.key == "example-key"
    assert service.account.serial_number == 3


@pytest.mark.parametrize(
    "views, message", [({}, "views must be a list"), ([None], "view at index 0")]
)
def test_malformed_home_is_not_an_empty_catalog(monkeypatch, views, message):
    service = audit_browser(monkeypatch, manifest_uri="https://test.invalid/manifest")
    service.session.get_responses.extend(
        [
            FakeResponse(
                json_value={
                    "endpoints": [
                        {"type": "browse", "uri": "https://test.invalid/home"}
                    ]
                }
            ),
            FakeResponse(json_value={"views": views}),
        ]
    )
    with pytest.raises(MusicServiceException, match=message):
        service.get_metadata()


def test_namespaced_presentation_map_keeps_search_routes():
    payload = b"""<root xmlns="urn:provider"><BrowseOptions PageSize="37"/>
        <PresentationMap type="Search"><SearchCategories>
        <Category id="tracks" mappedId="songs"/>
        </SearchCategories></PresentationMap></root>"""
    presentation = parse_presentation_map(payload)
    assert presentation.page_size == 37
    assert presentation.search_variants()["tracks"] == [("default", "songs")]


def test_presentation_maps_keep_independent_defaults_and_use_supplied_data():
    layouts = {"grid": {"display_mode": "GRID"}}
    first = PresentationMap(display_types=layouts)
    second = PresentationMap()
    first.menu_item_overrides.append({"StringId": "Open"})
    first.quick_skips["episode"] = {"forward_seconds": 15}
    assert first.display_types is layouts
    assert not second.display_types
    assert not second.menu_item_overrides
    assert not second.quick_skips


def test_layout_uses_normalized_fields_without_reinterpreting_the_payload():
    item = MusicServiceBrowseItem(
        "t",
        "Normalized",
        "mediaMetadata",
        display_type="grid",
        artist="Singer",
        raw={"displayType": "stale", "content": {"track": {"name": "Old title"}}},
    )
    layout = PresentationMap(
        display_types={"grid": {"lines": [{"token": "title"}, {"token": "artist"}]}}
    )
    assert [line["value"] for line in layout.layout_for(item)["lines"]] == [
        "Normalized",
        "Singer",
    ]
    assert layout.layout_for("grid")["lines"] == [
        {"token": "title"},
        {"token": "artist"},
    ]
    assert item.display_type == "grid"


def test_export_does_not_change_cached_labels_or_badges():
    presentation = parse_presentation_map(PMAP_XML)
    exported = presentation.to_dict(parse_string_tables(STRINGS_XML))
    exported["now_playing_ratings"][0]["rating"]["icons"].clear()
    exported["display_types"]["TitleWithArtist"]["lines"][0]["token"] = "other"
    exported["quality_badge_flags"]["16bit"]["track_enabled"] = True
    assert (
        presentation.now_playing_ratings[0]["rating"]["icons"]["acr"]
        == "https://img/star-acr.png"
    )
    assert presentation.display_types["TitleWithArtist"]["lines"][0] == {
        "token": "title"
    }
    assert presentation.quality_badge_flags["16bit"]["track_enabled"] is None


def test_account_repr_and_item_pickle_omit_credential_material():
    import pickle

    account = make_account()
    account.password = "fake-password"
    account.device_cert = "fake-certificate"
    account.ms_sig = "fake-signature"
    item = MusicServiceBrowseItem(
        "t", "Title", "mediaMetadata", browser=SimpleNamespace(account=account)
    )
    serialized = pickle.dumps(item)
    for secret in (
        account.token,
        account.key,
        account.password,
        account.device_cert,
        account.ms_sig,
    ):
        assert secret not in repr(account)
        assert secret.encode() not in serialized
    assert pickle.loads(serialized).title == "Title"


def test_device_link_renews_expired_session_and_reuses_it_across_operations():
    def session_reply(value):
        payload = (
            f"<getSessionIdResponse><getSessionIdResult>{value}</getSessionIdResult>"
            "</getSessionIdResponse>"
        )
        return FakeResponse(content=payload.encode())

    fault = b"""<Envelope><Body><Fault>
        <faultcode>Client.SessionIdInvalid</faultcode><faultstring>expired</faultstring>
    </Fault></Body></Envelope>"""
    session = FakeSession(
        post_responses=[
            session_reply("old"),
            FakeResponse(500, fault),
            session_reply("new"),
            FakeResponse(content=SMAPI_METADATA),
            FakeResponse(
                content=(
                    b"<getLastUpdateResult><catalog>2</catalog>"
                    b"</getLastUpdateResult>"
                )
            ),
            FakeResponse(
                content=(
                    b"<getMediaURIResult>https://example.org/song"
                    b"</getMediaURIResult>"
                )
            ),
        ]
    )
    account = ConfiguredMusicServiceAccount(204, 3, make_account().udn, username="test")
    service = MusicService(
        FakeService(auth_type="DeviceLink"),
        account=account,
        device=FakeDevice(),
        session=session,
    )
    assert service.get_metadata("library")
    assert service.get_last_update() == {"catalog": "2"}
    assert service.get_media_uri("song") == "https://example.org/song"
    calls = [XML.fromstring(req["data"]) for _, req in session.post_calls]
    assert [xml.findtext(".//{*}sessionId") for xml in calls] == [
        None,
        "old",
        None,
        "new",
        "new",
        "new",
    ]


def test_refresh_rejection_is_translated_without_another_retry():
    fault = b"""<Envelope><Body><Fault>
        <faultcode>Client.AuthTokenExpired</faultcode><faultstring>expired</faultstring>
    </Fault></Body></Envelope>"""
    refreshed = b"""<refreshAuthTokenResult>
        <authToken>fresh</authToken><privateKey>fresh-key</privateKey>
    </refreshAuthTokenResult>"""
    session = FakeSession(
        post_responses=[
            FakeResponse(401, fault),
            FakeResponse(content=refreshed),
            FakeResponse(401, fault),
        ]
    )
    service = MusicService(
        FakeService(capabilities="8"),
        account=make_account(),
        device=FakeDevice(),
        session=session,
    )
    with pytest.raises(MusicServiceAuthException) as caught:
        service.get_last_update()
    assert caught.value.http_status == 401
    assert service.account.token == "fresh"
    assert len(session.post_calls) == 3
    refresh = session.post_calls[1][1]
    assert "Authorization" not in refresh["headers"]
    xml = XML.fromstring(refresh["data"])
    assert xml.findtext(".//{*}householdId") == "Sonos_household_abcdef"
    assert session.post_calls[2][1]["headers"]["Authorization"] == "Bearer fresh"


def test_desktop_collection_attributes_and_presentation():
    from soco.music_services.smapi import media_page

    root = XML.fromstring(b"""
        <getMetadataResult>
          <mediaCollection userContent="true" renameable="true" readOnly="false">
            <id>p</id><title>Playlist</title><itemType>playlist</itemType>
            <canScroll>true</canScroll><canCache>false</canCache>
            <author>Author</author><narrator>Narrator</narrator>
            <producer>Producer</producer><albumArtist>Artist</albumArtist>
          </mediaCollection>
        </getMetadataResult>""")
    page = media_page(root, "getMetadata", 0)
    item = browser.smapi_item(page["items"][0])
    assert item.can_cache is False and item.can_scroll is True
    assert item.is_user_content and item.renameable and item.read_only is False
    values = item.presentation_values()
    assert values["author"] == "Author"
    assert values["narrator"] == "Narrator"
    assert values["producer"] == "Producer"
    assert values["albumArtist"] == "Artist"
    assert values["total"] == ""
