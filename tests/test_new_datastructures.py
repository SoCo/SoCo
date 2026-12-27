"""Module to test the data structure classes with pytest."""

import copy

import pytest

from soco import data_structures
from soco.exceptions import DIDLMetadataError
from soco.xml import XML


def assert_xml_equal(left, right, explain=None):
    """Helper function for comparing XML elements.

    Causes useful information to be output under pytest as to the differences
    between elements

    Args
         left (Element): an ElementTree.Element to compare
         right (Element): an Element to compare it with

    Raises
        AssertionError: if the Elements do not match
    """

    def _build_explanation(left, right, explain):
        if left.tag != right.tag:
            explain.append(f"tag <{left.tag}> does not match tag <{right.tag}>")
        for name, value in left.attrib.items():
            if right.get(name) != value:
                explain.append(
                    "%s attribute of element <%s> does not match: %s=%r, %s=%r"
                    % (name, left.tag, name, value, name, right.get(name))
                )
        for name in right.attrib:
            if name not in left.attrib:
                explain.append(
                    "right element <%s> has attribute %s but left does not"
                    % (left.tag, name)
                )
        if left.text != right.text:
            explain.append(
                "text for element <{}>: {!r} != {!r}".format(
                    left.tag, left.text, right.text
                )
            )
        if left.tail != right.tail:
            explain.append(
                "tail for element <{}>: {!r} != {!r}".format(
                    left.tag, left.text, right.text
                )
            )
        for i1, i2 in zip(left, right):
            _build_explanation(i1, i2, explain)
        return

    explain = []
    _build_explanation(left, right, explain)
    if explain != []:
        header = f"Comparing XML elements {left} and {right}"
        assert False, header + "\n".join(explain)


class TestResource:
    """Testing the Resource class."""

    def test_create_didl_resource_with_no_params(self):
        with pytest.raises(TypeError):
            _ = data_structures.DidlResource()

    def test_create_didl_resource(self):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx")
        assert res.uri == "a%20uri"
        assert res.protocol_info == "a:protocol:info:xx"

    def test_create_didl_resource_to_from_element(self, helpers):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx", bitrate=3)
        elt = res.to_element()
        assert helpers.compare_xml(
            elt,
            XML.fromstring(
                b'<res bitrate="3" ' b'protocolInfo="a:protocol:info:xx">a%20uri</res>'
            ),
        )
        assert data_structures.DidlResource.from_element(elt) == res

    def test_didl_resource_to_dict(self):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx")
        rez = res.to_dict()
        assert rez["uri"] == "a%20uri"
        assert rez["protocol_info"] == "a:protocol:info:xx"
        assert len(rez) == 12

    def test_didl_resource_to_dict_remove_nones(self):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx")
        rez = res.to_dict(remove_nones=True)
        assert rez["uri"] == "a%20uri"
        assert rez["protocol_info"] == "a:protocol:info:xx"
        assert len(rez) == 2

    def test_didl_resource_from_dict(self):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx")
        rez = data_structures.DidlResource.from_dict(res.to_dict())
        assert res == rez

    def test_didl_resource_from_dict_remove_nones(self):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx")
        rez = data_structures.DidlResource.from_dict(res.to_dict(remove_nones=True))
        assert res == rez

    def test_didl_resource_eq(self):
        res = data_structures.DidlResource("a%20uri", "a:protocol:info:xx")
        assert res != data_structures.DidlObject(
            title="a_title", parent_id="pid", item_id="iid"
        )
        assert res is not None
        assert res == res


class TestDidlObject:
    """Testing the DidlObject base class."""

    didl_xml = """
    <item xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"
      xmlns:dc="http://purl.org/dc/elements/1.1/"
      xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"
      id="iid" parentID="pid" restricted="true">
        <dc:title>the_title</dc:title>
        <upnp:class>object</upnp:class>
        <dc:creator>a_creator</dc:creator>
        <desc id="cdudn"
          nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">DUMMY</desc>
    </item>
    """

    def test_create_didl_object_with_no_params(self):
        with pytest.raises(TypeError):
            _ = data_structures.DidlObject()

    def test_create_didl_object_with_disallowed_params(self):
        with pytest.raises(ValueError) as excinfo:
            _ = data_structures.DidlObject(
                title="a_title", parent_id="pid", item_id="iid", bad_args="other"
            )
        assert "not allowed" in str(excinfo.value)

    def test_create_didl_object_with_good_params(self):
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a_creator",
            desc="dummy",
        )
        assert didl_object is not None
        assert didl_object.title == "a_title"
        assert didl_object.parent_id == "pid"
        assert didl_object.item_id == "iid"
        assert didl_object.creator == "a_creator"
        assert didl_object.resources == []
        assert didl_object.desc == "dummy"

    def test_didl_object_from_wrong_element(self):
        # Using the wrong element
        elt = XML.fromstring("""<res>URI</res>""")
        with pytest.raises(DIDLMetadataError) as excinfo:
            _ = data_structures.DidlObject.from_element(elt)
        assert "Wrong element. Expected <item> or <container>, "
        "got <res> for class object" in str(excinfo.value)

    def test_didl_object_from_element(self):
        elt = XML.fromstring(self.didl_xml)
        didl_object = data_structures.DidlObject.from_element(elt)
        assert didl_object.title == "the_title"
        assert didl_object.parent_id == "pid"
        assert didl_object.item_id == "iid"
        assert didl_object.creator == "a_creator"
        assert didl_object.desc == "DUMMY"
        assert didl_object.item_class == "object"

    @pytest.mark.parametrize(
        "value, expected",
        [("true", True), ("1", True), ("false", False), ("0", False)],
    )
    def test_didl_object_from_element_restricted(self, value, expected):
        """Test that both the word and the numeric form of restricted are
        parsed"""
        elt = XML.fromstring(
            self.didl_xml.replace('restricted="true"', f'restricted="{value}"')
        )
        didl_object = data_structures.DidlObject.from_element(elt)
        assert didl_object.restricted is expected

    def test_didl_object_from_element_missing_restricted(self):
        """Test that a missing restricted attribute is read as True"""
        elt = XML.fromstring(self.didl_xml.replace(' restricted="true"', ""))
        didl_object = data_structures.DidlObject.from_element(elt)
        assert didl_object.restricted is True

    def test_didl_object_from_element_unoff_subelement(self):
        """Test that for a DidlObject created from an element with an
        unofficial .# suffix, the canonical class remains unchanged.

        """
        elt = XML.fromstring(self.didl_xml.replace("object", "object.#SubClass"))
        didl_object = data_structures.DidlObject.from_element(elt)
        assert didl_object.item_class == "object"

    def test_didl_object_from_element_missing_parent_id(self, caplog):
        """Test that a missing parentID is quirked to an empty string"""
        elt = XML.fromstring(self.didl_xml.replace('parentID="pid" ', ""))
        with caplog.at_level("DEBUG", logger="soco.data_structure_quirks"):
            didl_object = data_structures.DidlObject.from_element(elt)
        assert didl_object.parent_id == ""
        assert didl_object.item_id == "iid"
        assert "Object quirk applied for missing parentID" in caplog.text

    def test_didl_object_from_element_missing_id(self):
        """Test that a missing id is still an error"""
        elt = XML.fromstring(self.didl_xml.replace('id="iid" ', ""))
        with pytest.raises(DIDLMetadataError) as excinfo:
            _ = data_structures.DidlObject.from_element(elt)
        assert "Missing id attribute" in str(excinfo.value)

    def test_didl_object_from_wrong_class(self):
        # mismatched upnp class
        bad_elt1 = XML.fromstring(
            """<item xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"
              xmlns:dc="http://purl.org/dc/elements/1.1/"
              xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"
              id="iid" parentID="pid" restricted="true">
                 <dc:title>the_title</dc:title>
                 <upnp:class>object.item</upnp:class>
                 <dc:creator>a_creator</dc:creator>
                 <desc id="cdudn"
                   nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">
                   RINCON_AssociatedZPUDN
                 </desc>
               </item>
        """
        )
        with pytest.raises(DIDLMetadataError) as excinfo:
            _ = data_structures.DidlObject.from_element(bad_elt1)
        assert ("UPnP class is incorrect. Expected 'object', got 'object.item'") in str(
            excinfo.value
        )

    def test_didl_object_from_dict(self):
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a_creator",
            desc="dummy",
        )
        the_dict = {
            "title": "a_title",
            "parent_id": "pid",
            "item_id": "iid",
            "creator": "a_creator",
            "restricted": True,
            "desc": "dummy",
        }
        assert data_structures.DidlObject.from_dict(the_dict) == didl_object
        # adding in an attribute not in _translation should make no difference
        the_dict["creator"] = "another_creator"
        assert data_structures.DidlObject.from_dict(the_dict) != didl_object
        # round trip
        assert data_structures.DidlObject.from_dict(the_dict).to_dict() == the_dict

    def test_didl_object_from_dict_resources(self):
        resources_list = [data_structures.DidlResource("a%20uri", "a:protocol:info:xx")]
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a_creator",
            desc="dummy",
            resources=resources_list,
        )
        the_dict = {
            "title": "a_title",
            "parent_id": "pid",
            "item_id": "iid",
            "creator": "a_creator",
            "restricted": True,
            "desc": "dummy",
            "resources": [resource.to_dict() for resource in resources_list],
        }
        assert data_structures.DidlObject.from_dict(the_dict) == didl_object

    def test_didl_object_from_dict_keeps_input(self):
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            resources=[data_structures.DidlResource("a%20uri", "a:protocol:info:xx")],
        )
        the_dict = didl_object.to_dict()
        original = copy.deepcopy(the_dict)
        assert data_structures.DidlObject.from_dict(the_dict) == didl_object
        assert data_structures.DidlObject.from_dict(the_dict) == didl_object
        assert the_dict == original

    def test_didl_object_repr_and_str(self):
        item = data_structures.DidlObject(
            title="Caf\u00e9 title", parent_id="p", item_id="i"
        )
        expected = f"<DidlObject 'Caf? title' at {hex(id(item))}>"
        assert repr(item) == expected
        assert str(item) == expected
        item.title = None
        assert repr(item).startswith("<DidlObject '{'parent_id': 'p'")

    def test_didl_object_from_dict_resources_remove_nones(self):
        resources_list = [data_structures.DidlResource("a%20uri", "a:protocol:info:xx")]
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a_creator",
            desc="dummy",
            resources=resources_list,
        )
        the_dict = {
            "title": "a_title",
            "parent_id": "pid",
            "item_id": "iid",
            "creator": "a_creator",
            "restricted": True,
            "desc": "dummy",
            "resources": [
                resource.to_dict(remove_nones=True) for resource in resources_list
            ],
        }
        assert data_structures.DidlObject.from_dict(the_dict) == didl_object

    def test_didl_comparisons(self):
        didl_object_1 = data_structures.DidlObject(
            title="a_title", parent_id="pid", item_id="iid", creator="a_creator"
        )
        didl_object_2 = data_structures.DidlObject(
            title="a_title", parent_id="pid", item_id="iid", creator="a_creator"
        )
        # should be not the same, but equal!
        assert didl_object_1 is not didl_object_2
        assert didl_object_1 == didl_object_2
        didl_object_3 = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a__different_creator",
        )
        assert didl_object_3 != didl_object_1

    def test_didl_object_to_dict(self):
        didl_object = data_structures.DidlObject(
            title="a_title", parent_id="pid", item_id="iid", creator="a_creator"
        )
        the_dict = {
            "title": "a_title",
            "parent_id": "pid",
            "item_id": "iid",
            "creator": "a_creator",
            "restricted": True,
            "desc": "RINCON_AssociatedZPUDN",
        }
        assert didl_object.to_dict() == the_dict
        # adding in an attribute not in _translation should make no difference
        didl_object.other = "other"
        assert didl_object.to_dict() == the_dict
        # but changing on the other should
        didl_object.creator = "another"
        assert didl_object.to_dict() != the_dict

    def test_didl_object_to_dict_resources(self):
        resources_list = [data_structures.DidlResource("a%20uri", "a:protocol:info:xx")]
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a_creator",
            resources=resources_list,
        )
        the_dict = {
            "title": "a_title",
            "parent_id": "pid",
            "item_id": "iid",
            "creator": "a_creator",
            "restricted": True,
            "desc": "RINCON_AssociatedZPUDN",
            "resources": [resource.to_dict() for resource in resources_list],
        }
        assert didl_object.to_dict() == the_dict

    def test_didl_object_to_dict_resources_remove_nones(self):
        resources_list = [data_structures.DidlResource("a%20uri", "a:protocol:info:xx")]
        didl_object = data_structures.DidlObject(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            creator="a_creator",
            resources=resources_list,
        )
        the_dict = {
            "title": "a_title",
            "parent_id": "pid",
            "item_id": "iid",
            "creator": "a_creator",
            "restricted": True,
            "desc": "RINCON_AssociatedZPUDN",
            "resources": [
                resource.to_dict(remove_nones=True) for resource in resources_list
            ],
        }
        assert didl_object.to_dict(remove_nones=True) == the_dict

    def test_didl_object_to_element(self):
        didl_object = data_structures.DidlObject(
            title="a_title", parent_id="pid", item_id="iid", creator="a_creator"
        )
        # we seem to have to go through this to get ElementTree to deal
        # with namespaces properly!
        elt = XML.fromstring(XML.tostring(didl_object.to_element(True)))
        elt2 = XML.fromstring(
            '<dummy xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            + 'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            + 'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            + '<item id="iid" parentID="pid" restricted="true">'
            + "<dc:title>a_title</dc:title>"
            + "<dc:creator>a_creator</dc:creator>"
            + '<upnp:class>object</upnp:class><desc id="cdudn" '
            + 'nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">'
            + "RINCON_AssociatedZPUDN</desc></item></dummy>"
        )[0]
        assert_xml_equal(elt2, elt)

    def test_didl_object_to_element_skips_none(self):
        """Test that an attribute set to None is not written as 'None'"""
        track = data_structures.DidlMusicTrack(
            title="a_title",
            parent_id="pid",
            item_id="iid",
            artist="an_artist",
            album=None,
        )
        elt = track.to_element()
        assert elt.find("upnp:artist").text == "an_artist"
        assert elt.find("upnp:album") is None
        # to_dict() still includes the attribute, as before
        assert track.to_dict()["album"] is None

    def test_didl_object_to_element_keeps_falsy(self):
        """Test that a set but falsy attribute is still written"""
        track = data_structures.DidlMusicTrack(
            title="a_title", parent_id="pid", item_id="iid", original_track_number=0
        )
        assert track.to_element().find("upnp:originalTrackNumber").text == "0"


# There is an overview of all observed classes, whether they are in or
# out of base DIDL in official_and_extended_didl_classes.txt


def test_didl_object_inheritance():
    """Test that DIDL object inheritance is as indicated by the didl class"""
    class_dict = data_structures._DIDL_CLASS_TO_CLASS.copy()
    class_dict["object"] = data_structures.DidlObject
    for didl_class, soco_class in data_structures._DIDL_CLASS_TO_CLASS.items():
        # Skip this one, because its DIDL class is expected to be an error
        if didl_class == "object.itemobject.item.sonos-favorite":
            continue
        # object does not inherit
        if didl_class == "object":
            continue

        # First make sure it is registered with the correct DIDL class
        assert didl_class == soco_class.item_class

        base_didl_class = ".".join(didl_class.split(".")[:-1])
        base_class = data_structures._DIDL_CLASS_TO_CLASS[base_didl_class]
        assert base_class == soco_class.__bases__[0]


@pytest.mark.parametrize(
    "didl_class,expected",
    [
        (
            "object.container.playlistContainer.sonos-favorite",
            data_structures.DidlPlaylistContainerFavorite,
        ),
        (
            "object.container.playlistContainer#PlaylistView.sonos-favorite",
            data_structures.DidlPlaylistContainerFavorite,
        ),
        (
            "object.container.playlistContainer.#PlaylistView.sonos-favoriteX",
            data_structures.DidlPlaylistContainer,
        ),
        (
            "object.container.album.musicAlbum.#AlbumView.sonos-favorite",
            data_structures.DidlMusicAlbumFavorite,
        ),
        (
            "object.item.audioItem.audioBroadcast.#Station.sonos-favorite",
            data_structures.DidlAudioBroadcastFavorite,
        ),
        (
            "object.container.playlistContainer.#PlaylistView"
            ".sonos-favorite.sonos-favorite",
            data_structures.DidlPlaylistContainerFavorite,
        ),
        (
            "object.container.playlistContainer.sonos-favorite.sonos-favorite",
            data_structures.DidlPlaylistContainerFavorite,
        ),
        (
            "object.container.playlistContainer.sonos-favorite.#PlaylistView",
            data_structures.DidlPlaylistContainerFavorite,
        ),
        (
            "object.container.playlistContainer.#PlaylistView.other",
            data_structures.DidlPlaylistContainer,
        ),
        (
            "object.item.audioItem.musicTrack.#TrackView.sonos-favorite",
            data_structures.DidlMusicTrack,
        ),
    ],
)
def test_service_view_class_lookup(didl_class, expected):
    """Resolve the canonical class without losing the original service suffix."""
    assert data_structures.didl_class_to_soco_class(didl_class) is expected
    item = expected("Title", "0", "1", original_item_class=didl_class)
    restored = expected.from_dict(item.to_dict(remove_nones=True))
    assert restored.to_element().findtext("upnp:class") == didl_class


def test_mismatched_original_class():
    """A dictionary cannot change a playlist into an album when serialized."""
    with pytest.raises(DIDLMetadataError, match="UPnP class is incorrect"):
        data_structures.DidlPlaylistContainer.from_dict(
            dict(
                title="Playlist",
                item_id="1",
                parent_id="0",
                original_item_class="object.container.album.musicAlbum.#AlbumView",
            )
        )


def test_didl_class_to_soco_class_none_raises():
    """Test that didl_class_to_soco_class raises DIDLMetadataError when passed None."""
    with pytest.raises(DIDLMetadataError) as excinfo:
        data_structures.didl_class_to_soco_class(None)
    assert "None" in str(excinfo.value)


@pytest.mark.parametrize(
    "bad_class",
    ["", "object.", "object..custom", "object.item..sonos-favorite"],
)
def test_form_name_rejects_empty_segments(bad_class):
    with pytest.raises(DIDLMetadataError):
        data_structures.form_name(bad_class)


class TestDidlFavorite:
    """Testing the DidlFavorite class and its 'reference' property."""

    # A minimal but valid resMD payload, holding a single music track.
    reference_didl = (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="riid" parentID="rpid" restricted="true">'
        "<dc:title>referenced_title</dc:title>"
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
        "</item>"
        "</DIDL-Lite>"
    )

    # Well formed DIDL-Lite, but with no <item> or <container> child. The
    # recovering XML parser also reduces truncated resMD to this.
    empty_didl = '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"/>'

    @staticmethod
    def make_favorite(**kwargs):
        """Return a DidlFavorite, passing kwargs through to the constructor."""
        return data_structures.DidlFavorite(
            title="a_favorite", parent_id="pid", item_id="iid", **kwargs
        )

    def test_play_mode_roundtrip(self):
        """Preserve the speaker's playmode text without interpreting it."""
        favorite = self.make_favorite(play_mode="SHUFFLE")
        didl = data_structures.to_didl_string(favorite)
        assert "<r:playmode>SHUFFLE</r:playmode>" in didl
        (parsed,) = data_structures.from_didl_string(didl)
        assert parsed.play_mode == "SHUFFLE"
        assert parsed.to_dict()["play_mode"] == "SHUFFLE"

    @pytest.mark.parametrize(
        "uri,queueable",
        [
            ("x-rincon-mp3radio://example.com/stream", False),
            ("x-sonosapi-stream:s123?sid=333&flags=8224&sn=7", False),
            ("x-sonosapi-radio:station", False),
            ("x-sonosapi-hls:live", False),
            ("x-rincon-stream:line-in", False),
            ("x-sonos-htastream:tv", False),
            ("x-rincon-buzzer:0", False),
            ("hls-radio:live", False),
            ("hls-aac:live", False),
            ("x-sonosapi-hls-static:track", True),
            ("x-sonos-http:song", True),
            ("x-rincon-cpcontainer:album", True),
        ],
    )
    def test_playback_by_uri(self, uri, queueable):
        favorite = self.make_favorite(
            type="instantPlay", resource_meta_data=self.reference_didl
        )
        favorite.set_uri(uri, protocol_info="a:b:c:d")
        assert favorite.is_playable
        assert favorite.is_queueable is queueable

    @pytest.mark.parametrize("kind", ["audioBook", "audioBook.chapter"])
    def test_audiobook_plays_directly(self, kind):
        metadata = self.reference_didl.replace("musicTrack", kind)
        favorite = self.make_favorite(resource_meta_data=metadata)
        favorite.set_uri("x-sonos-http:book", protocol_info="a:b:c:d")
        assert favorite.is_playable
        assert not favorite.is_queueable

    @pytest.mark.parametrize("scheme", ["http", "https", "aac"])
    def test_broadcast_plays_directly_with_any_scheme(self, scheme):
        metadata = self.reference_didl.replace("musicTrack", "audioBroadcast")
        favorite = self.make_favorite(resource_meta_data=metadata)
        favorite.set_uri(f"{scheme}://example.com/live", protocol_info="a:b:c:d")
        assert favorite.is_playable
        assert not favorite.is_queueable

    def test_shortcut_is_not_queueable(self):
        favorite = self.make_favorite(
            type="shortcut", resource_meta_data=self.reference_didl
        )
        assert not favorite.is_playable
        assert not favorite.is_queueable
        favorite.set_uri("x-rincon-cpcontainer:artist", protocol_info="a:b:c:d")
        assert not favorite.is_playable
        assert not favorite.is_queueable

    @pytest.mark.parametrize("uri", [None, "", "missing-scheme", "x-sonos-http: "])
    def test_unusable_resource(self, uri):
        favorite = self.make_favorite(type="instantPlay")
        if uri is not None:
            favorite.set_uri(uri, protocol_info="a:b:c:d")
        assert not favorite.is_playable
        assert not favorite.is_queueable

    def test_queueable_without_type(self):
        favorite = self.make_favorite(resource_meta_data=self.reference_didl)
        favorite.set_uri("x-file-cifs://library/song.mp3", protocol_info="a:b:c:d")
        assert favorite.is_playable
        assert favorite.is_queueable

    def test_queueable_missing_metadata(self):
        favorite = self.make_favorite()
        favorite.set_uri("x-sonos-http:song", protocol_info="a:b:c:d")
        with pytest.raises(DIDLMetadataError):
            _ = favorite.is_queueable

    def test_reference_returns_referenced_object(self):
        favorite = self.make_favorite(
            resource_meta_data=self.reference_didl,
            resources=[data_structures.DidlResource("x-file-cifs://uri", "a:b:c:d")],
        )

        reference = favorite.reference

        assert isinstance(reference, data_structures.DidlMusicTrack)
        assert reference.title == "referenced_title"
        # The resMD metadata lacks a <res> tag, so the favorite's own
        # resources are copied across to make the reference playable.
        assert reference.resources == favorite.resources

    def test_reference_setter_round_trips(self):
        favorite = self.make_favorite()
        track = data_structures.DidlMusicTrack(
            title="referenced_title",
            parent_id="rpid",
            item_id="riid",
            resources=[data_structures.DidlResource("x-file-cifs://uri", "a:b:c:d")],
        )

        favorite.reference = track

        assert favorite.reference.title == "referenced_title"
        assert favorite.resources == track.resources

    def test_reference_without_resource_meta_data_raises(self):
        """A favorite with no <r:resMD> element must not raise AttributeError."""
        favorite = self.make_favorite()
        with pytest.raises(DIDLMetadataError, match="resource_meta_data"):
            _ = favorite.reference

    def test_reference_with_empty_resource_meta_data_raises(self):
        """resMD that parses to zero items must not raise IndexError."""
        favorite = self.make_favorite(resource_meta_data=self.empty_didl)
        with pytest.raises(DIDLMetadataError, match="no DIDL item"):
            _ = favorite.reference


def test_didl_class_to_soco_class_generated_class_has_docstring():
    """Test that an automatically created subclass gets a docstring.

    The class namespace must be keyed by the *string* "__doc__". Using a bare
    __doc__ instead resolves to this module's docstring at function scope,
    which leaves the generated class undocumented and pollutes its namespace.
    """
    didl_class = "object.item.audioItem.musicTrack.exampleVendorTrack"
    soco_class = data_structures.didl_class_to_soco_class(didl_class)

    assert soco_class.__doc__ == f"Class that represents a {didl_class}"
    # The module docstring must not have leaked in as a namespace key.
    assert data_structures.__doc__ not in soco_class.__dict__


@pytest.mark.parametrize(
    "list_class, extra_args",
    [
        (data_structures.ListOfMusicInfoItems, ()),
        (data_structures.Queue, ()),
        (data_structures.SearchResult, ("tracks",)),
    ],
)
def test_list_of_music_info_items_indexing(list_class, extra_args):
    """Test that result lists support normal indexing and slicing"""
    items = ["a", "b", "c", "d"]
    if extra_args:
        result = list_class(items, *extra_args, 4, 4, 1)
    else:
        result = list_class(items, 4, 4, 1)
    assert isinstance(result, list)
    assert result[0] == "a"
    assert result[-1] == "d"
    assert result[1:3] == ["b", "c"]
    assert result[::-1] == ["d", "c", "b", "a"]
    assert result[:] == items
    with pytest.raises(IndexError):
        result[4]  # pylint: disable=pointless-statement


def test_list_of_music_info_items_legacy_metadata_access():
    """Test that the deprecated dict-style metadata access still works"""
    result = data_structures.SearchResult(["a", "b"], "tracks", 2, 5, 1)
    with pytest.warns(UserWarning):
        assert result["total_matches"] == 5
    with pytest.warns(UserWarning):
        assert result["search_type"] == "tracks"
    with pytest.warns(UserWarning):
        assert result["item_list"] == ["a", "b"]


def test_from_didl_string_import_locations():
    """from_didl_string lives in data_structures, and the old
    data_structures_entry import still gives the same function."""
    from soco import data_structures_entry

    assert data_structures_entry.from_didl_string is data_structures.from_didl_string


def test_parsed_didl_objects_are_independent():
    xml = (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="SQ:1/1" parentID="SQ:1" restricted="true">'
        "<dc:title>Original title</dc:title>"
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
        "<upnp:albumArtURI>/getaa?u=original</upnp:albumArtURI>"
        '<res protocolInfo="http-get:*:audio/mpeg:*">http://example.com/track.mp3</res>'
        "</item></DIDL-Lite>"
    )
    from soco.data_structures_entry import from_didl_string

    from_didl_string.cache_clear()
    first = data_structures.from_didl_string(xml)
    first[0].title = "Changed title"
    first[0].album_art_uri = "/getaa?u=changed"
    first[0].resources[0].uri = "http://example.com/changed.mp3"

    second = data_structures.from_didl_string(xml)
    cache_info = from_didl_string.cache_info()
    assert cache_info.hits == 1
    assert cache_info.misses == 1
    assert cache_info.currsize == 1
    assert data_structures.from_didl_string.cache_info() == cache_info
    assert second[0].title == "Original title"
    assert second[0].album_art_uri == "/getaa?u=original"
    assert second[0].resources[0].uri == "http://example.com/track.mp3"
    first.clear()
    assert len(data_structures.from_didl_string(xml)) == 1
    data_structures.from_didl_string.cache_clear()
    cache_info = from_didl_string.cache_info()
    assert cache_info.hits == cache_info.misses == cache_info.currsize == 0


def test_playlist_multiple_artwork():
    xml = (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<container id="SQ:1" parentID="SQ:" restricted="false">'
        "<dc:title>Playlist</dc:title>"
        '<res protocolInfo="x-rincon-playlist:*:*:*">'
        "file:///jffs/settings/savedqueues.rsq#1</res>"
        "<upnp:class>object.container.playlistContainer</upnp:class>"
        "<upnp:albumArtURI>/getaa?u=1</upnp:albumArtURI>"
        "<upnp:albumArtURI>/getaa?u=2</upnp:albumArtURI>"
        "<upnp:albumArtURI>/getaa?u=1</upnp:albumArtURI>"
        "</container></DIDL-Lite>"
    )
    playlist = data_structures.from_didl_string(xml)[0]
    artwork = ["/getaa?u=1", "/getaa?u=2", "/getaa?u=1"]
    assert playlist.album_art_uri == artwork[0]
    assert playlist.album_art_uris == artwork
    cls = data_structures.DidlPlaylistContainer
    assert cls.from_dict(playlist.to_dict()) == playlist
    restored = data_structures.from_didl_string(
        data_structures.to_didl_string(playlist)
    )[0]
    assert restored.album_art_uris == artwork
    assert restored.album_art_uri == artwork[0]

    playlist.album_art_uri = "/getaa?u=3"
    assert playlist.album_art_uris == ["/getaa?u=3", *artwork[1:]]
    playlist.album_art_uris[0] = "/getaa?u=4"
    assert playlist.album_art_uri == "/getaa?u=4"
    playlist.to_dict()["album_art_uris"].clear()
    assert len(playlist.album_art_uris) == 3
    assert data_structures.from_didl_string(xml)[0].album_art_uris == artwork

    playlist.album_art_uri = None
    assert playlist.album_art_uri is None
    assert playlist.to_dict()["album_art_uri"] is None
    assert cls.from_dict(playlist.to_dict()) == playlist

    legacy = cls("Playlist", "SQ:", "SQ:1", album_art_uri="/getaa?u=1")
    assert legacy.album_art_uris == ["/getaa?u=1"]
    empty = cls("Playlist", "SQ:", "SQ:1")
    assert not hasattr(empty, "album_art_uri")
    assert "album_art_uri" not in empty.to_dict()


def test_playlist_empty_artwork_list_roundtrip():
    cls = data_structures.DidlPlaylistContainer
    playlist = cls("Playlist", "SQ:", "SQ:1", album_art_uris=[])
    assert cls.from_dict(playlist.to_dict()).album_art_uris == []


def test_unrelated_metadata_remains_scalar():
    xml = (
        '<item xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
        'id="1" parentID="0" restricted="true">'
        "<dc:title>Track</dc:title>"
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
        "<upnp:albumArtURI>/getaa?u=1</upnp:albumArtURI>"
        "<upnp:albumArtURI>/getaa?u=2</upnp:albumArtURI></item>"
    )
    track = data_structures.DidlMusicTrack.from_element(XML.fromstring(xml))
    assert track.album_art_uri == "/getaa?u=1"
    assert "album_art_uris" not in track.to_dict()


def test_audio_line_in_didl_round_trip():
    """A line-in item can be parsed back from its own DIDL-Lite string."""
    line_in = data_structures.DidlAudioLineIn(
        title="Line-In", parent_id="AI:", item_id="AI:0"
    )
    parsed = data_structures.from_didl_string(data_structures.to_didl_string(line_in))
    assert parsed == [line_in]
    assert parsed[0].title == "Line-In"
