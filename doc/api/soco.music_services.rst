soco.music_services package
===========================

Submodules
----------

.. toctree::

   soco.music_services.token_store
   soco.music_services.music_service
   soco.music_services.descriptor
   soco.music_services.catalog
   soco.music_services.content
   soco.music_services.credentials
   soco.music_services.models
   soco.music_services.resources
   soco.music_services.smapi
   soco.music_services.util


Service discovery and account credentials
-----------------------------------------

``speaker.get_configured_music_services(decrypt)`` captures the encrypted
local account event and returns typed account records. ``decrypt`` receives
that value and the household ID and returns plaintext account XML as bytes.
The list includes non-browse services such as Last.fm. Multiple accounts for
one provider appear separately. Account flags and opaque metadata are
retained. Credentials and metadata are hidden from the record's ``repr``.
Decryption is supplied by the caller and only occurs on an explicit request.
Pass the records to ``MusicService("Spotify", device=speaker,
credential_provider=accounts)`` to browse a service. For later updates,
subscribe to ``speaker.zoneGroupTopology`` and read its
``third_party_media_servers_x`` event variable. It contains the encrypted
blob. Normal event logging remains redacted.
``speaker.decode_configured_music_services(encrypted, decrypt)`` converts that
event value to typed account records with the same caller-supplied hook.

``speaker.get_available_music_services()`` reads the local catalog without
credentials. It maps local service IDs to advertised names and endpoints.
The catalog does not identify added accounts. Use
``speaker.update_available_music_services()`` to request a catalog refresh
through the native SOAP action.

``ServiceDescriptor.logo_catalog()`` reads the public service-logo catalog
used by the desktop controller. It returns image URLs by service type and
placement; callers choose the image size for their interface.

``MusicService.get_extended_metadata(item)`` resolves related link and action
titles using the service's string table. Unknown titles are preserved.
Pass the result as ``data`` to reuse it without another metadata request.

``MusicService.get_provider_actions(item, data)`` returns provider menu links
and bodyless HTTP actions from extended metadata. The caller explicitly opens
a link or invokes an HTTP action's ``execute()`` method.


Account tiers
-------------

Use ``account.tier`` to inspect the subscription hint reported by a service.
The same field is used by multiple providers. It does not indicate whether
a particular recording is available. Check the item's playback policy in
the context where it will be played.

======== =============  ========  =========================
Number   Provider name  Short     Python member
======== =============  ========  =========================
0        unknown        (empty)   AccountTier.UNKNOWN
1        free           fr        AccountTier.FREE
2        paidLimited    pl        AccountTier.PAID_LIMITED
3        paidPremium    pp        AccountTier.PAID_PREMIUM
255      none           none      AccountTier.NONE
======== =============  ========  =========================

``ConfiguredMusicServiceAccount`` accepts all three representations.
Missing or unfamiliar values resolve to UNKNOWN. Account linking returns
the reported tier. A successful token refresh updates the account in memory
when the response includes a tier.

Playback and provider controls
------------------------------

A playlist can be available only through a provider-controlled session.
Spotify Free uses Spotify Connect. A Spotify playlist without the enumeration
flag can also take that route on paid plans. See
:mod:`soco.plugins.direct_control` for route identification and SOAP resume.
Selecting a new Spotify Connect playlist uses a separate control protocol.
Passing a playlist ID as a virtual line-in label does not select it.

Audible and Pandora also have direct control adapters. An adapter registration
alone does not imply a service requires direct control. Sonos Radio, TuneIn
and custom service definitions also have different routing rules. Do not
apply Spotify's Free-tier policy to them. Last.fm scrobbling is an account
setting handled by :mod:`soco.plugins.lastfm`.

A provider can return different policies for one track in a playlist and
as a standalone item. For standalone availability use
``service.get_media_metadata(track)``. To start a playlist at a chosen
track, pass the playlist to ``speaker.play_now(playlist, start_index=index)``.
This enqueues the playlist and uses its zero-based track index.
