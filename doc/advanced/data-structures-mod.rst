.. _data_structure_mod:

The Music Library Data Structures
*********************************

This page contains a thorough introduction to the data structures used
for the music library items. The data
structures are implemented in the :py:mod:`soco.data_structures`
module and they are used to represent the metadata for music items,
such as music tracks, albums, genres and playlists.

Many music related items have a lot of metadata in common. For example, a music
track and an album may both have artist and title metadata. It is therefore
possible and useful to derive a hierarchy of items, and to implement them as a
class hierarchy. The hierarchy which Sonos has adopted is represented by the
`DIDL Lite xml schema <http://www.upnp.org/schemas/av/didl-lite-v2.xsd>`_ (DIDL
stands for 'Digital Item Description Language'). For more details, see the `UPnP
specifications (PDF)
<http://www.upnp.org/specs/av/UPnP-av-ContentDirectory-v1-Service.pdf>`_.

In the ``data_structures`` module, each class represents a particular DIDL-Lite
object and is illustrated in :ref:`the figure below <figure-inheritance>`. The
black lines are the lines of inheritance, going from left to right.

.. _figure-inheritance:

DIDL-Lite class hierarchy
=========================

.. inheritance-diagram:: soco.data_structures
   :parts: 1

Music library containers and items derive from
:class:`~soco.data_structures.DidlObject`. A
:class:`~soco.data_structures.DidlContainer` can hold other objects.
A :class:`~soco.data_structures.DidlItem` represents an individual entry.

An object has a title, item ID, parent ID and UPnP class. Metadata such
as the artist, album and cover image depends on the object and provider.
The ``resources`` list contains :class:`~soco.data_structures.DidlResource`
objects. Check for a resource before requesting its URI.

.. code-block:: python

    from soco.data_structures import to_didl_string

    for track in player.get_queue():
        if track.resources:
            print(track.title, track.get_uri())
        metadata = to_didl_string(track)

Use :func:`~soco.data_structures.from_didl_string` to parse a DIDL-Lite
document. It returns a list. Pass one or more objects to
:func:`~soco.data_structures.to_didl_string` to create a document.
