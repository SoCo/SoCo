import ipaddress
import select
import socket
from collections import OrderedDict
from pathlib import Path
from unittest.mock import MagicMock as Mock
from unittest.mock import call, patch

import ifaddr
import pytest

from soco import config, discover
from soco.discovery import (
    _check_ip_and_port,
    _find_ipv4_addresses,
    _find_ipv4_networks,
    _is_sonos,
    _sonos_scan_worker_thread,
    by_name,
    contactable,
    scan_network,
)

IP_ADDR = "192.168.1.101"
TIMEOUT = 5


class TestDiscover:
    def test_discover(self, monkeypatch):
        # Create a fake socket, whose data is always a certain string
        monkeypatch.setattr("socket.socket", Mock())
        sock = socket.socket.return_value
        sock.recvfrom.return_value = (
            b"SERVER: Linux UPnP/1.0 Sonos/26.1-76230 (ZPS3)",
            [IP_ADDR],
        )  # (data, # address)
        # Return a couple of IP addresses from _find_ipv4_addresses()
        monkeypatch.setattr(
            "soco.discovery._find_ipv4_addresses",
            Mock(return_value={"192.168.0.15", "192.168.1.16"}),
        )
        # Prevent creation of soco instances
        monkeypatch.setattr("soco.config.SOCO_CLASS", Mock())
        # Fake return value for select
        monkeypatch.setattr("select.select", Mock(return_value=([sock], 1, 1)))

        # Set timeout
        TIMEOUT = 2
        discover(timeout=TIMEOUT)
        # 6 packets in total should be sent (3 to
        # 192.168.0.15 and 3 to 192.168.1.16)
        assert sock.sendto.call_count == 6
        # select called with the relevant timeout
        select.select.assert_called_with([sock, sock], [], [], min(TIMEOUT, 0.1))
        # SoCo should be created with the IP address received
        config.SOCO_CLASS.assert_called_with(IP_ADDR)

    def test_discover_timeout(self, monkeypatch):
        """Limit the final wait to the time left after the first poll."""
        monkeypatch.setattr("socket.socket", Mock())
        monkeypatch.setattr("select.select", Mock(return_value=([], [], [])))
        monkeypatch.setattr("soco.config.SOCO_CLASS", Mock())
        clock = Mock()
        clock.monotonic.side_effect = [0, 0, 0.1, 0.15]
        monkeypatch.setattr("soco.discovery.time", clock)

        assert discover(interface_addr=IP_ADDR, timeout=0.15) is None

        sock = socket.socket.return_value
        assert select.select.call_args_list == [
            call([sock], [], [], 0.1),
            call([sock], [], [], pytest.approx(0.05)),
        ]
        sock.close.assert_called_once_with()
        config.SOCO_CLASS.assert_not_called()

    @pytest.mark.parametrize("allow_network_scan", [True, False])
    @pytest.mark.parametrize(
        "addresses, send_error",
        [
            (set(), None),  # No usable interfaces
            ({IP_ADDR}, OSError("Network is unreachable")),  # All sends fail
        ],
    )
    def test_discover_scan_fallback_without_multicast(
        self, monkeypatch, addresses, send_error, allow_network_scan
    ):
        """If multicast can't be attempted, scan the network only if allowed."""
        monkeypatch.setattr("socket.socket", Mock())
        socket.socket.return_value.sendto.side_effect = send_error
        monkeypatch.setattr("select.select", Mock())
        monkeypatch.setattr(
            "soco.discovery._find_ipv4_addresses", Mock(return_value=addresses)
        )
        scan = Mock(return_value={"zone"})
        monkeypatch.setattr("soco.discovery.scan_network", scan)

        zones = discover(
            allow_network_scan=allow_network_scan, networks_to_scan=[IP_ADDR]
        )

        if allow_network_scan:
            assert zones == {"zone"}
            scan.assert_called_once_with(
                include_invisible=False, networks_to_scan=[IP_ADDR]
            )
        else:
            assert zones is None
            scan.assert_not_called()
        # There is nothing to wait for
        select.select.assert_not_called()

    @pytest.mark.parametrize(
        "fixture, hidden",
        [
            ("stereo.xml", {"192.168.1.102"}),
            ("surrounds.xml", {"192.168.1.102", "192.168.1.103"}),
        ],
    )
    def test_discover_bonded_players(self, moco, fixture, hidden):
        """One SSDP reply is enough to discover the entire bonded room."""
        # Anonymized GetZoneGroupState excerpts from Sonos 86.8. The stereo
        # partner is a ZoneGroupMember, while surrounds are nested Satellites.
        path = Path(__file__).parent / "data" / "discovery" / fixture
        moco.zoneGroupTopology.GetZoneGroupState.return_value = {
            "ZoneGroupState": path.read_text(encoding="utf-8")
        }
        with patch("socket.socket") as socket_factory, patch("select.select") as ready:
            sock = socket_factory.return_value
            sock.recvfrom.return_value = (b"SERVER: Sonos/86.8", (IP_ADDR, 1900))
            ready.return_value = ([sock], [], [])
            visible = discover(interface_addr=IP_ADDR)
            zones = discover(interface_addr=IP_ADDR, include_invisible=True)

        assert visible == {moco}
        assert {zone.ip_address for zone in zones} == {IP_ADDR} | hidden


def test_by_name():
    """Test the by_name method"""
    devices = set()
    for name in ("fake", "non", "Kitchen"):
        mymock = Mock(player_name=name)
        devices.add(mymock)

    # The mock we want to find is the last one
    mock_to_be_found = mymock

    # Patch out discover and test
    with patch("soco.discovery.discover") as discover_:
        discover_.return_value = devices

        # Test not found
        device = by_name("Living Room")
        assert device is None
        discover_.assert_called_once_with(allow_network_scan=False)

        # Test found
        device = by_name("Kitchen")
        assert device is mock_to_be_found
        discover_.assert_has_calls(
            [call(allow_network_scan=False), call(allow_network_scan=False)]
        )


# Tests for scan_network()


def test__find_ipv4_networks(monkeypatch):
    _set_up_adapters(monkeypatch)
    # Check that we get the expected networks; test different min_netmask values
    assert ipaddress.ip_network("192.168.0.55/24", False) in _find_ipv4_networks(24)
    assert ipaddress.ip_network("192.168.1.1/24", False) in _find_ipv4_networks(24)
    assert ipaddress.ip_network("192.168.1.1/16", False) not in _find_ipv4_networks(24)
    assert ipaddress.ip_network("192.168.1.1/16", False) in _find_ipv4_networks(16)
    assert ipaddress.ip_network("192.168.1.1/16", False) in _find_ipv4_networks(0)
    assert ipaddress.ip_network("15.100.100.100/8", False) not in _find_ipv4_networks(8)
    assert ipaddress.ip_network("127.0.0.1/24", False) not in _find_ipv4_networks(24)
    assert ipaddress.ip_network("169.254.1.10/16", False) not in _find_ipv4_networks(16)


def test__find_ipv4_addresses(monkeypatch):
    _set_up_adapters(monkeypatch)
    assert _find_ipv4_addresses() == {"192.168.0.1", "192.168.1.1", "15.100.100.100"}


def test__check_ip_and_port(monkeypatch):
    _setup_sockets(monkeypatch)
    assert _check_ip_and_port("192.168.0.1", 1400, 0.1) is True
    assert _check_ip_and_port("192.168.0.1", 1401, 0.1) is False
    assert _check_ip_and_port("192.168.0.3", 1400, 0.1) is False


def test__is_sonos(monkeypatch):
    with patch("soco.config.SOCO_CLASS", new=_mock_soco_new):
        assert _is_sonos("192.168.0.1") is True
        assert _is_sonos("192.168.0.2") is True
        assert _is_sonos("192.168.0.3") is False


def test__sonos_scan_worker_thread(monkeypatch):
    _setup_sockets(monkeypatch)

    with patch("soco.config.SOCO_CLASS", new=_mock_soco_new):
        ip_set = {"192.168.0.1", "192.168.0.2", "192.168.0.3"}
        sonos_ip_addresses = []
        _sonos_scan_worker_thread(ip_set, 0.1, sonos_ip_addresses, False)
        assert len(sonos_ip_addresses) == 1
        assert (
            "192.168.0.1" in sonos_ip_addresses or "192.168.0.2" in sonos_ip_addresses
        )
        assert "192.168.0.3" not in sonos_ip_addresses

        ip_set = {"192.168.0.1", "192.168.0.2", "192.168.0.3"}
        sonos_ip_addresses = []
        _sonos_scan_worker_thread(ip_set, 0.1, sonos_ip_addresses, True)
        assert len(sonos_ip_addresses) == 2
        assert {"192.168.0.1", "192.168.0.2"} == set(sonos_ip_addresses)
        assert "192.168.0.3" not in sonos_ip_addresses


def test_scan_network(monkeypatch):
    _setup_sockets(monkeypatch)
    _set_up_adapters(monkeypatch)
    with patch("soco.config.SOCO_CLASS", new=_mock_soco_new):
        assert "192.168.0.1" in scan_network(include_invisible=False)
        assert "192.168.0.2" not in scan_network(include_invisible=False)
        assert "192.168.0.1" in scan_network(
            include_invisible=False, multi_household=True
        )
        assert "192.168.0.2" not in scan_network(
            include_invisible=False, multi_household=True
        )
        assert "192.168.0.1" in scan_network(
            include_invisible=True, multi_household=True
        )
        assert "192.168.0.2" in scan_network(include_invisible=True)
        assert "192.168.0.2" in scan_network(
            include_invisible=True, multi_household=True
        )
        # This one can take a few seconds to run; large address
        # space, and large number of threads
        assert "192.168.0.1" in scan_network(
            include_invisible=False,
            multi_household=True,
            max_threads=15000,
            min_netmask=16,
        )
        # Test specified networks
        assert "192.168.0.1" in scan_network(
            include_invisible=False, networks_to_scan=["192.168.0.1/24"]
        )
        assert "192.168.0.2" in scan_network(
            include_invisible=True, networks_to_scan=["192.168.0.1/24"]
        )
        assert "192.168.0.2" not in scan_network(
            include_invisible=False, networks_to_scan=["192.168.0.1/24"]
        )
        # Test specified individual IPv4 addresses
        assert scan_network(networks_to_scan=["192.168.0.1"]) == {"192.168.0.1"}
        assert scan_network(
            include_invisible=True, networks_to_scan=["192.168.0.1"]
        ) == {"192.168.0.1", "192.168.0.2"}
        assert scan_network(networks_to_scan=["192.168.0.3"]) is None
        assert "192.168.0.1" in scan_network(networks_to_scan=[])
        assert scan_network(networks_to_scan=["not_a_network", ""]) is None


def test_contactable():
    class UnreachableSoCo:
        ip_address = "192.168.0.2"

        @property
        def is_visible(self):
            raise OSError

    reachable = Mock(ip_address="192.168.0.1")
    unreachable = UnreachableSoCo()
    speakers = {reachable, unreachable}

    assert contactable(speakers) == {reachable}
    # The caller's set is left alone
    assert speakers == {reachable, unreachable}


# Helper functions for scan_network() tests


def _set_up_adapters(monkeypatch):
    """Helper function that creates a number of mock network adapters to be
    returned by ifaddr.get_adapters()."""

    private_24 = ifaddr.IP("192.168.0.1", 24, "private-24")
    private_16 = ifaddr.IP("192.168.1.1", 16, "private-16")
    public = ifaddr.IP("15.100.100.100", 8, "public")
    loopback = ifaddr.IP("127.0.0.1", 24, "loopback")
    link_local = ifaddr.IP("169.254.1.10", 16, "link_local")
    ips = [private_24, private_16, public, loopback, link_local]

    # Set up mock adapters
    adapters = OrderedDict()
    for index in range(len(ips)):
        ip = ips[index]
        adapters[ip.nice_name] = ifaddr._shared.Adapter(
            ip.nice_name, ip.nice_name, [ip], index=index + 1
        )

    # Patch the response from ifaddr.get_adapters()
    monkeypatch.setattr("ifaddr.get_adapters", Mock(return_value=adapters.values()))


def _mock_soco_new(ip_address):
    """Helper function that replaces the SoCo constructor. Returns Mock objects for
    Sonos devices at two specific IP addresses."""

    if ip_address in ["192.168.0.1", "192.168.0.2"]:
        return Mock(
            visible_zones=["192.168.0.1"], all_zones=["192.168.0.1", "192.168.0.2"]
        )
    else:
        raise ValueError


def _setup_sockets(monkeypatch):
    """Helper function to create fake socket connection responses corresponding to
    Sonos speakers on specific IP address / port combinations only."""

    def mock_socket_connect_ex_return(_, address_port):
        if address_port in [("192.168.0.1", 1400), ("192.168.0.2", 1400)]:
            return 0
        else:
            return 1

    monkeypatch.setattr("socket.socket.connect_ex", mock_socket_connect_ex_return)
