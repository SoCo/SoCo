"""Account-scoped service discovery, browsing and search.

Browse results retain the account needed to build DIDL on demand.
Pass items directly to the coordinator's play_uri, add_to_queue or
play_now methods. Only the player sends transport commands.
"""

import json
import logging
import re
from collections.abc import Mapping

import requests

from .. import discovery
from ..exceptions import (
    MusicServiceAuthException,
    MusicServiceDisabledException,
    MusicServiceException,
)
from .descriptor import ServiceDescriptor
from .catalog import (
    search_routes,
    select_routes,
    _fetch_presentation_map,
    _fetch_string_tables,
    _resolve_presentation_map_uri,
    _resolve_strings_uri,
    PresentationMap,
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
    smapi_item,
    MusicServiceBrowseItem,
    MusicServiceBrowseResult,
    MusicServiceBrowseSection,
)
from .smapi import _BrowseSoapFault, _ConfiguredSmapiClient, device_identity
from .util import _artwork_uri, _as_list, _as_mapping, _as_string, _explicit_bool

_LOG = logging.getLogger(__name__)
TUNEIN_SERVICE_TYPE = "65031"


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


class MusicService:
    """Browse one service account and return items usable by the player.

    Supply an account or a provider accepting device and timeout keywords.
    Select an explicit account if a provider returns multiple registrations.
    Use from_token_store for accounts linked using ServiceDescriptor.
    """

    @classmethod
    def from_token_store(cls, descriptor, *, serial_number, udn, **kwargs):
        """Use a linked account's token pair with its player serial and UDN."""
        device = descriptor.device or discovery.any_soco()
        if device is None:
            raise MusicServiceException("No Sonos player available")
        token, key = descriptor.token_store.load_token_pair(
            descriptor.service_id, device.household_id
        )
        account = ConfiguredMusicServiceAccount(
            descriptor.service_id, serial_number, udn, token=token, key=key
        )
        return cls(descriptor.service_name, device=device, account=account, **kwargs)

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
        if self.device is None:
            raise MusicServiceException("No Sonos player available")
        self.descriptor = ServiceDescriptor(service_name, device=self.device)
        if is_disabled_service(self.descriptor.uri, self.descriptor.secure_uri):
            raise MusicServiceDisabledException("This service is no longer available.")
        self.session = session or requests.Session()
        self.credential_provider = credential_provider
        self.account = account or self._single_configured_account()
        if self.account.service_id != int(self.descriptor.service_id):
            raise MusicServiceException(
                f"Account belongs to service {self.account.service_id}, not "
                f"{self.descriptor.service_id}"
            )

        self.allow_credential_refresh = allow_credential_refresh
        self.explicit_content = explicit_content
        self.time_zone = time_zone or _local_time_zone()
        self.language = language
        self.device_id, self.controller_id = device_identity(self.device)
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
            if account.service_id == int(self.descriptor.service_id)
        ]
        if len(accounts) == 1:
            return accounts[0]
        if len(accounts) > 1:
            raise MusicServiceAuthException(
                f"Multiple {self.descriptor.service_name} accounts are "
                "configured; pass an account explicitly"
            )
        if self.descriptor.auth_type == "Anonymous":
            # The built-in TuneIn account has serial zero and a service
            # descriptor even though it is absent from /status/accounts.
            udn = (
                self.descriptor.desc
                if self.descriptor.service_type == TUNEIN_SERVICE_TYPE
                else ""
            )
            return ConfiguredMusicServiceAccount(self.descriptor.service_id, 0, udn)
        if self.credential_provider is None:
            raise MusicServiceAuthException(
                f"No {self.descriptor.service_name} account was supplied; "
                "pass account=... or credential_provider=..."
            )
        raise MusicServiceAuthException(
            f"No configured {self.descriptor.service_name} account "
            "was found in this household"
        )

    def _make_client(self, household_id):
        return _ConfiguredSmapiClient(
            self.descriptor,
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

        defaults = self.descriptor.search_defaults
        if defaults:
            return PresentationMap(
                search_categories=defaults
            ).search_categories_resolved()

        classic = self._classic_search_categories()
        return (
            [{"id": "classic", "label": None, "categories": classic}] if classic else []
        )

    def _search_variants(self):
        """Return category-to-variant mappings from the selected source."""
        return search_routes(self._search_groups())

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
    def presentation_map_uri(self):
        """str: The presentation-map URI, if advertised."""
        return (
            _resolve_presentation_map_uri(self.descriptor, self.get_manifest()) or None
        )

    @property
    def strings_uri(self):
        """str: The strings-document URI, if advertised.

        Prefer the manifest's ``strings.uri`` entry and fall back to the
        descriptor's ``StringsUri``.
        """
        return _resolve_strings_uri(self.descriptor, self.get_manifest())

    def get_manifest(self):
        """Return the service JSON manifest, fetching and caching it in memory.

        A manifest is fetched on first use and cached until invalidation.
        Services without a manifest return an empty dict.

        Returns:
            dict: The parsed manifest document.
        """
        if self._manifest is None:
            manifest = _service_manifest(
                self.descriptor, self.session, language=self.language
            )
            self._content_endpoint = _content_endpoint(
                self.descriptor, self.session, manifest=manifest
            )
            self._manifest = manifest
        return self._manifest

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
                self.descriptor,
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
                self.descriptor,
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
        for item in result:
            item.layout = presentation_map.layout_for(item, strings, language)
            if isinstance(item, MusicServiceBrowseSection):
                for child in item.items:
                    child.layout = presentation_map.layout_for(child, strings, language)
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
            self.descriptor,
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
                    f"{self.descriptor.service_name} content browse failed: {error}"
                ) from error
            if response.status_code != 401 or attempt == 1:
                break
            if not self.allow_credential_refresh:
                raise MusicServiceAuthException(
                    f"{self.descriptor.service_name} content browse "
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
                self.descriptor,
                self.account,
                content_device_id,
                self.controller_id,
                self.time_zone,
                self.explicit_content,
                language=self.language,
            )

        if response.status_code != 200:
            raise MusicServiceException(
                f"{self.descriptor.service_name} content browse returned "
                f"HTTP {response.status_code}"
            )
        try:
            page = response.json()
        except ValueError as error:
            raise MusicServiceException(
                f"{self.descriptor.service_name} content browse returned "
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
                for normalized in [
                    _content_item(raw_item, section=object_id, browser=self)
                ]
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
                    item_id=object_id,
                    album_art_uri=_artwork_uri(view) or _artwork_uri(container),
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
            sections,
            transport="content",
            requested_id="root",
            endpoint=self._content_endpoint,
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

        items = [smapi_item(record, self) for record in page["items"]]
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
                :attr:`MusicService.available_search_categories`.
            term (str): The term to search for.
            index (int): The starting index. Default 0.
            count (int): The maximum number of items to return. Default 100.
            variant (str): Choose one variant. By default, search
                every variant and merge the results.
                Available variants are listed per category by
                :attr:`MusicService.available_search_variants`.
            mapped_id (str, optional): Restrict the search to a provider ID
                advertised for this category.
            variant_indices (dict, optional): Per-route starting indexes
                for merged pagination, keyed by the returned route_key.
                Routes not present use ``index``. Set a route's offset to None to
                skip it, or reuse the previous result's next_variant_indices.
        """
        variants = select_routes(self._search_variants(), category, variant, mapped_id)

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
            offset = offsets.get(route_key, index)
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
                item = smapi_item(record, self)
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
            search_type=category,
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
        record = self._client.get_media_metadata(object_id)
        if record.get("id") and record["id"] != object_id:
            raise MusicServiceException("Provider returned different item metadata")
        return smapi_item({**record, "id": object_id, "kind": "mediaMetadata"}, self)

    def get_media_uri(self, item_id):
        """Read the provider streaming URI for one ID."""
        return self._client.get_media_uri(item_id)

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
            "primary": smapi_item(primary, self) if primary else None,
            "items": [smapi_item(record, self) for record in data["items"]],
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
