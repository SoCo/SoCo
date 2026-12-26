Controller features and queue behavior
======================================

Use the coordinator of the room or group you want to control. The following
comparison covers the local Python API. The official columns follow the
`Sonos feature table <https://support.sonos.com/en/article/supported-features-in-the-sonos-desktop-app>`_
and `queue guide <https://support.sonos.com/en-ca/article/add-tracks-to-the-queue>`_.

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
     - Combine service results with the coordinator’s queue methods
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
     - Partial. The caller supplies account details.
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

Pass the result to the group coordinator. Each example is independent.

.. code-block:: python

    player = room.group.coordinator
    player.add_to_queue(track)
    player.add_to_queue(track, as_next=True)
    player.play_now(track)
    player.play_now(album, start_index=2, shuffle=False)
    player.play_now(playlist, replace_queue=True)
    player.play_uri(station)

Play Next inserts after the active queue track and requests shuffle
priority. With another source selected, it inserts at the front. An explicit
one-based position overrides the automatic position. Play Now uses the
same placement by default. Pass ``after_current=False`` to append instead.

The speaker expands a collection. ``play_now()`` adds the zero-based
``start_index`` to the first inserted track's playback index. Replacement
clears the queue before insertion. Commands take effect independently,
so an insertion failure can leave an empty queue.

Provider flags such as ``can_play``, ``can_shuffle`` and
``can_add_to_favorites`` are available to the application. Resolving an
item does not check these permissions or change the queue.

Reading and editing the queue
-----------------------------

``iter_queue_items()`` advances by the number of items returned on each
page. Concurrent edits can cause skipped or repeated tracks. Applications
that need to track changes can read individual pages with ``get_queue()``
and pass an explicit ``update_id`` when editing.

.. code-block:: python

    titles = [track.title for track in player.iter_queue_items()]
    page = player.get_queue(max_items=2)
    if len(page) == 2:
        player.move_in_queue(0, 1, update_id=page.update_id)

Move, reorder and removal indices start at zero. SoCo forwards the requested
positions and update ID without reading the queue size or checking for
conflicts. The default update ID is zero. A speaker fault propagates to
the caller.

Saved Sonos playlists require the current playlist revision. If omitted,
SoCo reads it once before editing. An explicit value goes directly to
the speaker. To append multiple tracks, pass each returned revision to
the next call.

.. code-block:: python

    revision = None
    for track in tracks:
        revision = player.add_item_to_sonos_playlist(track, playlist, update_id=revision)

Working with provider pages
---------------------------

A home section contains a preview. Pass the section to
:meth:`~soco.music_services.music_service.MusicService.get_metadata`
to enumerate it, even when its reported total equals the preview length.
Keep the source row for navigation and use matching primary metadata for
details. An absent play or favorite flag means unknown. A service can
supply detail for a station even when it has no children.

A search can combine several routes, such as the catalog and the user's
library. The following example assumes the service advertises a tracks
category. It advances each route independently.

.. code-block:: python

    offsets = None
    while True:
        page = service.search("tracks", "jazz", variant_indices=offsets)
        for item in page:
            print(item.title, item.resource_type)
        offsets = page.next_variant_indices
        if all(value is None for value in offsets.values()):
            break

Each route's ``reported`` dictionary contains only the index, count and
total actually supplied. For a SOAP browse page use ``page.raw["reported"]``.
The normalized page can supply defaults when a field is absent. For a
complete playlist import, check the reported total and every page offset
before writing any tracks. Do not assume the requested page size was
consumed. The provider may filter out records or return additional ones.

Use ``service.refresh_if_changed()`` when checking an active view for
changes. The first call records the available catalog and favorites
versions. A later change clears cached configuration and returns true
so the caller can reload that view. A service can opt out with
``autoRefreshEnabled=false``. For an explicit reload, call
``service.invalidate_caches()`` and browse again.
See the `Sonos getLastUpdate contract <https://docs.sonos.com/docs/getlastupdate>`_.

SoCo reads recognized manifest fields regardless of schema version.
The caller decides whether to retry a failed metadata request. For SOAP
faults, inspect ``fault_code``, ``http_status`` and ``sonos_error``
separately. Some services return a SOAP fault with a successful HTTP status.
