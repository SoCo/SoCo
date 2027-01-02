"""ZoneGroupState set mutations and snapshots must be mutually exclusive."""

import asyncio
import queue
import threading
import types
from unittest import mock

import pytest

import soco.zonegroupstate as zgs_module
from soco.core import SoCo
from soco.zonegroupstate import ZoneGroupState

ZGS_PAYLOAD = """<ZoneGroups>
  <ZoneGroup Coordinator="RINCON_000XXX1400" ID="RINCON_000XXX1400:46">
    <ZoneGroupMember UUID="RINCON_000XXX1400"
        Location="http://192.168.1.101:1400/xml/device_description.xml"
        ZoneName="Living Room"/>
  </ZoneGroup>
</ZoneGroups>"""


def test_get_groups_blocks_while_payload_is_being_processed():
    """get_groups() must block while process_payload() is mutating the sets."""
    zgs = ZoneGroupState()
    zgs.poll = lambda soco: None  # Isolate the snapshot logic from polling

    update_started = threading.Event()
    release_writer = threading.Event()
    original_update = zgs.update_soco_instances

    def slow_update(tree):
        update_started.set()
        assert release_writer.wait(timeout=5)
        original_update(tree)

    zgs.update_soco_instances = slow_update

    writer = threading.Thread(
        target=zgs.process_payload,
        kwargs={"payload": ZGS_PAYLOAD, "source": "event", "source_ip": "192.168.1.1"},
    )
    writer.start()
    assert update_started.wait(timeout=5), "writer thread never started"

    # Writer is mid-mutation (holding the lock with the fix in place).
    reader_started = threading.Event()
    reader_finished = threading.Event()
    result = []

    def read_groups():
        reader_started.set()
        result.append(zgs.get_groups(None))
        reader_finished.set()

    reader = threading.Thread(target=read_groups)
    reader.start()
    try:
        assert reader_started.wait(timeout=5), "reader never started"
        # The reader is executing; it must not be able to finish.
        assert not reader_finished.wait(timeout=0.1), (
            "get_groups() returned while the ZGS was being mutated"
        )
    finally:
        release_writer.set()  # Don't leave the writer thread blocked on failure.
    writer.join(timeout=5)
    reader.join(timeout=5)
    assert not writer.is_alive(), "writer thread did not finish"
    assert not reader.is_alive(), "reader thread did not finish after release"
    assert result
    assert result[0] == zgs.groups


def test_bonded_satellite_is_no_longer_coordinator():
    member = (
        'UUID="{0}" Location="http://{1}:1400/xml/device_description.xml" '
        'ZoneName="{0}"'
    )
    bar = member.format("RINCON_BAR", "192.168.1.110")
    rear = member.format("RINCON_REAR", "192.168.1.111")
    group = '<ZoneGroup Coordinator="{0}" ID="{0}:1">{1}</ZoneGroup>'
    separate = group.format("RINCON_BAR", f"<ZoneGroupMember {bar}/>") + group.format(
        "RINCON_REAR", f"<ZoneGroupMember {rear}/>"
    )
    bonded = group.format(
        "RINCON_BAR",
        f"<ZoneGroupMember {bar}><Satellite {rear}/></ZoneGroupMember>",
    )
    zgs = ZoneGroupState()
    for groups in (separate, bonded):
        zgs.process_payload(
            payload=f"<ZoneGroups>{groups}</ZoneGroups>",
            source="event",
            source_ip="192.168.1.110",
        )

    satellite = SoCo("192.168.1.111")
    assert satellite._is_satellite
    assert not satellite._is_coordinator


def test_poll_discards_result_when_subscription_becomes_active():
    """A poll result fetched before a subscription became active is discarded.

    Once eventing is live, events own the topology state, so the stale poll
    result must not be applied.
    """
    zgs = ZoneGroupState()
    soco = mock.Mock()
    soco.ip_address = "192.168.1.100"
    soco._is_satellite = False
    soco.zoneGroupTopology.GetZoneGroupState.return_value = {
        "ZoneGroupState": "<ZoneGroups/>"
    }

    with mock.patch.object(
        type(zgs),
        "has_subscriptions",
        new_callable=mock.PropertyMock,
        side_effect=[False, True],  # pre-fetch: none; post-fetch: active
    ):
        with mock.patch.object(zgs, "process_payload") as process:
            zgs.poll(soco)

    soco.zoneGroupTopology.GetZoneGroupState.assert_called_once()
    process.assert_not_called()
    assert zgs.total_requests == 1  # The discarded poll is still counted.


def test_process_payload_is_atomic():
    """A second payload must not interleave with one being processed."""
    zgs = ZoneGroupState()
    first_started = threading.Event()
    release_first = threading.Event()
    original_normalize = zgs_module.normalize_zgs_xml

    def blocking_normalize(payload):
        if not first_started.is_set():
            first_started.set()
            assert release_first.wait(timeout=5)
        return original_normalize(payload)

    with mock.patch.object(
        zgs_module, "normalize_zgs_xml", side_effect=blocking_normalize
    ):
        writer = threading.Thread(
            target=zgs.process_payload,
            kwargs={"payload": ZGS_PAYLOAD, "source": "event", "source_ip": "1"},
        )
        writer.start()
        assert first_started.wait(timeout=5), "first payload never started parsing"

        # The first payload is mid-normalize (holding the lock with the fix).
        second_started = threading.Event()
        second_done = threading.Event()

        def run_second():
            second_started.set()
            zgs.process_payload(ZGS_PAYLOAD, "event", "2")
            second_done.set()

        second = threading.Thread(target=run_second)
        second.start()
        try:
            assert second_started.wait(timeout=5), "second payload never started"
            # It must be blocked on the lock until the first payload finishes.
            assert not second_done.wait(timeout=0.2)
        finally:
            release_first.set()  # Don't leave the writer blocked on failure.
        writer.join(timeout=5)
        second.join(timeout=5)
        assert not writer.is_alive(), "writer thread did not finish"
        assert not second.is_alive(), "second thread did not finish"
    assert zgs.processed_count == 1  # Same payload: applied once, second deduped.


@pytest.mark.parametrize(
    ("property_name", "getter"),
    [
        ("all_groups", "get_groups"),
        ("all_zones", "get_all_zones"),
        ("visible_zones", "get_visible_zones"),
    ],
)
def test_zone_properties_use_synchronized_getters(property_name, getter):
    """SoCo's zone properties must use the lock-protected getters."""
    soco = SoCo("192.168.1.200")
    zgs = mock.Mock()
    with mock.patch.object(
        SoCo, "zone_group_state", new_callable=mock.PropertyMock, return_value=zgs
    ):
        getattr(soco, property_name)
    getattr(zgs, getter).assert_called_once_with(soco)


def test_update_zgs_by_event_default_unsubscribes_on_timeout():
    """update_zgs_by_event_default() must unsubscribe if events.get() fails."""
    zgs = ZoneGroupState()
    sub = mock.Mock()
    sub.events.get.side_effect = queue.Empty
    speaker = mock.Mock()
    speaker.zoneGroupTopology.subscribe.return_value = sub

    with pytest.raises(queue.Empty):
        zgs.update_zgs_by_event_default(speaker)

    sub.unsubscribe.assert_called_once_with()


def test_twisted_poll_falls_back_to_threaded_subscription(monkeypatch):
    """A failed poll can get topology without waiting on the Twisted reactor."""
    twisted = types.SimpleNamespace(__name__="soco.events_twisted")
    monkeypatch.setattr(zgs_module.config, "EVENTS_MODULE", twisted)
    speaker = SoCo("192.168.1.101")
    speaker._household_id = "Sonos_test"
    service = speaker.zoneGroupTopology
    failure = zgs_module.SoCoUPnPException("Action Failed", "501", "")
    event = mock.Mock(variables={"zone_group_state": ZGS_PAYLOAD})

    with mock.patch.object(
        service, "GetZoneGroupState", side_effect=failure
    ), mock.patch("soco.events.Subscription") as subscription:
        sub = subscription.return_value.subscribe.return_value
        sub.events.get.side_effect = lambda timeout: service._update_cache_on_event(
            event
        )
        assert speaker.all_zones == {speaker}

    subscription.assert_called_once_with(service)
    sub.unsubscribe.assert_called_once_with()
    assert zgs_module.config.EVENTS_MODULE is twisted


def test_twisted_fallback_unsubscribes_on_timeout(monkeypatch):
    """A missing initial event must not leave a threaded listener running."""
    twisted = types.SimpleNamespace(__name__="soco.events_twisted")
    monkeypatch.setattr(zgs_module.config, "EVENTS_MODULE", twisted)
    with mock.patch("soco.events.Subscription") as subscription:
        sub = subscription.return_value.subscribe.return_value
        sub.events.get.side_effect = queue.Empty
        with pytest.raises(queue.Empty):
            ZoneGroupState().update_zgs_by_event(mock.Mock())
    sub.unsubscribe.assert_called_once_with()


def test_update_zgs_by_event_closes_loop_on_error():
    """update_zgs_by_event() closes the temporary loop and clears it on error."""
    zgs = ZoneGroupState()
    real_new_event_loop = asyncio.new_event_loop
    created_loops = []

    def tracking_new_event_loop():
        loop = real_new_event_loop()
        created_loops.append(loop)
        return loop

    fake_events_asyncio = types.SimpleNamespace(__name__="soco.events_asyncio")

    with mock.patch.object(
        zgs_module.config, "EVENTS_MODULE", fake_events_asyncio
    ), mock.patch.object(
        zgs_module.asyncio, "new_event_loop", side_effect=tracking_new_event_loop
    ), mock.patch.object(
        zgs_module.asyncio, "set_event_loop", wraps=asyncio.set_event_loop
    ) as set_loop, mock.patch.object(
        ZoneGroupState,
        "update_zgs_by_event_asyncio",
        side_effect=RuntimeError("boom"),
    ):
        with pytest.raises(RuntimeError, match="boom"):
            zgs.update_zgs_by_event(mock.Mock())

    assert len(created_loops) == 1
    assert created_loops[0].is_closed()
    assert set_loop.call_args_list[-1] == mock.call(None)


def test_update_zgs_by_event_asyncio_cleans_up_on_cancellation():
    """update_zgs_by_event_asyncio() unsubscribes and stops listener on cancel."""
    events_asyncio = pytest.importorskip("soco.events_asyncio")

    sub = mock.Mock()
    sub.unsubscribe = mock.AsyncMock()
    speaker = mock.Mock()
    speaker.zoneGroupTopology.subscribe = mock.AsyncMock(return_value=sub)

    fake_listener = mock.Mock()
    fake_listener.is_running = False
    fake_listener.async_stop = mock.AsyncMock()

    async def run():
        with mock.patch.object(
            events_asyncio, "event_listener", fake_listener
        ), mock.patch.object(
            zgs_module.asyncio,
            "sleep",
            new=mock.AsyncMock(side_effect=asyncio.CancelledError),
        ):
            await ZoneGroupState.update_zgs_by_event_asyncio(speaker)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())

    sub.unsubscribe.assert_awaited_once_with()
    fake_listener.async_stop.assert_awaited_once_with()


def test_update_zgs_by_event_asyncio_stops_listener_when_subscribe_fails():
    """If subscribe() fails after starting the listener, async_stop() still runs."""
    events_asyncio = pytest.importorskip("soco.events_asyncio")

    speaker = mock.Mock()
    speaker.zoneGroupTopology.subscribe = mock.AsyncMock(
        side_effect=RuntimeError("subscribe failed")
    )

    fake_listener = mock.Mock()
    fake_listener.is_running = False
    fake_listener.async_stop = mock.AsyncMock()

    async def run():
        with mock.patch.object(events_asyncio, "event_listener", fake_listener):
            await ZoneGroupState.update_zgs_by_event_asyncio(speaker)

    with pytest.raises(RuntimeError, match="subscribe failed"):
        asyncio.run(run())

    fake_listener.async_stop.assert_awaited_once_with()


def test_channel_cleared_when_unbonded():
    """A player's channel follows the channel maps, and is cleared without one."""
    zgs = ZoneGroupState()
    zone = SoCo("192.168.1.101")
    for attribute, expected in [
        ('ChannelMapSet="P:LF,RF;RINCON_000XXX1400:SW,SW"', "SW,SW"),
        ('ChannelMapSet="RINCON_000XXX14001:RF,RF"', None),
        ('HTSatChanMapSet="P:LF,RF;RINCON_000XXX1400:SW"', "SW"),
        ("", None),
    ]:
        payload = ZGS_PAYLOAD.replace('ZoneName="Living Room"', attribute)
        zgs.process_payload(payload=payload, source="event", source_ip="192.168.1.101")
        assert zone._channel == expected
