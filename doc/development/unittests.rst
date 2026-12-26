Unit and integration tests
**************************

There are two sorts of tests written for the ``SoCo`` package. Unit tests
implement elementary checks of whether the individual methods produce the
expected results. Integration tests check that the package as a whole is able to
interface properly with the Sonos hardware. Such tests are especially useful
during re-factoring and to check that already implemented functionality
continues to work past updates to the Sonos units' internal software.

Both kinds of tests are run with `pytest <https://docs.pytest.org/>`_ and live
in the :file:`tests` directory.

Setting up your environment
===========================

Install *SoCo* from your git checkout in editable mode, together with the
development dependencies (which include pytest), by running the following
commands from the root of the checkout:

.. code-block:: sh

    pip install -e .
    pip install -r requirements-dev.txt

Running the unit tests
======================

Change to the root directory of the checkout and run:

.. code-block:: sh

    pytest

pytest will discover and run all the tests. To run a single test module, or a
single test, pass its path:

.. code-block:: sh

    pytest tests/test_core.py
    pytest tests/test_core.py::test_only_on_master_true

See the `pytest documentation <https://docs.pytest.org/en/stable/how-to/usage.html>`_
for other ways of selecting and running tests.

Running the integration tests
=============================

Integration tests are marked with ``@pytest.mark.integration`` (or a
module-level ``pytestmark = pytest.mark.integration``) and are skipped unless
the IP address of a Sonos® unit is supplied with the ``--ip`` option:

.. code-block:: sh

    pytest --ip 192.168.0.110 tests/test_integration.py

where the IP address should be replaced with the IP address of the Sonos® unit
you want to use for the tests. The unit must be playing, with at least one item
in its queue, when the tests are started.

.. warning::

   Use a dedicated test room. The hardware fixture saves a temporary
   playlist, clears and rebuilds the queue, and restarts playback. Some
   tests change volume, equalization, favorites and playlists. An interrupted
   run may leave those changes in place. For offline tests only, run
   ``python -m pytest -m "not integration"``.

Writing unit tests
==================

Unit tests go in modules named ``test_*.py`` in the :file:`tests` directory,
usually one module per *SoCo* module under test (e.g. :file:`tests/test_core.py`
for :mod:`soco.core`). Tests are plain pytest test functions or classes.

Unit tests must not access the network. :file:`tests/conftest.py` provides
helpers for this:

* The ``moco`` fixture gives a :class:`soco.SoCo` instance whose UPnP
  services are replaced by mocks, so that calls to them can be checked
  without contacting a real device.
* The ``DataLoader`` class loads test data (XML and JSON files) from a
  subdirectory of :file:`tests/data`. Put larger test data, such as XML
  responses and DIDL strings, in files there rather than in inline strings.

Special test design consideration for *SoCo*
--------------------------------------------

*SoCo* is developed purely by volunteers in their spare time. This
leads to some special considerations when designing integration tests.

First off, volunteers will usually not have extra Sonos® units
dedicated for testing. For this reason the integration tests should be
developed in such a way that they can be run on units in use and with people
around, so e.g. setting the volume to max should be avoided.

Second, being developed in people's spare time, the development is
likely a recreational activity that might just be accompanied by
music from the same unit that is being tested. For this reason, that
unit should be left in the same state after the tests as it was
before. That means that the queue, play state, sound settings
etc. should be restored after the testing is complete.
