"""Account-aware browsing of configured Sonos music services.

The legacy :class:`soco.music_services.music_service.MusicService` API
remains available; this package adds account-aware browsing alongside it.
This package does not add, remove, rename, or authorize music-service
accounts. Credentials are supplied by the caller, either as an explicit
:class:`ConfiguredMusicServiceAccount` or through a ``credential_provider``
hook; SoCo does not decrypt stored credentials. Optional credential refresh
updates the in-memory token/key only.

Playback is resolved by the player, not by this package:
:meth:`~MusicServiceBrowser.play` builds the player-resolved URI and DIDL
metadata for a browsed item (track, stream, program, show or audiobook) and
hands them to :meth:`SoCo.play_uri`. :meth:`~MusicServiceBrowser.sonos_uri_from_id`
exposes the lower-level URI builder for callers that only need a URI.

Favorites store a res URI. Radio and track URIs can be handed to a player;
container URIs (``x-rincon-cpcontainer:``) cannot be played raw with
SetAVTransportURI. Use :meth:`~MusicServiceBrowser.add_container_to_queue` to expand
an explicitly playable album or playlist into the physical queue. Track URIs can
carry signed URLs that expire; re-resolving the embedded id through the
player is the reliable fallback.

A favorite remembers the account it was saved from through the ``cdudn`` in
its reference. That account can later disappear or break; a client should
detect that and prompt the user to switch the favorite to a different
configured account rather than guessing which one to use.
"""

import json
import logging
import re
import uuid
from collections.abc import Mapping

import requests

from ... import discovery
from ...exceptions import (
    MusicServiceAuthException,
    MusicServiceDisabledException,
    MusicServiceException,
)
from ..accounts import TUNEIN_SERVICE_TYPE
from ..music_service import MusicService
from .catalog import (
    _fetch_presentation_map,
    _fetch_string_tables,
    _resolve_presentation_map_uri,
    _resolve_strings_uri,
    PresentationMap,
    StringTables,
)
from .content import (
    _content_endpoint,
    _content_headers,
    _content_item,
    _service_manifest,
)
from .credentials import (
    _account_content_device_id,
    _local_time_zone,
    ConfiguredMusicServiceAccount,
)
from .models import (
    _legacy_item,
    MusicServiceBrowseItem,
    MusicServiceBrowseResult,
    MusicServiceBrowseSection,
)
from .playback import (
    build_container_playback,
    build_metadata,
    build_uri,
    is_contextual_show,
    resolve_item,
)
from .transport import _BrowseSoapFault, _ConfiguredSmapiClient
from .util import _as_list, _as_mapping, _as_string, _explicit_bool

_LOG = logging.getLogger(__name__)

_CLASSIC_CATEGORY_ALIASES = {
    "all": "all",
    "artist": "artists",
    "album": "albums",
    "track": "tracks",
    "playlist": "playlists",
    "station": "stations",
    "genre": "genres",
    "podcast": "podcasts",
    "episode": "episodes",
    "host": "hosts",
    "tag": "tags",
    "composer": "composers",
    "person": "people",
    "people": "people",
    "user": "people",
}


def is_disabled_service(uri, secure_uri):
    """Infer retirement only from the exact Reaper URI pair in a local descriptor.

    This is not the Sonos cloud ServiceConfiguration.disabled field. A missing
    or different endpoint and a provider failure are not retirement evidence.
    """
    endpoint = r"(?i:https://reaper\.ws\.sonos\.com(?::443)?)/smapi"
    return all(
        isinstance(url, str) and re.fullmatch(endpoint, url)
        for url in (uri, secure_uri)
    )


def _load_accounts(provider, device=None, timeout=8):
    """Load account records from a credential provider hook."""
    if provider is None:
        return []
    if hasattr(provider, "get_accounts"):
        accounts = provider.get_accounts(device=device, timeout=timeout)
    else:
        accounts = provider(device=device, timeout=timeout)
    return list(accounts or [])


def _page_error(page, expected_index):
    """Report gaps without changing provider data or guessing its page size."""
    if page["index"] != expected_index:
        return "wrong-page"
    if not page["count"] and page["index"] < page["total"]:
        return "no-progress"
    return ""


class MusicServiceBrowser:
    """Browse one configured music-service account without changing it.

    The existing :class:`MusicService` API remains the primary legacy SMAPI
    implementation. This class is an opt-in companion for applications which
    need to browse the accounts already configured by the Sonos controller,
    including services which use the newer manifest/content home page.

    Typical use::

        browser = MusicServiceBrowser(
            "Apple Music", device=speaker, credential_provider=provider
        )
        root = browser.get_metadata()
        child = browser.get_metadata(root.items[0])

    Credentials are supplied by the caller. Pass an explicit ``account`` or a
    ``credential_provider`` callable (or object with a ``get_accounts`` method)
    accepting ``device`` and ``timeout`` keyword arguments and returning
    :class:`ConfiguredMusicServiceAccount` records. If more than one account
    for the service is supplied, pass the desired account explicitly.
    """

    def __init__(
        self,
        service_name,
        account=None,
        device=None,
        allow_credential_refresh=True,
        explicit_content=False,
        time_zone=None,
        session=None,
        credential_provider=None,
        language="en-US",
    ):
        self.device = device or discovery.any_soco()
        self.music_service = MusicService(service_name, device=self.device)
        if is_disabled_service(self.music_service.uri, self.music_service.secure_uri):
            raise MusicServiceDisabledException("This service is no longer available.")
        self.session = session or requests.Session()
        self.credential_provider = credential_provider
        self.account = account or self._single_configured_account()
        if self.account.service_id != int(self.music_service.service_id):
            raise MusicServiceException(
                f"Account belongs to service {self.account.service_id}, not "
                f"{self.music_service.service_id}"
            )

        self.allow_credential_refresh = allow_credential_refresh
        self.explicit_content = explicit_content
        self.time_zone = time_zone or _local_time_zone()
        self.language = language
        self.device_id = self.device.systemProperties.GetString(
            [("VariableName", "R_TrialZPSerial")]
        )["StringValue"]
        self.controller_id = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"soco-music-service-browser:"
                f"{self.device.household_id}:{self.device_id}",
            )
        )
        household_id = self.device.household_id
        if self.account.udn:
            try:
                household_id = _account_content_device_id(household_id, self.account)
            except MusicServiceAuthException:
                pass
        self._client = self._make_client(household_id)
        self._versions = {}
        self._manifest = None
        self._presentation_map = None
        self._strings = None
        self._classic_search_cache = None
        self._content_endpoint = ""

    @classmethod
    def get_accounts(cls, device=None, timeout=8, credential_provider=None):
        """Return accounts supplied by a credential provider.

        Args:
            device (SoCo, optional): Device passed to the provider.
            timeout (float): Timeout passed to the provider.
            credential_provider (callable or object): Provider accepting
                ``device`` and ``timeout`` keyword arguments and returning
                :class:`ConfiguredMusicServiceAccount` records, or an object
                with a ``get_accounts`` method.

        Returns:
            list: :class:`ConfiguredMusicServiceAccount` instances.

        Raises:
            MusicServiceAuthException: If no ``credential_provider`` is given.
        """
        if credential_provider is None:
            raise MusicServiceAuthException(
                "A credential_provider is required to read configured accounts"
            )
        return _load_accounts(credential_provider, device, timeout)

    def _single_configured_account(self):
        accounts = [
            account
            for account in _load_accounts(self.credential_provider, self.device)
            if account.service_id == int(self.music_service.service_id)
        ]
        if len(accounts) == 1:
            return accounts[0]
        if len(accounts) > 1:
            raise MusicServiceAuthException(
                f"Multiple {self.music_service.service_name} accounts are "
                "configured; pass an account explicitly"
            )
        if self.music_service.auth_type == "Anonymous":
            # The built-in TuneIn account has serial zero and a service
            # descriptor even though it is absent from /status/accounts.
            udn = (
                self.music_service.desc
                if self.service_type == TUNEIN_SERVICE_TYPE
                else ""
            )
            return ConfiguredMusicServiceAccount(self.music_service.service_id, 0, udn)
        if self.credential_provider is None:
            raise MusicServiceAuthException(
                f"No {self.music_service.service_name} account was supplied; "
                "pass account=... or credential_provider=..."
            )
        raise MusicServiceAuthException(
            f"No configured {self.music_service.service_name} account "
            "was found in this household"
        )

    def _make_client(self, household_id):
        return _ConfiguredSmapiClient(
            self.music_service,
            self.account,
            self.device,
            household_id,
            self.device_id,
            self.controller_id,
            self.time_zone,
            self.explicit_content,
            self.allow_credential_refresh,
            self.session,
            language=self.language,
        )

    @property
    def root_transport(self):
        """Return 'content' for a manifest home page, otherwise 'smapi'.

        Resolve the manifest before choosing the transport. A missing Browse
        declaration is legacy SMAPI; an unavailable manifest is not evidence
        that the service has no Browse endpoint.
        """
        self.get_manifest()
        return "content" if self._content_endpoint else "smapi"

    def _classic_search_categories(self):
        """Return only actual search containers from getMetadata("search")."""
        if self._classic_search_cache is not None:
            return self._classic_search_cache
        categories = []
        index = 0
        while True:
            try:
                page = self._client.get_metadata("search", index, 100)
            except MusicServiceException as error:
                # NTS Radio explicitly reports the optional search root missing.
                fault = error.__cause__
                if (
                    index == 0
                    and isinstance(fault, _BrowseSoapFault)
                    and fault.code.rsplit(":", 1)[-1] == "Client.ItemNotFound"
                ):
                    break
                raise
            records = page.get("items", [])
            for record in records:
                if (
                    record.get("kind") != "mediaCollection"
                    or record.get("itemType") != "search"
                ):
                    continue
                mapped_id = str(record.get("id", "")).strip()
                if mapped_id:
                    categories.append(
                        {
                            "id": mapped_id,
                            "label": record.get("title"),
                            "mapped_id": mapped_id,
                            "custom": False,
                        }
                    )
            next_index = page["index"] + page["count"]
            if page["index"] != index or (next_index <= index < page["total"]):
                raise MusicServiceException("Invalid classic search pagination")
            if next_index >= page["total"]:
                break
            index = next_index
        self._classic_search_cache = categories
        return categories

    def _search_groups(self, resolve_labels=False):
        """Choose one category source for both discovery and searches."""
        presentation_map = self.get_presentation_map()
        if presentation_map is not None and presentation_map.search_variants():
            strings = self._optional(self.get_strings) if resolve_labels else None
            return presentation_map.search_categories_resolved(strings, self.language)

        if presentation_map is None and (
            not self.manifest_uri or self.service_name == "TuneIn"
        ):
            # Keep legacy service-specific mappings without letting the legacy
            # fetcher re-read an already-resolved manifest outside our session.
            # pylint: disable=protected-access
            legacy = self.music_service._get_search_variants()
            # pylint: enable=protected-access
            groups = {}
            for category_id, entries in legacy.items():
                for variant, mapped_id in entries:
                    group = groups.setdefault(
                        variant,
                        {
                            "id": variant,
                            "label": None,
                            "categories": [],
                        },
                    )
                    group["categories"].append(
                        {
                            "id": category_id,
                            "label": None,
                            "mapped_id": mapped_id,
                            "custom": False,
                        }
                    )
            if groups:
                return list(groups.values())

        classic = self._classic_search_categories()
        return (
            [{"id": "classic", "label": None, "categories": classic}] if classic else []
        )

    def _search_variants(self):
        """Return category-to-variant mappings from the selected source."""
        variants = {}
        for group in self._search_groups():
            for category in group["categories"]:
                routes = variants.setdefault(category["id"], [])
                route = (group["id"], category["mapped_id"])
                if route not in routes:
                    routes.append(route)
        return variants

    @property
    def search_categories(self):
        """list: Search variants/categories with resolved display labels."""
        return self._search_groups(resolve_labels=True)

    @property
    def available_search_categories(self):
        """list: Search categories advertised by the service."""
        return list(self._search_variants())

    @property
    def available_search_variants(self):
        """dict: Every search variant offered per category."""
        return {
            category: [variant for variant, _mapped_id in entries]
            for category, entries in self._search_variants().items()
        }

    @property
    def service_name(self):
        """str: The service name."""
        return self.music_service.service_name

    @property
    def service_id(self):
        """The Sonos service id from the descriptor."""
        return self.music_service.service_id

    @property
    def service_type(self):
        """str: The Sonos service type."""
        return self.music_service.service_type

    @property
    def auth_type(self):
        """str: The auth type (Anonymous, UserId, DeviceLink, AppLink)."""
        return self.music_service.auth_type

    @property
    def capabilities(self):
        """The descriptor capability flags."""
        return self.music_service.capabilities

    @property
    def version(self):
        """str: The descriptor version."""
        return self.music_service.version

    @property
    def container_type(self):
        """str: The descriptor container type."""
        return self.music_service.container_type

    @property
    def uri(self):
        """str: The (insecure) SMAPI endpoint."""
        return self.music_service.uri

    @property
    def secure_uri(self):
        """str: The HTTPS SMAPI endpoint."""
        return self.music_service.secure_uri

    @property
    def presentation_map_uri(self):
        """str: The presentation-map URI, if advertised."""
        return (
            _resolve_presentation_map_uri(self.music_service, self.get_manifest())
            or None
        )

    @property
    def manifest_uri(self):
        """str: The manifest URI, if advertised."""
        return self.music_service.manifest_uri

    @property
    def strings_uri(self):
        """str: The strings-document URI, if advertised.

        Prefer the manifest's ``strings.uri`` entry and fall back to the
        descriptor's ``StringsUri``.
        """
        return _resolve_strings_uri(self.music_service, self.get_manifest())

    def get_manifest(self):
        """Return the service JSON manifest, fetching and caching it in memory.

        A manifest is fetched on first use and cached until invalidation.
        Services without a manifest return an empty dict.

        Returns:
            dict: The parsed manifest document.
        """
        if self._manifest is None:
            manifest = _service_manifest(
                self.music_service, self.session, language=self.language
            )
            self._content_endpoint = _content_endpoint(
                self.music_service, self.session, manifest=manifest
            )
            self._manifest = manifest
        return self._manifest

    @property
    def manifest_data(self):
        """dict: The parsed service manifest, fetched and cached on demand.

        Mirrors the attribute of the same name on :class:`MusicService`.
        """
        return self.get_manifest()

    def get_presentation_map(self):
        """Return the service presentation map, fetching and caching it in memory.

        The presentation map is the XML document which defines search
        categories and variants, display types, artwork/icon size maps and
        provider badges.  Its URI is taken from the descriptor's
        ``PresentationMapUri`` when advertised, and otherwise from the JSON
        manifest's ``presentationMap`` entry.

        Returns:
            :class:`PresentationMap` or ``None``: The parsed presentation
            map, or ``None`` when the service does not advertise one.

        Raises:
            MusicServiceException: If the presentation map cannot be fetched
                or parsed.
        """
        if self._presentation_map is None:
            self._presentation_map = _fetch_presentation_map(
                self.music_service,
                self.session,
                self.get_manifest(),
                language=self.language,
            )
        return self._presentation_map

    def get_strings(self):
        """Return the service's localized string tables, fetching and caching.

        The strings document resolves the ``StringId``/``PromptStringId``/
        ``OnSuccessStringId``/... references carried by the presentation map
        (menu-item overrides, ratings, display-type lines) into display text
        per language.  Returns ``None`` when the service does not advertise a
        strings document.

        Returns:
            :class:`StringTables` or ``None``.

        Raises:
            MusicServiceException: If the strings document cannot be fetched
                or parsed.
        """
        if self._strings is None:
            self._strings = _fetch_string_tables(
                self.music_service,
                self.session,
                self.get_manifest(),
                language=self.language,
            )
        return self._strings

    @staticmethod
    def _optional(fetch):
        """Allow convenience methods to work when presentation assets fail."""
        try:
            return fetch()
        except MusicServiceException:
            _LOG.debug("Unavailable presentation asset", exc_info=True)
            return None

    @property
    def presentation_search_categories(self):
        """Search variants and categories with resolved labels."""
        return self.search_categories

    def localized_strings(self, lang=None):
        """Return the ``{string_id: text}`` table for a language.

        Convenience over :meth:`get_strings`; returns ``{}`` when the service
        has no strings document.
        """
        tables = self._optional(self.get_strings)
        if tables is None:
            return {}
        return tables.localized(lang or self.language)

    def get_presentation_data(self, lang=None):
        """Return the resolved presentation map as a JSON-serializable dict.

        The result includes display types with string ids resolved, search
        variants/categories with labels, page size, artwork/icon size maps,
        quality badges, menu-item overrides, ratings, quick skips and list
        overlays. Returns ``None`` when the service has no presentation map.
        """
        presentation_map = self._optional(self.get_presentation_map)
        if presentation_map is None:
            return None
        strings = self._optional(self.get_strings)
        return presentation_map.to_dict(strings, lang or self.language)

    @property
    def page_size(self):
        """Return the effective browse page size, defaulting to 100."""
        presentation_map = self._optional(self.get_presentation_map)
        return (presentation_map and presentation_map.page_size) or 100

    def layout_for(self, item, lang=None):
        """Return the resolved presentation-map layout for one item.

        Accepts a :class:`MusicServiceBrowseItem` or a display-type id. The
        returned dict carries ``display_mode``, ``lines``, ``header``,
        ``item_thumbnails`` and any theme/colour hints. Returns ``{}`` when
        the service has no presentation map or the item has no display type.
        """
        presentation_map = self._optional(self.get_presentation_map)
        if presentation_map is None:
            return {}
        strings = self._optional(self.get_strings)
        return presentation_map.layout_for(item, strings, lang or self.language)

    def attach_presentation(self, result, lang=None, parent_item=None):
        """Attach presentation-map layouts to a browse result and its items."""
        result.presentation_error = ""
        try:
            presentation_map = self.get_presentation_map()
        except MusicServiceException as error:
            result.presentation_error = str(error)
            return result
        if presentation_map is None:
            return result
        try:
            strings = self.get_strings()
        except MusicServiceException as error:
            result.presentation_error = str(error)
            strings = None
        language = lang or self.language
        for item in result.items:
            item.layout = presentation_map.layout_for(item, strings, language)
        for section in result.sections:
            section.layout = presentation_map.layout_for(
                section.display_type, strings, language
            )
            for item in section.items:
                item.layout = presentation_map.layout_for(item, strings, language)
        container_type = ""
        if isinstance(result.raw, Mapping):
            if "views" in result.raw:
                # Modern root pages mark displayType as deprecated; each view
                # owns its own layout. The root display is the map's root node.
                if "__root__" in presentation_map.display_types:
                    container_type = "__root__"
            else:
                container_type = result.raw.get("displayType", "") or ""
        if (
            not container_type
            and result.requested_id in ("", "root")
            and "__root__" in presentation_map.display_types
        ):
            container_type = "__root__"
        if container_type:
            result.layout = presentation_map.layout_for(
                container_type, strings, language
            )
        elif (
            result.transport == "smapi"
            and isinstance(parent_item, MusicServiceBrowseItem)
            and parent_item.source_transport != "content-section"
        ):
            result.layout = presentation_map.layout_for(parent_item, strings, language)
        result.presentation = presentation_map.to_dict(strings, language)
        return result

    def _content_root(self):
        content_device_id = self.device_id
        if self.account.udn:
            try:
                content_device_id = _account_content_device_id(
                    self.device.household_id, self.account
                )
            except MusicServiceAuthException:
                # Anonymous accounts have a bare SA_RINCON..._ UDN with no
                # account UID; use the household device identity instead.
                pass
        headers = _content_headers(
            self.music_service,
            self.account,
            content_device_id,
            self.controller_id,
            self.time_zone,
            self.explicit_content,
            language=self.language,
        )

        for attempt in range(2):
            try:
                response = self.session.get(
                    self._content_endpoint, headers=headers, timeout=20
                )
            except requests.RequestException as error:
                raise MusicServiceException(
                    f"{self.music_service.service_name} content browse failed: {error}"
                ) from error
            if response.status_code != 401 or attempt == 1:
                break
            if not self.allow_credential_refresh:
                raise MusicServiceAuthException(
                    f"{self.music_service.service_name} content browse "
                    "returned HTTP 401"
                )
            try:
                # Keep the existing plain-household refresh identity. Browsing
                # uses the account-scoped client and must discard any session
                # associated with the replaced credentials.
                self._make_client(self.device.household_id).refresh_auth_token()
                self._client.session_id = ""
            except _BrowseSoapFault as fault:
                # refreshAuthToken can fault (e.g. a transient HTTP 504); the
                # private fault type must not escape the public boundary.
                raise fault.as_music_service_exception() from fault
            headers = _content_headers(
                self.music_service,
                self.account,
                content_device_id,
                self.controller_id,
                self.time_zone,
                self.explicit_content,
                language=self.language,
            )

        if response.status_code != 200:
            raise MusicServiceException(
                f"{self.music_service.service_name} content browse returned "
                f"HTTP {response.status_code}"
            )
        try:
            page = response.json()
        except ValueError as error:
            raise MusicServiceException(
                f"{self.music_service.service_name} content browse returned "
                "invalid JSON"
            ) from error
        if not isinstance(page, Mapping):
            raise MusicServiceException("Content browse root was not an object")

        sections = []
        for view_value in _as_list(page.get("views")):
            view = _as_mapping(view_value)
            identity = _as_mapping(view.get("id"))
            content = _as_mapping(view.get("content"))
            container = _as_mapping(content.get("container"))
            object_id = _as_string(identity.get("objectId"))
            if not container or not object_id:
                continue
            embedded = [
                normalized
                for raw_item in _as_list(view.get("items"))
                for normalized in [_content_item(raw_item, section=object_id)]
                if normalized is not None
            ]
            title = _as_string(container.get("name"))
            policies = _as_mapping(view.get("browsePolicies"))
            can_enumerate = _explicit_bool(policies.get("canEnumerate"))
            can_play = _explicit_bool(policies.get("canPlay"))
            can_add_to_favorites = _explicit_bool(policies.get("canAddToFavorites"))
            is_ephemeral = _explicit_bool(policies.get("isEphemeral"))
            is_favorite = _explicit_bool(policies.get("isFavorite"))
            total = (
                int(view["total"]) if view.get("total") is not None else len(embedded)
            )
            sections.append(
                MusicServiceBrowseSection(
                    section_id=object_id,
                    title=title,
                    display_type=view.get("displayType", ""),
                    items=embedded,
                    total=total,
                    can_enumerate=can_enumerate,
                    can_play=can_play,
                    can_add_to_favorites=can_add_to_favorites,
                    is_ephemeral=is_ephemeral,
                    is_favorite=is_favorite,
                    raw=dict(view),
                )
            )

        return MusicServiceBrowseResult(
            [section.as_item() for section in sections],
            index=0,
            total=len(sections),
            transport="content",
            requested_id="root",
            endpoint=self._content_endpoint,
            sections=sections,
            raw=page,
        )

    def get_metadata(
        self,
        item="root",
        index=0,
        count=100,
        recursive=False,
        include_presentation=False,
        lang=None,
    ):
        """Browse a root/container using the configured service transport.

        Pass a browse item, a typed home section or a provider ID.

        When ``include_presentation`` is true, each item receives a resolved
        ``layout`` from the service presentation map and the result carries
        the container layout and full presentation data.
        """
        if isinstance(item, MusicServiceBrowseSection):
            item = item.as_item()
        object_id = item.item_id if isinstance(item, MusicServiceBrowseItem) else item

        # Even an explicit section called "root" is an enumeration request.
        if (
            isinstance(item, str)
            and object_id in ("", "root")
            and not recursive
            and self.root_transport == "content"
        ):
            result = self._content_root()
            return (
                self.attach_presentation(result, lang=lang)
                if include_presentation
                else result
            )

        page = self._client.get_metadata(object_id, index, count, recursive)

        items = [_legacy_item(record) for record in page["items"]]
        result = MusicServiceBrowseResult(
            items,
            index=page["index"],
            total=page["total"],
            transport="smapi",
            requested_id=object_id,
            raw=page,
            provider_count=page["count"],
        )
        result.pagination_error = _page_error(page, index)
        return (
            self.attach_presentation(result, lang=lang, parent_item=item)
            if include_presentation
            else result
        )

    def search(
        self,
        category,
        term="",
        index=0,
        count=100,
        variant="all",
        include_presentation=False,
        variant_indices=None,
        mapped_id=None,
    ):
        """Search one provider category or combine explicitly selected routes.

        Args:
            category (str): The search category (eg ``'artists'``). See
                :attr:`MusicServiceBrowser.available_search_categories`.
            term (str): The term to search for.
            index (int): The starting index. Default 0.
            count (int): The maximum number of items to return. Default 100.
            variant (str): Choose one variant. By default, search
                every variant and merge the results.
                Available variants are listed per category by
                :attr:`MusicServiceBrowser.available_search_variants`.
            mapped_id (str, optional): Restrict the search to a provider ID
                advertised for this category.
            variant_indices (dict, optional): Per-route starting indexes
                for merged pagination, keyed by the returned route_key.
                Legacy variant-name keys are also accepted. Routes not
                present use ``index``. Set a route's offset to None to
                skip it, or reuse the previous result's next_variant_indices.
        """
        all_variants = self._search_variants()
        variants = all_variants.get(category)
        if not variants:
            # Exact provider IDs win, including IDs that collide with aliases.
            variants = [
                route
                for key, routes in all_variants.items()
                if _CLASSIC_CATEGORY_ALIASES.get(key.lower()) == category
                for route in routes
                if route[0] == "classic"
            ]
        if not variants:
            categories = ", ".join(sorted(all_variants))
            raise MusicServiceException(
                f"Unknown search category {category!r}; available "
                f"categories: {categories}"
            )
        if mapped_id is not None:
            variants = [entry for entry in variants if entry[1] == mapped_id]
            if not variants:
                raise MusicServiceException(
                    f"Unknown search ID {mapped_id!r} for {category!r}"
                )
        if variant not in (None, "all"):
            available = [entry[0] for entry in variants]
            variants = [entry for entry in variants if entry[0] == variant]
            if not variants:
                raise MusicServiceException(
                    f"Unknown search variant {variant!r} for {category!r}; "
                    f"available variants: {', '.join(sorted(available))}"
                )

        client = self._client
        merged_items = []
        total = 0
        raw = []
        variant_pages = []
        next_indices = {}
        pagination_error = ""
        offsets = variant_indices or {}
        for variant_name, route_id in variants:
            # A group can advertise multiple service IDs for one category.
            # Its label alone is not a unique pagination route.
            route_key = json.dumps([variant_name, route_id], separators=(",", ":"))
            offset = offsets.get(route_key, offsets.get(variant_name, index))
            next_indices[route_key] = None
            if offset is None:
                continue
            start_index = int(offset)
            page = client.search(route_id, term, start_index, count)
            issue = _page_error(page, start_index)
            next_index = page["index"] + page["count"]
            if issue:
                if not pagination_error or issue == "wrong-page":
                    pagination_error = issue
            elif next_index < page["total"]:
                next_indices[route_key] = next_index
            page_items = []
            for record in page["items"]:
                item = _legacy_item(record)
                item.variant = variant_name
                page_items.append(item)
                merged_items.append(item)
            total += page["total"]
            raw.append(page)
            variant_pages.append(
                {
                    "variant": variant_name,
                    "mapped_id": route_id,
                    "route_key": route_key,
                    "reported": page.get("reported", {}),
                    "index": page["index"],
                    "count": page["count"],
                    "total": page["total"],
                    "items": page_items,
                }
            )
        result = MusicServiceBrowseResult(
            merged_items,
            index=variant_pages[0]["index"] if len(variant_pages) == 1 else index,
            total=total,
            transport="smapi",
            requested_id=category,
            variant_pages=variant_pages,
            raw=raw,
            provider_count=(
                variant_pages[0]["count"] if len(variant_pages) == 1 else None
            ),
        )
        result.next_variant_indices = next_indices
        result.pagination_error = pagination_error
        return self.attach_presentation(result) if include_presentation else result

    def artwork_sizes(self, *, browse_icon=False):
        """Return the declared pixel sizes in the selected ratio map."""
        mapping = self._optional(self.get_presentation_map)
        if mapping is None:
            return ()
        return tuple(
            sorted(
                mapping.browse_icon_size_map
                if browse_icon
                else mapping.artwork_size_map
            )
        )

    def artwork_uri(self, item, size, *, browse_icon=False):
        """Resolve the exact size or return an empty URI for an unknown ratio."""
        uri = item if isinstance(item, str) else item.album_art_uri
        mapping = (
            self._optional(self.get_presentation_map)
            if uri and "{ratio}" in uri
            else None
        )
        mapping = mapping or PresentationMap()
        resolved = mapping.artwork_uri(uri, size, browse_icon=browse_icon)
        return "" if "{ratio}" in resolved else resolved

    def get_media_metadata(self, item):
        """Return provider metadata for one item without changing playback."""
        object_id = item.item_id if isinstance(item, MusicServiceBrowseItem) else item
        # Use the account-scoped device identity like every other SMAPI call.
        return self._client.get_media_metadata(object_id)

    def sonos_uri_from_id(self, item_id):
        """Build a player URI using the same provider metadata as play().

        Except for Spotify track URIs, bare IDs require getMediaMetadata.
        Pass a typed browse item with
        its MIME type to avoid a separate metadata request.
        """
        if (
            isinstance(item_id, str)
            and item_id.startswith("spotify:track:")
            and item_id[len("spotify:track:") :]
            and int(self.service_id) in (9, 12)
        ):
            return build_uri(self, item_id, "track", "audio/x-spotify")
        provider_id, item_type, mime, _ = resolve_item(self, item_id)
        return build_uri(self, provider_id, item_type, mime)

    def play(self, item, device=None, **kwargs):
        """Play a browsed item on a Sonos device.

        Builds the player-resolved URI and DIDL metadata for one playable item
        and sends them with :meth:`SoCo.play_uri`. Track, stream, program,
        show and audiobook items are supported; containers must be browsed
        into first.

        Args:
            item (MusicServiceBrowseItem or str): A playable item from
                :meth:`get_metadata` or :meth:`search`, or a raw item id.
            device (SoCo, optional): The device to play on. Defaults to the
                device the browser was constructed with.
            kwargs: Additional arguments forwarded to :meth:`SoCo.play_uri`.

        Returns:
            The result of :meth:`SoCo.play_uri`.

        Raises:
            MusicServiceException: If the item cannot be played (for example
                a container, or an item type without a known URI mapping), or
                if the service is not added to this household.
        """
        player = device or self.device
        uri, metadata = self._playback_resource(item)
        return player.play_uri(uri, meta=metadata, **kwargs)

    def _playback_resource(self, item, *, for_queue=False):
        if self.auth_type == "Anonymous" and not self.account.udn:
            raise MusicServiceException(
                f"{self.service_name} is not added to this household, so its "
                "content cannot be played; add the service first"
            )
        if for_queue and self._is_collection(item):
            return build_container_playback(self, self._playable_container(item))
        item_id, item_type, mime, title = resolve_item(self, item, for_playback=True)
        if for_queue and item_type not in ("track", "episode"):
            raise MusicServiceException("Select a track or episode for the queue")
        uri = build_uri(self, item_id, item_type, mime)
        metadata = build_metadata(self, item_id, title, item_type, mime=mime, uri=uri)
        return uri, metadata

    def _playable_container(self, item):
        if not self._is_collection(item):
            raise MusicServiceException("Select a provider album, playlist or show")
        if item.can_play is None:
            primary = self.get_extended_metadata(item)["primary"]
            if (
                primary is None
                or primary.item_id != item.item_id
                or primary.item_type != item.item_type
            ):
                raise MusicServiceException(
                    "Provider returned different container metadata"
                )
            item = primary
        if item.item_type == "show":
            if not is_contextual_show(item):
                raise MusicServiceException(
                    "Provider show is not a browsable episode collection"
                )
        elif item.can_play is not True:
            raise MusicServiceException("Provider container is not explicitly playable")
        return item

    def add_container_to_queue(self, item, device=None, position=0, **kwargs):
        """Expand an album, playlist or browsable show without starting playback.

        See :meth:`add_to_queue` for insertion options and return values.
        """
        if not self._is_collection(item):
            raise MusicServiceException("Select a provider album, playlist or show")
        return self.add_to_queue(item, device, position, **kwargs)

    @staticmethod
    def _is_collection(item):
        return isinstance(item, MusicServiceBrowseItem) and item.item_type in (
            "album",
            "playlist",
            "show",
        )

    def add_to_queue(self, item, device=None, position=0, *, as_next=False, **kwargs):
        """Queue a track, episode, album, playlist or browsable show.

        Use a browse item for collections. A track or episode can also be
        supplied by provider ID. Position is one-based, with 0 for append.
        Set as_next=True instead of specifying a position to insert after
        the current track, or first if another source is selected. This also
        requests priority in shuffle mode. Playback stays unchanged.

        Returns the one-based first position and number of tracks added.
        """
        first, count, _ = self._enqueue(
            item, device or self.device, position, as_next, **kwargs
        )
        return first, count

    @staticmethod
    def _next_position(player):
        uri = player.get_current_media_info()["uri"]
        if not isinstance(uri, str):
            raise MusicServiceException("Player did not report its source")
        if not uri.startswith("x-rincon-queue:"):
            return 1
        track = player.get_current_track_info().get("playlist_position")
        if not re.fullmatch(r"[0-9]{1,10}", str(track)) or int(track) >= 0xFFFFFFFF:
            raise MusicServiceException("Player did not report a valid queue position")
        return int(track) + 1

    def _enqueue(self, item, player, position, as_next, *, play_now=False, **kwargs):
        if (
            not isinstance(position, int)
            or isinstance(position, bool)
            or not 0 <= position <= 0xFFFFFFFF
        ):
            raise ValueError("position must be a nonnegative integer")
        if not isinstance(as_next, bool) or (as_next and position):
            raise ValueError("as_next requires a boolean and no explicit position")
        if not player.is_coordinator:
            raise MusicServiceException("Queue playback requires the group coordinator")
        uri, metadata = self._playback_resource(item, for_queue=True)
        if as_next or play_now:
            position = self._next_position(player)
        response = player.avTransport.AddURIToQueue(
            [
                ("InstanceID", 0),
                ("EnqueuedURI", uri),
                ("EnqueuedURIMetaData", metadata),
                ("DesiredFirstTrackNumberEnqueued", position),
                ("EnqueueAsNext", int(as_next)),
            ],
            **kwargs,
        )
        try:
            first = int(response["FirstTrackNumberEnqueued"])
            count = int(response["NumTracksAdded"])
            revision = response.get("NewUpdateID")
            if revision is not None:
                revision = int(revision)
        except (KeyError, TypeError, ValueError) as error:
            raise MusicServiceException("Invalid queue insertion response") from error
        if first < 1 or count < 1:
            raise MusicServiceException("Provider did not add playable tracks")
        return first, count, revision

    def play_container(
        self, item, device=None, *, replace_queue=False, shuffle=None, start_index=None
    ):
        """Expand and play a provider collection using the physical queue.

        Existing tracks are retained unless ``replace_queue`` is explicitly
        true. Replacement removes the old range only after successful expansion
        and verifies the queue size before removing anything. ``shuffle`` is
        optional and changes only shuffle, preserving the device's repeat mode.
        start_index is the zero-based position within the expanded collection
        (not the existing queue), defaulting to its first track. A show requires
        an explicit episode position because its parent does not support Play All.
        Use shuffle=False to play from that position in the provider's order.
        The player reports the track count after enqueueing. If the index
        exceeds the collection, the added tracks remain queued and playback
        does not start.
        Returns the number of tracks added.
        """
        if not self._is_collection(item):
            raise MusicServiceException("Select a provider album, playlist or show")
        return self._play_queued(
            item,
            device or self.device,
            replace_queue=replace_queue,
            shuffle=shuffle,
            start_index=start_index,
        )

    def play_now(self, item, device=None, *, replace_queue=False):
        """Insert after the current track and immediately play the selection.

        Accepts tracks, episodes, albums and playlists. Supply the coordinator
        of another room as device to play there. Pass replace_queue=True to
        remove the existing queue after successful insertion. Returns the
        number of tracks added. For a show, use play_container with start_index.
        """
        return self._play_queued(
            item,
            device or self.device,
            replace_queue=replace_queue,
            insert_after_current=not replace_queue,
        )

    def _play_queued(
        self,
        item,
        player,
        *,
        replace_queue,
        shuffle=None,
        start_index=None,
        insert_after_current=False,
    ):
        if shuffle is not None and not isinstance(shuffle, bool):
            raise ValueError("shuffle must be a boolean")
        if not isinstance(replace_queue, bool):
            raise ValueError("replace_queue must be a boolean")
        if start_index is None:
            if isinstance(item, MusicServiceBrowseItem) and item.item_type == "show":
                raise MusicServiceException(
                    "Select an episode position within the show"
                )
            start_index = 0
        if (
            not isinstance(start_index, int)
            or isinstance(start_index, bool)
            or start_index < 0
        ):
            raise ValueError("start_index must be a nonnegative integer")
        old_count = player.queue_size if replace_queue else 0
        if old_count is None:
            raise MusicServiceException("Player did not report the queue size")
        if shuffle:
            resolved = self._playable_container(item)
            if item.can_shuffle is False or resolved.can_shuffle is False:
                raise MusicServiceException("Provider does not allow shuffle")
            item = resolved
        first, count, revision = self._enqueue(
            item, player, 0, False, play_now=insert_after_current
        )
        if start_index >= count:
            raise MusicServiceException(
                "Starting position is outside the expanded collection"
            )
        if replace_queue:
            queue = player.get_queue(max_items=1)
            if (
                first != old_count + 1
                or queue.total_matches != old_count + count
                or (revision is not None and revision != queue.update_id)
            ):
                raise MusicServiceException("Queue changed during collection expansion")
            if old_count:
                player.remove_range_from_queue(0, old_count, update_id=queue.update_id)
            first = 1
        if shuffle is not None:
            player.shuffle = shuffle
        player.play_from_queue(first - 1 + start_index)
        return count

    @staticmethod
    def _related_actions(relations):
        """Summarize individual actions, leaving request details in relations."""
        for wrapper in relations.get("actions", []):
            entries = wrapper.get("action", [])
            if isinstance(entries, Mapping):
                entries = [entries]
            for entry in _as_list(entries):
                if isinstance(entry, Mapping):
                    action_type = _as_string(entry.get("actionType"))
                    details = _as_mapping(entry.get(action_type + "Action"))
                    yield {
                        "id": _as_string(entry.get("id")),
                        "title": _as_string(entry.get("title")),
                        "action_type": action_type,
                        "refresh_on_success": _explicit_bool(
                            details.get("refreshOnSuccess")
                        ),
                        "success_message_id": _as_string(
                            entry.get("successMessageStringId")
                        ),
                        "failure_message_id": _as_string(
                            entry.get("failureMessageStringId")
                        ),
                        "show_in_browse": _explicit_bool(entry.get("showInBrowse")),
                    }

    def get_extended_metadata(self, item):
        """Return the primary resource, typed relations and text descriptors."""
        object_id = item.item_id if isinstance(item, MusicServiceBrowseItem) else item
        data = self._client.get_extended_metadata(object_id)
        primary = data.get("primary")
        return {
            "primary": _legacy_item(primary) if primary else None,
            "items": [_legacy_item(record) for record in data["items"]],
            "relations": data["relations"],
            "actions": list(self._related_actions(data["relations"])),
            "text": data["text"],
            "raw": data["raw"],
        }

    def get_extended_metadata_text(self, item, metadata_type):
        """Return the provider text body for one declared relatedText entry."""
        object_id = item.item_id if isinstance(item, MusicServiceBrowseItem) else item
        return self._client.get_extended_metadata_text(object_id, metadata_type)

    def get_last_update(self):
        """Return the provider's opaque catalog and favorites version strings."""
        return self._client.get_last_update()

    def refresh_if_changed(self):
        """Check the active account once and invalidate stale browse configuration.

        The first observation of each version establishes its baseline.
        Return True when a known version changes and automatic refresh is
        enabled. The caller can then reload its visible page. No background
        requests are scheduled. Disabled refresh leaves the baseline intact.
        """
        update = self.get_last_update()
        if _explicit_bool(update.get("autoRefreshEnabled")) is False:
            return False
        versions = {
            key: update[key]
            for key in ("catalog", "favorites")
            if isinstance(update.get(key), str) and update[key]
        }
        changed = any(
            key in self._versions and self._versions[key] != value
            for key, value in versions.items()
        )
        if changed:
            self.invalidate_caches()
        self._versions.update(versions)
        return changed

    def get_scroll_indices(self, item):
        """Return the scroll index entries for one container (jump bars)."""
        if isinstance(item, MusicServiceBrowseItem) and item.can_scroll is False:
            raise MusicServiceException(
                f"{item.title or item.item_id} does not support scroll indices"
            )
        object_id = item.item_id if isinstance(item, MusicServiceBrowseItem) else item
        return self._client.get_scroll_indices(object_id)

    def invalidate_caches(self):
        """Drop the manifest, presentation map, strings and search categories."""
        self._manifest = None
        self._presentation_map = None
        self._strings = None
        self._classic_search_cache = None
        self._content_endpoint = ""

    def set_played_seconds(self, item, seconds):
        """Report listening progress for one item back to the provider."""
        object_id = item.item_id if isinstance(item, MusicServiceBrowseItem) else item
        self._client.set_played_seconds(object_id, seconds)


__all__ = [
    "ConfiguredMusicServiceAccount",
    "MusicServiceBrowseItem",
    "MusicServiceBrowseResult",
    "MusicServiceBrowseSection",
    "MusicServiceBrowser",
    "PresentationMap",
    "StringTables",
]
