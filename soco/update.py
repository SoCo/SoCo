"""Classes and functions for checking for and applying software updates.

A Sonos household shares one update manifest. Each speaker picks its own
target version from that manifest based on its model, submodel and current
software version, so speakers in the same household can be on different
versions and still be up to date.

The update itself is started with the ``BeginSoftwareUpdate`` action of the
``ZoneGroupTopology`` service. S2 speakers can report progress while they
update, over a line based protocol on TCP port 4444. S1 speakers install the
update but don't report progress.
"""

import logging
import socket
import time
from collections import namedtuple
from urllib.parse import urljoin

import requests

from .exceptions import SoCoException
from .xml import XML

_LOG = logging.getLogger(__name__)

#: The speaker drives the update and reports progress to any client
#: connected to the progress port. S1 speakers accept the flag but don't
#: report progress.
FLAG_PROGRESS_MONITORED = 0x40

PROGRESS_PORT = 4444


class UpdateItem(
    namedtuple(
        "UpdateItem",
        [
            "version",
            "update_url",
            "manifest_url",
            "manifest_revision",
            "software_generation",
        ],
    )
):
    """The household update offered by a speaker.

    Attributes:
        version (str): The household's target software version.
        update_url (str): The base URL for the household's target version.
        manifest_url (str): The URL of the update manifest.
        manifest_revision (str): The revision of the update manifest.
        software_generation (int): The speaker's software generation, 1 for S1
            and 2 for S2, or `None` if the speaker doesn't report it.
    """

    __slots__ = ()


class UpdateStatus(
    namedtuple(
        "UpdateStatus",
        ["installed_version", "latest_version", "update_url", "software_generation"],
    )
):
    """The update status of one speaker.

    Attributes:
        installed_version (str): The software version the speaker is running.
        latest_version (str): The version the manifest targets for this
            speaker.
        update_url (str): The URL to pass to
            :meth:`~soco.core.SoCo.begin_software_update` for this speaker.
        software_generation (int): The speaker's software generation, 1 for
            S1 and 2 for S2, or `None` if the speaker doesn't report it.
    """

    __slots__ = ()

    @property
    def supports_progress(self):
        """bool: Whether :func:`monitor_update` works for this speaker.

        Only S2 speakers report progress while they update.
        """
        return self.software_generation is not None and self.software_generation >= 2

    @property
    def update_available(self):
        """bool: Whether the latest version is newer than the installed one.

        A speaker on a newer build than the manifest targets, such as a beta,
        has no update available. `False` if either version can't be parsed.
        """
        installed = parse_version(self.installed_version)
        latest = parse_version(self.latest_version)
        if installed is None or latest is None:
            return False
        return latest > installed


class UpdateProgress(namedtuple("UpdateProgress", ["phase", "percent"])):
    """Progress reported by a speaker during an update.

    Attributes:
        phase (str): The update phase, ``DOWNLOAD``, ``FLASHWRITE`` or
            ``REBOOT``.
        percent (int): Overall progress of the update, from 0 to 100.
    """

    __slots__ = ()


class SoftwareUpdateError(SoCoException):
    """Raised when a speaker reports that its software update failed."""

    def __init__(self, phase, error_code, detail=None):
        super().__init__(
            "Update failed in phase {} with error code {}{}".format(
                phase, error_code, ": {}".format(detail) if detail else ""
            )
        )
        self.phase = phase
        self.error_code = error_code
        self.detail = detail


class UnsupportedModelError(SoCoException):
    """Raised when a speaker's update manifest has no target for its model.

    The manifest has no image entry for the model, and its supported models
    for its software generation don't include it. This doesn't go away on
    retry: it needs the household to get a newer manifest.
    """

    def __init__(self, model, submodel, manifest_url=None):
        super().__init__(
            "The update manifest doesn't support model {}.{}{}".format(
                model, submodel, ": {}".format(manifest_url) if manifest_url else ""
            )
        )
        self.model = model
        self.submodel = submodel
        self.manifest_url = manifest_url


def parse_version(version):
    """Convert a Sonos software version string to a comparable tuple.

    Args:
        version (str): A version like ``97.2-81220``.

    Returns:
        tuple: ``(97, 2, 81220)``, or `None` if the version can't be parsed.
    """
    try:
        major_minor, build = version.split("-")
        major, minor = major_minor.split(".")
        return int(major), int(minor), int(build)
    except (AttributeError, ValueError):
        return None


def parse_hardware_version(hardware_version):
    """Get the model and submodel from a speaker's hardware version.

    Args:
        hardware_version (str): The ``hardware_version`` from
            :meth:`~soco.core.SoCo.get_speaker_info`, like ``1.33.1.8-1.9``.

    Returns:
        tuple: ``(model, submodel)`` as ints, like ``(33, 1)``, or `None` if
        the hardware version can't be parsed.
    """
    try:
        parts = hardware_version.split("-")[0].split(".")
        return int(parts[1]), int(parts[2])
    except (AttributeError, IndexError, ValueError):
        return None


def parse_update_item(update_item):
    """Parse the ``UpdateItem`` returned by ``CheckForUpdate``.

    Args:
        update_item (str): The ``UpdateItem`` XML.

    Returns:
        UpdateItem: The parsed item, or `None` if no update is offered.
    """
    if not update_item:
        return None
    item = XML.fromstring(update_item.encode("utf-8"))
    if not item.get("Version"):
        return None
    try:
        software_generation = int(item.get("Swgen"))
    except (TypeError, ValueError):
        software_generation = None
    return UpdateItem(
        item.get("Version"),
        item.get("UpdateURL"),
        item.get("ManifestURL"),
        item.get("ManifestRevision"),
        software_generation,
    )


class UpdateManifest:
    """A Sonos update manifest (``update.upm``)."""

    def __init__(self, default_version, base_url, images, supported_models=None):
        """
        Args:
            default_version (str): The version for models with no image entry.
            base_url (str): The URL for models with no image entry.
            images (list): The manifest's image entries as dicts of their
                attributes, with the image URL under ``url``.
            supported_models (set): The ``(model, submodel)`` tuples the
                manifest supports for its own software generation, with a
                submodel of `None` for every submodel of a model, or `None`
                if the manifest doesn't list them.
        """
        self.default_version = default_version
        self.base_url = base_url
        self.images = images
        self.supported_models = supported_models

    @classmethod
    def from_xml(cls, xml, url=None):
        """Parse a manifest.

        Some manifests give relative URLs, such as a ``base_url`` of
        ``^90.0-77070``. These are resolved against ``url``, so the speaker
        is always given an absolute URL.

        Args:
            xml (bytes): The manifest XML.
            url (str): The URL the manifest was downloaded from.

        Returns:
            UpdateManifest: The parsed manifest.
        """

        def resolve(value):
            if value and url:
                return urljoin(url, value)
            return value

        root = XML.fromstring(xml)
        images = []
        for image in root.iter("image"):
            attrs = dict(image.attrib)
            attrs["url"] = resolve((image.text or "").strip())
            images.append(attrs)
        return cls(
            root.get("default_version"),
            resolve(root.get("base_url")),
            images,
            _parse_supported_models(root),
        )

    @classmethod
    def fetch(cls, url, timeout=None):
        """Download and parse a manifest.

        Args:
            url (str): The ``manifest_url`` of an :class:`UpdateItem`.
            timeout: Passed to `requests.get`.

        Returns:
            UpdateManifest: The parsed manifest.
        """
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        return cls.from_xml(response.content, url)

    def target(self, model, submodel, current_version):
        """Find the version and URL the manifest targets for a speaker.

        The last image entry for the model whose ``fromver`` range includes
        the current version wins, and an
        entry whose submodel range matches beats one with no submodel range.
        Models with no matching entry get the manifest's default version, if
        the manifest's supported models for its software generation include
        them.

        Args:
            model (int): The speaker's model, from
                :func:`parse_hardware_version`.
            submodel (int): The speaker's submodel.
            current_version (str): The speaker's software version.

        Returns:
            tuple: ``(version, url)``, or `None` if the manifest has no
            matching entry for the model and doesn't support it.
        """
        if (
            self.supported_models is None
            or {
                (model, submodel),
                (model, None),
            }
            & self.supported_models
        ):
            version, url = self.default_version, self.base_url
        else:
            version, url = None, None
        current = parse_version(current_version)
        submodel_matched = False
        for image in self.images:
            if image.get("model") != str(model):
                continue
            # Entries for a specific arch or component (Android based
            # products) aren't handled.
            if image.get("arch", "default") != "default" or image.get("component"):
                continue
            fromver_min = parse_version(image.get("fromver_min"))
            fromver_max = parse_version(image.get("fromver_max"))
            if fromver_min and (current is None or current < fromver_min):
                continue
            if fromver_max and (current is None or current > fromver_max):
                continue
            if "submodel_min" in image:
                if not (
                    int(image["submodel_min"])
                    <= submodel
                    <= int(image.get("submodel_max", image["submodel_min"]))
                ):
                    continue
                submodel_matched = True
            elif submodel_matched:
                continue
            version, url = image.get("version"), image["url"] or self.base_url
        if version is None:
            return None
        return version, url


def _parse_supported_models(root):
    """Get the supported models for a manifest's own software generation.

    A ``model_list`` holds entries like ``17`` (every submodel of model 17)
    and ``17.3`` (submodel 3 only).

    Returns:
        set: ``(model, submodel)`` tuples, with a submodel of `None` for
        every submodel, or `None` if the manifest has no list for its
        software generation.
    """
    swgen = root.get("swgen")
    for model_list in root.iter("model_list"):
        if swgen is None or model_list.get("swgen") != swgen:
            continue
        models = set()
        for entry in (model_list.text or "").split(","):
            model, _, submodel = entry.strip().partition(".")
            try:
                models.add((int(model), int(submodel) if submodel else None))
            except ValueError:
                _LOG.debug("Ignoring supported model entry %r", entry)
        return models
    return None


def monitor_update(ip_address, timeout=60, connect_timeout=300):
    """Read the progress of a monitored update from a speaker.

    Start the update with :meth:`~soco.core.SoCo.begin_software_update` and
    the :data:`FLAG_PROGRESS_MONITORED` flag first. The speaker closes the
    connection when it reboots into the new version. The update carries on
    if the connection drops, so a failure to connect or read doesn't mean
    the update failed.

    Only S2 speakers report progress. An S1 speaker installs the update but
    never accepts the connection, so check
    :attr:`UpdateStatus.supports_progress` first.

    The speaker only listens for monitoring connections once its upgrade has
    started, which can take from ten seconds to a couple of minutes after
    :meth:`~soco.core.SoCo.begin_software_update` returns, so connecting is
    retried until ``connect_timeout``.

    The generator ends when the connection closes, times out or is reset,
    whether or not the update finished. Check the speaker's software version
    afterwards, for example with :meth:`~soco.core.SoCo.check_for_update`, to
    confirm the update.

    Args:
        ip_address (str): The speaker's IP address.
        timeout (float): Socket timeout in seconds.
        connect_timeout (float): How long to keep trying to connect, in
            seconds.

    Yields:
        UpdateProgress: Each progress report.

    Raises:
        SoftwareUpdateError: If the speaker reports that the update failed.
        OSError: If the speaker can't be reached within ``connect_timeout``.
    """
    with _connect(ip_address, timeout, connect_timeout) as sock:
        lines = sock.makefile("r", encoding="utf-8", newline="\n")
        while True:
            try:
                line = lines.readline()
            except OSError as error:
                _LOG.debug("Progress connection to %s ended: %s", ip_address, error)
                return
            if not line:
                return
            command, _, args = line.strip().partition("?")
            params = dict(arg.split("=", 1) for arg in args.split(";") if "=" in arg)
            _LOG.debug("Progress from %s: %s", ip_address, line.strip())
            if command == "STATUS":
                yield UpdateProgress(
                    params.get("phase"), _parse_percent(params.get("percent-complete"))
                )
            elif command == "ERROR":
                raise SoftwareUpdateError(
                    params.get("phase"),
                    params.get("error-code"),
                    params.get("internal-data"),
                )


def _connect(ip_address, timeout, connect_timeout):
    """Connect to a speaker's progress port, retrying until it accepts."""
    deadline = time.monotonic() + connect_timeout
    while True:
        try:
            return socket.create_connection(
                (ip_address, PROGRESS_PORT), timeout=timeout
            )
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)


def _parse_percent(percent):
    """Parse a ``percent-complete`` value, defaulting to 0."""
    try:
        return int(percent)
    except (TypeError, ValueError):
        return 0
