Player capabilities
===================

Read :attr:`soco.SoCo.capabilities` to check the hardware features reported
by a player. SoCo reads the device description once and reuses the result
until you call ``player.get_speaker_info(refresh=True)``.

.. code-block:: python

    caps = player.capabilities
    if caps.is_airplay_capable:
        print("AirPlay enabled")
    if caps.supports_stereo_pair:
        print("Stereo pairing available")
    if caps.supports_voice:
        print("Voice service configured", player.voice_service_configured)

The flags describe individual players. Room configuration and the other
player can restrict which combinations work. In particular,

* ``supports_sub_output`` describes a wired output. ``is_subwoofer`` identifies
  the Sub itself. Use ``caps.has_subwoofer`` to check the room.
* ``supports_satellite`` includes Subs. Use ``can_be_surround`` for rear speakers.
* ``supports_ble`` describes Bluetooth Low Energy. Audio streaming support
  cannot be inferred from this flag.
* ``supports_self_trueplay`` describes self-tuning. Use ``player.trueplay``
  to check the tuning state.
* ``caps.is_home_theater_source`` includes Amp, as does the existing
  ``player.is_soundbar`` property. Use ``caps.is_soundbar`` for soundbars only.
* ``caps.is_airplay_capable`` reads the current AirPlay topology flag and
  returns ``None`` if the player omits it. It can trigger a topology request
  independently of the device description.

Missing hardware flags default to false. A reference to ``caps`` stays
current across description refreshes and topology updates.

Migrating existing code
-----------------------

The following player properties are deprecated since 0.34. Each still
forwards to the corresponding property on ``player.capabilities``.

================================  =========================================
Previous property                 Replacement
================================  =========================================
``player.is_soundbar``            ``caps.is_home_theater_source``
``player.is_subwoofer``           ``caps.is_subwoofer``
``player.has_subwoofer``          ``caps.has_subwoofer``
``player.is_arc_ultra_soundbar``  ``caps.is_arc_ultra_soundbar``
``player.is_ultra_soundbar``      ``caps.is_ultra_soundbar``
``player.supports_fixed_volume``  ``caps.supports_fixed_volume``
================================  =========================================

``caps.supports_fixed_volume`` asks the player via RenderingControl.
``caps.supports_fixed_output`` reads the cached hardware flag.

API reference
-------------

.. automodule:: soco.capabilities
    :members:
    :member-order: bysource
