"""Configured household music-service account records.

This module deliberately contains no credential decryption or envelope code.
Callers supply plaintext account XML through a decryption hook (see
:meth:`soco.core.SoCo.get_configured_music_services`).
"""

import re
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Optional

from ..exceptions import MusicServiceAuthException, MusicServiceException
from ..xml import XML


class AccountTier(IntEnum):
    """Sonos account tiers shared across music services."""

    UNKNOWN = 0
    FREE = 1
    PAID_LIMITED = 2
    PAID_PREMIUM = 3
    NONE = 255

    @property
    def label(self):
        """Full desktop accountTier value."""
        return _TIER_NAMES[self][0]

    @property
    def code(self):
        """Compact desktop tier code."""
        return _TIER_NAMES[self][1]

    @classmethod
    def parse(cls, value):
        """Read a numeric Tier0, provider label or desktop abbreviation."""
        return value if isinstance(value, cls) else _TIERS.get(str(value), cls.UNKNOWN)


_TIER_NAMES = {
    AccountTier.UNKNOWN: ("unknown", ""),
    AccountTier.FREE: ("free", "fr"),
    AccountTier.PAID_LIMITED: ("paidLimited", "pl"),
    AccountTier.PAID_PREMIUM: ("paidPremium", "pp"),
    AccountTier.NONE: ("none", "none"),
}
_TIERS = {
    key: tier
    for tier, names in _TIER_NAMES.items()
    for key in (str(tier.value), *names)
}


@dataclass(eq=False)
class ConfiguredMusicServiceAccount:
    """Credentials for one music-service account supplied by the caller."""

    service_id: int
    serial_number: Optional[int]
    udn: str = field(repr=False)
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    token: str = field(default="", repr=False)
    key: str = field(default="", repr=False)
    nickname: str = ""
    tier: AccountTier = AccountTier.UNKNOWN
    schema_revision: int = 7
    service_name: str = ""
    flags: str = ""
    metadata: str = field(default="", repr=False)

    def __post_init__(self):
        if self.serial_number is not None:
            self.serial_number = int(self.serial_number)
        self.service_id = int(self.service_id)
        self.schema_revision = int(self.schema_revision)
        self.tier = AccountTier.parse(self.tier)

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
            "Account UDN does not contain a numeric AccountUID"
        )


def parse_configured_accounts(payload, service_names=None):
    """Convert decrypted household account XML into typed account records."""
    try:
        root = XML.fromstring(payload)
    except XML.ParseError as error:
        raise MusicServiceException(
            "Invalid decrypted music-service accounts"
        ) from error

    service_names = service_names or {}
    accounts = []
    for element in root:
        attrs = element.attrib
        match = re.match(r"^SA_RINCON(\d+)", attrs.get("UDN", ""))
        if match is None:
            continue
        encoded_type = int(match.group(1))
        service_id, schema_revision = divmod(encoded_type, 256)
        is_lastfm = service_id == 0 and (schema_revision & 0x7F) in (11, 12)
        service_name = "Last.fm" if is_lastfm else service_names.get(service_id, "")
        for slot in range(int(attrs.get("NumAccounts", "1"))):
            accounts.append(
                ConfiguredMusicServiceAccount(
                    service_id=service_id,
                    serial_number=attrs.get(f"SerialNum{slot}") or None,
                    udn=attrs["UDN"],
                    username=attrs.get(f"Username{slot}", ""),
                    password=attrs.get(f"Password{slot}", ""),
                    token=attrs.get(f"Token{slot}", ""),
                    key=attrs.get(f"Key{slot}", ""),
                    nickname=attrs.get(f"Nickname{slot}", ""),
                    tier=attrs.get(f"Tier{slot}", ""),
                    schema_revision=schema_revision,
                    service_name=service_name,
                    flags=attrs.get(f"Flags{slot}", ""),
                    metadata=attrs.get(f"Md{slot}", ""),
                )
            )
    return accounts
