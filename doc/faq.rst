.. _faq:

Frequently Asked Questions
==========================

This page contains answers to a few commonly asked questions.

.. _faq_discovery_multicast:

Why does discovery fail in WSL2, Docker or other network environments?
----------------------------------------------------------------------

SoCo normally discovers Sonos devices using SSDP multicast. In some
network environments, such as WSL2 using NAT networking, Docker,
VPNs or routed networks, multicast discovery may fail even though
individual Sonos devices are reachable by IP address.

In these environments, the network interfaces visible to SoCo may
not correspond to the physical network on which the Sonos devices
are located.

If you know the subnet on which your Sonos devices are located,
you can explicitly specify it for network scanning::

    from soco import discover

    speakers = discover(
        allow_network_scan=True,
        networks_to_scan=["192.168.1.0/24"],
    )

Alternatively, if you know the IP address of a single Sonos device,
you can use that address instead of scanning an entire subnet::

    speakers = discover(
        allow_network_scan=True,
        networks_to_scan=["192.168.1.63"],
    )

Once a Sonos device has been found, SoCo retrieves the household
topology from that device. It is therefore not necessary to know
the IP addresses of all the devices in the household.

Both examples attempt normal multicast discovery first, falling
back to network scanning if necessary. To bypass multicast
discovery entirely, use :func:`~soco.discovery.scan_network`
directly::

    from soco.discovery import scan_network

    speakers = scan_network(networks_to_scan=["192.168.1.63"])

If multiple Sonos households are present (for example, a split S1/S2
system), network scanning stops by default after finding the first
Sonos device and returns only the zones in that device's household.

To discover multiple households, use ``multi_household=True`` with
a subnet covering the households or a known device address from
each household::

    speakers = scan_network(
        networks_to_scan=["192.168.1.63", "192.168.1.75"],
        multi_household=True,
    )

By default, both ``discover()`` and ``scan_network()`` return only
visible zones. To include invisible devices, such as secondary
speakers in stereo pairs and bonded surround speakers, specify
``include_invisible=True``.

Note that successful discovery does not necessarily mean that event
subscriptions will work. In environments using NAT networking, Sonos
devices may be unable to connect back to the SoCo host to deliver
events, even when the host can communicate with the devices.

For further details, see :func:`~soco.discovery.discover` and
:func:`~soco.discovery.scan_network`.

.. _faq_no_play_uri_from_music_service:

Why can't I play a URI from music service X with the :meth:`~soco.core.SoCo.play_uri` method?
---------------------------------------------------------------------------------------------

The :meth:`~soco.core.SoCo.play_uri` method is only for playing URIs
with un-restricted access such as podcasts, certain radio stations or
sound clips on webpages. In short, the
:meth:`~soco.core.SoCo.play_uri` method is for anything that will play
as a sound file in your browser without authentication.

To play music from a music service, you will need to go via the
:mod:`~soco.music_services.music_service` module. Here you can search
or browse to obtain music service items, which can be added to the
queue and played.

Why can't I add a URI from music service X to the queue with the :meth:`~soco.core.SoCo.add_uri_to_queue` method?
-----------------------------------------------------------------------------------------------------------------

See :ref:`faq_no_play_uri_from_music_service`.

Can I make my Sonos® speaker play music from my local hard drive with SoCo?
---------------------------------------------------------------------------

At the face of it, *no*. Sonos® devices can only play music that is
available on the network i.e. can be reached via a URI. So you have
two options:

1. You can share your local music folder onto the network and add it
   to the Sonos® library as a part of your music collection, which can
   then be searched, browsed and played with SoCo.
2. You can cheat and make Python serve the files on the fly and play
   them as URIs. The `play local files
   <https://github.com/SoCo/SoCo/blob/master/examples/play_local_files/play_local_files.py>`_ example shows one way in which this can be accomplished.

 .. warning:: Note that this example is meant as a convenient way to get
       started, but that no security precautions have been taken to
       e.g. prevent serving other files out into the local
       network. Take appropriate actions if this is a concern.

How can I save, then restore the previous playing Sonos state ?
---------------------------------------------------------------

This is useful for scenarios such as when you want to switch to radio,
an announcement or doorbell sound and then back to what was playing previously.
Documentation of the Snapshot :mod:`~soco.snapshot` module.

SoCo provides a snapshot module that captures the current state of a player and
then when requested re-instates that state. Examples of its use are:

 * `basic snap example  <https://github.com/SoCo/SoCo/blob/master/examples/snapshot/basic_snap.py>`_
 * `multi zone example  <https://github.com/SoCo/SoCo/blob/master/examples/snapshot/multi_zone_snap.py>`_
