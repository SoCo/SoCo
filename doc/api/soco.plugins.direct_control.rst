Direct control
==============

Use the direct control plugin to identify the app controlling a room,
follow changes to its session, or hand off to an installed provider app.
SoCo's regular player methods still handle the speaker transport and queue.

Follow the active app
---------------------

Use one instance per coordinator. Feed it events in order from that
coordinator's AVTransport subscription. An event may change only the
suspended state. A change of app clears the previous account and state.

.. code-block:: python

    from soco.plugins.direct_control import DirectControl

    player = speaker.group.coordinator
    control = DirectControl(player)
    subscription = player.avTransport.subscribe()
    try:
        event = subscription.events.get(timeout=10)
        control.update(event)
        print(control.display_name, control.serial_number, control.suspended)
    finally:
        subscription.unsubscribe()

Pass subsequent events to the same object while subscribed. Explicitly
calling ``player.end_direct_control_session()`` disconnects the current
session. Unsubscribing only stops notifications.

Provider links
--------------

Sonos registers Spotify (9 and 12), Pandora (236) and Audible (239).
Registration identifies an application. It does not determine whether
the provider will accept a particular playback command.

.. code-block:: python

    from soco.plugins.direct_control import direct_control_app, get_application

    client = direct_control_app(service.account.service_id)
    if client:
        app = get_application(client)
        print(app.name, app.logo_url)
        url = control.handoff_url(app)

Only ``get_application`` contacts the public HTTPS application catalog.
Use ``DirectControlApp.from_catalog(client, data)`` with a local copy for
offline operation. The default profile follows the Mac link selection.
A mobile host can request ``platform="ios"`` or ``platform="android"``.
Use ``get_application.cache_clear()`` to refresh cached records.

The host controls external launches. Pass a function that checks the
destination and returns whether the OS accepted the URL. Call these
methods only in response to a user action. The room-aware link shares a
device identifier with the application. Search also shares the query.

.. code-block:: python

    app.launch(opener)  # Ordinary app launch with store fallback
    control.handoff(app, opener)  # Open for this group
    control.handoff(app, opener, query="artist")  # Search if advertised

An unavailable action returns False. An accepted URL does not establish
that the provider started streaming. The plugin does not launch an app
when it receives an event or reads a catalog entry.

Spotify Connect
---------------

.. code-block:: python

    from soco.plugins.direct_control import SpotifyConnect

    if SpotifyConnect.handles(service.account, item):
        print("Select this item in Spotify Connect")

    # Only when the user asks to continue the existing session
    SpotifyConnect(player).resume()

    # Select a Spotify playlist with the desktop player's HTTPS command
    SpotifyConnect(player).play(service.account, item)

Resume uses SOAP and leaves the Sonos queue intact.
``SpotifyConnect.play(account, item)`` sends the desktop HTTPS
``loadContainer`` request using the controller's configured key.
Certificate verification for speakers is deferred to global SoCo support.
This request uses HTTPS without verifying the speaker's certificate.
A successful response acknowledges selection. Check the speaker's
subsequent playback state to confirm that streaming began.
Pandora and Audible app registration does not imply a SOAP resume URI.

.. automodule:: soco.plugins.direct_control
    :members:
