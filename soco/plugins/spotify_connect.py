"""Spotify Connect playback for Sonos players."""

from urllib.parse import quote

import requests

from ..exceptions import MusicServiceAuthException, MusicServiceException
from . import SoCoPlugin
from .sharelink import SpotifyShare, SpotifyUSShare

# X-Sonos-Api-Key is a non-secret client identifier. The desktop app uses its
# own generated ID; the player only checks presence/format. SoCo's fixed
# identifier follows the protocol as designed, not as an exploit.
DIRECT_CONTROL_API_KEY = "SOCO-DIRECTPLAY"


class SpotifyConnect(SoCoPlugin):
    """Control Spotify Connect playback for a Sonos group."""

    name = "Spotify Connect"

    def play(self, container, *, account_serial=0, service_id=None, timeout=10):
        """Play a Spotify URI using the specified Sonos account.

        Args:
            container: Spotify URI or open.spotify.com link.
            account_serial: Sonos account serial, or 0 for the default account.
            service_id: Spotify service ID, overriding automatic selection.
            timeout: Request timeout in seconds.

        A successful request does not guarantee that playback has started.
        """
        container = SpotifyShare().canonical_uri(container, direct=True)
        if not container:
            raise ValueError("Expected a Spotify URI or open.spotify.com link")
        _, item_type, _ = container.split(":")

        group = self.soco.group
        coordinator = group.coordinator
        if service_id is None:
            service_id = _spotify_service_id(coordinator)
        group_id = quote(group.uid, safe=":")

        # Sonos rejects "track" as a loadContainer type. Let the player
        # resolve the Spotify track URI using the generic container type.
        body = {
            "containerId": {
                "objectId": container,
                "serviceId": service_id,
                "accountId": f"sn_{account_serial}",
            },
            "containerMetadata": {
                "type": "container" if item_type == "track" else item_type,
                "name": "Spotify",
                "imageUrl": "",
                "tags": [],
            },
            "playOnCompletion": True,
        }

        response = requests.post(
            f"https://{coordinator.ip_address}:1443/api/v1/groups/"
            f"{group_id}/playback/loadContainer",
            json=body,
            headers={"X-Sonos-Api-Key": DIRECT_CONTROL_API_KEY},
            timeout=timeout,
            verify=False,
            allow_redirects=False,
        )
        _check_response(response)

    def resume(self):
        """Select the Spotify Connect source and resume its existing context.

        Unlike ``player.play()``, this switches back to the Spotify virtual
        line-in source if another source is currently selected.
        """
        coordinator = self.soco.group.coordinator
        return coordinator.play_uri(f"x-sonos-vli:{coordinator.uid}:2,spotify:soco")


def _spotify_service_id(coordinator):
    """Get the Spotify service advertised by this group coordinator."""
    services = coordinator.musicServices.ListAvailableServices()
    types = services["AvailableServiceTypeList"].split(",")
    spotify = {SpotifyShare().service_number(), SpotifyUSShare().service_number()}
    available = {number for number in spotify if str(number) in types}
    if not available:
        raise MusicServiceException("Spotify is unavailable on this player")
    if len(available) > 1:
        raise ValueError("Pass service_id from the Spotify account's sid parameter")
    # Sonos service types encode (service ID << 8) | 7.
    return available.pop() >> 8


def _check_response(response):
    """Raise an exception if the player rejected the request."""
    if 200 <= response.status_code < 300:
        return

    try:
        error = response.json()
    except ValueError:
        error = {}

    if not isinstance(error, dict):
        error = {}

    reason = error.get("reason")
    code = error.get("errorCode")

    # Players can report an invalid API key with HTTP 400.
    if (
        response.status_code in (401, 403)
        or reason == "Invalid api key"
        or code == "ERROR_API_KEY_VALIDATION_FAILED"
    ):
        raise MusicServiceAuthException("The controller is not authorized")

    raise MusicServiceException(
        f"Failed to load Spotify container: "
        f"{reason or code or response.status_code}"
    )
