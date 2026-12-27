SoCo
====

SoCo (Sonos Controller) is a Python library that allows you to
control `Sonos speakers`_ programmatically. It was originally created at `Music
Hack Day Sydney`_ by `Rahim Sonawalla`_ and is now developed by a `team of
people`_ at its `GitHub repository`_.

For more background on the project, please see Rahim's `blog post
<http://www.hirahim.com/blog/2012/04/29/dissecting-the-sonos-controller/>`_.

Visit the `SoCo documentation`_ for a more detailed overview of the functionality.

.. image:: https://img.shields.io/pypi/v/soco.svg?style=flat
    :target: https://pypi.org/project/soco/
    :alt: Latest PyPI version

WARNING
-------

Sonos has changed the way music service authentication works, and **a number of streaming services currently have known issues or cannot be used at all**. Known affected services include Apple Music, Amazon Music, Spotify, and Napster.

Support for these services is an ongoing effort. See the project's `GitHub Issues <https://github.com/SoCo/SoCo/issues>`_ for current status.

Music Services
--------------

SoCo can list the household's configured music-service accounts when you
provide one function to decrypt the account value. SoCo handles the local
Sonos event, the account XML, service-name lookup, and typed accounts. The hook
receives the encrypted ``ThirdPartyMediaServersX`` value and the speaker's
household ID. It returns the decrypted XML as bytes. Decryption itself stays
in your application.

.. code:: python

    from soco.discovery import any_soco
    from soco.music_services import MusicService
    from my_credentials import decrypt_music_service_accounts

    speaker = any_soco()
    accounts = speaker.get_configured_music_services(
        decrypt_music_service_accounts
    )
    for account in accounts:
        print(account.service_name, account.nickname)

    service = MusicService("Spotify", device=speaker, credential_provider=accounts)
    root = service.get_metadata()
    for item in root:
        print(item.title, item.item_id)

    tracks = service.search("tracks", "miles davis")
    for track in tracks:
        print(track.title, track.artist)

Each returned object is a typed ``ConfiguredMusicServiceAccount``. The collection
includes Last.fm and accounts absent from the playable catalog. Multiple
accounts for one provider appear separately. For later changes, subscribe to
``speaker.zoneGroupTopology`` as with other Sonos events. Its
``third_party_media_servers_x`` variable contains the updated encrypted blob.
SoCo redacts the blob in debug logs.

.. code:: python

    subscription = speaker.zoneGroupTopology.subscribe(auto_renew=True)
    try:
        event = subscription.events.get()
        encrypted = event.variables.get("third_party_media_servers_x")
        if encrypted is not None:
            accounts = speaker.decode_configured_music_services(
                encrypted, decrypt_music_service_accounts
            )
    finally:
        subscription.unsubscribe()

``speaker.get_available_music_services()`` lists the speaker's service catalog
without a hook. The catalog includes services the household has not added.
``speaker.update_available_music_services()`` asks the speaker to refresh
that catalog.

``MusicService`` also accepts an explicit account or a callable
``credential_provider`` when your application already has account records.

Playback
^^^^^^^^

Pass results directly to the group coordinator. Use ``play_now()`` to insert
and start a track, or ``add_to_queue()`` to append without starting playback.

.. code:: python

    player = service.device.group.coordinator
    if tracks:
        player.play_now(tracks[0])

For albums and playlists the speaker expands the collection. Pass
``start_index=2`` to start the third track. With ``replace_queue=True``,
SoCo clears the queue before insertion. If insertion fails, the queue
remains cleared. Use ``item.to_didl()`` for the underlying media object.

For device linking, use ``ServiceDescriptor.begin_authentication()`` and
``complete_authentication()`` on the same descriptor. Open the linked
account with ``MusicService.from_token_store(descriptor, serial_number=sn,
udn=udn)``. The service exposes its provider details as ``service.descriptor``.

``item.can_browse`` handles collections with an omitted enumeration flag.
``item.can_enumerate`` and ``item.can_play`` retain the provider's original
flags, including ``None``. The service searches all variants of a category
by default. Use ``variant`` or ``mapped_id`` to narrow the search.

Use ``item.resource_type`` for browsing. A provider can send a ``track`` with
``semantic_type="episode.podcast"``. Its resource type is ``episode``
and its ``item_type`` stays ``track``. Where supplied, ``podcast_id``,
``podcast``, ``position_ms`` and ``is_completed`` describe the episode.
``duration`` is in seconds. ``duration_ms`` retains a provider's
``durationMillis`` value. Playlist flags such as ``read_only`` and
``renameable`` are independent of playback and shuffle permissions.

``service.get_extended_metadata(item)["actions"]`` lists individual
provider actions with their IDs, titles, action types and optional
``show_in_browse`` flags. Each summary also carries ``refresh_on_success``,
``success_message_id`` and ``failure_message_id``. Callers can resolve these
IDs using the service's string tables. The original descriptors remain under
``["relations"]["actions"]``. SoCo does not execute these actions.

TuneIn's built-in account works without a credential provider:

.. code:: python

    radio = MusicService("TuneIn", device=speaker)
    stations = radio.search("stations", "KEXP")
    if stations:
        station = stations[0]
        print(radio.artwork_uri(station, size=200))
        speaker.group.coordinator.play_uri(station)

``album_art_uri`` retains the original URL or template. ``artwork_uri()``
uses the requested dimensions and the exact advertised substitution.
Use ``service.artwork_sizes()`` to discover sizes for a ratio template.
Pass ``browse_icon=True`` to either helper for the icon map. If the requested
ratio is unavailable, the service returns an empty URI. The lower-level
``PresentationMap.artwork_uri()`` leaves unmatched tokens intact.

Item layouts resolve localized templates while the original string tables
remain available. ``localized_strings()`` tries the requested locale, then
the same language, then English. Use ``strings.localized(tag, fallback=False)``
for an exact match. ``service.page_size`` defaults to 100. The presentation
map retains the original advertised value. When optional presentation
assets fail, the browse result exposes ``presentation_error`` alongside
the items.

Presentation map and strings
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Services may advertise an XML presentation map describing search categories,
display types, artwork sizes, quality badges, ratings and quick-skip rules,
and a JSON manifest that can also point at a localized ``strings`` document.
Both are parsed and exposed read-only:

.. code:: python

    pmap = service.get_presentation_map()     # None if not advertised
    print(pmap.search_variants())             # {category: [(variant, id)]}
    print(pmap.artwork_size_map, pmap.display_types)

    strings = service.get_strings()           # localized string tables
    print(strings.localized("en-US")["StartStation"])
    # "Start Station"

    resolved = pmap.resolve_strings(strings)  # StringIds -> display text
    print(resolved["menu_item_overrides"])

Installation
------------

SoCo requires Python 3.8 or newer.

Use pip:

``pip install soco``


SoCo depends on a number of Python packages. If you use pip to install SoCo,
the dependencies will be installed automatically for you. If not, you can inspect
the requirements in the `requirements.txt <https://github.com/SoCo/SoCo/blob/master/requirements.txt>`_
file.


Basic Usage
-----------

You can interact with a Sonos Zone Player through a SoCo object. If you know
the IP address of a Zone Player, you can create a SoCo object directly:

.. code:: python

    >>> from soco import SoCo
    >>> my_zone = SoCo('192.168.1.101')
    >>> my_zone.player_name
    Kitchen
    >>> my_zone.status_light = True
    >>> my_zone.volume = 6


But perhaps the easiest way is to use the module-level `discover` function.
This will find all the Zone Players on your network, and return a python
set containing them:

.. code:: python

    >>> from soco import discover
    >>> for zone in discover():
    ...        print(zone.player_name)
    Living Room
    Kitchen


If you prefer a list to a set:

.. code:: python

    >>> zone_list = list(discover())
    >>> zone_list
    [SoCo("192.168.1.101"), SoCo("192.168.1.102")]
    >>> zone_list[0].mute = True

Of course, you can also play music!

.. code:: python

    #!/usr/bin/env python
    from soco import SoCo

    if __name__ == '__main__':
        sonos = SoCo('192.168.1.102') # Pass in the IP of your Sonos speaker
        # You could use the discover function instead, if you don't know the IP

        # Pass in a URI to a media file to have it streamed through the Sonos
        # speaker
        sonos.play_uri(
            'https://ia801402.us.archive.org/20/items/TenD2005-07-16.flac16/TenD2005-07-16t10Wonderboy.mp3')

        track = sonos.get_current_track_info()

        print(track['title'])

        sonos.pause()

        # Play a stopped or paused track
        sonos.play()

Support
-------

If you need support for SoCo, feel free to open an issue or discussion on the `SoCo GitHub repository <https://github.com/SoCo/SoCo>`_.

Example Applications
--------------------

To show off what can be made with SoCo, a simple web application is included in
the ``examples`` folder.

.. figure:: https://github.com/SoCo/SoCo/raw/master/examples/webapp/screenshot.png
   :alt: Screenshot of web app

   Screenshot of web app


Features
--------

SoCo supports the following controls amongst others:

-  Play, Pause, Stop
-  Next track, Previous track
-  Volume get and set
-  Mute (or unmute)
-  Get current transport information (if speaker is
   playing, paused or stopped)
-  Get information about the currently playing track

   -  Track title
   -  Artist
   -  Album
   -  Album Art (if available)
   -  Track length
   -  Duration played (for example, 30 seconds into a 3 minute song)
   -  Playlist position (for example, item 5 in the playlist)
   -  Track URI

-  Receive events when the player state changes
-  Search for and play music items:

   -  Local music library
   -  Webradio via TuneIn and music services (note: some services have known issues — see Warning above)
   -  Saved Sonos favorites, favorite radio stations and shows

-  Switch the speaker’s source to line-in or TV input (if the Zone Player
   supports it)
-  Manage the Sonos queue:

   -  Get the items in the queue
   -  Add items to the queue
   -  Clear the queue
   -  Play a specific song from the queue

-  Join or unjoin speakers from a group
-  Put all Sonos speakers in a network into “party mode”.

-  Get or set alarms
-  Get or set sleep timers

-  Enable or disable surround speakers or subwoofer
-  Get information regarding a home theater setup:

   - If surround speakers or a subwoofer are paired
   - Which audio channel a given speaker handles

-  Get or set the speaker’s bass and treble EQ
-  Toggle the speaker’s loudness compensation, night mode and dialog mode
-  Toggle the white status light on the unit
-  Get the speaker’s information

   -  Zone Name
   -  Zone Icon
   -  UID (usually something like RINCON\_XXXXXXXXXXXXXXXXX)
   -  Serial Number
   -  Software version
   -  Hardware version
   -  MAC Address

-  Set the speaker’s Zone Name
-  Start a music library update and determine if one is in progress

SoCo also supports lower level access from Python to all Sonos services
(e.g. ContentDirectory or RenderingControl).


Related Projects
----------------

**Socos** is a command line tool for controlling Sonos devices. It is developed
in conjunction with SoCo, but in a `separate repository <https://github.com/SoCo/socos>`_.

**SoCo-CLI** (`soco-cli <https://github.com/avantrec/soco-cli>`_) is a powerful and
fully-featured command line tool suitable for use in scripts, scheduled tasks, etc. It
supports time-based and state-based actions, and repeated commands using loops. Audio
files on the local filesystem can be played back directly on Sonos from the command line.
Multi-household Sonos systems are supported.

Older Projects
^^^^^^^^^^^^^^

More of a Ruby fan? `Sam Soffes`_ built a `Ruby gem`_, though it is no longer maintained.

`Joel Björkman`_ built SoCo-Tk, a Sonos Controller GUI for Linux, though it is no longer maintained:
https://github.com/labero/SoCo-Tk.


License
-------

SoCo is released under the `MIT license`_.


.. _Sonos speakers: http://www.sonos.com/system/
.. _Music Hack Day Sydney: http://sydney.musichackday.org/2012/
.. _blog post: http://www.hirahim.com/blog/2012/04/29/dissecting-the-sonos-controller/
.. _Sam Soffes: https://github.com/soffes
.. _Ruby gem: https://github.com/soffes/sonos
.. _Joel Björkman: https://github.com/labero
.. _MIT license: http://www.opensource.org/licenses/mit-license.php
.. _Rahim Sonawalla: https://github.com/rahims/SoCo
.. _GitHub repository: https://github.com/SoCo/SoCo
.. _team of people: https://github.com/SoCo/SoCo/blob/master/AUTHORS.rst
.. _SoCo documentation: https://soco.readthedocs.io/en/latest/
