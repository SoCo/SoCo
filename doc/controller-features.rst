Controller features and queue behavior
======================================

Use the coordinator of the room or group you want to control. The following
comparison covers the local Python API. The official columns follow the
`Sonos feature table <https://support.sonos.com/en/article/supported-features-in-the-sonos-desktop-app>`_
and `queue guide <https://support.sonos.com/en-ca/article/add-tracks-to-the-queue>`_.
The Android SDK comparison below refers to the separate Python project
``android-sonos-api``. It is independent of the official Android application.

.. list-table::
   :header-rows: 1
   :widths: 30 12 14 44

   * - Task
     - Android
     - Desktop
     - SoCo
   * - Connect to an existing system, group rooms and control playback
     - Yes
     - Yes
     - Discovery, groups, transport and volume controls
   * - Play Now, Play Next, append, replace, or play in another room
     - Yes
     - Yes
     - Configured browser and physical queue, subject to provider support
   * - Reorder, remove and clear tracks
     - Yes
     - Yes
     - Queue methods on the coordinator
   * - Browse services and search
     - Yes
     - Yes
     - Per-service browse, provider search routes and presentation metadata
   * - Add and manage household service accounts
     - Yes
     - Yes
     - Partial. Browser uses accounts supplied by the caller.
   * - Manage local library shares and index
     - Yes
     - Yes
     - List and delete shares, refresh index and browse
   * - Rename rooms and create stereo pairs
     - Yes
     - No
     - Player name and stereo pair methods on supported devices
   * - Set up a household, provision products or transfer ownership
     - Yes
     - No
     - No complete setup workflow

Choosing a playback path
------------------------

For a configured ``MusicServiceBrowser``, choose one of these independent
operations. The first two leave the transport alone.

.. code-block:: python

    first, count = browser.add_to_queue(track)
    first, count = browser.add_to_queue(album, as_next=True)
    browser.play_now(track, device=room.group.coordinator)
    browser.play_now(playlist, replace_queue=True)
    browser.play_container(album, start_index=2, shuffle=False)

Play Next requests the position after the active queue track and sets the
speaker's shuffle priority flag. With another source selected, insertion is
at position one. Play Now inserts and starts playback. By contrast,
``play_container`` appends by default and can start at a specified offset.
For a browsable show, supply an episode offset. For a station use
``browser.play(station)``, which sets the source directly.

Replacement is a sequence of speaker requests. An insertion can succeed
even if the later checks fail. On failure, refresh the queue before retrying.
The browser checks the first position, length and, when supplied by the
speaker, the insertion revision. Some speakers omit that revision. A
concurrent edit that preserves length can then escape detection. Avoid
simultaneous replacements from multiple controllers.

Reading and editing a queue
---------------------------

``iter_queue_items`` advances by the actual page length. If a later page
reports a different revision or length it raises ``SoCoException``. Discard
any partial view and start again. For an edit based on a displayed page,
pass that page's update ID to the speaker. Zero requests the current revision.

.. code-block:: python

    player = room.group.coordinator
    titles = [item.title for item in player.iter_queue_items(page_size=50)]
    page = player.get_queue(max_items=2)
    if len(page) == 2:
        player.move_in_queue(0, 1, update_id=page.update_id)

Insertion positions are one-based, with zero for append. Playback, movement
and removal indexes are zero-based. Fetch a fresh revision after an edit.

Differences from android-sonos-api
----------------------------------

* Its ``sonos/content/local_queue.py`` reads the selected source and track
  before inserting next. SoCo uses the same placement rules. Both rely on
  the speaker for actual playback and provider access.
* Its ``sonos/content/_queues.py`` and ``_watches.py`` include asynchronous
  cloud and local queue operations and watches. SoCo provides local queue
  requests and UPnP subscriptions. A local revision does not identify a
  cloud queue.
* Its ``sonos/content/_search.py`` includes cross-service iteration and
  recent searches. SoCo exposes each provider's results. Keep separate
  offsets for the routes in ``variant_pages`` and pass them as
  ``variant_indices``. A provider may return more rows than requested.
* The official app's cloud ranking, menus, provider-specific actions and
  Spotify Connect session control are outside the configured browser's
  direct playback path. A working browse result alone does not establish
  playback rights.

Working with provider pages
---------------------------

A home section contains a preview. Pass the section to
:meth:`~soco.music_services.browser.MusicServiceBrowser.get_metadata`
to enumerate it, even when its reported total equals the preview length.
Keep the source row for navigation and use matching primary metadata for
details. An absent play or favorite flag means unknown. A service can
supply detail for a station even when it has no children.

A search can combine several routes, such as the catalog and the user's
library. The following example assumes the service advertises a tracks
category. It advances each route independently. It stops on a gap so
the caller can keep the accepted pages and display a warning.

.. code-block:: python

    offsets = None
    while True:
        page = browser.search("tracks", "jazz", variant_indices=offsets)
        if page.pagination_error == "wrong-page":
            print("The provider skipped a page.")
            break
        for item in page.items:
            print(item.title, item.resource_type)
        if page.pagination_error:
            print("The provider stopped before the reported total.")
            break
        offsets = page.next_variant_indices
        if not any(value is not None for value in offsets.values()):
            break

Each route's ``reported`` dictionary contains only the index, count and
total actually supplied. For a SOAP browse page use ``page.raw["reported"]``.
The normalized page can supply defaults when a field is absent. For a
complete playlist import, check the reported total and every page offset
before writing any tracks. Do not assume the requested page size was
consumed. The provider may filter out records or return additional ones.

Use ``browser.refresh_if_changed()`` when checking an active view for
changes. The first call records the available catalog and favorites
versions. A later change clears cached configuration and returns true
so the caller can reload that view. A service can opt out with
``autoRefreshEnabled=false``. For an explicit reload, call
``browser.invalidate_caches()`` and browse again.
See the `Sonos getLastUpdate contract <https://docs.sonos.com/docs/getlastupdate>`_.

The browser accepts manifest versions through 1.0. It also accepts omitted
versions for legacy compatibility. An explicit malformed or unsupported
version raises :class:`~soco.exceptions.MusicServiceException`. For SOAP
faults, inspect ``fault_code``, ``http_status`` and ``sonos_error``
separately. Some services return a SOAP fault with a successful HTTP status.
