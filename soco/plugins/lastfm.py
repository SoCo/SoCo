"""Last.fm scrobbling settings for an existing Sonos account."""

from . import SoCoPlugin


class LastFM(SoCoPlugin):
    """Control scrobbling through the speaker's SystemProperties service.

    Use the native account type, account ID and current hexadecimal metadata
    from the same Last.fm registration. These are not SMAPI service IDs.
    """

    name = "Last.fm"

    def set_scrobbling(self, account_type, account_id, enabled, *, account_md):
        """Change the scrobbling bit while retaining the other account flags.

        This writes a household setting. Supply fresh account metadata for
        each edit. No Last.fm login or external API call is made.
        """
        if account_type & 0x7F not in (11, 12) or not account_id:
            raise ValueError("Expected a Last.fm account type and account ID")
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a boolean")
        flags = int(account_md, 16)
        updated = (flags & ~1) | enabled
        self.soco.systemProperties.EditAccountMd(
            [
                ("AccountType", account_type),
                ("AccountID", account_id),
                ("NewAccountMd", format(updated, "x")),
            ]
        )
