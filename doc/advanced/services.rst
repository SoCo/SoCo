.. _upnp_services:

UPnP Services
=============

Sonos devices offer several UPnP services which are accessible from classes in
the :mod:`soco.services` module.

* :class:`soco.services.AlarmClock`
* :class:`soco.services.AudioIn`
* :class:`soco.services.MusicServices`
* :class:`soco.services.DeviceProperties`
* :class:`soco.services.SystemProperties`
* :class:`soco.services.ZoneGroupTopology`
* :class:`soco.services.GroupManagement`
* :class:`soco.services.QPlay`
* :class:`soco.services.ContentDirectory`
* :class:`soco.services.MS_ConnectionManager`
* :class:`soco.services.RenderingControl`
* :class:`soco.services.MR_ConnectionManager`
* :class:`soco.services.AVTransport`
* :class:`soco.services.VirtualLineIn`
* :class:`soco.services.Queue`
* :class:`soco.services.GroupRenderingControl`

All services take a :class:`soco.SoCo` instance as their first parameter.
They are also available directly on a SoCo instance, including
``groupManagement``, ``qPlay``, ``msConnectionManager``,
``mrConnectionManager``, ``virtualLineIn`` and ``queue``. The two ConnectionManager
services share an action description but have separate endpoints.
The presence of a service attribute does not guarantee that the player
supports every action offered by that service.

Inspecting
----------

To get a list of supported actions you can call the service's
:meth:`soco.services.Service.iter_actions`. It yields the service's actions
with their in_arguments (ie parameters to pass to the action) and out_arguments
(ie returned values).

Each action is an :class:`soco.services.Action` namedtuple, consisting
of ``name`` (a string), ``in_args`` (a list of
:class:`soco.services.Argument` namedtuples consisting of ``name`` and
``vartype``), and ``out_args`` (ditto), e.g.:

.. code-block:: python

    >>> import soco
    >>> device = soco.SoCo('192.168.1.102')
    >>> for action in device.avTransport.iter_actions():
    ...     print(action)
    ...
    SetAVTransportURI(InstanceID: ui4, CurrentURI: string, CurrentURIMetaData: string) -> {}
    ...

Actions are called as methods on the service, passing the in_args as a list
of ``(name, value)`` tuples. The out_args are returned as a dictionary, e.g.:

.. code-block:: python

    >>> device.avTransport.GetTransportInfo([('InstanceID', 0)])
    {'CurrentTransportState': 'STOPPED', 'CurrentTransportStatus': 'OK',
     'CurrentSpeed': '1'}

Events
------

You can subscribe to the events of a service using the
:meth:`soco.services.Service.subscribe` method. See :ref:`events` for details.
