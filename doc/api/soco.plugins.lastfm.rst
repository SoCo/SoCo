Last.fm
========

.. automodule:: soco.plugins.lastfm
    :members:

The Last.fm desktop entry manages scrobbling. It does not represent a
playable SMAPI catalog. The plugin uses the speaker's SOAP
``SystemProperties.EditAccountMd`` action for an existing registration.
Pass the native account type and account ID together with the current
hexadecimal metadata. Editing this setting affects the household. Stale
metadata can overwrite concurrent changes. The plugin does not link
accounts or send listening history itself.
