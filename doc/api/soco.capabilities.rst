Player capabilities
===================

Read :attr:`soco.SoCo.capabilities` to check the hardware features reported
by a player. SoCo reads the device description once and reuses the result
until you call ``player.get_speaker_info(refresh=True)``.

.. code-block:: python

    caps = player.capabilities
    if caps.supports_stereo_pair:
        print("Stereo pairing available")
    if caps.supports_voice:
        print("Voice service configured", player.voice_service_configured)

The flags describe individual players. Room configuration and the other
player can restrict which combinations work. In particular,

* ``supports_sub_output`` describes a wired output. ``is_subwoofer`` identifies
  the Sub itself. Use ``player.has_subwoofer`` to check the room.
* ``supports_satellite`` includes Subs. Use ``can_be_surround`` for rear speakers.
* ``supports_ble`` describes Bluetooth Low Energy. Audio streaming support
  cannot be inferred from this flag.
* ``supports_self_trueplay`` describes self-tuning. Use ``player.trueplay``
  to check the tuning state.
* ``player.is_airplay_capable`` follows the current AirPlay topology flag.

Missing flags default to false. For older descriptions that omit a feature
word, SoCo retains model-name detection for home theater and Amp controls.

.. automodule:: soco.capabilities
    :members:
    :member-order: bysource
