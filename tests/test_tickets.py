from concurrent.futures import ThreadPoolExecutor

import pytest

from app.tickets import DuplicateTicket, TicketStore


def test_confirmation():
    store = TicketStore()
    draft = store.preview_ticket("VPN disconnects", "me")
    assert len(store) == 0
    with ThreadPoolExecutor(5) as pool:
        first, second, *_ = pool.map(
            lambda _: store.create_ticket(draft.token, "me"), range(8)
        )
    assert first.id == second.id and len(store) == 1


def test_concurrent_distinct_drafts_require_review_of_new_match():
    store = TicketStore()
    drafts = [
        store.preview_ticket("Wi-Fi drops after startup", "first"),
        store.preview_ticket("WiFi keeps disconnecting", "second"),
    ]
    assert all(draft.duplicate_of is None for draft in drafts)

    def confirm(pair):
        draft, sid = pair
        try:
            return store.create_ticket(draft.token, sid)
        except DuplicateTicket:
            return None

    pairs = list(zip(drafts, ["first", "second"], strict=True))
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(confirm, pairs))
    assert results.count(None) == 1 and len(store) == 1
    draft, sid = pairs[results.index(None)]
    assert draft.duplicate_of == store.recent()[0]
    store.cancel(draft.token, sid)
    assert len(store) == 1


def test_distinct_issues_on_one_device_are_not_duplicates():
    store = TicketStore()
    first = store.preview_ticket("Laptop freezes during login", "me")
    store.create_ticket(first.token, "me")
    assert store.preview_ticket("Laptop won't boot", "me").duplicate_of is None


def test_failure_and_expiry(monkeypatch):
    store = TicketStore()
    draft = store.preview_ticket("VPN disconnects", "me")
    with pytest.raises(ValueError):
        store.create_ticket(draft.token, "other")
    with monkeypatch.context() as m:
        m.setattr(store, "_write", lambda d: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            store.create_ticket(draft.token, "me")
    assert len(store) == 0
    draft.expires_at = draft.expires_at.replace(year=2020)
    with pytest.raises(ValueError):
        store.create_ticket(draft.token, "me")
