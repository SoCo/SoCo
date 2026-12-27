"""Stateless SMAPI requests, response parsing and provider faults."""

import re
import uuid
from collections.abc import Mapping

import requests

from ..exceptions import MusicServiceAuthException, MusicServiceException
from ..xml import NAMESPACES, XML
from ..soap import SoapMessage

SMAPI_NS = NAMESPACES["ms"]

# User agent used for Sonos controller-style requests. Keep it explicit
# rather than relying on requests' default user agent.
DESKTOP_USER_AGENT = (
    "Linux UPnP/1.0 Sonos/90.0-77070 (WDCR:Microsoft Windows NT 10.0.19045 64-bit)"
)


def strip_namespaces(root):
    """Normalize provider element names once. Keep attributes such as xml:lang."""
    for node in root.iter():
        node.tag = node.tag.rpartition("}")[2]


def _element_value(node):
    """Convert a SMAPI result element without discarding nested metadata.

    Third-party services are not consistent enough for a fixed schema at this
    boundary. The conversion therefore preserves unknown fields and repeated
    elements, and the public browse models normalize only the small set of
    fields needed to navigate the result.
    """
    if len(node) == 0:
        return node.text or ""

    result = {}
    for child in node:
        name = child.tag
        value = _element_value(child)
        if name not in result:
            result[name] = value
            continue
        if not isinstance(result[name], list):
            result[name] = [result[name]]
        result[name].append(value)
    return result


def _explicit_bool(value):
    """Return a provider boolean only when it is explicitly represented."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.lower()
        if normalized in ("true", "1"):
            return True
        if normalized in ("false", "0"):
            return False
    return None


def _artwork_uri(record):
    """Return the provider URI, preserving any template tokens."""
    if not isinstance(record, Mapping):
        return ""
    for key in ("albumArtURI", "albumArtUri", "imageUrl", "logo", "album_art_uri"):
        value = record.get(key)
        if isinstance(value, str) and value:
            return value

    for key in (
        "streamMetadata",
        "trackMetadata",
        "metadata",
        "container",
        "track",
        "album",
    ):
        if key in record:
            value = _artwork_uri(record[key])
            if value:
                return value
    return ""


def _normalize_media_record(node, provider_kind=None):
    """Normalize one SMAPI mediaMetadata/mediaCollection element."""
    record = _element_value(node)
    if not isinstance(record, dict):
        return None
    for key in ("readOnly", "userContent", "renameable"):
        if key in node.attrib:
            record.setdefault(key, node.attrib[key])
    record["kind"] = provider_kind or node.tag
    record["album_art_uri"] = _artwork_uri(record)
    return record


def result_node(root, action):
    """Read an operation result from a SOAP envelope or a decoded response."""
    result = next(root.iter(action + "Result"), None)
    if result is None:
        raise MusicServiceException(f"{action} response did not contain a result")
    return result


def media_metadata(result, object_id):
    """Normalize a getMediaMetadata result for :func:`smapi_item`."""
    return {**_element_value(result), "id": object_id, "kind": "mediaMetadata"}


def media_uri(result):
    """Read the provider streaming URI from a getMediaURI result."""
    return _element_value(result)


def extended_text(result):
    """Read the provider text body from a getExtendedMetadataText result."""
    value = _element_value(result)
    return value.strip() if isinstance(value, str) else value


def last_update(result):
    """Read the provider's opaque catalog and favorites version strings."""
    value = _element_value(result)
    return value if isinstance(value, dict) else {"value": value}


def media_page(root, operation, requested_index, *, optional_search=False):
    """Keep consumed rows separate from the number of usable media records."""
    # Providers with no search root may return an empty body or response.
    if optional_search:
        body = root.find("Body")
        if body is not None and len(body) == 1 and body[0].tag == "getMetadataResponse":
            body = body[0]
        if body is not None and len(body) == 0 and not (body.text or "").strip():
            return {"index": 0, "count": 0, "total": 0, "items": [], "reported": {}}
    result = result_node(root, operation)
    nodes = [
        node for node in result if node.tag in ("mediaCollection", "mediaMetadata")
    ]
    records = [_normalize_media_record(node) for node in nodes]
    reported = {}

    def number(name, default):
        value = result.findtext(name)
        if value is None:
            return default
        text = value.strip()
        if not re.fullmatch("[0-9]+", text):
            raise MusicServiceException(f"{operation} returned an invalid {name}")
        try:
            reported[name] = int(text)
            return reported[name]
        except ValueError as error:
            raise MusicServiceException(
                f"{operation} returned an invalid {name}"
            ) from error

    index = number("index", requested_index)
    count = number("count", len(nodes))
    return {
        "index": index,
        "count": count,
        "total": number("total", index + count),
        "reported": reported,
        "displayType": result.findtext("displayType", ""),
        "items": [record for record in records if record is not None],
    }


def _descriptor_record(node):
    """Return a read-only descriptor mapping, preserving XML attributes."""
    value = _element_value(node)
    result = value if isinstance(value, dict) else {"value": value}
    if node.attrib:
        result["attributes"] = node.attrib
    return result


def _text_descriptor(descriptor):
    """Return one relatedText descriptor with its id and type preserved."""
    entry = {
        "type": descriptor.get("type", ""),
        "text": descriptor.get("text", ""),
    }
    if descriptor.get("id"):
        entry["id"] = descriptor["id"]
    if descriptor.get("attributes"):
        entry["attributes"] = descriptor["attributes"]
    return entry


def _action_record(node):
    """Flatten one provider action, including its request details.

    Every consumer reads the same keys whether or not the provider supplied
    them, so no caller needs its own fallbacks.
    """
    record = _element_value(node)
    action_type = record.get("actionType", "")
    details = record.get(action_type + "Action") or {}
    raw_headers = details.get("httpHeaders", {}).get("httpHeader", [])
    if isinstance(raw_headers, dict):
        raw_headers = [raw_headers]
    return {
        "id": record.get("id", ""),
        "title": record.get("title", ""),
        "action_type": action_type,
        "url": details.get("url", ""),
        "method": details.get("method", ""),
        "headers": {pair["header"]: pair["value"] for pair in raw_headers},
        "refresh_on_success": _explicit_bool(details.get("refreshOnSuccess")),
        "success_message_id": record.get("successMessageStringId", ""),
        "failure_message_id": record.get("failureMessageStringId", ""),
        "show_in_browse": _explicit_bool(record.get("showInBrowse")),
    }


def device_identity(device):
    """Return the SMAPI device and controller IDs for a speaker."""
    device_id = device.systemProperties.GetString(
        [("VariableName", "R_TrialZPSerial")]
    )["StringValue"]
    controller_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"soco-music-service-browser:{device.household_id}:{device_id}",
        )
    )
    return device_id, controller_id


def device_credentials(device_id, zone_player_id=None):
    """Create the device credentials shared by linking and account requests."""
    credentials = XML.Element("credentials", {"xmlns": SMAPI_NS})
    if zone_player_id:
        XML.SubElement(credentials, "zonePlayerId").text = zone_player_id
    XML.SubElement(credentials, "deviceId").text = device_id
    XML.SubElement(credentials, "deviceProvider").text = "Sonos"
    return credentials


def send(
    descriptor,
    action,
    fields,
    *,
    session,
    controller_id,
    header,
    language="en-US",
    http_headers=None,
    timeout=20,
):
    """Send one SOAP request. The caller owns the session and credentials."""
    endpoint = descriptor.secure_uri
    headers = {
        "Connection": "close",
        "Accept-Encoding": "gzip",
        "Accept-Language": language,
        "X-Sonos-Corr-Id": str(uuid.uuid4()),
        "X-Sonos-Controller-ID": controller_id,
        "User-Agent": DESKTOP_USER_AGENT,
    }
    if http_headers:
        headers.update(http_headers)
    message = SoapMessage(
        endpoint,
        action,
        fields.items(),
        http_headers=headers,
        soap_action=f"{SMAPI_NS}#{action}",
        namespace=SMAPI_NS,
        soap_header="".join(
            XML.tostring(block, encoding="unicode") for block in header
        ),
        encoding_style=False,
        timeout=timeout,
    )
    try:
        response = message.send(session)
    except requests.RequestException as error:
        raise MusicServiceException(
            f"{descriptor.service_name} request failed: {error}"
        ) from error

    payload = response.content
    if not payload.strip():
        if response.status_code != 200:
            raise _BrowseSoapFault(
                "HTTP", f"Empty {action} response", response.status_code
            )
        raise MusicServiceException(
            f"{descriptor.service_name} returned an empty {action} response"
        )
    try:
        root = XML.fromstring(payload)
    except XML.ParseError as error:
        # Some providers return xsi:nil without declaring the xsi prefix.
        # Repair only that case before treating the response as corrupt.
        repaired = payload
        if b"xsi:" in payload and b"xmlns:xsi" not in payload:
            repaired = re.sub(
                rb"(<(?:[A-Za-z_][\w.-]*:)?Envelope)(\s)",
                rb'\1 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\2',
                payload,
                count=1,
            )
        if repaired == payload:
            raise _non_xml_response_error(
                descriptor, payload, response.status_code
            ) from error
        try:
            root = XML.fromstring(repaired)
        except XML.ParseError as repaired_error:
            raise _non_xml_response_error(
                descriptor, payload, response.status_code
            ) from repaired_error

    strip_namespaces(root)
    fault = root.find(".//Fault")
    if fault is not None:
        detail_node = fault.find("detail")
        detail = _element_value(detail_node) if detail_node is not None else None
        raise _BrowseSoapFault(
            fault.findtext("faultcode") or "SMAPI.Fault",
            fault.findtext("faultstring") or "Unknown SMAPI fault",
            response.status_code,
            detail,
        )
    if response.status_code != 200:
        raise _BrowseSoapFault(
            "HTTP",
            f"Unexpected status {response.status_code}",
            response.status_code,
        )
    return root


def _non_xml_response_error(descriptor, payload, status_code):
    """Return the right exception for a response that is not XML.

    Some providers answer with plain text instead of a SOAP envelope.
    Surfacing that as a fault gives a truthful error and lets the
    credential-refresh flow run.
    """
    stripped = payload.strip()
    if stripped and not stripped.startswith(b"<"):
        text = stripped.decode("utf-8", "replace")[:200]
        return _BrowseSoapFault("HTTP", text, status_code)
    return MusicServiceException(
        f"{descriptor.service_name} returned malformed SMAPI XML"
    )


def replacement_credentials(detail):
    """Find a replacement pair in a provider fault detail."""
    if isinstance(detail, Mapping):
        token = detail.get("authToken")
        key = detail.get("privateKey")
        if isinstance(token, str) and isinstance(key, str) and token and key:
            return token, key
        detail = detail.values()
    elif not isinstance(detail, list):
        return None
    for child in detail:
        replacement = replacement_credentials(child)
        if replacement:
            return replacement
    return None


def parse_extended_metadata(result):
    """Preserve provider order, nested items and related actions."""
    primary = None
    records = []
    text_entries = []
    relations = {"browse": [], "text": [], "play": [], "actions": []}

    def add_relation(name, node):
        key = name[len("related") :].lower()
        if key == "actions":
            relations["actions"].extend(
                _action_record(a) for a in node.findall("action")
            )
            return
        descriptor = _descriptor_record(node)
        relations.setdefault(key, []).append(descriptor)
        if key == "text":
            text_entries.append(_text_descriptor(descriptor))
        elif key == "play":
            normalized = _normalize_media_record(node, "mediaMetadata")
            if normalized is not None:
                records.append(normalized)

    def collect(parent):
        nonlocal primary
        for node in parent:
            if node.tag.startswith("related"):
                add_relation(node.tag, node)
            elif node.tag in ("mediaMetadata", "mediaCollection"):
                record = _normalize_media_record(node)
                if record is None:
                    continue
                if primary is None:
                    primary = record
                else:
                    records.append(record)
                if node.tag == "mediaCollection":
                    collect(node)

    collect(result)
    return {
        "primary": primary,
        "items": records,
        "relations": relations,
        "text": text_entries,
        "raw": _element_value(result),
    }


def parse_scroll_indices(result):
    """Decode XML entries or the provider's compact title/index pairs."""
    entries = []
    total = None
    for child in result:
        name = child.tag
        if name == "index":
            value = _element_value(child)
            if isinstance(value, dict):
                entries.append(value)
            else:
                entries.append({"index": (child.text or "").strip()})
        elif name in ("total", "count") and (child.text or "").strip().isdigit():
            total = int(child.text.strip())
    text = (result.text or "").strip()
    if not entries and text:
        parts = [part.strip() for part in text.split(",")]
        if len(parts) % 2:
            raise MusicServiceException(
                "getScrollIndices response contained malformed index pairs"
            )
        for offset in range(0, len(parts), 2):
            title, index = parts[offset], parts[offset + 1]
            if not index.isdigit():
                raise MusicServiceException(
                    "getScrollIndices response contained a non-numeric index"
                )
            entries.append({"title": title, "index": index})
        if total is None:
            total = len(entries)
    return {"total": total, "indices": entries}


class _BrowseSoapFault(Exception):
    """Internal representation of a provider SOAP fault."""

    def __init__(self, code, message, http_status, detail=None):
        self.code = code
        self.message = message
        self.http_status = http_status
        self.detail = detail
        super().__init__(code, message, http_status)

    def __str__(self):
        return f"{self.code}: {self.message} (HTTP {self.http_status})"

    @property
    def invalid_session(self):
        """Whether the provider rejected a DeviceLink session."""
        text = f"{self.code} {self.message}".lower().replace(" ", "")
        return "sessionidinvalid" in text or "invalidsession" in text

    @property
    def is_expired(self):
        """Whether this fault can indicate an expired login."""
        combined = f"{self.code} {self.message}".lower()
        return (
            "authtokenexpired" in combined
            or "invalidtoken" in combined
            or "tokenrefreshrequired" in combined
            or "token expired" in combined
            or "unauthorized" in combined
            or "logindisabled" in combined
            or "logininvalid" in combined
            or self.http_status == 401
        )

    def as_music_service_exception(self):
        """Return the appropriate existing public SoCo exception."""
        combined = f"{self.code} {self.message}".lower()
        if (
            self.is_expired
            or "token" in combined
            or "authorization" in combined
            or ("login" in combined and "loginunsupported" not in combined)
            or "sessionidinvalid" in combined
            or "devicecert" in combined
        ):
            error = MusicServiceAuthException(str(self))
        else:
            error = MusicServiceException(str(self))
        error.http_status = self.http_status
        error.fault_code = self.code
        error.sonos_error = (
            self.detail.get("SonosError") if isinstance(self.detail, Mapping) else None
        )
        return error
