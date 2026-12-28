"""Tests for Twisted subscription callbacks."""

from unittest import mock

import pytest

from soco.events_base import SubscriptionBase
from soco.exceptions import SoCoException

defer = pytest.importorskip("twisted.internet.defer")
from soco.events_twisted import Subscription  # noqa: E402


@pytest.mark.parametrize("method", ["subscribe", "renew", "unsubscribe"])
def test_subscription_result(method):
    """The Deferred exposes the same subscription before and after completion."""
    sub = Subscription(mock.Mock())
    pending = defer.Deferred()
    with mock.patch.object(
        SubscriptionBase, method, autospec=True, return_value=pending
    ):
        result = getattr(sub, method)()

    assert result.subscription is sub
    callback = mock.Mock()
    result.addCallback(callback)
    callback.assert_not_called()
    pending.callback(None)
    callback.assert_called_once_with(sub)


@pytest.mark.parametrize("strict", [True, False])
def test_subscription_error(strict):
    """Only strict subscriptions pass failures to the errback."""
    sub = Subscription(
        mock.Mock(base_url="http://speaker", event_subscription_url="/event")
    )
    error = SoCoException("Subscription failed")
    with mock.patch.object(
        SubscriptionBase, "subscribe", autospec=True, return_value=defer.fail(error)
    ):
        result = sub.subscribe(strict=strict)

    callback, errback = mock.Mock(), mock.Mock()
    result.addCallbacks(callback, errback)
    if strict:
        callback.assert_not_called()
        assert errback.call_args[0][0].value is error
    else:
        errback.assert_not_called()
        callback.assert_called_once_with(sub)
