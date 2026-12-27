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
        each edit.
        """
        flags = int(account_md, 16)
        updated = (flags & ~1) | enabled
        self.soco.systemProperties.EditAccountMd(
            [
                ("AccountType", account_type),
                ("AccountID", account_id),
                ("NewAccountMd", format(updated, "x")),
            ]
        )
