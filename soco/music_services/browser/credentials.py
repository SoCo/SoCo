"""Account records and helpers for configured music-service browsing.

This module deliberately contains no credential decryption or envelope code.
Callers supply :class:`ConfiguredMusicServiceAccount` records through a
credential provider (see :class:`soco.music_services.browser.MusicServiceBrowser`)
or pass an account explicitly.
"""

import os
import re

from ...exceptions import MusicServiceAuthException


class ConfiguredMusicServiceAccount:
    """Credentials for one music-service account supplied by the caller.

    Intentionally separate from :class:`soco.music_services.accounts.Account`
    (the legacy ``/status/accounts`` model).
    """

    def __init__(
        self,
        service_id,
        serial_number,
        udn,
        username="",
        password="",
        token="",
        key="",
        nickname="",
        tier="",
        schema_revision=7,
    ):
        self.service_id = int(service_id)
        self.serial_number = int(serial_number)
        self.udn = udn
        self.username = username
        self.password = password
        self.token = token
        self.key = key
        self.nickname = nickname
        self.tier = tier
        self.schema_revision = int(schema_revision)

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} service_id={self.service_id} "
            f"serial_number={self.serial_number} nickname={self.nickname!r} "
            f"at {hex(id(self))}>"
        )

    @property
    def account_uid(self):
        """int: The account UID encoded in the Sonos account UDN.

        ``SerialNum0`` is the controller-facing account selector. The native
        content transport instead keys its per-account device identity from the
        hexadecimal account UID at the end of the token UDN.
        """
        match = re.search(r"X_#Svc\d+-([0-9a-fA-F]+)-Token$", self.udn)
        if not match:
            raise MusicServiceAuthException(
                f"Account UDN does not contain a numeric AccountUID: {self.udn}"
            )
        return int(match.group(1), 16)


def _account_content_device_id(household_id, account):
    """Build the per-account identity used by native content sessions."""
    return f"{household_id}_{account.account_uid:08x}"


def _local_time_zone():
    """Return the controller time-zone name used in SMAPI context headers."""
    configured = os.environ.get("TZ", "").strip()
    if configured:
        return configured
    resolved = os.path.realpath("/etc/localtime")
    marker = "/zoneinfo/"
    if marker in resolved:
        return resolved.split(marker, 1)[1]
    return "UTC"
