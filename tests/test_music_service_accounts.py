"""Tests for configured music-service account discovery hooks."""

from queue import Queue
from types import SimpleNamespace
from unittest import mock

import pytest

from soco import SoCo, config
from soco.events_base import EventNotifyHandlerBase, REDACTED_VARIABLES
from soco.exceptions import MusicServiceAuthException, MusicServiceException
from soco.music_services import ConfiguredMusicServiceAccount
from soco.music_services.credentials import parse_configured_accounts
from soco.music_services.music_service import MusicService

ACCOUNT_XML = b"""<Accounts>
  <Account UDN="SA_RINCON3079_X_#Svc3079-00abcdef-Token"
           NumAccounts="2" SerialNum0="7" Nickname0="Personal" Tier0="1"
           Token0="private-token" Key0="private-key"
           SerialNum1="8" Nickname1="Work" Tier1="3"
           Token1="second-token" Key1="second-key"/>
  <Account UDN="SA_RINCON65031_" SerialNum0="0"/>
  <Account UDN="SA_RINCON11_" SerialNum0="2" Flags0="3"
           Md0="private-metadata"/>
  <Account UDN="SA_RINCON139_" SerialNum0="3"/>
  <Account UDN="SA_RINCON140_" SerialNum0="4"/>
</Accounts>"""


def test_decrypted_accounts_are_typed_and_hide_credentials():
    accounts = parse_configured_accounts(ACCOUNT_XML, {12: "Spotify", 254: "TuneIn"})

    assert [(a.service_name, a.service_id, a.serial_number) for a in accounts] == [
        ("Spotify", 12, 7),
        ("Spotify", 12, 8),
        ("TuneIn", 254, 0),
        ("Last.fm", 0, 2),
        ("Last.fm", 0, 3),
        ("Last.fm", 0, 4),
    ]
    assert accounts[0].account_uid == 0xABCDEF
    assert accounts[0].tier.label == "free"
    assert accounts[0].token == "private-token"
    assert accounts[0].key == "private-key"
    assert accounts[1].token == "second-token"
    assert "private-token" not in repr(accounts)
    assert "private-key" not in repr(accounts)
    assert accounts[2].account_uid == 0
    assert accounts[3].flags == "3"
    assert accounts[3].metadata == "private-metadata"
    assert "private-metadata" not in repr(accounts)
    assert [a.schema_revision for a in accounts[-2:]] == [139, 140]
    assert isinstance(accounts[0], ConfiguredMusicServiceAccount)


def test_lastfm_mask_does_not_capture_other_services():
    xml = b'<Accounts><Account UDN="SA_RINCON3083_" SerialNum0="0"/></Accounts>'
    accounts = parse_configured_accounts(xml, {12: "Spotify"})
    assert [(a.service_id, a.service_name) for a in accounts] == [(12, "Spotify")]


def test_invalid_decrypted_accounts_do_not_expose_xml():
    with pytest.raises(MusicServiceException, match="Invalid decrypted"):
        parse_configured_accounts(b"<Accounts><private-token>")


def test_missing_serial_number_is_not_treated_as_zero():
    xml = b"""<Accounts>
      <Account UDN="SA_RINCON3079_" SerialNum0="0"/>
      <Account UDN="SA_RINCON3079_"/>
      <Account UDN="SA_RINCON3079_" SerialNum0=""/>
    </Accounts>"""
    accounts = parse_configured_accounts(xml)
    assert [a.serial_number for a in accounts] == [0, None, None]


def test_account_uid_error_does_not_expose_udn():
    account = ConfiguredMusicServiceAccount(
        12, 1, "SA_RINCON3079_X_#Svc3079-not-hex-Token"
    )
    with pytest.raises(MusicServiceAuthException) as error:
        _ = account.account_uid
    assert "SA_RINCON" not in str(error.value)
    assert "not-hex" not in str(error.value)


@pytest.mark.parametrize("include_sensitive", [False, True])
def test_normal_subscription_redacts_blob_unless_opted_in(caplog, include_sensitive):
    service = SimpleNamespace(
        service_id="ZoneGroupTopology", _update_cache_on_event=mock.Mock()
    )
    subscription = SimpleNamespace(
        service=service,
        send_event=mock.Mock(),
        include_sensitive=include_sensitive,
    )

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
    expected = "2:example" if include_sensitive else "[redacted]"
    assert event.variables["third_party_media_servers_x"] == expected
    changed = body.replace(b"2:example", b"2:changed")
    Handler().handle_notification({"seq": "1", "sid": "sid"}, changed)
    updated = subscription.send_event.call_args.args[0]
    expected = "2:changed" if include_sensitive else "[redacted]"
    assert updated.variables["third_party_media_servers_x"] == expected
    assert REDACTED_VARIABLES == ("ThirdPartyMediaServersX",)
    assert "2:example" not in caplog.text
    assert "2:changed" not in caplog.text


def test_get_configured_music_services_uses_initial_event():
    subscription = mock.Mock(events=Queue())
    subscription.events.put(
        SimpleNamespace(variables={"third_party_media_servers_x": "2:example"})
    )

    def subscribe(**kwargs):
        assert kwargs == {"requested_timeout": 18, "include_sensitive": True}
        return subscription

    device = mock.Mock(household_id="household")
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
        "Last.fm",
        "Last.fm",
    ]
    subscription.unsubscribe.assert_called_once_with()


def test_get_configured_music_services_skips_unrelated_events():
    subscription = mock.Mock(events=Queue())
    subscription.events.put(SimpleNamespace(variables={"zone_group_state": "<x/>"}))
    subscription.events.put(
        SimpleNamespace(variables={"third_party_media_servers_x": "2:example"})
    )
    device = mock.Mock(household_id="household")
    device.zoneGroupTopology.subscribe.return_value = subscription
    device.get_available_music_services.return_value = {}
    device.decode_configured_music_services.side_effect = (
        lambda encrypted, decrypt: SoCo.decode_configured_music_services(
            device, encrypted, decrypt
        )
    )
    hook = mock.Mock(return_value=ACCOUNT_XML)

    accounts = SoCo.get_configured_music_services(device, hook, timeout=8)

    assert len(accounts) == 6
    hook.assert_called_once_with("2:example", "household")
    subscription.unsubscribe.assert_called_once_with()


def test_get_configured_music_services_times_out_and_unsubscribes():
    subscription = mock.Mock(events=Queue())
    device = mock.Mock(household_id="household")
    device.zoneGroupTopology.subscribe.return_value = subscription

    with pytest.raises(MusicServiceException, match="No music-service account"):
        SoCo.get_configured_music_services(device, mock.Mock(), timeout=0)

    subscription.unsubscribe.assert_called_once_with()


@pytest.mark.parametrize("module_name", ["soco.events_asyncio", "soco.events_twisted"])
def test_get_configured_music_services_checks_backend_before_subscribing(
    monkeypatch, module_name
):
    monkeypatch.setattr(config, "EVENTS_MODULE", SimpleNamespace(__name__=module_name))
    device = mock.Mock(household_id="household")

    with pytest.raises(MusicServiceException, match="synchronous"):
        SoCo.get_configured_music_services(device, mock.Mock())

    device.zoneGroupTopology.subscribe.assert_not_called()


DESCRIPTOR_XML = """<Services SchemaVersion="1">
  <Service Id="12" Name="Spotify" Version="1.1"
      Uri="https://spotify.ws.sonos.com/smapi"
      SecureUri="https://spotify.ws.sonos.com/smapi"
      ContainerType="MService" Capabilities="2563" MaxMessagingChars="0">
    <Policy Auth="DeviceLink" PollInterval="30"/>
  </Service>
  <Service Id="254" Name="TuneIn" Version="1.1"
      Uri="http://legato.radiotime.com/Radio.asmx"
      SecureUri="http://legato.radiotime.com/Radio.asmx"
      ContainerType="MService" Capabilities="0" MaxMessagingChars="0">
    <Policy Auth="Anonymous" PollInterval="0"/>
  </Service>
</Services>"""


def test_get_available_music_services_maps_catalog_by_id(monkeypatch):
    # A stale global cache must not redirect the lookup to another speaker.
    monkeypatch.setattr(
        MusicService,
        "_music_services_data",
        {"999": {"Name": "Wrong Household", "Id": "999"}},
    )
    device = mock.Mock()
    device.musicServices.ListAvailableServices.return_value = {
        "AvailableServiceDescriptorList": DESCRIPTOR_XML
    }

    services = SoCo.get_available_music_services(device)

    device.musicServices.ListAvailableServices.assert_called_once_with(
        cache_timeout=300
    )
    assert set(services) == {12, 254}
    assert services[12]["Name"] == "Spotify"
    assert services[12]["ServiceType"] == "3079"
    assert services[254]["Name"] == "TuneIn"
    assert services[254]["ServiceType"] == "65031"
