.. _getting_started:

Getting started
===============

This section will help you to quickly get started with *SoCo*.

.. _installation:

Installation
------------

*SoCo* requires Python 3.8 or newer. It can be installed either with
:ref:`pip <installation_pip>` (recommended) or :ref:`from source
<installation_manually>`.

.. _installation_pip:

From PyPI with pip
^^^^^^^^^^^^^^^^^^

The easiest way to install *SoCo* is to install it from `PyPI
<https://pypi.org/>`_ with the program `pip
<https://pip.pypa.io/en/stable/>`_. This can be done with the command:

.. code-block:: sh

   pip install soco

This will automatically take care of installing any dependencies you need.

.. _installation_manually:

Installation from source
^^^^^^^^^^^^^^^^^^^^^^^^

*SoCo* can also be installed from source, e.g. to try out the latest
development version. Clone the `SoCo repository on GitHub
<https://github.com/SoCo/SoCo>`_, move into the cloned folder and install it
with pip:

.. code-block:: sh

   git clone https://github.com/SoCo/SoCo.git
   cd SoCo
   pip install .

As with the installation from PyPI, pip will take care of installing the
dependencies listed in the ``requirements.txt`` file.

After installation check
^^^^^^^^^^^^^^^^^^^^^^^^

After installation, open a Python interpreter and check that :mod:`soco` can be
imported and that your Sonos® players can be discovered:

.. code-block:: python

   >>> import soco
   >>> soco.discover()
   {SoCo("192.168.0.16"), SoCo("192.168.0.17"), SoCo("192.168.0.10")}

.. note::

    If discovery fails in environments such as WSL2 or Docker,
    see :ref:`faq_discovery_multicast` for alternative discovery methods.

.. _tutorial:

Tutorial
--------

*SoCo* allows you to control your Sonos sound system from a Python program. For
a quick start have a look at the `example applications
<https://github.com/SoCo/SoCo/tree/master/examples>`_ that come with the
library.


Discovery
^^^^^^^^^

For discovering the Sonos devices in your network, use :meth:`soco.discover`.

.. code-block:: python

    >>> import soco
    >>> speakers = soco.discover()

It returns a :class:`set` of :class:`soco.SoCo` instances, each representing a
speaker in your network.


Music
^^^^^

You can use those SoCo instances to inspect and interact with your speakers.

.. code-block:: python

    >>> speaker = speakers.pop()
    >>> speaker.player_name
    'Living Room'
    >>> speaker.ip_address
    '192.168.0.129'

    >>> speaker.volume
    10
    >>> speaker.volume = 15
    >>> speaker.play()


See :class:`soco.SoCo` for all methods that are available for a speaker.
