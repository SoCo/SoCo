"""Spotify Connect playback for Sonos players."""

from urllib.parse import quote

import requests

from ..exceptions import MusicServiceAuthException, MusicServiceException
from . import SoCoPlugin

SPOTIFY_SERVICE_ID = 12
# X-Sonos-Api-Key is a non-secret client identifier. The desktop app uses its
# own generated ID; the player only checks presence/format. SoCo's fixed
# identifier follows the protocol as designed, not as an exploit.
DIRECT_CONTROL_API_KEY = "SOCO-DIRECTPLAY"


class SpotifyConnect(SoCoPlugin):
    """Control Spotify Connect playback for a Sonos group."""

    name = "Spotify Connect"

    def play(self, container, *, account_serial, timeout=10):
        """Play a Spotify URI using the specified Sonos account.

        Args:
            container: Spotify URI, e.g. ``spotify:playlist:...``.
            account_serial: Numeric Sonos account serial.
            timeout: Request timeout in seconds.

        A successful request does not guarantee that playback has started.
        """
        _, item_type, _ = container.split(":", 2)

        group = self.soco.group
        coordinator = group.coordinator
        group_id = quote(group.uid, safe=":")

        # The player treats containerMetadata as a fallback; Spotify's resolved
        # container and track metadata replace it in Now Playing.
        body = {
            "containerId": {
                "objectId": container,
                "serviceId": SPOTIFY_SERVICE_ID,
                "accountId": f"sn_{account_serial}",
            },
            "containerMetadata": {
                "type": item_type,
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
        """Resume the existing Spotify Connect session."""
        coordinator = self.soco.group.coordinator
        return coordinator.play_uri(
            f"x-sonos-vli:{coordinator.uid}:2,spotify:soco"
        )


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
