"""Sonos service descriptors and account linking through the token store."""

from functools import lru_cache

import requests

from .. import discovery
from ..exceptions import MusicServiceException, MusicServiceAuthException
from .credentials import AccountTier
from .token_store import JsonFileTokenStore
from . import smapi
from .smapi import _BrowseSoapFault
from .util import _element_value
from ..xml import XML


class ServiceDescriptor:
    """A service advertised by the speaker, independent of the selected account.

    Use begin_authentication and complete_authentication on the same instance
    to link a provider. Browsing does not open a linking session or read
    the local token store.
    """

    def __init__(self, service_name, device=None, *, token_store=None):
        self.service_name = service_name
        self.device = device
        self._token_store = token_store
        self._link_session = None
        self._device_id = self._controller_id = None
        data = self.get_data_for_name(service_name, device)
        self.uri = data["Uri"]
        self.secure_uri = data["SecureUri"]
        self.capabilities = data["Capabilities"]
        self.version = data["Version"]
        self.container_type = data["ContainerType"]
        self.service_id = data["Id"]
        self.auth_type = data["Auth"]
        self.strings_uri = data.get("StringsUri")
        self.presentation_map_uri = data.get("PresentationMapUri")
        self.manifest_uri = data.get("ManifestUri")
        self.service_type = data["ServiceType"]

        # Cached values used between begin_authentication and complete_authentication
        self.link_code = None
        self.link_device_id = None

    @property
    def is_custom(self):
        """Whether this is a custom service definition in the desktop client."""
        service_id = int(self.service_id)
        return 240 <= service_id <= 253 or service_id == 255

    @property
    def token_store(self):
        """Open the configured store only when linking or reading stored tokens."""
        if self._token_store is None:
            self._token_store = JsonFileTokenStore.from_config_file()
        return self._token_store

    def _link(self, action, **fields):
        if self._link_session is None:
            self.device = self.device or discovery.any_soco()
            if self.device is None:
                raise MusicServiceException("No Sonos player available")
            self._device_id, self._controller_id = smapi.device_identity(self.device)
            self._link_session = requests.Session()
        try:
            root = smapi.send(
                self,
                action,
                {"householdId": self.device.household_id, **fields},
                session=self._link_session,
                controller_id=self._controller_id,
                header=[smapi.device_credentials(self._device_id)],
            )
        except _BrowseSoapFault as fault:
            raise fault.as_music_service_exception() from fault
        result = _element_value(smapi.result_node(root, action))
        if not isinstance(result, dict):
            raise MusicServiceAuthException(f"Invalid {action} result")
        return result

    def __repr__(self):
        return f"<{self.__class__.__name__} '{self.service_name}' at {hex(id(self))}>"

    @staticmethod
    def _get_music_services_data_xml(soco=None):
        """Fetch the music services data xml from a Sonos device.

        Args:
            soco (SoCo): a SoCo instance to query. If none is specified, a
                random device will be used. Defaults to `None`.

        Returns:
            str: a string containing the music services data xml
        """
        device = soco or discovery.any_soco()
        if device is None:
            raise MusicServiceException("No Sonos player available")
        response = device.musicServices.ListAvailableServices(cache_timeout=300)
        return response["AvailableServiceDescriptorList"]

    @classmethod
    def services(cls, device=None):
        """Return descriptors keyed by Sonos service type for this speaker."""
        result = {}
        root = XML.fromstring(cls._get_music_services_data_xml(device).encode("utf-8"))
        for service in root.findall("Service"):
            result_value = service.attrib.copy()
            policy = service.find("Policy")
            if policy is None:
                raise MusicServiceException("Missing service policy")
            result_value.update(policy.attrib)

            for tag in ("PresentationMap", "Strings", "Manifest"):
                element = service.find(".//" + tag)
                if element is not None:
                    result_value[tag + "Uri"] = element.get("Uri")

            service_type = str(int(service.get("Id")) * 256 + 7)
            result_value["ServiceType"] = service_type
            result[service_type] = result_value

        return result

    @staticmethod
    @lru_cache(maxsize=1)
    def logo_catalog():
        """Return the desktop controller's service logos by service type.

        Each service maps image placement names to URLs. The caller chooses
        the placement appropriate for its interface. This public catalog is
        separate from the speaker's SOAP service descriptors.
        """
        response = requests.get(
            "https://update-services.sonos.com/services/mslogo.xml", timeout=10
        )
        response.raise_for_status()
        root = XML.fromstring(response.content)
        return {
            service.get("id"): {
                image.get("placement"): image.text
                for image in service.findall("image")
                if image.get("placement") and image.text
            }
            for service in root.findall("./sized/service")
        }

    @classmethod
    def get_all_music_services_names(cls):
        """Get a list of the names of all available music services.

        These services have not necessarily been subscribed to.

        Returns:
            list: A list of strings.
        """
        return [service["Name"] for service in cls.services().values()]

    @classmethod
    def get_data_for_name(cls, service_name, device=None):
        """Get the data relating to a named music service.

        Args:
            service_name (str): The name of the music service for which data
                is required.

        Returns:
            dict: Data relating to the music service.

        Raises:
            `MusicServiceException`: if the music service cannot be found.
        """
        for service in cls.services(device).values():
            if service_name == service["Name"]:
                return service
        raise MusicServiceException(f"Unknown music service: '{service_name}'")

    @property
    def search_defaults(self):
        """Return built-in routes for services without a presentation map."""
        if self.service_name != "TuneIn":
            return {}
        return {
            "default": [
                {"id": kind + "s", "mapped_id": "search:" + kind}
                for kind in ("station", "show", "host")
            ]
        }

    @property
    def desc(self):
        """str: The Sonos descriptor to use for this service.

        The Sonos descriptor is used as the content of the <desc> tag in
        DIDL metadata, to indicate the relevant music service id.
        """
        if self.auth_type == "DeviceLink":
            return f"SA_RINCON{self.service_type}_X_#Svc{self.service_type}-0-Token"
        return f"SA_RINCON{self.service_type}_"

    def begin_authentication(self):
        """Start account linking and return the provider registration URL."""
        self.link_code = self.link_device_id = None
        if self.auth_type == "DeviceLink":
            result = self._link("getDeviceLinkCode")
        elif self.auth_type == "AppLink":
            result = self._link("getAppLink")
            result = result.get("authorizeAccount", {}).get("deviceLink", {})
        else:
            raise MusicServiceAuthException(f"Cannot link {self.auth_type} accounts")
        if not result.get("regUrl") or not result.get("linkCode"):
            raise MusicServiceAuthException("Incomplete provider link response")
        self.link_code = result["linkCode"]
        self.link_device_id = result.get("linkDeviceId")
        return result["regUrl"]

    def complete_authentication(self):
        """Save the linked token pair and return the reported :class:`AccountTier`.

        Supply the result as ``tier`` to ``MusicService.from_token_store``.
        The token store retains only the pair.
        """
        if not self.link_code:
            raise MusicServiceAuthException("Begin account linking first")
        result = self._link(
            "getDeviceAuthToken",
            linkCode=self.link_code,
            linkDeviceId=self.link_device_id or self._device_id,
        )
        if not result.get("authToken") or not result.get("privateKey"):
            raise MusicServiceAuthException("Incomplete provider token response")
        self.token_store.save_token_pair(
            self.service_id,
            self.device.household_id,
            (result["authToken"], result["privateKey"]),
        )
        self.link_code = self.link_device_id = None
        self._link_session.close()
        self._link_session = None
        self._device_id = self._controller_id = None
        info = result.get("userInfo") or {}
        return AccountTier.parse(info.get("accountTier"))
