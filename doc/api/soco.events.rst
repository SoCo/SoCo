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

The ``event.parsed`` property returns an :class:`~soco.event_data.EventData`
object for this notification. Missing values default to ``None``. A volume
of zero and a mute value of ``False`` are valid updates::

    data = event.parsed
    if data.volume is not None:
        print(data.volume)
    if data.mute is not None:
        print(data.mute)

For RenderingControl, ``volume``, ``mute`` and ``loudness`` describe the master
channel. The ``balance`` pair is available when both LF and RF are present.
Use ``data.volume_channels`` for individual channels in a partial update.
GroupRenderingControl reports ``volume`` and ``mute`` for the group.

AVTransport exposes ``play_mode``, ``shuffle``, ``repeat`` and ``cross_fade``
with the same meanings as the corresponding speaker properties. Reading
an event never polls the speaker or fills gaps from earlier notifications.
The original strings and DIDL objects remain available in ``event.variables``.

ContentDirectory exposes ``favorites_update_id`` as an ``UpdateVersion`` and
``container_update_ids`` as a mapping of container IDs to counters. Compare
both the origin and counter when checking a favorites version.

For Queue notifications, ``event.parsed.queues`` maps each reported queue
ID (a string) to a :class:`~soco.event_data.QueueData` object.
The top-level fields describe the first queue. Use ``Event.from_notify``
when replaying a captured body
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
