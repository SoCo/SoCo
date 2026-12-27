"""Direct control sessions, provider links and Spotify Connect playback."""

import hashlib
import json
import ssl
import uuid
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import parse_qs, quote, urlsplit

import requests
import urllib3

from ..exceptions import MusicServiceAuthException, MusicServiceException
from ..music_services.credentials import AccountTier
from ..music_services.util import escape_provider_id
from . import SoCoPlugin

_SPOTIFY = "spotify.connect.adapter"
_ADAPTERS = {
    9: _SPOTIFY,
    12: _SPOTIFY,
    236: "com.pandora.dc",
    239: "com.audible.mobile.sonos",
}
_NAMES = {
    _SPOTIFY: "Spotify",
    "com.pandora.dc": "Pandora",
    "com.audible.mobile.sonos": "Audible",
    "com.sonos.airplay": "AirPlay",
    "com.sonos.bluetooth": "Bluetooth",
    "alexa.bridge": "Amazon Alexa",
}
_CATALOG = "https://dcapps.ws.sonos.com/v1/applications/"


def direct_control_app(service_id):
    """Return the registered desktop app ID, independent of playback policy."""
    return _ADAPTERS.get(int(service_id))


@dataclass(frozen=True)
class DirectControlApp:
    """A provider's public metadata and links for one platform."""

    client_id: str
    name: str
    logo_url: str = ""
    activate: str = ""
    store: str = ""
    search: str = ""

    @classmethod
    def from_catalog(cls, client_id, data, platform="default"):
        """Parse a Sonos application record without making network requests."""
        name = data.get("name", "").strip()
        if not name:
            raise MusicServiceException("Direct control app has no name")
        links = data.get("links", {})
        selected = links.get(platform, links.get("default"))
        if selected is None:
            selected = links
            store = links.get("otherStore", "")
        else:
            store = selected.get("store", "")
        return cls(
            client_id,
            name,
            data.get("logoURL", "").strip(),
            selected.get("activate", ""),
            store,
            selected.get("search", ""),
        )

    def launch(self, opener):
        """Ask the host to open the app, falling back to the advertised store.

        The host supplies a callable accepting a URL and returning whether
        the platform accepted it. Return False if no launch action exists.
        """
        if not self.activate or not self.store:
            return False
        return opener(self.activate) or opener(self.store)


@lru_cache(maxsize=64)
def get_application(client_id, platform="default"):
    """Fetch public app metadata explicitly, caching successful lookups.

    The Mac client uses the default links. Use ios or android only for a
    host on that platform. No account or speaker data is sent to the catalog.
    """
    catalog_id = (
        "com.sonos.dcv2.airplay" if client_id == "com.sonos.airplay" else client_id
    )
    response = requests.get(_CATALOG + quote(catalog_id, safe="") + ".json", timeout=10)
    response.raise_for_status()
    return DirectControlApp.from_catalog(client_id, response.json(), platform)


def _spotify_device_id(coordinator):
    """Format the coordinator serial as the desktop Spotify device identifier."""
    mac = coordinator.get_speaker_info()["mac_address"]
    octets = bytes.fromhex(mac.replace("-", "").replace(":", ""))
    if len(octets) != 6:
        raise ValueError("Expected a six-byte speaker MAC address")
    check = int.from_bytes(octets[2:], "big") % 17
    digit = "0123456789ABCDEFG"[check]
    serial = f"Sonos_{octets.hex('-').upper()}:{digit}"
    # Spotify uses the 20-byte digest as a public device identifier.
    return hashlib.sha1(serial.encode("ascii")).hexdigest()


class DirectControl(SoCoPlugin):
    """Keep direct control state for one coordinator's AVTransport subscription.

    Feed notifications in order to update(). No subscriptions, external
    launches or catalog lookups happen automatically.
    """

    name = "Direct control"

    def __init__(self, soco):
        super().__init__(soco)
        self.client_id = ""
        self.account_id = ""
        self.suspended = None
        self._track_serial = None

    @property
    def serial_number(self):
        """Prefer the session's ``sn_`` account ID over the track URI's ``sn``."""
        if self.account_id.startswith("sn_"):
            serial = self.account_id[3:]
            if serial.isdecimal() and int(serial):
                return int(serial)
        return self._track_serial

    @property
    def display_name(self):
        """Identify common sources without contacting the app catalog."""
        return _NAMES.get(self.client_id, self.client_id)

    def update(self, event):
        """Merge a partial AVTransport event and report whether the app changed."""
        data = event.parsed
        client = data.direct_control_client_id
        changed = client is not None and client != self.client_id
        if changed:
            self.client_id = client
            self.account_id = ""
            self.suspended = None
            self._track_serial = None
        if self.client_id:
            if data.current_track_uri is not None:
                uri = urlsplit(data.current_track_uri)
                serial = parse_qs(uri.query).get("sn", [""])[0]
                self._track_serial = (
                    int(serial)
                    if uri.scheme.startswith("x-sonos") and serial.isdecimal()
                    else None
                )
            if data.direct_control_account_id is not None:
                self.account_id = data.direct_control_account_id
            if data.direct_control_is_suspended is not None:
                self.suspended = data.direct_control_is_suspended
        return changed

    def handoff_url(self, app, *, query=None):
        """Build a room-aware activation or search URL, or None if unavailable.

        The returned URL identifies the group to the external app. It does
        not issue a speaker command or change the current Spotify playlist.
        """
        if query is None:
            url = app.activate
        elif app.search and app.store:
            url = app.search + escape_provider_id(query)
        else:
            return None
        if not url:
            return None
        group = self.soco.group
        device_id = (
            _spotify_device_id(group.coordinator)
            if app.client_id == _SPOTIFY
            else group.uid
        )
        separator = "&" if "?" in url else "?"
        return f"{url}{separator}DeviceId={device_id}"

    def handoff(self, app, opener, *, query=None):
        """Ask the host to open a room-aware link with the app store as fallback."""
        url = self.handoff_url(app, query=query)
        if not url:
            return False
        return opener(url) or bool(app.store and opener(app.store))


class SpotifyConnect(SoCoPlugin):
    """Select a Spotify container over player HTTPS or resume over SOAP."""

    name = "Spotify Connect"

    @staticmethod
    def handles(account, item):
        """Match the desktop's Spotify route for a resolved browse item.

        A playlist that explicitly denies enumeration takes the Connect route
        even on a paid plan. Other Spotify items use it on the Free tier.
        """
        return direct_control_app(account.service_id) == _SPOTIFY and (
            account.tier == AccountTier.FREE
            or (item.item_type == "playlist" and item.can_enumerate is False)
        )

    def play(self, account, item, *, timeout=10):
        """Select a Spotify container using the desktop player HTTPS command.

        A return without an exception acknowledges the command. It does not
        confirm playback.
        """
        if direct_control_app(account.service_id) != _SPOTIFY:
            raise ValueError("Expected a Spotify account")
        if item.item_type not in ("playlist", "album", "artist") or not item.item_id:
            raise ValueError("Expected a Spotify playlist, album or artist")

        group = self.soco.group
        coordinator = group.coordinator
        body = {
            "containerId": {
                "objectId": item.item_id,
                "serviceId": account.service_id,
                "accountId": f"sn_{account.serial_number}",
            },
            "containerMetadata": {
                "type": item.item_type,
                "name": item.title,
                "imageUrl": item.album_art_uri or "",
                "description": item.summary or item.description or "",
                "tags": ["TAG_EXPLICIT"] if item.is_explicit else [],
            },
            "playOnCompletion": True,
        }
        path = f"/api/v1/groups/{quote(group.uid, safe=':')}/playback/loadContainer"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # TODO: Verify speaker certificates globally.  # pylint: disable=fixme
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with urllib3.HTTPSConnectionPool(
            coordinator.ip_address,
            port=1443,
            ssl_context=context,
            assert_hostname=False,
            timeout=timeout,
        ) as pool:
            response = pool.urlopen(
                "POST",
                path,
                body=json.dumps(body).encode(),
                headers={
                    "Content-Type": "application/json",
                    "X-Sonos-Api-Key": "4e4561be-d88d-4297-b0d9-ffef5591b730",
                    "X-Sonos-Corr-Id": str(uuid.uuid4()),
                    "X-SONOS-TARGET-UDN": f"uuid:{coordinator.uid}",
                },
                redirect=False,
                retries=False,
            )
        if 200 <= response.status < 300:
            return
        # Some players return a JSON authorization failure with HTTP 400.
        try:
            error = json.loads(response.data)
        except ValueError:
            error = None
        denied = isinstance(error, dict) and error.get("reason") == "Invalid api key"
        if denied or response.status in (401, 403):
            raise MusicServiceAuthException(
                f"Player denied Spotify selection (HTTP {response.status}). "
                "The controller is not authorized."
            )
        raise MusicServiceException(
            f"Player rejected loadContainer (HTTP {response.status})"
        )

    def resume(self):
        """Resume the existing session without selecting a track or playlist.

        The virtual line-in suffix identifies the client. Spotify controls
        the account and context. The Sonos queue is left intact.
        """
        return self.soco.play_uri(f"x-sonos-vli:{self.soco.uid}:2,spotify:soco")
