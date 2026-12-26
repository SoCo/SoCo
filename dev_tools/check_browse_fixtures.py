"""Replay the five redacted December browse captures with no network requests.

Run from the repository root with python -m dev_tools.check_browse_fixtures.
Only aggregate results are printed. Do not commit household captures.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, patch

from soco.music_services.browser import (
    ConfiguredMusicServiceAccount,
    MusicServiceBrowser,
)
from soco.music_services.browser.catalog import parse_presentation_map
from soco.music_services.browser.models import _legacy_item


def read(directory, name):
    path = directory / f"direct-browse-{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))["response"]


def replay_home(page, presentation):
    """Use the public API with only the descriptor and HTTP boundaries mocked."""
    service = Mock(
        service_id="204",
        manifest_uri="https://fixture.invalid/manifest",
        capabilities=0,
        auth_type="Anonymous",
        service_name="Fixture",
        uri="",
        secure_uri="",
    )
    session = Mock()
    manifest = Mock(status_code=200)
    manifest.json.return_value = {
        "endpoints": [{"type": "browse", "uri": "https://fixture.invalid/home"}]
    }
    home = Mock(status_code=200)
    home.json.return_value = page
    session.get.side_effect = [manifest, home]
    device = Mock(household_id="fixture")
    device.systemProperties.GetString.return_value = {"StringValue": "device"}
    with patch("soco.music_services.browser.MusicService", return_value=service):
        browser = MusicServiceBrowser(
            "Fixture",
            ConfiguredMusicServiceAccount(204, 0, ""),
            device=device,
            session=session,
        )
    browser.get_presentation_map = Mock(return_value=presentation)
    browser.get_strings = Mock(return_value=None)
    result = browser.get_metadata(include_presentation=True)
    assert result.transport == "content"
    assert len(result.sections) == len(page["views"])
    for section, source in zip(result.sections, page["views"]):
        assert section.section_id == source["id"]["objectId"]
        assert len(section.items) == len(source["items"])
        for item, raw in zip(section.items, source["items"]):
            assert item.item_id == raw["id"]["objectId"]
            assert item.section == section.section_id
            assert item.can_play is raw.get("browsePolicies", {}).get("canPlay")
    return result.sections


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--apple-map", type=Path)
    parser.add_argument("--radio-map", type=Path)
    args = parser.parse_args()
    for name, path, rails, cards in (
        ("apple-music-s104", args.apple_map, 8, 137),
        ("apple-music-s115", args.apple_map, 8, 137),
        ("sonos-radio", args.radio_map, 25, 193),
    ):
        presentation = parse_presentation_map(path.read_bytes()) if path else None
        sections = replay_home(
            read(args.directory, name + "-home")["raw_page"], presentation
        )
        assert len(sections) == rails + 1
        assert sum(len(section.items) for section in sections) == cards
        if presentation:
            modes = Counter(section.layout["display_mode"] for section in sections)
            assert modes == {"GRID": rails, "LIST": 1}, modes
        print(name, len(sections), "sections,", cards, "ordered cards")
    for name, total in (("apple-music-s104-songs", 596), ("sonos-radio", 5505)):
        page = read(args.directory, name + "-offset100")
        assert (page["index"], page["count"], page["total"]) == (100, 100, total)
        rows = [_legacy_item(record) for record in page["items"]]
        assert len(rows) == 100
        assert all(item.item_id == raw["id"] for item, raw in zip(rows, page["items"]))
        if name == "sonos-radio":
            assert all(x.can_play is True and x.can_enumerate is False for x in rows)
        else:
            assert Counter(x.can_play for x in rows) == {True: 99, False: 1}
            assert Counter(x.is_explicit for x in rows) == {True: 8, False: 92}
            assert all(
                x.duration is not None and x.can_skip and x.can_add_to_favorites
                for x in rows
            )
        print(name, "100 records at offset 100, policy checks passed")


if __name__ == "__main__":
    main()
