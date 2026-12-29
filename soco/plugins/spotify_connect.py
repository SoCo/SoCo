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


API_PREFIX = "/api/v1"
LEGACY_API_PREFIX = "/api"


class SpotifyConnect(SoCoPlugin):
    """Control Spotify Connect playback for a Sonos group."""

    name = "Spotify Connect"

    def __init__(self, soco):
        super().__init__(soco)
        self._api_prefix = None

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

        coordinator = self.soco.group.coordinator
        if service_id is None:
            service_id = _spotify_service_id(coordinator)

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
        self._post(
            "/playback/loadContainer",
            body,
            timeout=timeout,
            operation="Failed to load Spotify container",
        )

    def resume(self):
        """Select the Spotify Connect source and resume its existing context.

        Unlike ``player.play()``, this switches back to the Spotify virtual
        line-in source if another source is currently selected.
        """
        coordinator = self.soco.group.coordinator
        return coordinator.play_uri(f"x-sonos-vli:{coordinator.uid}:2,spotify:soco")

    def playback_status(self, timeout=10):
        """Return the player's Spotify Connect playback status and capabilities."""
        return self._get("/playback", timeout=timeout).json()

    def play_modes(self, timeout=10):
        """Return the current Spotify Connect play modes."""
        return self.playback_status(timeout=timeout).get("playModes", {})

    def set_play_modes(
        self,
        *,
        repeat=None,
        repeat_one=None,
        shuffle=None,
        crossfade=None,
        timeout=10,
    ):
        """Change one or more Spotify Connect play modes.

        Only modes permitted by the player and Spotify account can change.
        The player can return success while ignoring a disallowed mode, so
        the resulting modes are read back and returned.
        """
        modes = {}
        for name, value in (
            ("repeat", repeat),
            ("repeatOne", repeat_one),
            ("shuffle", shuffle),
            ("crossfade", crossfade),
        ):
            if value is not None:
                modes[name] = bool(value)
        if not modes:
            return self.play_modes(timeout=timeout)
        self._post("/playback/playMode", {"playModes": modes}, timeout=timeout)
        return self.play_modes(timeout=timeout)

    def play_current(self, timeout=10):
        """Resume the current Spotify Connect transport."""
        self._post("/playback/play", timeout=timeout)

    def pause(self, timeout=10):
        """Pause the current Spotify Connect transport."""
        self._post("/playback/pause", timeout=timeout)

    def toggle_play_pause(self, timeout=10):
        """Toggle Spotify Connect play/pause."""
        self._post("/playback/togglePlayPause", timeout=timeout)

    def next(self, timeout=10):
        """Skip to the next Spotify Connect track."""
        self._post("/playback/skipToNextTrack", timeout=timeout)

    def previous(self, timeout=10):
        """Skip to the previous Spotify Connect track."""
        self._post("/playback/skipToPreviousTrack", timeout=timeout)

    def skip_to_track(self, track_number, timeout=10):
        """Skip to a track number within the current Spotify context."""
        self._post(
            "/playback/skipToTrack",
            {"trackNumber": track_number},
            timeout=timeout,
        )

    def skip_back(self, *, delta_milliseconds=None, timeout=10):
        """Skip backwards in the current Spotify Connect item."""
        body = {}
        if delta_milliseconds is not None:
            body["deltaMillis"] = delta_milliseconds
        self._post("/playback/skipBack", body, timeout=timeout)

    def seek(self, position_milliseconds, timeout=10):
        """Seek to an absolute position in the current Spotify item."""
        self._post(
            "/playback/seek",
            {"positionMillis": position_milliseconds},
            timeout=timeout,
        )

    def seek_relative(self, delta_milliseconds, timeout=10):
        """Seek relative to the current Spotify item position."""
        self._post(
            "/playback/seekRelative",
            {"deltaMillis": delta_milliseconds},
            timeout=timeout,
        )

    def _url(self, path, prefix):
        group = self.soco.group
        coordinator = group.coordinator
        group_id = quote(group.uid, safe=":")
        return (
            f"https://{coordinator.ip_address}:1443{prefix}/groups/" f"{group_id}{path}"
        )

    def _request(
        self,
        method,
        path,
        body=None,
        timeout=10,
        operation="Spotify Connect request failed",
    ):
        prefixes = (
            (self._api_prefix,)
            if self._api_prefix
            else (
                API_PREFIX,
                LEGACY_API_PREFIX,
            )
        )
        last_response = None
        for index, prefix in enumerate(prefixes):
            url = self._url(path, prefix)
            headers = {"X-Sonos-Api-Key": DIRECT_CONTROL_API_KEY}
            if method == "GET":
                response = requests.get(
                    url,
                    headers=headers,
                    timeout=timeout,
                    verify=False,
                    allow_redirects=False,
                )
            else:
                response = requests.post(
                    url,
                    json={} if body is None else body,
                    headers=headers,
                    timeout=timeout,
                    verify=False,
                    allow_redirects=False,
                )
            if response.status_code == 404 and index == 0 and len(prefixes) > 1:
                # S1 firmware registers the same routes without the v1 segment.
                last_response = response
                continue
            _check_response(response, operation)
            self._api_prefix = prefix
            return response
        _check_response(last_response, operation)

    def _get(self, path, timeout=10):
        return self._request("GET", path, timeout=timeout)

    def _post(
        self, path, body=None, timeout=10, operation="Spotify Connect request failed"
    ):
        return self._request(
            "POST",
            path,
            body=body,
            timeout=timeout,
            operation=operation,
        )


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


def _check_response(response, operation="Spotify Connect request failed"):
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
        f"{operation}: {reason or code or response.status_code}"
    )
