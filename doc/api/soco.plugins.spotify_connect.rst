Spotify Connect
===============

Use the Spotify Connect plugin to start a Spotify container on a Sonos group
or resume an existing Spotify Connect session.

Start playback
--------------

Create the plugin with a player or group coordinator. Pass a Spotify URI and
the numeric Sonos account serial for the linked Spotify account:

.. code-block:: python

    from soco import SoCo
    from soco.plugins.spotify_connect import SpotifyConnect

    player = SoCo("192.168.1.42")
    SpotifyConnect(player).play(
        "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M",
        account_serial=127,
    )

``account_serial`` is the Sonos Spotify account number, not a Spotify
username or password.

Finding ``account_serial``
~~~~~~~~~~~~~~~~~~~~~~~~~~

The serial is the ``sn`` value Sonos uses for that music-service account.
As suggested in `SoCo issue #922 <https://github.com/SoCo/SoCo/issues/922>`_,
play something from the account in the Sonos app and inspect the URI SoCo
reports:

.. code-block:: python

    track = speaker.get_current_track_info()
    print(track["uri"])
    # e.g. ...?sid=12&flags=8224&sn=127

The ``sn`` value is the serial (``127`` in this example). For Direct
Control/VLI playback the track URI is ``x-sonos-vli:...``, so look at the
resource URI inside ``track["metadata"]`` instead; it contains
``...&amp;sn=127``. Automatic account discovery is proposed in the unmerged
SoCo PR #1010 and is not part of this standalone plugin.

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

Resume uses SOAP, leaves the Sonos queue intact, and lets Spotify control the
account and playback context.

.. automodule:: soco.plugins.spotify_connect
    :members:
