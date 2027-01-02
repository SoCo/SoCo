soco.music_services package
===========================

Service logos
-------------

For a music service instance, use ``get_logo_url()`` to select one image::

    from soco.music_services import MusicService

    service = MusicService("Spotify")
    icon = service.get_logo_url("square:medium")
    logo = service.get_logo_url("AttributionFullLogo")

The default placement is ``square``. SoCo checks the requested placement and
its parent, such as ``square`` for ``square:medium``. Higher priority wins.
On a tie, SoCo keeps the first URL from the more specific placement.
If neither placement is available, the method returns ``None``.

For the full catalog, use ``MusicService.get_service_logos()``. This requires
no speaker or account. The keys are service type strings, and each placement
maps to a list of URLs. SoCo caches the catalog for five minutes and does
not download the images::

    logos = MusicService.get_service_logos()
    placements = logos.get(service.service_type, {})
    for placement, urls in placements.items():
        print(placement, urls)

.. note::

   The catalog comes from Sonos's website, not the speaker, so these methods
   need internet access. It isn't a documented Sonos API, and could change or
   be withdrawn. The download is over 1 MB, so save the URLs you need instead
   of looking them up repeatedly.

Submodules
----------

.. toctree::

   soco.music_services.accounts
   soco.music_services.token_store
   soco.music_services.music_service

