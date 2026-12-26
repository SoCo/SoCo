"""Manifest, presentation-map and strings data for configured services.

Services may advertise a JSON ``manifest`` and an XML presentation map
through their descriptor or manifest. The presentation map references
localized strings by id; the manifest advertises the ``strings`` document
which resolves them. This module parses these documents into usable
structures. The browser keeps the parsed results cached in memory, so the
documents are only fetched once per :class:`MusicService` instance.
"""

import re
from collections.abc import Mapping

import requests

from ..exceptions import MusicServiceException
from ..xml import XML
from .util import _as_mapping, _as_string, _explicit_bool, _local_name


def search_routes(groups):
    """Index ordered presentation groups by category and unique provider route."""
    variants = {}
    for group in groups:
        for category in group["categories"]:
            routes = variants.setdefault(category["id"], [])
            route = (group["id"], category["mapped_id"])
            if route not in routes:
                routes.append(route)
    return variants


def select_routes(all_variants, category, variant, mapped_id=None):
    """Resolve a category using only advertised provider routes."""
    variants = all_variants.get(category)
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
    return variants


class StringTables:
    """Parsed localized string tables for one music service.

    The presentation map references strings by id (``StringId``,
    ``PromptStringId``, ``OnSuccessStringId``, ...).  The strings document
    resolves those ids to display text per language.  :attr:`tables` maps a
    language tag (``en-US``, ``de-DE``, ...) to a ``{string_id: text}`` dict.
    """

    def __init__(self, uri="", version=None, tables=None, raw_xml=""):
        self.uri = uri
        self.version = version
        self.tables = {lang: dict(entries) for lang, entries in (tables or {}).items()}
        self.raw_xml = raw_xml

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} uri={self.uri!r} version="
            f"{self.version} languages={len(self.tables)} at {hex(id(self))}>"
        )

    @property
    def languages(self):
        """tuple: The language tags with a table, in document order."""
        return tuple(self.tables)

    def localized(self, lang="en-US", *, fallback=True):
        """Prefer the requested locale, then its language, then English."""
        if not fallback:
            return self.tables.get(lang, {})
        tags = {tag.lower(): table for tag, table in self.tables.items()}
        requested = lang.lower()
        if requested in tags:
            return tags[requested]
        for base in (requested.split("-")[0], "en"):
            if base in tags:
                return tags[base]
            for tag, table in tags.items():
                if tag.startswith(base + "-"):
                    return table
        return {}

    def resolve(self, string_id, lang="en-US", default=None):
        """Return the display text for a string id in a language.

        Args:
            string_id (str): The id referenced by the presentation map.
            lang (str): The desired language tag.
            default: Returned when the id is unknown; ``string_id`` itself
                when ``None``.
        """
        if not string_id:
            return default
        text = self.localized(lang).get(string_id)
        if text is None:
            return string_id if default is None else default
        return text

    @staticmethod
    def format(text, values):
        """Substitute ``{token}`` placeholders in a localized template.

        Missing tokens are replaced with an empty string; when that happens,
        leading/trailing separators left behind by the substitution are
        trimmed so a template such as ``{artist} - {album}`` does not render
        with a trailing dash after the artist name.
        """
        if not text or not values:
            return text
        missing = False

        def replace(match):
            nonlocal missing
            key = match.group(1)
            value = values.get(key)
            if value is None or value == "":
                missing = True
                return ""
            return str(value)

        result = re.sub(r"\{([A-Za-z0-9_]+)\}", replace, str(text))
        if missing:
            result = result.strip(" -–—/|,;:")
        return result


class PresentationMap:
    """A parsed music-service presentation map.

    The presentation map is the XML document which tells controllers how to
    present a service: which search categories and variants exist, which
    display types to use for each container, how artwork and browse icons
    scale, and which quality badges streams may carry. Selected blocks are
    parsed into plain dicts/lists; the original XML is retained in
    :attr:`raw_xml`.
    """

    def __init__(
        self,
        uri="",
        version=None,
        page_size=None,
        artwork_size_map=None,
        browse_icon_size_map=None,
        display_types=None,
        search_categories=None,
        menu_item_overrides=None,
        stream_quality_badges=None,
        quality_badge_flags=None,
        now_playing_ratings=None,
        quick_skips=None,
        list_overlays=None,
        raw_xml="",
    ):
        self.uri = uri
        self.version = version
        self.page_size = page_size
        self.artwork_size_map = dict(artwork_size_map or {})
        self.browse_icon_size_map = dict(browse_icon_size_map or {})
        self.display_types = dict(display_types or {})
        self.search_categories = {
            variant: list(entries)
            for variant, entries in (search_categories or {}).items()
        }
        self.menu_item_overrides = list(menu_item_overrides or [])
        self.stream_quality_badges = dict(stream_quality_badges or {})
        self.quality_badge_flags = dict(quality_badge_flags or {})
        self.now_playing_ratings = list(now_playing_ratings or [])
        self.quick_skips = {
            skip_type: dict(entry) for skip_type, entry in (quick_skips or {}).items()
        }
        self.list_overlays = list(list_overlays or [])
        self.raw_xml = raw_xml

    def __repr__(self):
        return (
            f"<{self.__class__.__name__} uri={self.uri!r} version="
            f"{self.version} at {hex(id(self))}>"
        )

    def search_variants(self):
        """Return the ordered provider routes per category."""
        return search_routes(self.search_categories_resolved())

    def display_type_id(self, item_or_id):
        """Return the presentation-map display-type id for an item or id."""
        if isinstance(item_or_id, str):
            return item_or_id
        display_type = getattr(item_or_id, "display_type", "") or ""
        if not display_type:
            raw = getattr(item_or_id, "raw", None) or {}
            if isinstance(raw, Mapping):
                display_type = raw.get("displayType", "") or ""
        return str(display_type or "")

    def resolve_display_type(
        self, display_type_id, string_tables=None, lang="en-US", values=None
    ):
        """Return one display type with its lines and strings resolved.

        The returned dict always carries ``id``, ``display_mode``,
        ``item_thumbnails``, ``lines`` and ``header``. Optional theme and
        colour fields are included when the presentation map defines them.
        """
        node = self.display_types.get(display_type_id) or {}
        result = {
            "id": display_type_id,
            "display_mode": node.get("display_mode", ""),
            "item_thumbnails": node.get("item_thumbnails", ""),
            "lines": self._resolve_lines(
                node.get("lines", []), string_tables, lang, values
            ),
            "header": self._resolve_lines(
                node.get("header", []), string_tables, lang, values
            ),
        }
        for key in (
            "theme",
            "background_color",
            "title",
            "subtitle",
            "primary",
            "secondary",
        ):
            if node.get(key):
                result[key] = node[key]
        return result

    @staticmethod
    def _resolve_lines(lines, string_tables, lang, values):
        resolved = []
        for line in lines:
            entry = dict(line)
            if entry.get("string_id"):
                table = string_tables.localized(lang) if string_tables else {}
                if entry["string_id"] in table:
                    text = table[entry["string_id"]]
                else:
                    text = entry["string_id"]
                    entry["unresolved"] = True
                entry["text"] = StringTables.format(text, values)
                entry["raw_id"] = entry["string_id"]
            elif entry.get("token") and values:
                entry["value"] = values.get(entry["token"], "")
            resolved.append(entry)
        return resolved

    def layout_for(self, item_or_id, string_tables=None, lang="en-US"):
        """Return the resolved layout for an item or display-type id.

        This is the presentation-map contract a controller uses to render an
        item: the display mode (``GRID``, ``LIST``, ``HERO``, ``EDITORIAL``,
        ``TABLE``, ``TEXT``, ...), the lines/header to show, whether to show
        thumbnails, and any theme/colour hints. String-id lines are resolved
        through the supplied string tables. Item fields fill template tokens.
        The source table stays unchanged.
        """
        display_type_id = self.display_type_id(item_or_id)
        values = _presentation_values(item_or_id)
        return self.resolve_display_type(display_type_id, string_tables, lang, values)

    def search_categories_resolved(self, string_tables=None, lang="en-US"):
        """Return provider labels, leaving untranslated entries unlabeled."""
        table = string_tables.localized(lang) if string_tables else {}
        variants = []
        for variant, entries in self.search_categories.items():
            variant_label = table.get(variant)
            categories = []
            for entry in entries:
                category_id = entry["id"]
                category_label = table.get(category_id)
                categories.append(
                    {
                        "id": category_id,
                        "label": category_label,
                        "mapped_id": entry["mapped_id"],
                        "custom": entry.get("custom", False),
                    }
                )
            variants.append(
                {
                    "id": variant,
                    "label": variant_label,
                    "categories": categories,
                }
            )
        return variants

    def artwork_uri(self, item, size, *, browse_icon=False):
        """Resolve provider artwork for the exact pixel size requested.

        Accept an item or its URI. Use browse_icon for the separate icon map.
        An unmapped ratio stays unresolved. Static URLs pass through unchanged.
        """
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError("size must be a positive integer")
        uri = item if isinstance(item, str) else item.album_art_uri
        if not uri:
            return ""
        mapping = self.browse_icon_size_map if browse_icon else self.artwork_size_map
        substitution = mapping.get(size)
        for key, value in (
            ("width", str(size)),
            ("height", str(size)),
            ("ratio", substitution),
        ):
            if value:
                token = "{" + key + "}"
                uri = uri.replace("$" + token, value).replace(token, value)
        return uri

    def to_dict(self, string_tables=None, lang="en-US"):
        """Return a JSON-serializable view of the presentation map."""
        resolved = self.resolve_strings(string_tables, lang)
        return {
            "uri": self.uri,
            "version": self.version,
            "page_size": self.page_size,
            "artwork_size_map": dict(self.artwork_size_map),
            "browse_icon_size_map": dict(self.browse_icon_size_map),
            "display_types": resolved["display_types"],
            "search_categories": resolved["search_categories"],
            "menu_item_overrides": resolved["menu_item_overrides"],
            "stream_quality_badges": dict(self.stream_quality_badges),
            "quality_badge_flags": {
                key: dict(value) for key, value in self.quality_badge_flags.items()
            },
            "now_playing_ratings": resolved["now_playing_ratings"],
            "quick_skips": {
                key: dict(value) for key, value in self.quick_skips.items()
            },
            "list_overlays": resolved["list_overlays"],
        }

    def resolve_strings(self, string_tables, lang="en-US"):
        """Return a dict with presentation-map string ids resolved to text.

        The presentation map references localized strings by id
        (``StringId``, ``PromptStringId``, ``SuccessStringId``,
        ``FailureStringId``, ``InProgressStringId``, ``OnSuccessStringId``,
        ``OnFailureStringId`` and ``OnSkipLimitReachedStringId`` on menu-item
        overrides; ``StringId``/``OnSuccessStringId``/``OnFailureStringId``/
        ``OnSkipLimitReachedStringId`` on ratings; ``string_id`` on display
        lines). This returns a plain dict with ``menu_item_overrides``,
        ``now_playing_ratings`` and ``display_types``, with each id resolved
        into its own text field plus ``raw_<attr>`` keys keeping the original
        ids.

        Args:
            string_tables (:class:`StringTables`): The service strings.
            lang (str): The desired language tag.

        Returns:
            dict: ``{"menu_item_overrides": [...], "now_playing_ratings":
            [...], "display_types": {...}}`` with string ids resolved.
        """

        def resolve(string_id):
            if string_tables is None:
                return string_id
            return string_tables.resolve(string_id, lang)

        # Map a presentation-map string-id attribute to its resolved field
        # name.  Menu entries can carry separate prompt/success/failure/
        # in-progress texts, so each id is resolved into its own field rather
        # than collapsing them all into a single "text" (which would lose
        # information for entries carrying more than one id).
        text_fields = {
            "StringId": "text",
            "PromptStringId": "prompt_text",
            "SuccessStringId": "success_text",
            "FailureStringId": "failure_text",
            "InProgressStringId": "in_progress_text",
            "OnSuccessStringId": "on_success_text",
            "OnFailureStringId": "on_failure_text",
            "OnSkipLimitReachedStringId": "on_skip_limit_reached_text",
        }

        def resolved_override(override):
            result = dict(override)
            for raw_key, text_key in text_fields.items():
                if result.get(raw_key):
                    result[text_key] = resolve(result[raw_key])
                    result[f"raw_{raw_key}"] = result[raw_key]
            return result

        def resolved_rating(entry):
            result = {
                key: dict(value) if isinstance(value, dict) else value
                for key, value in entry.items()
            }
            rating = result["rating"]
            # Mirror the menu-override treatment: a rating can carry both a
            # button label (StringId) and a success message
            # (OnSuccessStringId); resolve each into its own field instead of
            # taking the first and discarding the other.
            for raw_key, text_key in (
                ("string_id", "text"),
                ("on_success_string_id", "success_text"),
                ("on_failure_string_id", "failure_text"),
                ("on_skip_limit_reached_string_id", "skip_limit_text"),
            ):
                raw_id = rating.get(raw_key)
                if raw_id:
                    rating[text_key] = resolve(raw_id)
                    rating[f"raw_{raw_key}"] = raw_id
            return result

        def resolved_display_type(node):
            result = dict(node)
            for key in ("lines", "header"):
                lines = []
                for line in result.get(key, []):
                    entry = dict(line)
                    if entry.get("string_id"):
                        table = string_tables.localized(lang) if string_tables else {}
                        if entry["string_id"] in table:
                            entry["text"] = table[entry["string_id"]]
                        else:
                            entry["text"] = entry["string_id"]
                            entry["unresolved"] = True
                        entry["raw_id"] = entry["string_id"]
                    lines.append(entry)
                if lines:
                    result[key] = lines
            return result

        def resolved_overlay(overlay):
            result = dict(overlay)
            for key, value in list(result.items()):
                if key.lower().endswith("stringid") and value:
                    result[f"{key}_text"] = resolve(value)
            return result

        return {
            "menu_item_overrides": [
                resolved_override(override) for override in self.menu_item_overrides
            ],
            "now_playing_ratings": [
                resolved_rating(entry) for entry in self.now_playing_ratings
            ],
            "display_types": {
                key: resolved_display_type(node)
                for key, node in self.display_types.items()
            },
            "search_categories": self.search_categories_resolved(string_tables, lang),
            "list_overlays": [
                resolved_overlay(overlay) for overlay in self.list_overlays
            ],
        }


def _presentation_values(item):
    """Return the item fields available to presentation-map templates."""
    if item is None or isinstance(item, str):
        return {}
    values = {}
    for key in (
        "title",
        "artist",
        "album",
        "summary",
        "duration",
        "release_date",
        "item_type",
        "kind",
    ):
        value = getattr(item, key, None)
        if value not in (None, ""):
            values[key] = value
    raw = getattr(item, "raw", None) or {}
    if isinstance(raw, Mapping):
        content = raw.get("content")
        if isinstance(content, Mapping):
            record = content.get("track") or content.get("container") or {}
            if isinstance(record, Mapping):
                for key in ("name", "title", "summary", "duration", "releaseDate"):
                    if key not in values and record.get(key) not in (None, ""):
                        values["title" if key == "name" else key] = record[key]
                artist = record.get("artist")
                if isinstance(artist, Mapping) and artist.get("name"):
                    values.setdefault("artist", artist["name"])
                album = record.get("album")
                if isinstance(album, Mapping) and album.get("name"):
                    values.setdefault("album", album["name"])
    return values


def parse_presentation_map(payload, uri="", version=None):
    """Parse presentation-map XML bytes into a :class:`PresentationMap`.

    Args:
        payload (bytes): The raw presentation-map document.
        uri (str): Where the document was fetched from, kept for reference.
        version: The version advertised by the manifest, if any.

    Returns:
        :class:`PresentationMap`: The parsed model.

    Raises:
        XML.ParseError: If ``payload`` is not well-formed XML.
    """
    root = XML.fromstring(payload)

    page_size = None
    browse_options = next(
        (
            element
            for element in root.iter()
            if _local_name(element.tag) == "BrowseOptions"
        ),
        None,
    )
    if browse_options is not None and browse_options.get("PageSize"):
        try:
            page_size = int(browse_options.get("PageSize"))
        except ValueError:
            pass

    artwork_size_map = {}
    browse_icon_size_map = {}
    display_types = {}
    search_categories = {}
    menu_item_overrides = []
    stream_quality_badges = {}
    quality_badge_flags = {}
    now_playing_ratings = []
    quick_skips = {}
    list_overlays = []

    for block in root.iter():
        if _local_name(block.tag) != "PresentationMap":
            continue
        block_type = block.get("type", "")
        if block_type == "ArtWorkSizeMap":
            artwork_size_map = _parse_size_entries(block)
        elif block_type == "BrowseIconSizeMap":
            browse_icon_size_map = _parse_size_entries(block)
        elif block_type == "DisplayType":
            display_types = _parse_display_types(block)
        elif block_type == "Search":
            for variant, entries in _parse_search_categories(block).items():
                search_categories.setdefault(variant, []).extend(entries)
        elif block_type == "InfoView":
            menu_item_overrides = _parse_menu_item_overrides(block)
        elif block_type == "StreamQualityBadgeDictionary":
            stream_quality_badges = _parse_quality_badges(block)
            quality_badge_flags = _parse_quality_badge_flags(block)
        elif block_type in ("NowPlayingRatings", "NowPlayingRatings_v2"):
            now_playing_ratings.extend(_parse_now_playing_ratings(block))
        elif block_type == "QuickSkips":
            quick_skips = _parse_quick_skips(block)
        elif block_type == "ListOverlays":
            list_overlays = _parse_list_overlays(block)

    return PresentationMap(
        uri=uri,
        version=version,
        page_size=page_size,
        artwork_size_map=artwork_size_map,
        browse_icon_size_map=browse_icon_size_map,
        display_types=display_types,
        search_categories=search_categories,
        menu_item_overrides=menu_item_overrides,
        stream_quality_badges=stream_quality_badges,
        quality_badge_flags=quality_badge_flags,
        now_playing_ratings=now_playing_ratings,
        quick_skips=quick_skips,
        list_overlays=list_overlays,
        raw_xml=payload.decode("utf-8", "replace"),
    )


def _parse_size_entries(block):
    """Parse an ``imageSizeMap``/``browseIconSizeMap`` block into {size: sub}."""
    result = {}
    for entry in block.iter():
        if _local_name(entry.tag) != "sizeEntry":
            continue
        size = entry.get("size")
        substitution = entry.get("substitution")
        if not size or not substitution:
            continue
        try:
            result[int(size)] = substitution
        except ValueError:
            continue
    return result


def _parse_display_types(block):
    """Parse a ``DisplayType`` block into {id: {display_mode, lines, ...}}."""
    result = {}
    for node in block:
        name = _local_name(node.tag)
        if name == "RootNodeDisplayType":
            result["__root__"] = _parse_display_node(node)
        elif name == "DisplayType" and node.get("id"):
            result[node.get("id")] = _parse_display_node(node)
        elif name == "Popup":
            result["__popup__"] = _parse_display_node(node)
    return result


def _parse_display_node(node):
    parsed = {}
    for child in node:
        name = _local_name(child.tag)
        if name == "DisplayMode":
            parsed["display_mode"] = (child.text or "").strip()
        elif name in ("Lines", "Header"):
            lines = [
                parsed_line
                for line in child
                if _local_name(line.tag) == "Line"
                for parsed_line in [_parse_line(line)]
                if parsed_line is not None
            ]
            if lines:
                parsed["lines" if name == "Lines" else "header"] = lines
        elif name == "ItemThumbnails":
            parsed["item_thumbnails"] = child.get("source", "")
        elif name in (
            "Theme",
            "backgroundColor",
            "TITLE",
            "SUBTITLE",
            "PRIMARY",
            "SECONDARY",
        ):
            key = "background_color" if name == "backgroundColor" else name.lower()
            parsed[key] = (child.text or "").strip()
    return parsed


def _parse_line(line):
    parsed = {}
    if line.get("stringId"):
        parsed["string_id"] = line.get("stringId")
    elif line.get("token"):
        parsed["token"] = line.get("token")
    return parsed or None


def _parse_search_categories(block):
    """Parse a ``Search`` block into {variant: [{id, mapped_id, custom}]}."""
    result = {}
    for categories in block.iter():
        if _local_name(categories.tag) != "SearchCategories":
            continue
        variant = categories.get("stringId", "default")
        entries = result.setdefault(variant, [])
        for category in categories:
            name = _local_name(category.tag)
            if name == "Category":
                category_id = category.get("id", "")
                mapped_id = category.get("mappedId") or category_id
                if category_id and mapped_id:
                    entries.append(
                        {
                            "id": category_id,
                            "mapped_id": mapped_id,
                            "custom": False,
                        }
                    )
            elif name == "CustomCategory":
                category_id = category.get("stringId", "")
                mapped_id = category.get("mappedId", "")
                if category_id and mapped_id:
                    entries.append(
                        {
                            "id": category_id,
                            "mapped_id": mapped_id,
                            "custom": True,
                        }
                    )
    return result


def _parse_menu_item_overrides(block):
    """Parse an ``InfoView`` block into the menu-item override attributes."""
    return [
        dict(item.attrib)
        for item in block.iter()
        if _local_name(item.tag) == "MenuItem"
    ]


def _parse_quality_badges(block):
    """Parse a ``StreamQualityBadgeDictionary`` block into {id: text}."""
    result = {}
    for badge in block.iter():
        if _local_name(badge.tag) != "QualityBadgeMap":
            continue
        if badge.get("id"):
            result[badge.get("id")] = badge.get("text", "")
    return result


def _parse_quality_badge_flags(block):
    """Parse per-badge track/program enable flags."""
    result = {}
    for badge in block.iter():
        if _local_name(badge.tag) != "QualityBadgeMap":
            continue
        badge_id = badge.get("id")
        if not badge_id:
            continue
        result[badge_id] = {
            "track_enabled": _explicit_bool(badge.get("trackEnabled")),
            "program_enabled": _explicit_bool(badge.get("programEnabled")),
        }
    return result


def _parse_now_playing_ratings(block):
    """Parse a ``NowPlayingRatings`` block into per-rating entries.

    Each ``<Match>`` groups one vote/rating state (``propname``/``value``) and
    every ``<Rating>`` under it carries its ids, skip behavior and one icon
    URL per controller.  ``NowPlayingRatings_v2`` additionally carries
    ``type``/``state`` attributes on both the match and the rating.
    """
    result = []
    for match in block.iter():
        if _local_name(match.tag) != "Match":
            continue
        for rating in match.iter():
            if _local_name(rating.tag) != "Rating":
                continue
            icons = {}
            for icon in rating:
                if _local_name(icon.tag) != "Icon":
                    continue
                if icon.get("Controller") and icon.get("Uri"):
                    icons[icon.get("Controller")] = icon.get("Uri")
            result.append(
                {
                    "propname": match.get("propname", ""),
                    "value": match.get("value", ""),
                    "type": match.get("type"),
                    "state": match.get("state"),
                    "rating": {
                        "id": rating.get("Id", ""),
                        "string_id": rating.get("StringId", ""),
                        "auto_skip": rating.get("AutoSkip", ""),
                        "on_success_string_id": rating.get("OnSuccessStringId", ""),
                        "on_failure_string_id": rating.get("OnFailureStringId", ""),
                        "on_skip_limit_reached_string_id": rating.get(
                            "OnSkipLimitReachedStringId", ""
                        ),
                        "type": rating.get("Type"),
                        "state": rating.get("State"),
                        "icons": icons,
                    },
                }
            )
    return result


def _parse_list_overlays(block):
    """Parse a ``ListOverlays`` block into a list of overlay dicts."""
    return [
        dict(overlay.attrib)
        for overlay in block.iter()
        if _local_name(overlay.tag) == "Overlay"
    ]


def _parse_quick_skips(block):
    """Parse a ``QuickSkips`` block into {type: {forward, backward seconds}}."""
    result = {}
    for skip in block.iter():
        if _local_name(skip.tag) != "QuickSkip":
            continue
        skip_type = skip.get("type", "")
        if not skip_type:
            continue
        entry = {}
        for attr, key in (
            ("forwardSeconds", "forward_seconds"),
            ("backwardSeconds", "backward_seconds"),
        ):
            raw = skip.get(attr)
            if raw:
                try:
                    entry[key] = int(raw)
                except ValueError:
                    pass
        result[skip_type] = entry
    return result


def parse_string_tables(payload, uri="", version=None):
    """Parse a strings document into a :class:`StringTables`.

    The document is the ``<stringtables>`` XML advertised by the manifest's
    ``strings`` entry: one ``<stringtable xml:lang="...">`` per language,
    each holding ``<string stringId="...">text</string>`` entries.

    Args:
        payload (bytes): The raw strings document.
        uri (str): Where the document was fetched from, kept for reference.
        version: The version advertised by the manifest, if any.

    Returns:
        :class:`StringTables`: The parsed model.
    """
    try:
        root = XML.fromstring(payload)
    except XML.ParseError:
        # Some labels contain literal " & " (for example, "Music & Video").
        # Only repair plain string text. Preserve entities and the source XML.
        repaired = re.sub(
            rb"(<string\b[^>]*>)([^<]*)(</string>)",
            lambda m: m[1] + m[2].replace(b" & ", b" &amp; ") + m[3],
            payload,
        )
        if repaired == payload:
            raise
        root = XML.fromstring(repaired)
    tables = {}
    # ``xml:lang`` is a namespaced attribute: ElementTree exposes it under the
    # XML namespace URI, so both spellings are handled here.
    lang_keys = ("xml:lang", "lang", "{http://www.w3.org/XML/1998/namespace}lang")
    for table in root.iter():
        if _local_name(table.tag) != "stringtable":
            continue
        lang = next(
            (table.get(key) for key in lang_keys if table.get(key)),
            None,
        )
        if not lang:
            continue
        entries = {}
        for entry in table:
            if _local_name(entry.tag) != "string":
                continue
            string_id = entry.get("stringId")
            if string_id:
                entries[string_id] = entry.text or ""
        tables[lang] = entries
    return StringTables(
        uri=uri,
        version=version,
        tables=tables,
        raw_xml=payload.decode("utf-8", "replace"),
    )


def _resolve_strings_uri(music_service, manifest=None):
    """Return the service strings URI, or ``""`` when none exists.

    The selected manifest's ``strings.uri`` entry wins when present; the
    descriptor's ``StringsUri`` is the legacy fallback.
    """
    if manifest:
        entry = _as_mapping(manifest.get("strings"))
        uri = _as_string(entry.get("uri"))
        if uri:
            return uri
    if getattr(music_service, "strings_uri", None):
        return music_service.strings_uri
    return ""


def _fetch_string_tables(music_service, session, manifest=None, language="en-US"):
    """Fetch and parse a service's strings document.

    The URI is resolved from the descriptor or the (already fetched)
    ``manifest``.  Returns ``None`` when the service does not advertise one.
    Network and parse failures raise :class:`MusicServiceException`.

    Args:
        music_service: The legacy descriptor object.
        session: The shared requests session.
        manifest (dict, optional): The parsed service manifest, when already
            available.
        language (str): Value for the ``Accept-Language`` header.

    Returns:
        :class:`StringTables` or ``None``.
    """
    uri = _resolve_strings_uri(music_service, manifest)
    if not uri:
        return None
    version = None
    if manifest:
        entry = _as_mapping(manifest.get("strings"))
        version = entry.get("version")
    try:
        response = session.get(
            uri,
            headers={"Accept": "application/xml", "Accept-Language": language},
            timeout=20,
        )
        response.raise_for_status()
    except requests.RequestException as error:
        raise MusicServiceException(
            f"{music_service.service_name} strings request failed: {error}"
        ) from error
    try:
        return parse_string_tables(response.content, uri=uri, version=version)
    except XML.ParseError as error:
        raise MusicServiceException(
            f"{music_service.service_name} strings document was not valid XML"
        ) from error


def _resolve_presentation_map_uri(music_service, manifest=None):
    """Return the service presentation-map URI, or ``""`` when none exists.

    The selected manifest's ``presentationMap.uri`` entry wins when present;
    the descriptor's ``PresentationMapUri`` is the legacy fallback.
    """
    if manifest:
        entry = _as_mapping(manifest.get("presentationMap"))
        uri = _as_string(entry.get("uri"))
        if uri:
            return uri
    if music_service.presentation_map_uri:
        return music_service.presentation_map_uri
    return ""


def _fetch_presentation_map(music_service, session, manifest=None, language="en-US"):
    """Fetch and parse a service's presentation map.

    The URI is resolved from the descriptor or the (already fetched)
    ``manifest``.  Returns ``None`` when the service does not advertise a
    presentation map.  Network and parse failures raise
    :class:`MusicServiceException`; callers decide when to pay that cost.

    Args:
        music_service: The legacy descriptor object.
        session: The shared requests session.
        manifest (dict, optional): The parsed service manifest, when already
            available.
        language (str): Value for the ``Accept-Language`` header.

    Returns:
        :class:`PresentationMap` or ``None``.
    """
    uri = _resolve_presentation_map_uri(music_service, manifest)
    if not uri:
        return None
    version = None
    if manifest:
        entry = _as_mapping(manifest.get("presentationMap"))
        version = entry.get("version")
    try:
        response = session.get(
            uri,
            headers={"Accept": "application/xml", "Accept-Language": language},
            timeout=20,
        )
        response.raise_for_status()
    except requests.RequestException as error:
        raise MusicServiceException(
            f"{music_service.service_name} presentation map request failed: {error}"
        ) from error
    try:
        return parse_presentation_map(response.content, uri=uri, version=version)
    except XML.ParseError as error:
        raise MusicServiceException(
            f"{music_service.service_name} presentation map was not valid XML"
        ) from error
