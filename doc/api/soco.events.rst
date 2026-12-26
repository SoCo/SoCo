soco.events module
==================

.. automodule:: soco.events
    :member-order: bysource
    :members:

soco.events_base module
=======================

.. automodule:: soco.events_base
    :member-order: bysource
    :members:

soco.event_data module
======================

Use ``event.parsed`` for a fresh dictionary of decoded values. Notifications
can be partial. Check for a key before using it, even in an initial event.
The original strings and DIDL objects remain available in ``event.variables``.

For example, a RenderingControl notification can include only one channel::

    volume = event.parsed.get("volume", {})
    if "Master" in volume:
        print(volume["Master"])  # integer, including zero

ContentDirectory exposes ``favorites_update_id`` as an ``UpdateVersion`` and
``container_update_ids`` as a mapping of container IDs to counters. Compare
both the origin and counter when checking a favorites version.

For Queue notifications, ``event.parsed["queues"]`` maps each reported queue
ID (a string) to its changed fields. The top-level fields still describe
the first queue. Use ``Event.from_notify`` when replaying a captured body
to retain queue IDs. The legacy ``parse_event_xml`` dictionary omits them.

.. automodule:: soco.event_data
    :member-order: bysource
    :members:

soco.events_twisted module
==========================

.. automodule:: soco.events_twisted
    :member-order: bysource
    :members:

soco.events_asyncio module
==========================

.. automodule:: soco.events_asyncio
    :member-order: bysource
    :members:
