soco.device_features module
===========================

These are the hardware features that a player reports in its device
description. Read them from :attr:`soco.SoCo.features`, using the names below as
keys:

.. code-block:: python

    if player.features["HDMI_EARC"]:
        print("eARC supported")

A value is `True` or `False` if the player reports the feature word, or `None`
if the word is missing or invalid. For example, S1 players don't report
``feature4``.

.. automodule:: soco.device_features
    :member-order: bysource
    :members:

Feature names
-------------

The names in each feature word, with their bit masks:

.. literalinclude:: ../../soco/device_features.py
    :language: python
    :start-at: FEATURE1_MAP = {
    :end-before: FEATURE_GROUP_TO_MAP = {
