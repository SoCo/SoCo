"""Account records and helpers for configured music-service browsing.

This module deliberately contains no credential decryption or envelope code.
Callers supply :class:`ConfiguredMusicServiceAccount` records through a
credential provider (see :class:`soco.music_services.music_service.MusicService`)
or pass an account explicitly.
"""

import re
from datetime import datetime

from ..exceptions import MusicServiceAuthException


class ConfiguredMusicServiceAccount:
    """Credentials for one music-service account supplied by the caller."""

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
        device_cert="",
        ms_sig="",
    ):
        self.service_id = int(service_id)
        if not str(serial_number).isascii() or not str(serial_number).isdigit():
            raise ValueError("serial_number must be a nonnegative integer")
        self.serial_number = int(serial_number)
        self.udn = udn
        self.username = username
        self.password = password
        self.token = token
        self.key = key
        self.nickname = nickname
        self.tier = tier
        self.schema_revision = int(schema_revision)
        self.device_cert = device_cert
        self.ms_sig = ms_sig

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} service_id={self.service_id} "
            f"serial_number={self.serial_number} nickname={self.nickname!r} "
            f"at {hex(id(self))}>"
        )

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
    offset = datetime.now().astimezone().utcoffset()
    if offset is None:
        return "+00:00"
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"{sign}{hours:02d}:{minutes:02d}"
