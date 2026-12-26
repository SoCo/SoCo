.. _plugins:

Plugins
=======

Plugins can extend the functionality of SoCo.


Creating a Plugin
-----------------

To write a plugin, simply extend the class ``soco.plugins.SoCoPlugin``.  The
``__init__`` method of the plugin should accept a ``SoCo`` instance as the
first positional argument, which it should pass to its ``super`` constructor.

The class ``soco.plugins.example.ExamplePlugin`` contains an example plugin
implementation.


Using a Plugin
--------------

To use a plugin, it can be loaded and instantiated directly.

.. code-block:: python

    from soco.discovery import by_name
    from soco.plugins.example import ExamplePlugin

    # create a new plugin, pass the soco instance to it
    player = by_name('Living Room')
    if player is None:
        raise RuntimeError('Room unavailable')
    myplugin = ExamplePlugin(player.group.coordinator, 'a user')

    # do something with your plugin
    print('Testing', myplugin.name)
    myplugin.music_plugin_stop()


Alternatively a plugin can also be loaded by its name using
``SoCoPlugin.from_name()``.

.. code-block:: python

    from soco.plugins import SoCoPlugin

    # Reuse the player selected above.
    myplugin = SoCoPlugin.from_name('soco.plugins.example.ExamplePlugin',
                                    player.group.coordinator, 'some user')

    # do something with your plugin
    print('Testing', myplugin.name)
    myplugin.music_plugin_play()



The ``SoCoPlugin`` class
------------------------

See :class:`~soco.plugins.SoCoPlugin` for the plugin API and
:meth:`~soco.plugins.SoCoPlugin.from_name` for dynamic loading.
