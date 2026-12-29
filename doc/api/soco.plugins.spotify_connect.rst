Spotify Connect
===============

Use the Spotify Connect plugin to start a Spotify container on a Sonos group
or resume an existing Spotify Connect session.

Start playback
--------------

Create the plugin with a player or group coordinator. Pass a Spotify URI or an
``open.spotify.com`` link. The player uses its default Spotify account unless
you select one:

.. code-block:: python

    from soco import SoCo
    from soco.plugins.spotify_connect import SpotifyConnect

    player = SoCo("192.168.1.42")
    SpotifyConnect(player).play("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M")

For an individual track, pass its URI or link in the same way:

.. code-block:: python

    SpotifyConnect(player).play("spotify:track:4uLU6hMCjMI75M1A2tKUQC")

The player resolves the track through Spotify Connect. Playback remains
subject to the linked account's Spotify playback permissions.

To select a particular linked account, pass its numeric Sonos account
serial as ``account_serial``.

Finding ``account_serial``
~~~~~~~~~~~~~~~~~~~~~~~~~~

The serial is the ``sn`` value Sonos uses for that music-service account.
As suggested in `SoCo issue #922 <https://github.com/SoCo/SoCo/issues/922>`_,
play something from the account in the Sonos app and inspect the URI SoCo
reports:

.. code-block:: python

    track = player.get_current_track_info()
    print(track["uri"])
    # e.g. ...?sid=12&flags=8224&sn=127

Here ``sn=127`` identifies the account and ``sid=12`` identifies the service.
These numbers are independent. If the group coordinator lists both Spotify
services, pass the ``sid`` from the same URI explicitly:

.. code-block:: python

    SpotifyConnect(player).play(
        "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
        account_serial=127,
        service_id=12,
    )

If the coordinator lists a single Spotify service, the plugin selects it
automatically. A direct control URI (``x-sonos-vli:...``) may lack both
values. Check the resource URI in the track metadata or play a track
through the Sonos app using the desired account.

The request sends the desktop HTTPS ``loadContainer`` command with the only
required header, ``X-Sonos-Api-Key``. A successful response acknowledges the
command; check the player's transport state to confirm playback started.

The local player API requires the ``X-Sonos-Api-Key`` header; SoCo sends the
fixed client identifier ``SOCO-DIRECTPLAY``. The request uses HTTPS without
verifying the speaker certificate.

Resume
------

To resume an existing Spotify Connect session without choosing a new
container:

.. code-block:: python

    SpotifyConnect(player).resume()

The plugin selects the coordinator's Spotify source with SOAP and requests
playback. It does not save a track, position or account. The result depends
on the Spotify context still available to the player. A successful SOAP
response alone does not mean that the previous track resumed.

Pause and transport controls
----------------------------

For an active Connect session, use the normal SoCo transport methods:

.. code-block:: python

    player.pause()
    player.play()
    player.next()

``player.play()`` resumes whichever source is currently selected. In
contrast, ``SpotifyConnect.resume()`` switches the coordinator back to the
Spotify virtual line-in source before sending Play. Use ``resume()`` when
another source has taken over; use ``player.play()`` for an ordinary pause.

On tested S2 players, ``player.stop()`` on a Connect session leaves the
transport in ``PAUSED_PLAYBACK`` rather than ``STOPPED``. Use ``player.pause()``
for normal pause control.

Playback actions depend on the Spotify account and context. For example, a
Free account may disallow seeking, skip-to-previous or disabling shuffle.
The Sonos queue's play mode (``player.play_mode``, ``player.repeat`` and
``player.shuffle``) does not control an active Spotify Connect session.

Unlike ShareLink, neither operation adds items to the Sonos queue. Use
ShareLink when you want to build a Sonos queue. Spotify Free accounts cannot
play Spotify content from the Sonos queue on the tested firmware; use
``SpotifyConnect.play()`` for Spotify playback.

The plugin has been tested on S2. S1 compatibility is unverified.

.. automodule:: soco.plugins.spotify_connect
    :members:
