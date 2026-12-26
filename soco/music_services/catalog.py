"""Manifest, presentation-map and strings data for configured services.

Services may advertise a JSON ``manifest`` and an XML presentation map
through their descriptor or manifest. The presentation map references
localized strings by id; the manifest advertises the ``strings`` document
which resolves them. This module parses these documents into usable
structures. The browser keeps the parsed results cached in memory, so the
documents are only fetched once per :class:`MusicService` instance.
"""

import re
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Optional, Union

from ..exceptions import MusicServiceException
from ..xml import XML
from .util import _explicit_bool, strip_namespaces


def search_routes(categories):
    """Index ordered presentation groups by category and unique provider route."""
    variants = {}
    for variant, entries in categories.items():
        for category in entries:
            routes = variants.setdefault(category["id"], [])
            route = (variant, category["mapped_id"])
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


@dataclass(eq=False)
class StringTables:
    """Parsed localized string tables for one music service.

    The presentation map references strings by id (``StringId``,
    ``PromptStringId``, ``OnSuccessStringId``, ...).  The strings document
    resolves those ids to display text per language.  :attr:`tables` maps a
    language tag (``en-US``, ``de-DE``, ...) to a ``{string_id: text}`` dict.
    """

    uri: str = ""
    version: Optional[Union[int, str]] = None
    tables: dict = field(default_factory=dict, repr=False)
    raw_xml: str = field(default="", repr=False)

    @property
    def languages(self):
        """tuple: The language tags with a table, in document order."""
        return tuple(self.tables)

    def localized(self, lang="en-US", *, fallback=True):
        """Prefer the requested locale, then its language, then English."""
        if lang in self.tables or not fallback:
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


@dataclass(eq=False)
class PresentationMap:
    """A parsed music-service presentation map.

    The presentation map is the XML document which tells controllers how to
    present a service: which search categories and variants exist, which
    display types to use for each container, how artwork and browse icons
    scale, and which quality badges streams may carry. Selected blocks are
    parsed into plain dicts/lists; the original XML is retained in
    :attr:`raw_xml`.
    """

    uri: str = ""
    version: Optional[Union[int, str]] = None
    page_size: Optional[int] = None
    artwork_size_map: dict = field(default_factory=dict, repr=False)
    browse_icon_size_map: dict = field(default_factory=dict, repr=False)
    display_types: dict = field(default_factory=dict, repr=False)
    search_categories: dict = field(default_factory=dict, repr=False)
    menu_item_overrides: list = field(default_factory=list, repr=False)
    stream_quality_badges: dict = field(default_factory=dict, repr=False)
    quality_badge_flags: dict = field(default_factory=dict, repr=False)
    now_playing_ratings: list = field(default_factory=list, repr=False)
    quick_skips: dict = field(default_factory=dict, repr=False)
    list_overlays: list = field(default_factory=list, repr=False)
    raw_xml: str = field(default="", repr=False)

    def search_variants(self):
        """Return the ordered provider routes per category."""
        return search_routes(self.search_categories)

    def resolve_display_type(
        self, display_type_id, string_tables=None, lang="en-US", values=None
    ):
        """Resolve the lines and header for one display type."""
        table = string_tables.localized(lang) if string_tables else {}
        node = self.display_types.get(display_type_id, {})
        return {
            "display_mode": "",
            "item_thumbnails": "",
            **node,
            "id": display_type_id,
            "lines": self._resolve_lines(node.get("lines", ()), table, values),
            "header": self._resolve_lines(node.get("header", ()), table, values),
        }

    @staticmethod
    def _resolve_lines(lines, table, values=None):
        resolved = []
        for line in lines:
            entry = line.copy()
            if "string_id" in line:
                key = line["string_id"]
                entry["raw_id"] = key
                entry["text"] = StringTables.format(table.get(key, key), values)
                if key not in table:
                    entry["unresolved"] = True
            elif "token" in line and values is not None:
                entry["value"] = values.get(line["token"], "")
            resolved.append(entry)
        return resolved

    def layout_for(self, item_or_id, string_tables=None, lang="en-US"):
        """Resolve a named layout or fill its tokens from a normalized item."""
        if isinstance(item_or_id, str):
            return self.resolve_display_type(item_or_id, string_tables, lang)
        return self.resolve_display_type(
            item_or_id.display_type,
            string_tables,
            lang,
            item_or_id.presentation_values(),
        )

    def search_categories_resolved(self, string_tables=None, lang="en-US"):
        """Return provider labels, leaving untranslated entries unlabeled."""
        table = string_tables.localized(lang) if string_tables else {}
        return [
            {
                "id": variant,
                "label": table.get(variant),
                "categories": [
                    {
                        "custom": False,
                        **entry,
                        "label": entry.get("label") or table.get(entry["id"]),
                    }
                    for entry in entries
                ],
            }
            for variant, entries in self.search_categories.items()
        ]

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
        return {
            "uri": self.uri,
            "version": self.version,
            "page_size": self.page_size,
            "artwork_size_map": self.artwork_size_map.copy(),
            "browse_icon_size_map": self.browse_icon_size_map.copy(),
            "stream_quality_badges": self.stream_quality_badges.copy(),
            "quality_badge_flags": deepcopy(self.quality_badge_flags),
            "quick_skips": deepcopy(self.quick_skips),
            **self.resolve_strings(string_tables, lang),
        }

    def resolve_strings(self, string_tables, lang="en-US"):
        """Resolve provider labels without modifying the cached map or losing IDs."""
        table = string_tables.localized(lang) if string_tables else {}

        def translated(entry, fields):
            result = deepcopy(entry)
            for key, target in fields.items():
                text_id = entry.get(key)
                if text_id:
                    result[target] = table.get(text_id, text_id)
                    result["raw_" + key] = text_id
            return result

        displays = {}
        for key, node in self.display_types.items():
            display = node.copy()
            for part in ("lines", "header"):
                if part in node:
                    display[part] = self._resolve_lines(node[part], table)
            displays[key] = display

        overlays = []
        for overlay in self.list_overlays:
            labels = {
                key + "_text": table.get(value, value)
                for key, value in overlay.items()
                if key.lower().endswith("stringid") and value
            }
            overlays.append({**overlay, **labels})

        return {
            "menu_item_overrides": [
                translated(item, _MENU_LABELS) for item in self.menu_item_overrides
            ],
            "now_playing_ratings": [
                {
                    **entry,
                    "rating": translated(entry["rating"], _RATING_LABELS),
                }
                for entry in self.now_playing_ratings
            ],
            "display_types": displays,
            "search_categories": self.search_categories_resolved(string_tables, lang),
            "list_overlays": overlays,
        }


_MENU_LABELS = {
    "StringId": "text",
    "PromptStringId": "prompt_text",
    "SuccessStringId": "success_text",
    "FailureStringId": "failure_text",
    "InProgressStringId": "in_progress_text",
    "OnSuccessStringId": "on_success_text",
    "OnFailureStringId": "on_failure_text",
    "OnSkipLimitReachedStringId": "on_skip_limit_reached_text",
}
_RATING_LABELS = {
    "string_id": "text",
    "on_success_string_id": "success_text",
    "on_failure_string_id": "failure_text",
    "on_skip_limit_reached_string_id": "skip_limit_text",
}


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
    strip_namespaces(root)

    page_size = None
    browse_options = next(root.iter("BrowseOptions"), None)
    if browse_options is not None and browse_options.get("PageSize"):
        try:
            page_size = int(browse_options.get("PageSize"))
        except ValueError:
            pass

    result = PresentationMap(
        uri=uri,
        version=version,
        page_size=page_size,
        raw_xml=payload.decode("utf-8", "replace"),
    )
    for block in root.iter("PresentationMap"):
        block_type = block.get("type")
        if block_type == "ArtWorkSizeMap":
            result.artwork_size_map = _parse_size_entries(block)
        elif block_type == "BrowseIconSizeMap":
            result.browse_icon_size_map = _parse_size_entries(block)
        elif block_type == "DisplayType":
            result.display_types = _parse_display_types(block)
        elif block_type == "Search":
            for variant, entries in _parse_search_categories(block).items():
                result.search_categories.setdefault(variant, []).extend(entries)
        elif block_type == "InfoView":
            result.menu_item_overrides = [
                item.attrib for item in block.iter("MenuItem")
            ]
        elif block_type == "StreamQualityBadgeDictionary":
            for badge in block.iter("QualityBadgeMap"):
                badge_id = badge.get("id")
                if badge_id:
                    result.stream_quality_badges[badge_id] = badge.get("text", "")
                    result.quality_badge_flags[badge_id] = {
                        "track_enabled": _explicit_bool(badge.get("trackEnabled")),
                        "program_enabled": _explicit_bool(badge.get("programEnabled")),
                    }
        elif block_type in ("NowPlayingRatings", "NowPlayingRatings_v2"):
            result.now_playing_ratings.extend(_parse_now_playing_ratings(block))
        elif block_type == "QuickSkips":
            result.quick_skips = _parse_quick_skips(block)
        elif block_type == "ListOverlays":
            result.list_overlays = [item.attrib for item in block.iter("Overlay")]
    return result


def _parse_size_entries(block):
    """Parse an ``imageSizeMap``/``browseIconSizeMap`` block into {size: sub}."""
    result = {}
    for entry in block.iter("sizeEntry"):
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
        name = node.tag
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
        name = child.tag
        if name == "DisplayMode":
            parsed["display_mode"] = (child.text or "").strip()
        elif name in ("Lines", "Header"):
            lines = [
                line
                for line in map(_parse_line, child.findall("Line"))
                if line is not None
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
    for categories in block.iter("SearchCategories"):
        variant = categories.get("stringId", "default")
        entries = result.setdefault(variant, [])
        for category in categories:
            name = category.tag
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


def _parse_now_playing_ratings(block):
    """Parse a ``NowPlayingRatings`` block into per-rating entries.

    Each ``<Match>`` groups one vote/rating state (``propname``/``value``) and
    every ``<Rating>`` under it carries its ids, skip behavior and one icon
    URL per controller.  ``NowPlayingRatings_v2`` additionally carries
    ``type``/``state`` attributes on both the match and the rating.
    """
    result = []
    for match in block.iter("Match"):
        for rating in match.iter("Rating"):
            icons = {}
            for icon in rating.findall("Icon"):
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


def _parse_quick_skips(block):
    """Parse a ``QuickSkips`` block into {type: {forward, backward seconds}}."""
    result = {}
    for skip in block.iter("QuickSkip"):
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
    strip_namespaces(root)
    tables = {}
    for table in root.iter("stringtable"):
        lang = table.get("{http://www.w3.org/XML/1998/namespace}lang") or table.get(
            "lang"
        )
        if not lang:
            continue
        entries = {}
        for entry in table.findall("string"):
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
