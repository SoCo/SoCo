soco.music_library module
=========================

SoCo can add only shares that allow guest access and cannot change saved
credentials.

Adding a share registers the path with Sonos. To monitor indexing, subscribe
before making changes. Notifications can contain only the fields that changed.

.. code-block:: python

    from datetime import time

    def on_change(event):
        data = event.parsed
        if data.share_index_in_progress is not None:
            print("Indexing" if data.share_index_in_progress else "Idle")
        if data.share_index_last_error:
            print(data.share_index_last_error)

    subscription = speaker.contentDirectory.subscribe(callback=on_change)
    library = speaker.music_library
    share = library.add_library_share("//server/Music")
    library.daily_index_refresh_time = time(3, 0)

Call ``subscription.unsubscribe()`` when finished. Set
``library.daily_index_refresh_time = None`` to disable scheduled updates.

.. automodule:: soco.music_library
    :member-order: bysource
    :members:
