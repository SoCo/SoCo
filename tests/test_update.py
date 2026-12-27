"""Tests for the update module."""

import io
import socket
from unittest import mock

import pytest

from soco import update
from soco.core import SoCo
from soco.exceptions import SoCoException

MANIFEST = b"""<?xml version="1.0"?>
<update_manifest version="1.1"
                 default_version="97.2-81220"
                 base_url="http://update.example.com/97.2/^97.2-81220">
  <update_list>
    <image model="20" fromver_max="34.7-33245" version="34.16-37101">http://update.example.com/34.16/^34.16-37101</image>
    <image model="20" fromver_min="54.2-71230" version="86.10-81100">http://update.example.com/86.10/^86.10-81100</image>
    <image model="10" submodel_min="2" submodel_max="2" version="31.9-27151"/>
    <image model="10" submodel_min="6" submodel_max="6" version="54.2-73060">http://update.example.com/54.2/^54.2-73060</image>
    <image model="10" version="90.0-82050">http://update.example.com/90.0/^90.0-82050</image>
  </update_list>
</update_manifest>
"""

UPDATE_ITEM = (
    '<UpdateItem xmlns="urn:schemas-rinconnetworks-com:update-1-0" '
    'Type="Software" Version="97.2-81220" '
    'UpdateURL="http://update.example.com/97.2/^97.2-81220" DownloadSize="0" '
    'ManifestURL="http://update.example.com/update.upm" Swgen="2" '
    'LatestSwgen="2" ManifestRevision="f0cb0108"/>'
)

UPDATE_ITEM_S1 = (
    '<UpdateItem xmlns="urn:schemas-rinconnetworks-com:update-1-0" '
    'Type="Software" Version="57.23-83121" '
    'UpdateURL="http://update.example.com/57.23/^57.23-83121" DownloadSize="0" '
    'ManifestURL="http://update.example.com/s1/update.upm" Swgen="1" '
    'LatestSwgen="2" ManifestRevision="1794845320"/>'
)


@pytest.fixture
def manifest():
    return update.UpdateManifest.from_xml(MANIFEST)


@pytest.mark.parametrize(
    "version, expected",
    [
        ("97.2-81220", (97, 2, 81220)),
        ("86.10-81100", (86, 10, 81100)),
        ("", None),
        (None, None),
        ("97.2", None),
    ],
)
def test_parse_version(version, expected):
    assert update.parse_version(version) == expected


def test_parse_hardware_version():
    assert update.parse_hardware_version("1.33.1.8-1.9") == (33, 1)


def test_parse_update_item():
    item = update.parse_update_item(UPDATE_ITEM)
    assert item == update.UpdateItem(
        "97.2-81220",
        "http://update.example.com/97.2/^97.2-81220",
        "http://update.example.com/update.upm",
        "f0cb0108",
        2,
    )


def test_parse_update_item_s1():
    item = update.parse_update_item(UPDATE_ITEM_S1)
    assert item.version == "57.23-83121"
    assert item.software_generation == 1


def test_parse_update_item_no_generation():
    item = update.parse_update_item(UPDATE_ITEM.replace('Swgen="2" ', ""))
    assert item.software_generation is None


@pytest.mark.parametrize(
    "software_generation, expected", [(2, True), (1, False), (None, False)]
)
def test_supports_progress(software_generation, expected):
    status = update.UpdateStatus(
        "97.1-80312", "97.2-81220", "http://update.example.com/", software_generation
    )
    assert status.supports_progress is expected


@pytest.mark.parametrize("update_item", ["", None])
def test_parse_update_item_empty(update_item):
    assert update.parse_update_item(update_item) is None


@pytest.mark.parametrize(
    "model, submodel, current, expected",
    [
        # No entry for the model: the default version
        (
            33,
            1,
            "97.1-80312",
            ("97.2-81220", "http://update.example.com/97.2/^97.2-81220"),
        ),
        # fromver ranges
        (
            20,
            1,
            "86.10-81100",
            ("86.10-81100", "http://update.example.com/86.10/^86.10-81100"),
        ),
        (
            20,
            1,
            "34.0-30000",
            ("34.16-37101", "http://update.example.com/34.16/^34.16-37101"),
        ),
        # A submodel match beats the later generic entry
        (
            10,
            6,
            "54.2-73060",
            ("54.2-73060", "http://update.example.com/54.2/^54.2-73060"),
        ),
        # Entries with no URL fall back to the base URL
        (
            10,
            2,
            "31.9-27151",
            ("31.9-27151", "http://update.example.com/97.2/^97.2-81220"),
        ),
        # No submodel match: the generic entry
        (
            10,
            9,
            "60.0-10000",
            ("90.0-82050", "http://update.example.com/90.0/^90.0-82050"),
        ),
    ],
)
def test_manifest_target(manifest, model, submodel, current, expected):
    assert manifest.target(model, submodel, current) == expected


# Trimmed from a production manifest, whose base_url is relative
MANIFEST_URL_RELATIVE = (
    "http://update.example.com/firmware/Prod/90.0-77070-v17.2.3-RC-6/update.upm"
)
MANIFEST_RELATIVE = b"""<?xml version="1.0"?>
<update_manifest version="1.1"
                 default_version="90.0-77070"
                 base_url="^90.0-77070"
                 swgen="2">
  <update_list>
    <image model="20" fromver_max="34.7-33245" version="34.16-37101">http://update.example.com/firmware/Prod/34.16-37101-v7.1-MS-1/^34.16-37101</image>
    <image model="22" fromver_max="57.5-87009" version="57.5-87010">^57.5-87010</image>
  </update_list>
</update_manifest>
"""


@pytest.mark.parametrize(
    "model, current, expected",
    [
        # The relative base_url is resolved against the manifest URL
        (
            38,
            "86.8-78270",
            (
                "90.0-77070",
                "http://update.example.com/firmware/Prod/"
                "90.0-77070-v17.2.3-RC-6/^90.0-77070",
            ),
        ),
        # Relative image URLs are resolved too
        (
            22,
            "57.1-80000",
            (
                "57.5-87010",
                "http://update.example.com/firmware/Prod/"
                "90.0-77070-v17.2.3-RC-6/^57.5-87010",
            ),
        ),
        # Absolute image URLs are kept
        (
            20,
            "34.0-30000",
            (
                "34.16-37101",
                "http://update.example.com/firmware/Prod/"
                "34.16-37101-v7.1-MS-1/^34.16-37101",
            ),
        ),
    ],
)
def test_manifest_target_relative_urls(model, current, expected):
    manifest = update.UpdateManifest.from_xml(MANIFEST_RELATIVE, MANIFEST_URL_RELATIVE)
    assert manifest.target(model, 1, current) == expected


@mock.patch("soco.update.requests")
def test_manifest_fetch_resolves_relative_urls(requests):
    requests.get.return_value.content = MANIFEST_RELATIVE
    manifest = update.UpdateManifest.fetch(MANIFEST_URL_RELATIVE, timeout=5)
    assert manifest.base_url == (
        "http://update.example.com/firmware/Prod/90.0-77070-v17.2.3-RC-6/^90.0-77070"
    )


def _progress_lines(*lines):
    return io.StringIO("".join(line + "\n" for line in lines))


@mock.patch("soco.update.socket.create_connection")
def test_monitor_update(create_connection):
    sock = create_connection.return_value.__enter__.return_value
    sock.makefile.return_value = _progress_lines(
        "HELLO?version=97.2-81220",
        "STATUS?phase=DOWNLOAD;percent-complete=17",
        "COMPLETE?phase=DOWNLOAD",
        "STATUS?phase=FLASHWRITE;percent-complete=90",
        "STATUS?phase=REBOOT;percent-complete=100",
    )
    progress = list(update.monitor_update("192.168.1.10"))
    create_connection.assert_called_once_with(("192.168.1.10", 4444), timeout=60)
    assert progress == [
        update.UpdateProgress("DOWNLOAD", 17),
        update.UpdateProgress("FLASHWRITE", 90),
        update.UpdateProgress("REBOOT", 100),
    ]


@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_error(create_connection):
    sock = create_connection.return_value.__enter__.return_value
    sock.makefile.return_value = _progress_lines(
        "STATUS?phase=DOWNLOAD;percent-complete=0",
        "ERROR?phase=DOWNLOAD;error-code=9;internal-data=downgrade blocked",
    )
    with pytest.raises(update.SoftwareUpdateError) as excinfo:
        list(update.monitor_update("192.168.1.10"))
    assert excinfo.value.phase == "DOWNLOAD"
    assert excinfo.value.error_code == "9"
    assert excinfo.value.detail == "downgrade blocked"


@mock.patch("soco.update.requests")
@mock.patch("soco.core.requests")
def test_check_for_update(core_requests, update_requests):
    speaker = SoCo("192.168.1.11")
    speaker.zoneGroupTopology = mock.Mock()
    speaker.zoneGroupTopology.CheckForUpdate.return_value = {"UpdateItem": UPDATE_ITEM}
    with mock.patch.object(
        SoCo,
        "get_speaker_info",
        return_value={
            "hardware_version": "1.33.1.8-1.9",
            "software_version": "97.1-80312",
        },
    ):
        update_requests.get.return_value.content = MANIFEST
        status = speaker.check_for_update()
    speaker.zoneGroupTopology.CheckForUpdate.assert_called_once_with(
        [("UpdateType", "Software"), ("CachedOnly", "0"), ("Version", "")],
        timeout=20.0,
    )
    update_requests.get.assert_called_once_with(
        "http://update.example.com/update.upm", timeout=20.0
    )
    assert status == update.UpdateStatus(
        "97.1-80312", "97.2-81220", "http://update.example.com/97.2/^97.2-81220", 2
    )
    assert status.supports_progress


@mock.patch("soco.update.requests")
def test_check_for_update_cached_only(update_requests):
    speaker = SoCo("192.168.1.15")
    speaker.zoneGroupTopology = mock.Mock()
    speaker.zoneGroupTopology.CheckForUpdate.return_value = {"UpdateItem": UPDATE_ITEM}
    update_requests.get.return_value.content = MANIFEST
    with mock.patch.object(
        SoCo,
        "get_speaker_info",
        return_value={
            "hardware_version": "1.33.1.8-1.9",
            "software_version": "97.1-80312",
        },
    ):
        status = speaker.check_for_update(cached_only=True)
    speaker.zoneGroupTopology.CheckForUpdate.assert_called_once_with(
        [("UpdateType", "Software"), ("CachedOnly", "1"), ("Version", "")],
        timeout=20.0,
    )
    assert status.latest_version == "97.2-81220"


def test_begin_software_update():
    speaker = SoCo("192.168.1.12")
    speaker.zoneGroupTopology = mock.Mock()
    speaker.begin_software_update("http://update.example.com/97.2/^97.2-81220")
    speaker.zoneGroupTopology.BeginSoftwareUpdate.assert_called_once_with(
        [
            ("UpdateURL", "http://update.example.com/97.2/^97.2-81220"),
            ("Flags", 0x40),
            ("ExtraOptions", ""),
        ]
    )


@mock.patch("soco.update.time.sleep")
@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_waits_for_upgrade_app(create_connection, sleep):
    sock = mock.MagicMock()
    sock.__enter__.return_value.makefile.return_value = _progress_lines(
        "STATUS?phase=DOWNLOAD;percent-complete=12",
    )
    create_connection.side_effect = [
        ConnectionRefusedError,
        ConnectionRefusedError,
        sock,
    ]
    progress = list(update.monitor_update("192.168.1.10"))
    assert progress == [update.UpdateProgress("DOWNLOAD", 12)]
    assert create_connection.call_count == 3


@mock.patch("soco.update.time.monotonic", side_effect=[0, 150, 301])
@mock.patch("soco.update.time.sleep")
@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_connect_timeout(create_connection, sleep, monotonic):
    create_connection.side_effect = ConnectionRefusedError
    with pytest.raises(ConnectionRefusedError):
        list(update.monitor_update("192.168.1.10"))
    assert create_connection.call_count == 2


@mock.patch("soco.update.time.monotonic")
@mock.patch("soco.update.time.sleep")
@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_unsupported_speaker(create_connection, sleep, monotonic):
    # Speakers without progress support, such as S1 speakers, refuse every
    # connection to the progress port, before and during the update
    clock = [0.0]

    def advance(seconds):
        clock[0] += seconds

    monotonic.side_effect = lambda: clock[0]
    sleep.side_effect = advance
    create_connection.side_effect = ConnectionRefusedError
    progress = []
    with pytest.raises(OSError):
        for item in update.monitor_update("192.168.1.10", connect_timeout=10):
            progress.append(item)
    assert not progress
    # Retried every 0.5 s until connect_timeout, then gave up
    assert create_connection.call_count == 21
    assert clock[0] == pytest.approx(10)
    status = update.UpdateStatus(
        "57.23-83121", "57.23-83122", "http://update.example.com/", 1
    )
    assert not status.supports_progress


@pytest.mark.parametrize("hardware_version", [None, "", "1.33", "1.x.1.8-1.9"])
def test_parse_hardware_version_unexpected(hardware_version):
    assert update.parse_hardware_version(hardware_version) is None


def test_check_for_update_unexpected_hardware_version():
    speaker = SoCo("192.168.1.13")
    speaker.zoneGroupTopology = mock.Mock()
    speaker.zoneGroupTopology.CheckForUpdate.return_value = {"UpdateItem": UPDATE_ITEM}
    with mock.patch.object(
        SoCo,
        "get_speaker_info",
        return_value={"hardware_version": "", "software_version": "97.1-80312"},
    ):
        with pytest.raises(SoCoException):
            speaker.check_for_update()


@pytest.mark.parametrize(
    "installed, latest, expected",
    [
        ("97.1-80312", "97.2-81220", True),
        ("97.2-81220", "97.2-81220", False),
        ("98.0-90010", "97.2-81220", False),
        ("garbage", "97.2-81220", False),
    ],
)
def test_update_available(installed, latest, expected):
    status = update.UpdateStatus(installed, latest, "http://update.example.com/", 2)
    assert status.update_available is expected


@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_bad_percent(create_connection):
    sock = create_connection.return_value.__enter__.return_value
    sock.makefile.return_value = _progress_lines(
        "STATUS?phase=DOWNLOAD;percent-complete=",
        "STATUS?phase=DOWNLOAD",
        "STATUS?phase=DOWNLOAD;percent-complete=abc",
    )
    progress = list(update.monitor_update("192.168.1.10"))
    assert progress == [update.UpdateProgress("DOWNLOAD", 0)] * 3


@pytest.mark.parametrize("error", [socket.timeout, ConnectionResetError])
@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_read_error_ends(create_connection, error):
    sock = create_connection.return_value.__enter__.return_value
    lines = mock.Mock()
    lines.readline.side_effect = [
        "STATUS?phase=FLASHWRITE;percent-complete=60\n",
        error,
    ]
    sock.makefile.return_value = lines
    progress = list(update.monitor_update("192.168.1.10"))
    assert progress == [update.UpdateProgress("FLASHWRITE", 60)]


@pytest.mark.parametrize(
    "error", [ConnectionRefusedError, socket.timeout, OSError(113, "No route")]
)
@mock.patch("soco.update.time.sleep")
@mock.patch("soco.update.socket.create_connection")
def test_monitor_update_retries_connect_errors(create_connection, sleep, error):
    sock = mock.MagicMock()
    sock.__enter__.return_value.makefile.return_value = _progress_lines(
        "STATUS?phase=DOWNLOAD;percent-complete=5",
    )
    create_connection.side_effect = [error, sock]
    progress = list(update.monitor_update("192.168.1.10"))
    assert progress == [update.UpdateProgress("DOWNLOAD", 5)]
    assert create_connection.call_count == 2


# Trimmed from a production S2 manifest, which lists its supported models
# for both software generations
MANIFEST_SUPPORTED = b"""<?xml version="1.0"?>
<update_manifest version="1.1"
                 default_version="96.0-78270"
                 base_url="http://update.example.com/96.0/^96.0-78270"
                 swgen="2">
  <supported_models>
    <model_list swgen="2">8,9,17.3,17.5,20,38</model_list>
    <model_list swgen="1">1.3,1.16,8,9,17,20</model_list>
  </supported_models>
  <update_list>
    <image model="1" fromver_max="34.7-33245" version="34.16-37101">http://update.example.com/34.16/^34.16-37101</image>
    <image model="8" fromver_min="57.19-46310" fromver_max="57.99-99999" version="86.8-78270">http://update.example.com/86.8/^86.8-78270</image>
  </update_list>
</update_manifest>
"""


@pytest.mark.parametrize(
    "model, submodel, current, expected",
    [
        # Supported for the manifest's generation: the default version
        (
            38,
            1,
            "95.0-77000",
            ("96.0-78270", "http://update.example.com/96.0/^96.0-78270"),
        ),
        (
            17,
            3,
            "95.0-77000",
            ("96.0-78270", "http://update.example.com/96.0/^96.0-78270"),
        ),
        # Only listed for S1: no target
        (1, 3, "57.23-83121", None),
        # Not listed for this submodel: no target
        (17, 4, "95.0-77000", None),
        # Not listed at all: no target
        (99, 1, "95.0-77000", None),
        # An explicit image entry wins, even for a model that's only listed
        # for S1
        (
            1,
            3,
            "34.0-30000",
            ("34.16-37101", "http://update.example.com/34.16/^34.16-37101"),
        ),
        # An explicit image entry moves a listed model off S1
        (
            8,
            1,
            "57.23-83121",
            ("86.8-78270", "http://update.example.com/86.8/^86.8-78270"),
        ),
    ],
)
def test_manifest_target_supported_models(model, submodel, current, expected):
    manifest = update.UpdateManifest.from_xml(MANIFEST_SUPPORTED)
    assert manifest.target(model, submodel, current) == expected


def test_manifest_supported_models_parsed():
    manifest = update.UpdateManifest.from_xml(MANIFEST_SUPPORTED)
    assert manifest.supported_models == {
        (8, None),
        (9, None),
        (17, 3),
        (17, 5),
        (20, None),
        (38, None),
    }


def test_manifest_without_supported_models(manifest):
    # Manifests that don't list supported models don't restrict the default
    assert manifest.supported_models is None


@mock.patch("soco.update.requests")
def test_check_for_update_unsupported_model(update_requests):
    speaker = SoCo("192.168.1.14")
    speaker.zoneGroupTopology = mock.Mock()
    speaker.zoneGroupTopology.CheckForUpdate.return_value = {"UpdateItem": UPDATE_ITEM}
    update_requests.get.return_value.content = MANIFEST_SUPPORTED
    with mock.patch.object(
        SoCo,
        "get_speaker_info",
        return_value={
            "hardware_version": "1.1.3.8-1.9",
            "software_version": "57.23-83121",
        },
    ):
        with pytest.raises(update.UnsupportedModelError, match="model 1.3") as excinfo:
            speaker.check_for_update()
    assert isinstance(excinfo.value, SoCoException)
    assert excinfo.value.model == 1
    assert excinfo.value.submodel == 3
    assert excinfo.value.manifest_url == "http://update.example.com/update.upm"
