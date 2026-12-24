from datetime import UTC, datetime, timedelta

import pytest

from aicaller.ai.intent import CallIntent
from aicaller.services.identity_memory import (
    CallerHistoryStore,
    CallerIdentityResolver,
    CallerIdentityStatus,
    CallerInteractionMetadata,
    ContactRecord,
    IdentityMemoryError,
    IdentityPrivacyError,
    LocalContactBook,
    ShortTermMemoryStore,
    normalize_phone_number,
)


def test_normalize_phone_number_handles_india_and_e164() -> None:
    assert normalize_phone_number("98765 43210") == "+919876543210"
    assert normalize_phone_number("+91 (98765)-43210") == "+919876543210"
    assert normalize_phone_number("0014155552671") == "+14155552671"
    with pytest.raises(IdentityMemoryError):
        normalize_phone_number("abc")
    with pytest.raises(IdentityMemoryError):
        normalize_phone_number("   ")


def test_local_contact_privacy_boundary_blocks_unapproved_export() -> None:
    book = LocalContactBook()
    private_contact = ContactRecord(
        contact_id="c-1",
        display_name="Priya Sharma",
        phone_number="9876543210",
        tags=("family",),
        is_vip=True,
        allow_external_export=False,
    )
    book.upsert(private_contact)

    redacted = book.export_external("+91 98765 43210")
    assert redacted == {
        "known": True,
        "caller_status": "KNOWN",
        "is_vip": True,
    }
    assert "Priya Sharma" not in str(redacted)

    with pytest.raises(IdentityPrivacyError, match="local-only"):
        book.export_external("+919876543210", strict=True)

    approved = ContactRecord(
        contact_id="c-2",
        display_name="Clinic Desk",
        phone_number="+919999988888",
        tags=("doctor",),
        allow_external_export=True,
    )
    book.upsert(approved)
    exported = book.export_external("9999988888", strict=True)
    assert exported["display_name"] == "Clinic Desk"
    assert exported["tags"] == ["doctor"]
    assert book.delete("9999988888") is True
    assert book.lookup("+919999988888") is None


def test_caller_identity_resolver_classifies_known_unknown_and_anonymous() -> None:
    t0 = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    book = LocalContactBook()
    book.upsert(
        ContactRecord(
            contact_id="c-vip",
            display_name="Dr. Mehta",
            phone_number="+919811122233",
            is_vip=True,
        )
    )
    history = CallerHistoryStore(max_per_caller=5, retention_days=30)
    history.record(
        CallerInteractionMetadata(
            call_id="call-old",
            phone_number="9811122233",
            intent=CallIntent.ROUTINE,
            outcome="AI_HANDLED",
            timestamp=t0 - timedelta(days=2),
            duration_seconds=42.5,
        )
    )
    history.record(
        CallerInteractionMetadata(
            call_id="call-last",
            phone_number="+919811122233",
            intent=CallIntent.URGENT,
            outcome="HUMAN_TAKEOVER",
            timestamp=t0 - timedelta(hours=3),
            duration_seconds=120.0,
            summary="Follow-up appointment urgent",
        )
    )
    resolver = CallerIdentityResolver(contacts=book, history=history)

    known = resolver.resolve("98111 22233", now=t0)
    assert known.status is CallerIdentityStatus.KNOWN
    assert known.display_name == "Dr. Mehta"
    assert known.is_vip
    assert known.previous_intent is CallIntent.URGENT
    assert known.last_interaction is not None
    assert known.last_interaction.call_id == "call-last"
    assert known.interaction_count == 2

    unknown = resolver.resolve("+919000000000", now=t0)
    assert unknown.status is CallerIdentityStatus.UNKNOWN
    assert unknown.display_name is None
    assert unknown.previous_intent is None

    anon = resolver.resolve(None, now=t0)
    assert anon.status is CallerIdentityStatus.ANONYMOUS
    assert anon.normalized_number is None

    malformed = resolver.resolve("not-a-number", now=t0)
    assert malformed.status is CallerIdentityStatus.UNKNOWN
    assert malformed.normalized_number is None


def test_history_store_prunes_retention_and_supports_deletion() -> None:
    t0 = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    store = CallerHistoryStore(max_per_caller=2, retention_days=7)
    store.record(
        CallerInteractionMetadata(
            call_id="expired",
            phone_number="9876543210",
            intent=CallIntent.SPAM,
            outcome="BLOCKED",
            timestamp=t0 - timedelta(days=10),
        )
    )
    store.record(
        CallerInteractionMetadata(
            call_id="recent-1",
            phone_number="9876543210",
            intent=CallIntent.IMPORTANT,
            outcome="AI_HANDLED",
            timestamp=t0 - timedelta(days=2),
        )
    )
    store.record(
        CallerInteractionMetadata(
            call_id="recent-2",
            phone_number="9876543210",
            intent=CallIntent.HUMAN_REQUEST,
            outcome="HUMAN_TAKEOVER",
            timestamp=t0 - timedelta(hours=1),
        )
    )

    entries = store.history("+919876543210", now=t0)
    assert [e.call_id for e in entries] == ["recent-2", "recent-1"]
    assert store.previous_intent("+919876543210", now=t0) is CallIntent.HUMAN_REQUEST
    assert store.delete_caller("9876543210") == 2
    assert store.history("+919876543210", now=t0) == ()


def test_short_term_memory_bounds_ttl_expiry_and_clear() -> None:
    t0 = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    memory = ShortTermMemoryStore(ttl_seconds=60.0, max_entries_per_call=2)

    memory.put("call-1", "topic", "delivery", now=t0)
    memory.put("call-1", "order_id", "ORD-77", now=t0 + timedelta(seconds=10))
    assert memory.get_value("call-1", "topic", now=t0 + timedelta(seconds=20)) == "delivery"

    # Inserting a third key enforces max_entries_per_call.
    memory.put("call-1", "slot", "5pm", now=t0 + timedelta(seconds=25))
    assert memory.get_value("call-1", "topic", now=t0 + timedelta(seconds=30)) is None
    assert memory.get_value("call-1", "order_id", now=t0 + timedelta(seconds=30)) == "ORD-77"
    assert memory.get_value("call-1", "slot", now=t0 + timedelta(seconds=30)) == "5pm"

    # At t0 + 75s, order_id (expires t0+70) is expired; slot (expires t0+85) remains.
    assert memory.get_value("call-1", "order_id", now=t0 + timedelta(seconds=75)) is None
    assert memory.get_value("call-1", "slot", now=t0 + timedelta(seconds=75)) == "5pm"

    # Purge after everything expires removes remaining entry.
    assert memory.purge_expired(now=t0 + timedelta(seconds=90)) == 1
    assert memory.get_all("call-1", now=t0 + timedelta(seconds=90)) == ()

    memory.put("call-2", "lang", "hi", now=t0)
    assert memory.clear_call("call-2") == 1
    assert memory.get_all("call-2", now=t0) == ()


def test_identity_memory_validation_guards() -> None:
    with pytest.raises(IdentityMemoryError):
        ShortTermMemoryStore(ttl_seconds=0)
    with pytest.raises(IdentityMemoryError):
        ShortTermMemoryStore(max_entries_per_call=0)
    with pytest.raises(IdentityMemoryError):
        CallerHistoryStore(retention_days=0)
    with pytest.raises(IdentityMemoryError):
        CallerInteractionMetadata(
            call_id="c1",
            phone_number="9876543210",
            intent=CallIntent.ROUTINE,
            outcome="AI_HANDLED",
            timestamp=datetime.now(UTC),
            duration_seconds=-1,
        )
