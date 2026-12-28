soco.music_services package
===========================

Submodules
----------

.. toctree::

   soco.music_services.accounts
   soco.music_services.credentials
   soco.music_services.token_store
   soco.music_services.music_service


Service discovery and account credentials
-----------------------------------------

``speaker.get_configured_music_services(decrypt)`` captures the encrypted
local account event and returns typed account records. ``decrypt`` receives
that value and the household ID and returns plaintext account XML as bytes.
The list includes non-browse services such as Last.fm. Multiple accounts for
one provider appear separately. Account flags and opaque metadata are
retained. Credentials and metadata are hidden from the record's ``repr``.
Decryption is supplied by the caller and only occurs on an explicit request.

For later updates, subscribe to ``speaker.zoneGroupTopology`` with
``include_sensitive=True`` and read its ``third_party_media_servers_x`` event
variable. It then contains the encrypted blob for that subscription only;
default subscriptions and normal event logging remain redacted.
``speaker.decode_configured_music_services(encrypted, decrypt)`` converts that
event value to typed account records with the same caller-supplied hook.

``speaker.get_available_music_services()`` reads the local catalog without
credentials. It maps local service IDs to advertised names and endpoints.
The catalog does not identify which accounts the household has linked.

