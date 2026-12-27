.. _upnp_errors:

Handling UPnP errors
====================

When a speaker rejects a command, SoCo raises a
:class:`~soco.exceptions.SoCoUPnPException`. The exception carries the
UPnP error code the speaker returned, and its message already includes a
short description of that code, for example::

    UPnP Error 701 received: Transition not available from 192.168.1.171

The descriptions come from tables in :mod:`soco.services`: a common table for
the codes every UPnP service shares, and additional, service-specific
meanings for codes from 700 upwards. The same number can therefore mean
different things depending on which service raised it. For example, 701 is
"Transition not available" from AVTransport (playback control) but "No such
object" from ContentDirectory (browsing).

Catching errors
---------------

The code is available as ``error_code``. It is a **string**, not an
integer::

    from soco.exceptions import SoCoUPnPException

    try:
        speaker.pause()
    except SoCoUPnPException as error:
        if error.error_code == "701":
            pass  # Nothing to pause
        else:
            raise

``error_description`` holds the description on its own, and ``error_xml``
holds the full SOAP fault returned by the speaker.

Common error codes
------------------

These are the codes users most often run into. The list is not exhaustive.

.. list-table::
   :header-rows: 1
   :widths: 10 30 60

   * - Code
     - Meaning
     - Typical causes
   * - 402
     - Invalid Args
     - The arguments were not accepted. For example, some music service URIs
       passed to :meth:`~soco.core.SoCo.play_uri` without metadata.
   * - 701
     - Transition not available (playback)
     - :meth:`~soco.core.SoCo.pause` when nothing is playing, e.g. the
       speaker is stopped; :meth:`~soco.core.SoCo.next` or
       :meth:`~soco.core.SoCo.previous` on a stream that cannot skip;
       :meth:`~soco.core.SoCo.seek` when the source does not support
       seeking.
   * - 701
     - No such object (browsing)
     - Browsing a music library item that does not exist or cannot be
       browsed, e.g. :meth:`~soco.music_library.MusicLibrary.browse`.
   * - 711
     - Illegal seek target
     - :meth:`~soco.core.SoCo.seek` to a position or track that does not
       exist.
   * - 801
     - Already an alarm for this time
     - Saving an alarm that clashes with an existing one.
   * - 803
     - Duplicate favorite
     - Adding an item that is already a favorite with
       :meth:`Favorites.add() <soco.favorites.Favorites.add>`. SoCo raises
       :class:`~soco.exceptions.FavoritesAlreadyAddedError` instead.
   * - 805
     - Favorites list full
     - Adding a favorite when the list is at capacity. SoCo raises
       :class:`~soco.exceptions.FavoritesFullError` instead.

:class:`~soco.exceptions.FavoritesAlreadyAddedError` and
:class:`~soco.exceptions.FavoritesFullError` are subclasses of
:class:`~soco.exceptions.SoCoException`, not of
:class:`~soco.exceptions.SoCoUPnPException`. The original UPnP exception is
available as their ``__cause__``.

Commands sent to a speaker that is not its group's coordinator raise
:class:`~soco.exceptions.SoCoSlaveException` before anything is sent, rather
than a UPnP error.
