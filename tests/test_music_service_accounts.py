"""Local account discovery with caller-owned decryption."""

from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from soco.core import SoCo
from soco.events_base import EventNotifyHandlerBase, REDACTED_VARIABLES
from soco.exceptions import MusicServiceException
from soco.music_services.credentials import (
    parse_configured_accounts,
)
from soco.music_services.music_service import _load_accounts
from soco.music_services import MusicService
from soco.services import MusicServices

ACCOUNT_XML = b"""<Accounts>
  <Account UDN="SA_RINCON3079_X_#Svc3079-00abcdef-Token"
           NumAccounts="2" SerialNum0="7" Nickname0="Personal" Tier0="1"
           Token0="private-token" Key0="private-key"
           SerialNum1="8" Nickname1="Work" Tier1="3"
           Token1="second-token" Key1="second-key"/>
  <Account UDN="SA_RINCON65031_" SerialNum0="0"/>
  <Account UDN="SA_RINCON11_" SerialNum0="2" Flags0="3"
           Md0="private-metadata"/>
</Accounts>"""


def test_decrypted_accounts_are_typed_and_can_be_reused_as_provider():
    accounts = parse_configured_accounts(ACCOUNT_XML, {12: "Spotify", 254: "TuneIn"})

    assert [(a.service_name, a.service_id, a.serial_number) for a in accounts] == [
        ("Spotify", 12, 7),
        ("Spotify", 12, 8),
        ("TuneIn", 254, 0),
        ("Last.fm", 0, 2),
    ]
    assert accounts[0].account_uid == 0xABCDEF
    assert accounts[0].tier.label == "free"
    assert accounts[0].token == "private-token"
    assert accounts[1].token == "second-token"
    assert "private-token" not in repr(accounts)
    assert accounts[3].flags == "3"
    assert accounts[3].metadata == "private-metadata"
    assert "private-metadata" not in repr(accounts)
    assert _load_accounts(accounts) == accounts
    assert MusicService.get_accounts(credential_provider=accounts) == accounts


def test_invalid_decrypted_accounts_do_not_expose_xml():
    with pytest.raises(MusicServiceException, match="Invalid decrypted"):
        parse_configured_accounts(b"<Accounts><private-token>")


def test_normal_subscription_receives_encrypted_blob_without_logging_it(caplog):
    service = SimpleNamespace(
        service_id="ZoneGroupTopology", _update_cache_on_event=Mock()
    )
    subscription = SimpleNamespace(service=service, send_event=Mock())

    class Handler(EventNotifyHandlerBase):
        subscriptions_map = SimpleNamespace(get_subscription=lambda sid: subscription)

        def log_event(self, seq, service_id, timestamp):
            pass

    body = (
        b'<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
        b"<e:property><ThirdPartyMediaServersX>2:example</ThirdPartyMediaServersX>"
        b"</e:property></e:propertyset>"
    )
    caplog.set_level("DEBUG", logger="soco.events_base")
    Handler().handle_notification({"seq": "0", "sid": "sid"}, body)

    event = subscription.send_event.call_args.args[0]
    assert event.variables["third_party_media_servers_x"] == "2:example"
    changed = body.replace(b"2:example", b"2:changed")
    Handler().handle_notification({"seq": "1", "sid": "sid"}, changed)
    updated = subscription.send_event.call_args.args[0]
    assert updated.variables["third_party_media_servers_x"] == "2:changed"
    assert REDACTED_VARIABLES == ("ThirdPartyMediaServersX",)
    assert "2:example" not in caplog.text
    assert "2:changed" not in caplog.text


def test_get_configured_accounts_uses_normal_initial_event():
    subscription = Mock(events=Queue())
    subscription.events.put(
        SimpleNamespace(variables={"third_party_media_servers_x": "2:example"})
    )

    def subscribe(**kwargs):
        assert kwargs["requested_timeout"] == 18
        return subscription

    device = Mock(household_id="household")
    device.zoneGroupTopology.subscribe.side_effect = subscribe
    device.get_available_music_services.return_value = {
        12: {"Name": "Spotify", "Id": "12"},
        254: {"Name": "TuneIn", "Id": "254"},
    }
    device.decode_configured_music_services.side_effect = (
        lambda encrypted, decrypt: SoCo.decode_configured_music_services(
            device, encrypted, decrypt
        )
    )
    calls = []

    def decrypt(encrypted, household_id):
        calls.append((encrypted, household_id))
        return ACCOUNT_XML

    accounts = SoCo.get_configured_music_services(device, decrypt, timeout=8)

    assert calls == [("2:example", "household")]
    assert [a.service_name for a in accounts] == [
        "Spotify",
        "Spotify",
        "TuneIn",
        "Last.fm",
    ]
    subscription.unsubscribe.assert_called_once_with()


def test_update_available_services_uses_soap_and_clears_catalog_cache():
    service = MusicServices(Mock(base_url="http://127.0.0.1:1400"))
    headers, body = service.build_command("UpdateAvailableServices", [])
    assert headers["SOAPACTION"].endswith("#UpdateAvailableServices")
    assert "<u:UpdateAvailableServices" in body

    device = Mock()
    device.musicServices.send_command.return_value = True
    assert SoCo.update_available_music_services(device) is True
    device.musicServices.send_command.assert_called_once_with(
        "UpdateAvailableServices", args=[]
    )
    device.musicServices.cache.clear.assert_called_once_with()
