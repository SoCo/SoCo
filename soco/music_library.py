"""Access to the Music Library.

The Music Library is the collection of music stored on your local network.
For access to third party music streaming services, see the
:mod:`soco.music_services` package."""

import logging
from datetime import datetime
from urllib.parse import quote as quote_url, urlsplit

from . import discovery
from .data_structures import (
    DidlContainer,
    DidlMusicAlbum,
    DidlObject,
    DidlResource,
    SearchResult,
    to_didl_string,
)
from .data_structures_entry import from_didl_string
from .exceptions import SoCoException, SoCoUPnPException
from .utils import url_escape_path, really_unicode, camel_to_underscore

_LOG = logging.getLogger(__name__)

# URI schemes for which Sonos uses its music service artwork resolver.
_SERVICE_ARTWORK_URI_PREFIXES = (
    "x-sonos-http:",
    "x-sonosprog-http:",
    "x-sonos-mms:",
    "x-sonosprog-mms:",
    "x-sonosapi-stream:",
    "x-sonosapi-hls:",
    "x-sonosapi-hls-static:",
    "x-sonosapi-radio:",
    "x-sonosapi-rtrecent:",
    "x-sonos-spotify:",
    "x-sonosprog-spotify:",
)


_FAVORITE_CATEGORIES = (
    "all",
    "shortcuts",
    "albums",
    "tracks",
    "playlists",
    "stations",
    "audiobooks",
    "shows",
    "misc",
)


def _browse(content_directory, item_id, browse_flag, start, max_items):
    """Send a ContentDirectory Browse request and return the raw response."""
    return content_directory.Browse(
        [
            ("ObjectID", item_id),
            ("BrowseFlag", browse_flag),
            ("Filter", "*"),
            ("StartingIndex", start),
            ("RequestedCount", max_items),
            ("SortCriteria", ""),
        ]
    )


def _album_search(item_id):
    """Build a title search in the album's original library category.

    BrowseMetadata can drop the compilation class or use a disambiguating
    artist as the album title. Keep the original escaping and empty segments.
    """
    category, *parts = item_id.split("/")
    if not parts or not parts[-1]:
        return None
    if category == "A:ALBUM":
        return "A:ALBUM:" + parts[0]

    # Genre adds an artist level, which is empty when browsing All.
    if (category == "A:GENRE" and len(parts) == 3) or (
        category in ("A:ARTIST", "A:ALBUMARTIST", "A:COMPOSER") and len(parts) == 2
    ):
        parent, title = item_id.rsplit("/", 1)
        return parent + ":" + title
    return None


class MusicLibrary:
    """The Music Library."""

    # Key words used when performing searches
    SEARCH_TRANSLATION = {
        "artists": "A:ARTIST",
        "album_artists": "A:ALBUMARTIST",
        "albums": "A:ALBUM",
        "genres": "A:GENRE",
        "composers": "A:COMPOSER",
        "tracks": "A:TRACKS",
        "playlists": "A:PLAYLISTS",
        "share": "S:",
        "sonos_playlists": "SQ:",
        "categories": "A:",
        "sonos_favorites": "FV:2",
        "radio_stations": "R:0/0",
        "radio_shows": "R:0/1",
    }

    # pylint: disable=invalid-name, protected-access
    def __init__(self, soco=None):
        """
        Args:
            soco (`SoCo`, optional): A `SoCo` instance to query for music
                library information. If `None`, or not supplied, a random
                `SoCo` instance will be used.
        """
        self.soco = soco if soco is not None else discovery.any_soco()
        self.contentDirectory = self.soco.contentDirectory

    def build_album_art_full_uri(self, url):
        """Ensure an Album Art URI is an absolute URI.

        Args:
            url (str): the album art URI.

        Returns:
            str: An absolute URI.
        """
        # Add on the full album art link, as the URI version
        # does not include the ipaddress
        if not url.startswith(("http:", "https:")):
            url = self.soco.base_url + url
        return url

    def build_track_album_art_uri(self, track_uri):
        """Build the speaker's artwork URL for a track's playback URI.

        Prefer an artwork URI supplied in the track metadata when available.

        Args:
            track_uri (str): The track's playback URI.

        Returns:
            str or None: An absolute artwork URI, or None for an unsupported
            Windows Media Player URI. Artwork availability is not checked.
        """
        uri = urlsplit(track_uri)
        mode = ""
        if uri.netloc.endswith(".x-udn"):
            if uri.scheme != "http" or not uri.path.startswith("/WMPNSSv"):
                return None
            mode = "m=1&"
            track_uri += "?albumArt=true"
        elif track_uri.startswith(_SERVICE_ARTWORK_URI_PREFIXES):
            mode = "s=1&"
        return self.build_album_art_full_uri(
            f"/getaa?{mode}u={quote_url(track_uri, safe='')}"
        )

    def _update_album_art_to_full_uri(self, item):
        """Update an item's Album Art URI to be an absolute URI.

        Args:
            item: The item to update the URI for
        """
        if getattr(item, "album_art_uris", None):
            item.album_art_uris = [
                self.build_album_art_full_uri(uri) if uri else uri
                for uri in item.album_art_uris
            ]
        elif getattr(item, "album_art_uri", False):
            item.album_art_uri = self.build_album_art_full_uri(item.album_art_uri)

    def get_artists(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='artists'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        """
        args = tuple(["artists"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_album_artists(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='album_artists'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        """
        args = tuple(["album_artists"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_albums(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='albums'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        """
        args = tuple(["albums"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_genres(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='genres'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        """
        args = tuple(["genres"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_composers(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='composers'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        """
        args = tuple(["composers"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_tracks(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='tracks'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        """
        args = tuple(["tracks"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_playlists(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='playlists'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.

        Note:
            The playlists that are referred to here are the playlists imported
            from the music library, they are not the Sonos playlists.

        """
        args = tuple(["playlists"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_sonos_favorites(
        self,
        start=0,
        max_items=100,
        full_album_art_uri=False,
        search_term=None,
        subcategories=None,
        complete_result=False,
        *,
        category=None,
    ):
        """Browse Sonos Favorites, optionally filtered by the speaker.

        Set ``category`` to ``all``, ``shortcuts``, ``albums``, ``tracks``,
        ``playlists``, ``stations``, ``audiobooks``, ``shows`` or ``misc``.
        Omit it to browse the favorites root. A category cannot be combined
        with ``search_term`` or ``subcategories``.

        See :meth:`get_music_library_information` for the other arguments.
        """
        if category is not None:
            if category not in _FAVORITE_CATEGORIES:
                raise ValueError(f"Unknown Sonos Favorites category: {category!r}")
            if search_term is not None or subcategories is not None:
                raise ValueError(
                    "Cannot combine category with search_term or subcategories"
                )
            # The speaker expects FV:2/:stations, with a slash before the colon.
            subcategories = [""]
            search_term = category
        return self.get_music_library_information(
            "sonos_favorites",
            start=start,
            max_items=max_items,
            full_album_art_uri=full_album_art_uri,
            search_term=search_term,
            subcategories=subcategories,
            complete_result=complete_result,
        )

    def get_favorite_radio_stations(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='radio_stations'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.
        """
        args = tuple(["radio_stations"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_favorite_radio_shows(self, *args, **kwargs):
        """Convenience method for `get_music_library_information`
        with ``search_type='radio_shows'``. For details of other arguments,
        see `that method
        <#soco.music_library.MusicLibrary.get_music_library_information>`_.
        """
        args = tuple(["radio_shows"] + list(args))
        return self.get_music_library_information(*args, **kwargs)

    def get_music_library_information(
        self,
        search_type,
        start=0,
        max_items=100,
        full_album_art_uri=False,
        search_term=None,
        subcategories=None,
        complete_result=False,
    ):
        """Retrieve music information objects from the music library.

        This method is the main method to get music information items, like
        e.g. tracks, albums etc., from the music library with. It can be used
        in a few different ways:

        The ``search_term`` argument limits the results to items matching
        that string, so e.g. calling::

            get_music_library_information('artists', search_term='Metallica')

        will return the artists that match the term 'Metallica'. The matching
        is done by the Sonos speaker, not by SoCo. It is a case- and
        accent-insensitive substring match anywhere in the name, so e.g.
        'lock' matches 'A Flock Of Seagulls' and 'andre' matches 'André
        Previn'. It is not a fuzzy search: misspellings and reordered words
        don't match. (Checked on S1 and S2 software.) Pass ``search_term``
        as a keyword argument, as shown: in the ``get_artists``,
        ``get_albums`` etc. shortcuts, the first positional argument is
        ``start``.

        Using the ``subcategories`` argument, will jump directly into that
        subcategory of the search and return results from there. So e.g.
        knowing that among the artists is one called 'Metallica', calling::

            get_music_library_information('artists',
                                          subcategories=['Metallica'])

        will jump directly into the 'Metallica' sub category and return the
        albums associated with Metallica and::

            get_music_library_information('artists',
                                          subcategories=['Metallica', 'Black'])

        will return the tracks of the album 'Black' by the artist 'Metallica'.
        The order of sub category types is: Genres->Artists->Albums->Tracks.
        It is also possible to combine the two, to search within a sub
        category.

        The ``start``, ``max_items`` and ``complete_result`` arguments all
        have to do with paging of the results. By default the searches are
        always paged, because there is a limit to how many items we can get at
        a time. This paging is exposed to the user with the ``start`` and
        ``max_items`` arguments. So calling::

            get_music_library_information('artists', start=0, max_items=100)
            get_music_library_information('artists', start=100, max_items=100)

        will get the first and next 100 items, respectively. It is also
        possible to ask for all the elements at once::

            get_music_library_information('artists', complete_result=True)

        This will perform the paging internally and simply return all the
        items.

        Args:

            search_type (str):
                The kind of information to retrieve. Can be one of:
                ``'artists'``, ``'album_artists'``, ``'albums'``,
                ``'genres'``, ``'composers'``, ``'tracks'``, ``'share'``,
                ``'sonos_playlists'``, or ``'playlists'``, where playlists
                are the imported playlists from the music library.
            start (int, optional): starting number of returned matches
                (zero based). Default 0.
            max_items (int, optional): Maximum number of returned matches.
                Default 100.
            full_album_art_uri (bool):
                whether the album art URI should be absolute (i.e. including
                the IP address). Default `False`.
            search_term (str, optional):
                a string used to limit the results to matching items. The
                Sonos speaker matches it as a case- and accent-insensitive
                substring of the name. If used in combination
                with subcategories, the search is performed in the
                subcategory.
            subcategories (list, optional):
                A list of strings that indicate one or more subcategories to
                dive into.
            complete_result (bool): if `True`, will disable
                paging (ignore ``start`` and ``max_items``) and return all
                results for the search.

        Warning:
            Getting e.g. all the tracks in a large collection might
            take some time.


        Returns:
            `SearchResult`: an instance of `SearchResult`.

        Note:
            * The maximum number of results may be restricted by the unit,
              presumably due to transfer size consideration, so check the
              returned number against that requested.

            * The playlists that are returned with the ``'playlists'`` search,
              are the playlists imported from the music library, they
              are not the Sonos playlists.

        Raises:
            `SoCoException` if a complete search returns an empty page
            while the speaker still reports more matches.
        """
        search = self.SEARCH_TRANSLATION[search_type]

        # Add sub categories
        # sub categories are not allowed when searching shares
        if subcategories is not None and search_type != "share":
            for category in subcategories:
                search += "/" + url_escape_path(really_unicode(category))
        # Add the search term
        if search_term is not None:
            if search_type == "share":
                # Don't insert ":" and don't escape "/" (so can't use url_escape_path)
                search += quote_url(really_unicode(search_term).encode("utf-8"))
            else:
                search += ":" + url_escape_path(really_unicode(search_term))

        item_list = []
        while True:
            # Change start and max for complete searches
            if complete_result:
                start, max_items = len(item_list), 100000

            # Try and get this batch of results
            try:
                response, metadata = self._music_lib_search(search, start, max_items)
            except SoCoUPnPException as exception:
                # 'No such object' UPnP errors
                if exception.error_code == "701":
                    return SearchResult([], search_type, 0, 0, None)
                else:
                    raise exception

            # Parse the results
            items = from_didl_string(response["Result"])
            for item in items:
                # Check if the album art URI should be fully qualified
                if full_album_art_uri:
                    self._update_album_art_to_full_uri(item)
                # Append the item to the list
                item_list.append(item)

            if not complete_result or len(item_list) >= metadata["total_matches"]:
                break
            if not items:
                raise SoCoException("Unexpected empty page in music library search")

        metadata["search_type"] = search_type
        if complete_result:
            metadata["number_returned"] = len(item_list)

        # pylint: disable=star-args
        return SearchResult(item_list, **metadata)

    def get_item_by_id(self, item_id, full_album_art_uri=False):
        """Return a ContentDirectory item or container by its exact ID.

        Pass the exact ``item_id`` returned by a library browse, including any
        escaping. For example, ``get_item_by_id("SQ:3")`` returns the saved
        playlist itself, while :meth:`browse` returns its contents.

        Looking up a file or folder on a music share may require browsing
        several pages of its parent folder. If the speaker lists multiple
        albums with the same ID, the first match is returned.

        Args:
            item_id (str): The Sonos object ID.
            full_album_art_uri (bool): Whether to make artwork URLs absolute.

        Returns:
            DidlObject: The item or container, or ``None`` if no object was found.

        Raises:
            SoCoUPnPException: For UPnP errors other than "No such object".
        """
        search = _album_search(item_id)
        try:
            if item_id.startswith("S://"):
                item = self._get_share_item(item_id)
            elif search:
                item = self._find_child(search, item_id)
            else:
                response = _browse(
                    self.contentDirectory, item_id, "BrowseMetadata", 0, 1
                )
                items = from_didl_string(response["Result"])
                item = items[0] if items else None
        except SoCoUPnPException as exc:
            if exc.error_code == "701":
                return None
            raise

        if item is not None and full_album_art_uri:
            self._update_album_art_to_full_uri(item)
        return item

    def _get_share_item(self, item_id):
        """Browse the parent because BrowseMetadata can return empty DIDL on SMB."""
        # A configured share can itself be a nested folder.
        shares = self.get_music_library_information("share", complete_result=True)
        for share in shares:
            if share.item_id == item_id:
                return share
        if any(item_id.startswith(share.item_id + "/") for share in shares):
            return self._find_child(item_id.rsplit("/", 1)[0], item_id)
        return None

    def _find_child(self, parent_id, item_id):
        """Search each page for a child with the exact item ID."""
        start = 0
        while True:
            response, metadata = self._music_lib_search(parent_id, start, 100)
            for item in from_didl_string(response["Result"]):
                if item.item_id == item_id:
                    return item
            start += metadata["number_returned"]
            if not metadata["number_returned"] or start >= metadata["total_matches"]:
                return None

    def browse(
        self,
        ml_item=None,
        start=0,
        max_items=100,
        full_album_art_uri=False,
        search_term=None,
        subcategories=None,
    ):
        """Browse (get sub-elements from) a music library item.

        Args:
            ml_item (`DidlItem`): the item to browse, if left out or
                `None`, items at the root level will be searched.
            start (int): the starting index of the results.
            max_items (int): the maximum number of items to return.
            full_album_art_uri (bool): whether the album art URI should be
                fully qualified with the relevant IP address.
            search_term (str): A string used to limit the results to matching
                items. The Sonos speaker matches it as a case- and
                accent-insensitive substring of the name. If used in
                combination with subcategories, the search is performed on
                the subcategory. Note: Searching will not work if ``ml_item`` is
                `None`.
            subcategories (list): A list of strings that indicate one or more
                subcategories to descend into. Note: Providing sub categories
                will not work if ``ml_item`` is `None`.

        Returns:
            A `SearchResult` instance.

        Raises:
            AttributeError: if ``ml_item`` has no ``item_id`` attribute.
            SoCoUPnPException: with ``error_code='701'`` if the item cannot be
                browsed.
        """
        if ml_item is None:
            search = "A:"
        else:
            search = ml_item.item_id

        # Add sub categories
        if subcategories is not None:
            for category in subcategories:
                search += "/" + url_escape_path(really_unicode(category))
        # Add the search term
        if search_term is not None:
            search += ":" + url_escape_path(really_unicode(search_term))

        try:
            response, metadata = self._music_lib_search(search, start, max_items)
        except SoCoUPnPException as exception:
            # 'No such object' UPnP errors
            if exception.error_code == "701":
                return SearchResult([], "browse", 0, 0, None)
            else:
                raise exception
        metadata["search_type"] = "browse"

        # Parse the results
        containers = from_didl_string(response["Result"])
        item_list = []
        for container in containers:
            # Check if the album art URI should be fully qualified
            if full_album_art_uri:
                self._update_album_art_to_full_uri(container)
            item_list.append(container)

        # pylint: disable=star-args
        return SearchResult(item_list, **metadata)

    def browse_by_idstring(
        self, search_type, idstring, start=0, max_items=100, full_album_art_uri=False
    ):
        """Browse (get sub-elements from) a given music library item,
        specified by a string.

        Args:
            search_type (str): The kind of information to retrieve. Can be
                one of: ``'artists'``, ``'album_artists'``, ``'albums'``,
                ``'genres'``, ``'composers'``, ``'tracks'``, ``'share'``,
                ``'sonos_playlists'``, and ``'playlists'``, where
                playlists are the imported file based playlists from the
                music library.
            idstring (str): a term to search for.
            start (int): starting number of returned matches. Default 0.
            max_items (int): Maximum number of returned matches. Default 100.
            full_album_art_uri (bool): whether the album art URI should be
                absolute (i.e. including the IP address). Default `False`.

        Returns:
            `SearchResult`: a `SearchResult` instance.

        Note:
            The maximum number of results may be restricted by the unit,
            presumably due to transfer size consideration, so check the
            returned number against that requested.
        """
        search = self.SEARCH_TRANSLATION[search_type]

        # Check if the string ID already has the type, if so we do not want to
        # add one also. Imported playlists have a full path to them, so they do
        # not require the A:PLAYLISTS part first
        if idstring.startswith(search) or (search_type == "playlists"):
            search = ""

        search_item_id = search + idstring
        search_uri = "#" + search_item_id
        # Not sure about the res protocol. But this seems to work
        res = [DidlResource(uri=search_uri, protocol_info="x-rincon-playlist:*:*:*")]
        search_item = DidlObject(
            resources=res, title="", parent_id="", item_id=search_item_id
        )

        # Call the base version
        return self.browse(search_item, start, max_items, full_album_art_uri)

    def _music_lib_search(self, search, start, max_items):
        """Perform a music library search and extract search numbers.

        You can get an overview of all the relevant search prefixes (like
        'A:') and their meaning with the request:

        .. code ::

         response = device.contentDirectory.Browse([
             ('ObjectID', '0'),
             ('BrowseFlag', 'BrowseDirectChildren'),
             ('Filter', '*'),
             ('StartingIndex', 0),
             ('RequestedCount', 100),
             ('SortCriteria', '')
         ])

        Args:
            search (str): The ID to search.
            start (int): The index of the first item to return.
            max_items (int): The maximum number of items to return.

        Returns:
            tuple: (response, metadata) where response is the returned metadata
                and metadata is a dict with the 'number_returned',
                'total_matches' and 'update_id' integers
        """
        response = _browse(
            self.contentDirectory, search, "BrowseDirectChildren", start, max_items
        )

        # Get result information
        metadata = {}
        for tag in ["NumberReturned", "TotalMatches", "UpdateID"]:
            metadata[camel_to_underscore(tag)] = int(response[tag])
        return response, metadata

    @property
    def library_updating(self):
        """bool: whether the music library is in the process of being updated."""
        result = self.contentDirectory.GetShareIndexInProgress()
        return result["IsIndexing"] != "0"

    @property
    def last_index_change(self):
        """str: The speaker's change marker for the music library index."""
        return self.contentDirectory.GetLastIndexChange()["LastIndexChange"]

    @property
    def daily_index_refresh_time(self):
        """datetime.time or None: Daily library update in Sonos local time.

        Set to None to turn off scheduled updates.
        """
        result = self.soco.alarmClock.GetDailyIndexRefreshTime()
        value = result["CurrentDailyIndexRefreshTime"]
        return datetime.strptime(value, "%H:%M:%S").time() if value else None

    @daily_index_refresh_time.setter
    def daily_index_refresh_time(self, value):
        refresh_time = value.strftime("%H:%M:%S") if value is not None else ""
        self.soco.alarmClock.SetDailyIndexRefreshTime(
            [("DesiredDailyIndexRefreshTime", refresh_time)]
        )

    def request_resort(self, sort_order=""):
        """Resort the library using Chinese (zh-CN) or Japanese (ja-JP) ordering.

        An empty string restores the default ordering.
        """
        self.contentDirectory.RequestResort([("SortOrder", sort_order)])

    def start_library_update(self, album_artist_display_option="", *, full=False):
        """Start an update of the music library.

        Args:
            album_artist_display_option (str): a value for the album artist
                compilation setting (see `album_artist_display_option`).
            full (bool): Force a full reindex with the current compilation
                setting. Sonos accepts only one of these options per request.

        Subscribe to ContentDirectory events to monitor
        ``share_index_in_progress`` and ``share_index_last_error``.
        """
        if full:
            if album_artist_display_option:
                raise ValueError(
                    "Cannot change compilation settings during a full reindex"
                )
            album_artist_display_option = "FULL"
        return self.contentDirectory.RefreshShareIndex(
            [
                ("AlbumArtistDisplayOption", album_artist_display_option),
            ]
        )

    def search_track(self, artist, album=None, track=None, full_album_art_uri=False):
        """Search for an artist, an artist's albums, or specific track.

        Args:
            artist (str): an artist's name.
            album (str, optional): an album name. Default `None`.
            track (str, optional): a track name. Default `None`.
            full_album_art_uri (bool): whether the album art URI should be
                absolute (i.e. including the IP address). Default `False`.

        Returns:
            A `SearchResult` instance.
        """
        subcategories = [artist]
        subcategories.append(album or "")

        # Perform the search
        result = self.get_album_artists(
            full_album_art_uri=full_album_art_uri,
            subcategories=subcategories,
            search_term=track,
            complete_result=True,
        )
        result._metadata["search_type"] = "search_track"
        return result

    def get_albums_for_artist(self, artist, full_album_art_uri=False):
        """Get an artist's albums.

        Args:
            artist (str): an artist's name.
            full_album_art_uri: whether the album art URI should be
                absolute (i.e. including the IP address). Default `False`.

        Returns:
            A `SearchResult` instance.
        """
        subcategories = [artist]
        result = self.get_album_artists(
            full_album_art_uri=full_album_art_uri,
            subcategories=subcategories,
            complete_result=True,
        )

        reduced = [item for item in result if isinstance(item, DidlMusicAlbum)]
        # It is necessary to update the list of items in two places, due to
        # a bug in SearchResult
        result[:] = reduced
        result._metadata.update(
            {
                "item_list": reduced,
                "search_type": "albums_for_artist",
                "number_returned": len(reduced),
                "total_matches": len(reduced),
            }
        )
        return result

    def get_tracks_for_album(self, artist, album, full_album_art_uri=False):
        """Get the tracks of an artist's album.

        Args:
            artist (str): an artist's name.
            album (str): an album name.
            full_album_art_uri: whether the album art URI should be
                absolute (i.e. including the IP address). Default `False`.

        Returns:
            A `SearchResult` instance.
        """
        subcategories = [artist, album]
        result = self.get_album_artists(
            full_album_art_uri=full_album_art_uri,
            subcategories=subcategories,
            complete_result=True,
        )
        result._metadata["search_type"] = "tracks_for_album"
        return result

    @property
    def album_artist_display_option(self):
        """str: The current value of the album artist compilation setting.

        Possible values are:

        * ``'WMP'`` - use Album Artists
        * ``'ITUNES'`` - use iTunes® Compilations
        * ``'BOTH'`` - use both Album Artists and iTunes® Compilations
        * ``'NONE'`` - do not group compilations

        See Also:
            The Sonos `FAQ <https://sonos.custhelp.com
            /app/answers/detail/a_id/3056/kw/artist%20compilation>`_ on
            compilation albums.

        To change the current setting, call `start_library_update` and
        pass the new setting.
        """
        result = self.contentDirectory.GetAlbumArtistDisplayOption()
        return result["AlbumArtistDisplayOption"]

    def list_library_shares(self):
        """Return a list of the music library shares.

        Returns:
            list: The music library shares, which are strings of the form
            ``'//hostname_or_IP/share_path'``.
        """
        return [share.title for share in self._browse_library_shares()]

    def _browse_library_shares(self):
        """Return the music library shares as a list of `DidlContainer`."""
        response, _ = self._music_lib_search("S:", 0, 0)
        return from_didl_string(response["Result"])

    def add_library_share(self, share_name):
        """Add a guest-accessible SMB share to the household music library.

        Args:
            share_name (str): A path such as ``//server/Music``.

        Returns:
            DidlContainer: The registered share. Registration alone does not
            guarantee that Sonos can read or index its contents.

        Raises:
            ValueError: The path would replace an existing share.
            SoCoUPnPException: The speaker rejected the share.
        """
        share_name = share_name.rstrip("/")
        # Sonos replaces an exact match and removes shares below a new parent.
        # Either operation could discard credentials for a protected share.
        path = share_name.casefold() + "/"
        for existing in self.list_library_shares():
            if (existing.casefold() + "/").startswith(path):
                raise ValueError(f"Adding this path would replace {existing!r}")

        # Authenticated shares need encrypted r:usernameX and r:passwordX.
        # Defer credential support to a separate change. Guest shares omit both.
        share = DidlContainer(share_name, "S:", "", restricted=False)
        response = self.contentDirectory.CreateObject(
            [("ContainerID", "S:"), ("Elements", to_didl_string(share))]
        )
        return from_didl_string(response["Result"])[0]

    def delete_library_share(self, share_name):
        """Delete a music library share.

        Args:
            share_name (str): the name of the share to be deleted, which
                should be of the form ``'//hostname_or_IP/share_path'``.

        :raises: `SoCoUPnPException`
        """
        # DestroyObject expects the share's ID, in which Sonos escapes special
        # characters, so look it up instead of rebuilding it from the name.
        object_id = "S:" + share_name
        for share in self._browse_library_shares():
            if share.title == share_name:
                object_id = share.item_id
                break
        self.contentDirectory.DestroyObject([("ObjectID", object_id)])
