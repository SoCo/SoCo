"""Account-scoped service discovery, browsing and search.

Browse results retain the account needed to build DIDL on demand.
Pass items to the group coordinator for playback or queue operations.
"""

import json
import logging
import re
from collections.abc import Mapping

import requests

from .. import discovery
from ..xml import XML
from ..exceptions import (
    MusicServiceAuthException,
    MusicServiceException,
)
from .descriptor import ServiceDescriptor
from .catalog import (
    search_routes,
    select_routes,
    parse_presentation_map,
    parse_string_tables,
    PresentationMap,
)
from .content import (
    _content_endpoint,
    _content_headers,
    _content_section,
    _service_manifest,
)
from .credentials import (
    _account_content_device_id,
    _local_time_zone,
    AccountTier,
    ConfiguredMusicServiceAccount,
)
from .models import (
    smapi_item,
    MusicServiceBrowseItem,
    MusicServiceBrowseResult,
    MusicServiceBrowseSection,
    ProviderAction,
)
from . import smapi
from .smapi import _BrowseSoapFault
from .util import SMAPI_NS, _element_value, _explicit_bool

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
    load = getattr(provider, "get_accounts", None)
    if load is not None:
        return list(load(device=device, timeout=timeout))
    if callable(provider):
        return list(provider(device=device, timeout=timeout))
    return list(provider)


class MusicService:
    """Browse one service account and return items usable by the player.

    Supply the service name or descriptor and an account or credential provider.
    Select an explicit account if a provider returns multiple registrations.
    Use from_token_store for accounts linked using ServiceDescriptor.
    """

    @classmethod
    def from_token_store(
        cls, descriptor, *, serial_number, udn, tier=AccountTier.UNKNOWN, **kwargs
    ):
        """Use a linked account's token pair with its player serial and UDN."""
        device = descriptor.device or discovery.any_soco()
        if device is None:
            raise MusicServiceException("No Sonos player available")
        token, key = descriptor.token_store.load_token_pair(
            descriptor.service_id, device.household_id
        )
        account = ConfiguredMusicServiceAccount(
            descriptor.service_id, serial_number, udn, token=token, key=key, tier=tier
        )
        return cls(descriptor, device=device, account=account, **kwargs)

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
        self.device = (
            device or getattr(service_name, "device", None) or discovery.any_soco()
        )
        if self.device is None:
            raise MusicServiceException("No Sonos player available")
        self.descriptor = (
            ServiceDescriptor(service_name, device=self.device)
            if isinstance(service_name, str)
            else service_name
        )
        self.session = session or requests.Session()
        self.account = account or self._single_configured_account(credential_provider)
        if self.account.service_id != int(self.descriptor.service_id):
            raise MusicServiceException(
                f"Account belongs to service {self.account.service_id}, not "
                f"{self.descriptor.service_id}"
            )

        self.allow_credential_refresh = allow_credential_refresh
        self.explicit_content = explicit_content
        self.time_zone = time_zone or _local_time_zone()
        self.language = language
        self.device_id, self.controller_id = smapi.device_identity(self.device)
        self._session_id = ""
        self._account_household_id = None
        if self.account.udn:
            try:
                self._account_household_id = _account_content_device_id(
                    self.device.household_id, self.account
                )
            except MusicServiceAuthException:
                # Some registrations lack a numeric account UID.
                pass
        self._versions = {}
        self._catalog = {}

    @classmethod
    def get_accounts(cls, device=None, timeout=8, credential_provider=None):
        """Return accounts supplied by a credential provider.

        Args:
            device (SoCo, optional): Device passed to the provider.
            timeout (float): Timeout passed to the provider.
            credential_provider (callable, object or iterable): Provider
                accepting ``device`` and ``timeout`` keyword arguments and
                returning :class:`ConfiguredMusicServiceAccount` records,
                an object with a ``get_accounts`` method, or a list of
                accounts returned by ``speaker.get_configured_music_services``.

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

    def _single_configured_account(self, provider):
        accounts = [
            account
            for account in _load_accounts(provider, self.device)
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
            # Built-in TuneIn uses serial zero and a service descriptor.
            udn = (
                self.descriptor.desc
                if self.descriptor.service_type == TUNEIN_SERVICE_TYPE
                else ""
            )
            return ConfiguredMusicServiceAccount(self.descriptor.service_id, 0, udn)
        if provider is None:
            raise MusicServiceAuthException(
                f"No {self.descriptor.service_name} account was supplied; "
                "pass account=... or credential_provider=..."
            )
        raise MusicServiceAuthException(
            f"No configured {self.descriptor.service_name} account "
            "was found in this household"
        )

    def _request(self, action, fields, *, household_id=None):
        """Send one SMAPI operation using this service's current credentials."""
        if self.account.token == "needs_reauth":
            raise MusicServiceAuthException(
                "The Sonos household stores needs_reauth instead of a usable token"
            )
        capabilities = int(self.descriptor.capabilities)
        refresh = action == "refreshAuthToken"
        login = action == "getSessionId"
        normal = not (refresh or login)
        zone = self.device.uid if normal and capabilities & (1 << 18) else None
        credentials = smapi.device_credentials(self.device_id, zone)
        header = [credentials]
        headers = {}
        if capabilities & (1 << 17):
            if self.account.ms_sig:
                headers["X-Sonos-MS-Sig"] = self.account.ms_sig
            if self.account.device_cert:
                headers["X-Sonos-DeviceCert"] = self.account.device_cert
                if normal:
                    XML.SubElement(credentials, "deviceCert").text = (
                        self.account.device_cert
                    )
        if normal and self._session_id:
            XML.SubElement(credentials, "sessionId").text = self._session_id

        auth = self.descriptor.auth_type
        if normal and capabilities & 8 and self.account.token:
            headers["Authorization"] = f"Bearer {self.account.token}"
        if normal and auth in ("UserId", "UserIdPassword"):
            user = XML.SubElement(credentials, "login")
            XML.SubElement(user, "username").text = self.account.username
            XML.SubElement(user, "password").text = self.account.password
        elif (
            not login
            and auth != "Anonymous"
            and (auth != "DeviceLink" or self.account.token or refresh)
        ):
            token = XML.SubElement(credentials, "loginToken")
            if refresh or not capabilities & 8:
                if self.account.token:
                    XML.SubElement(token, "token").text = self.account.token
                if self.account.key:
                    XML.SubElement(token, "key").text = self.account.key
            XML.SubElement(token, "householdId").text = (
                household_id or self._account_household_id or self.device.household_id
            )
        if capabilities & (1 << 16) and self.time_zone:
            context = XML.Element("context", {"xmlns": SMAPI_NS})
            header.append(context)
            XML.SubElement(context, "timeZone").text = self.time_zone
            if capabilities & (1 << 21) and self.explicit_content:
                filtering = XML.SubElement(context, "contentFiltering")
                XML.SubElement(filtering, "explicit").text = "true"

        return smapi.send(
            self.descriptor,
            action,
            fields,
            session=self.session,
            header=header,
            controller_id=self.controller_id,
            language=self.language,
            http_headers=headers,
            timeout=40 if login else 20,
        )

    def _refresh_credentials(self, fault=None, *, household_id=None):
        """Use a fault's token pair or request fresh credentials in memory."""
        pair = None
        if fault is not None and not int(self.descriptor.capabilities) & 8:
            pair = smapi.replacement_credentials(fault.detail)
        if pair is None:
            try:
                root = self._request("refreshAuthToken", {}, household_id=household_id)
            except _BrowseSoapFault as error:
                raise error.as_music_service_exception() from error
            result = smapi.result_node(root, "refreshAuthToken")
            pair = result.findtext("authToken"), result.findtext("privateKey")
            if not all(pair):
                raise MusicServiceAuthException(
                    "refreshAuthToken returned no authToken/privateKey pair"
                )
            tier = result.findtext("userInfo/accountTier")
            if tier:
                self.account.tier = AccountTier.parse(tier)
        self.account.token, self.account.key = pair
        self._session_id = ""

    def _ensure_session(self):
        if (
            self.descriptor.auth_type != "DeviceLink"
            or self.account.token
            or self._session_id
        ):
            return
        root = self._request(
            "getSessionId",
            {"username": self.account.username, "password": self.account.password},
        )
        self._session_id = root.findtext(".//getSessionIdResult", "").strip()
        if not self._session_id:
            raise MusicServiceAuthException(
                "getSessionId response did not contain a session ID"
            )

    def _call(self, action, **fields):
        """Retry once after recovering an expired session or token."""
        retried = False
        while True:
            try:
                self._ensure_session()
                return self._request(action, fields)
            except _BrowseSoapFault as fault:
                auth = self.descriptor.auth_type
                if retried:
                    raise fault.as_music_service_exception() from fault
                if auth == "DeviceLink" and fault.invalid_session:
                    self._session_id = ""
                elif (
                    self.allow_credential_refresh
                    and auth != "Anonymous"
                    and fault.is_expired
                ):
                    self._refresh_credentials(fault)
                else:
                    raise fault.as_music_service_exception() from fault
                retried = True

    def _result(self, action, **fields):
        return smapi.result_node(self._call(action, **fields), action)

    @property
    def root_transport(self):
        """Return 'content' for a manifest home page, otherwise 'smapi'.

        Resolve the manifest before choosing the transport. A missing Browse
        declaration is legacy SMAPI; an unavailable manifest is not evidence
        that the service has no Browse endpoint.
        """
        self.get_manifest()
        return "content" if self._catalog["endpoint"] else "smapi"

    def _classic_search_categories(self):
        """Return only actual search containers from getMetadata("search")."""
        if "categories" in self._catalog:
            return self._catalog["categories"]
        categories = []
        index = 0
        while True:
            page = self._metadata_page("search", index, 100)
            for record in page["items"]:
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
        self._catalog["categories"] = categories
        return categories

    def _fallback_categories(self):
        """Use built-in routes or the SMAPI search root when no map defines them."""
        defaults = self.descriptor.search_defaults
        if defaults:
            return defaults
        classic = self._classic_search_categories()
        return {"classic": classic} if classic else {}

    def _search_variants(self):
        presentation = self.get_presentation_map()
        if presentation and presentation.search_categories:
            return presentation.search_variants()
        return search_routes(self._fallback_categories())

    @property
    def search_categories(self):
        """list: Search variants/categories with resolved display labels."""
        presentation = self.get_presentation_map()
        if presentation and presentation.search_categories:
            strings = self._optional(self.get_strings)
            return presentation.search_categories_resolved(strings, self.language)
        return PresentationMap(
            search_categories=self._fallback_categories()
        ).search_categories_resolved()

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
        entry = self.get_manifest().get("presentationMap", {})
        return entry.get("uri") or self.descriptor.presentation_map_uri

    @property
    def strings_uri(self):
        """Return the advertised strings document URI."""
        entry = self.get_manifest().get("strings", {})
        return entry.get("uri") or self.descriptor.strings_uri or ""

    def get_manifest(self):
        """Return the service JSON manifest, fetching and caching it in memory.

        A manifest is fetched on first use and cached until invalidation.
        Services without a manifest return an empty dict.

        Returns:
            dict: The parsed manifest document.
        """
        if "manifest" not in self._catalog:
            manifest = _service_manifest(
                self.descriptor, self.session, language=self.language
            )
            self._catalog["endpoint"] = _content_endpoint(manifest)
            self._catalog["manifest"] = manifest
        return self._catalog["manifest"]

    def _load_catalog_xml(self, uri, key, label, parse):
        if key in self._catalog:
            return self._catalog[key]
        if not uri:
            return None
        try:
            response = self.session.get(
                uri,
                headers={"Accept": "application/xml", "Accept-Language": self.language},
                timeout=20,
            )
            response.raise_for_status()
            version = self.get_manifest().get(key, {}).get("version")
            self._catalog[key] = parse(response.content, uri=uri, version=version)
            return self._catalog[key]
        except requests.RequestException as error:
            raise MusicServiceException(
                f"{self.descriptor.service_name} {label} request failed: {error}"
            ) from error
        except XML.ParseError as error:
            raise MusicServiceException(
                f"{self.descriptor.service_name} {label} was not valid XML"
            ) from error

    def get_presentation_map(self):
        """Return the cached presentation map, or None if none is advertised."""
        return self._load_catalog_xml(
            self.presentation_map_uri,
            "presentationMap",
            "presentation map",
            parse_presentation_map,
        )

    def get_strings(self):
        """Return the cached string tables, or None if none are advertised."""
        return self._load_catalog_xml(
            self.strings_uri, "strings", "strings", parse_string_tables
        )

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
        layout = result.display_type
        if (
            not layout
            and result.requested_id in ("", "root")
            and "__root__" in presentation_map.display_types
        ):
            layout = "__root__"
        if (
            not layout
            and isinstance(parent_item, MusicServiceBrowseItem)
            and parent_item.source_transport != "content-section"
        ):
            layout = parent_item
        if layout:
            result.layout = presentation_map.layout_for(layout, strings, language)
        result.presentation = presentation_map.to_dict(strings, language)
        return result

    def _content_root(self):
        for attempt in range(2):
            headers = _content_headers(
                self.descriptor,
                self.account,
                self._account_household_id or self.device_id,
                self.controller_id,
                self.time_zone,
                self.explicit_content,
                language=self.language,
            )
            try:
                response = self.session.get(
                    self._catalog["endpoint"], headers=headers, timeout=20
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
            # Content refresh uses the household ID, not the scoped browse ID.
            self._refresh_credentials(household_id=self.device.household_id)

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
        views = page.get("views", [])
        if not isinstance(views, list):
            raise MusicServiceException("Content views must be a list")
        for index, view in enumerate(views):
            try:
                section = _content_section(view, self)
            except (AttributeError, TypeError, ValueError) as error:
                raise MusicServiceException(
                    f"Invalid content view at index {index}"
                ) from error
            if section is not None:
                sections.append(section)

        return MusicServiceBrowseResult(
            sections,
            transport="content",
            requested_id="root",
            endpoint=self._catalog["endpoint"],
            raw=page,
        )

    def _metadata_page(self, object_id, index, count, recursive=False):
        fields = {"id": object_id, "index": str(index), "count": str(count)}
        if recursive:
            fields["recursive"] = "true"
        root = self._call("getMetadata", **fields)
        return smapi.media_page(
            root,
            "getMetadata",
            index,
            optional_search=object_id == "search" and index == 0 and not recursive,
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
        object_id = getattr(item, "item_id", item)

        # Even an explicit section called "root" is an enumeration request.
        if (
            isinstance(item, str)
            and item in ("", "root")
            and not recursive
            and self.root_transport == "content"
        ):
            result = self._content_root()
            return (
                self.attach_presentation(result, lang=lang)
                if include_presentation
                else result
            )

        page = self._metadata_page(object_id, index, count, recursive)

        items = [smapi_item(record, self) for record in page["items"]]
        result = MusicServiceBrowseResult(
            items,
            index=page["index"],
            total=page["total"],
            transport="smapi",
            requested_id=object_id,
            raw=page,
            display_type=page.get("displayType", ""),
            provider_count=page["count"],
        )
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

        merged_items = []
        total = 0
        raw = []
        variant_pages = []
        next_indices = {}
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
            root = self._call(
                "search",
                id=route_id,
                term=term,
                index=str(start_index),
                count=str(count),
            )
            page = smapi.media_page(root, "search", start_index)
            next_index = page["index"] + page["count"]
            if start_index < next_index < page["total"]:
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
        """Return standalone metadata without changing playback.

        A service may allow a track within a playlist but deny standalone
        playback here. To start within that playlist, pass the playlist to
        :meth:`soco.core.SoCo.play_now` with its zero-based ``start_index``.
        """
        object_id = getattr(item, "item_id", item)
        record = _element_value(self._result("getMediaMetadata", id=object_id))
        if not isinstance(record, dict):
            raise MusicServiceException("getMediaMetadata returned no item")
        if record.get("id") and record["id"] != object_id:
            raise MusicServiceException("Provider returned different item metadata")
        return smapi_item({**record, "id": object_id, "kind": "mediaMetadata"}, self)

    def get_media_uri(self, item_id):
        """Read the provider streaming URI for one ID."""
        return _element_value(self._result("getMediaURI", id=item_id))

    @staticmethod
    def _related_actions(relations, strings):
        """Flatten action groups and resolve their labels and messages."""
        for wrapper in relations["actions"]:
            entries = wrapper.get("action", [])
            if isinstance(entries, Mapping):
                entries = [entries]
            for entry in entries:
                action_type = entry.get("actionType", "")
                details = entry.get(action_type + "Action") or {}
                title = entry.get("title", "")
                success_id = entry.get("successMessageStringId", "")
                failure_id = entry.get("failureMessageStringId", "")
                yield {
                    "id": entry.get("id", ""),
                    "title": strings.get(title, title),
                    "action_type": action_type,
                    "refresh_on_success": _explicit_bool(
                        details.get("refreshOnSuccess")
                    ),
                    "success_message_id": success_id,
                    "failure_message_id": failure_id,
                    "success_message": strings.get(success_id, ""),
                    "failure_message": strings.get(failure_id, ""),
                    "show_in_browse": _explicit_bool(entry.get("showInBrowse")),
                    "details": details,
                }

    def get_extended_metadata(self, item):
        """Return extended metadata with localized links and action titles."""
        object_id = getattr(item, "item_id", item)
        data = smapi.parse_extended_metadata(
            self._result("getExtendedMetadata", id=object_id)
        )
        primary = data["primary"]
        data["primary"] = smapi_item(primary, self) if primary else None
        data["items"] = [smapi_item(record, self) for record in data["items"]]

        strings = self.localized_strings()
        relations = data["relations"]
        for kind in ("browse", "play", "text"):
            for entry in relations[kind]:
                if "title" in entry:
                    title = entry["title"]
                    entry["title"] = strings.get(title, title)

        data["actions"] = list(self._related_actions(relations, strings))
        return data

    def get_provider_actions(self, item, data=None):
        """Return links and opt-in HTTP actions from extended metadata."""
        if data is None:
            data = self.get_extended_metadata(item)
        primary = data.get("primary")
        item_id = getattr(item, "item_id", item)
        if primary is not None and primary.item_id != item_id:
            return []

        actions = []
        for entry in data["actions"]:
            if entry["show_in_browse"] is False:
                continue

            title = entry["title"]
            details = entry["details"]
            url = details.get("url")
            if not title or not url:
                continue

            if entry["action_type"] == "openUrl":
                actions.append(ProviderAction(title, url))
                continue
            if entry["action_type"] != "simpleHttpRequest":
                continue

            raw_headers = details.get("httpHeaders", {}).get("httpHeader", [])
            if isinstance(raw_headers, dict):
                raw_headers = [raw_headers]
            headers = {pair["header"]: pair["value"] for pair in raw_headers}
            actions.append(
                ProviderAction(
                    title=title,
                    url=url,
                    method=details.get("method", ""),
                    headers=headers,
                    success_message=entry["success_message"],
                    failure_message=entry["failure_message"],
                    refresh_on_success=entry["refresh_on_success"] is True,
                )
            )
        return actions

    def get_extended_metadata_text(self, item, metadata_type):
        """Return the provider text body for one declared relatedText entry."""
        object_id = getattr(item, "item_id", item)
        if not metadata_type:
            raise MusicServiceException("metadata_type is required")
        result = self._result(
            "getExtendedMetadataText", id=object_id, type=metadata_type
        )
        value = _element_value(result)
        return value.strip() if isinstance(value, str) else value

    def get_last_update(self):
        """Return the provider's opaque catalog and favorites version strings."""
        value = _element_value(self._result("getLastUpdate"))
        return value if isinstance(value, dict) else {"value": value}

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
        object_id = getattr(item, "item_id", item)
        return smapi.parse_scroll_indices(
            self._result("getScrollIndices", id=object_id)
        )

    def invalidate_caches(self):
        """Drop the manifest, presentation map, strings and search categories."""
        self._catalog.clear()

    def set_played_seconds(self, item, seconds):
        """Report listening progress for one item back to the provider."""
        object_id = getattr(item, "item_id", item)
        self._call("setPlayedSeconds", id=object_id, seconds=str(int(seconds)))
