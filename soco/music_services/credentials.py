"""Account records and helpers for configured music-service browsing.

This module deliberately contains no credential decryption or envelope code.
Callers supply :class:`ConfiguredMusicServiceAccount` records through a
credential provider (see :class:`soco.music_services.music_service.MusicService`)
or pass an account explicitly.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from ..exceptions import MusicServiceAuthException


@dataclass(eq=False)
class ConfiguredMusicServiceAccount:
    """Credentials for one music-service account supplied by the caller."""

    service_id: int
    serial_number: int
    udn: str = field(repr=False)
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    token: str = field(default="", repr=False)
    key: str = field(default="", repr=False)
    nickname: str = ""
    tier: str = ""
    schema_revision: int = 7
    device_cert: str = field(default="", repr=False)
    ms_sig: str = field(default="", repr=False)

    def __post_init__(self):
        if not re.fullmatch("[0-9]+", str(self.serial_number)):
            raise ValueError("serial_number must be a nonnegative integer")
        self.serial_number = int(self.serial_number)
        self.service_id = int(self.service_id)
        self.schema_revision = int(self.schema_revision)

    @property
    def account_uid(self):
        """int: The account UID encoded in the Sonos account UDN.

        Token UDNs end in ``X_#Svc<service>-<uid>-Token``. A bare
        ``SA_RINCON<service>_`` UDN has no account UID and returns ``0``.
        """
        match = re.search(r"X_#Svc\d+-([0-9a-fA-F]+)-Token$", self.udn)
        if match:
            return int(match.group(1), 16)
        if re.match(r"SA_RINCON\d+_$", self.udn):
            return 0
        raise MusicServiceAuthException(
            f"Account UDN does not contain a numeric AccountUID: {self.udn}"
        )


def _account_content_device_id(household_id, account):
    """Build the per-account device identity used by content requests."""
    uid = account.account_uid
    if uid == 0:
        return household_id
    return f"{household_id}_{uid:x}"


def _local_time_zone():
    """Return the local UTC offset used in SMAPI/content context headers.

    Sonos context headers use a signed ``HH:MM`` offset (for example
    ``-08:00`` or ``+05:45``), not an IANA zone name.
    """
    offset = datetime.now().astimezone().strftime("%z")
    return f"{offset[:3]}:{offset[3:]}"
