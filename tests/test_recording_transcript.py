from datetime import UTC, datetime, timedelta

import pytest

from aicaller.ai.intent import CallIntent
from aicaller.domain.call import CallState
from aicaller.security.controls import (
    AuthorizationError,
    EncryptionNotConfiguredError,
    OperatorSession,
    Role,
)
from aicaller.security.policy import RetentionPolicy
from aicaller.services.recording_transcript import (
    CallRecordMetadata,
    EncryptedObjectStorage,
    InMemoryObjectStorage,
    RecordExpiredError,
    RecordingPipeline,
    RecordingTranscriptError,
    RecordingTranscriptService,
    TranscriptSegmentInput,
)


class FakeEnvelopeCipher:
    """Test-only stub proving plaintext never reaches object storage."""

    def encrypt(self, plaintext: bytes) -> bytes:
        return b"ENC:" + plaintext[::-1]

    def decrypt(self, ciphertext: bytes) -> bytes:
        assert ciphertext.startswith(b"ENC:")
        return ciphertext[4:][::-1]


def _session(role: Role) -> OperatorSession:
    now = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    return OperatorSession(
        subject="user-1",
        role=role,
        device_id="dev-1",
        issued_at=now,
        expires_at=now + timedelta(minutes=15),
        token_id="tok-1",
    )


def test_encrypted_storage_fails_closed_without_cipher_and_blocks_traversal() -> None:
    storage = EncryptedObjectStorage()
    with pytest.raises(EncryptionNotConfiguredError):
        storage.put_encrypted("calls/c1/rec.bin", b"pcm-bytes")

    safe_storage = EncryptedObjectStorage(cipher=FakeEnvelopeCipher())
    with pytest.raises(RecordingTranscriptError, match="invalid object storage key"):
        safe_storage.put_encrypted("../escape.bin", b"pcm-bytes")
    with pytest.raises(RecordingTranscriptError, match="invalid object storage key"):
        safe_storage.put_encrypted("/abs/path.bin", b"pcm-bytes")


def test_recording_pipeline_requires_consent_bounds_size_and_clears_buffer() -> None:
    backend = InMemoryObjectStorage()
    storage = EncryptedObjectStorage(backend=backend, cipher=FakeEnvelopeCipher())
    no_consent = RecordingPipeline(
        recording_id="rec-1",
        call_id="call-1",
        stream_sid="stream-1",
        storage=storage,
        consent_granted=False,
    )
    with pytest.raises(RecordingTranscriptError, match="consent"):
        no_consent.append_chunk(stream_sid="stream-1", payload=b"abc")

    pipeline = RecordingPipeline(
        recording_id="rec-1",
        call_id="call-1",
        stream_sid="stream-1",
        storage=storage,
        consent_granted=True,
        max_bytes=6,
    )
    pipeline.append_chunk(stream_sid="stream-1", payload=b"abc")
    with pytest.raises(RecordingTranscriptError, match="stream_sid"):
        pipeline.append_chunk(stream_sid="stream-other", payload=b"d")
    with pytest.raises(RecordingTranscriptError, match="max_bytes"):
        pipeline.append_chunk(stream_sid="stream-1", payload=b"defg")
    pipeline.append_chunk(stream_sid="stream-1", payload=b"def")

    t0 = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    record = pipeline.finalize(now=t0)
    assert record.byte_length == 6
    assert pipeline.buffered_bytes == 0
    raw_stored = backend.get(record.storage_key)
    assert raw_stored is not None
    assert raw_stored != b"abcdef"
    assert storage.get_decrypted(record.storage_key) == b"abcdef"

    with pytest.raises(RecordingTranscriptError, match="already finalized"):
        pipeline.finalize(now=t0)


def test_transcript_redaction_metadata_retention_and_rbac_retrieval() -> None:
    t0 = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    storage = EncryptedObjectStorage(cipher=FakeEnvelopeCipher())
    retention = RetentionPolicy(
        audio_retention_days=7,
        transcript_retention_days=14,
        metadata_retention_days=30,
    )
    service = RecordingTranscriptService(storage=storage, retention_policy=retention)

    pipeline = RecordingPipeline(
        recording_id="rec-1",
        call_id="call-1",
        stream_sid="stream-1",
        storage=storage,
        retention_policy=retention,
        consent_granted=True,
    )
    pipeline.append_chunk(stream_sid="stream-1", payload=b"audio-1234")
    record = pipeline.finalize(now=t0)
    service.register_recording(record)

    transcript = service.save_transcript(
        transcript_id="tr-1",
        call_id="call-1",
        segments=(
            TranscriptSegmentInput("caller", "My OTP is 482910", sequence=1, language="en"),
            TranscriptSegmentInput("assistant", "I will not store OTPs.", sequence=2, language="en"),
        ),
        now=t0,
    )
    assert transcript.segments[0].redacted is True
    assert "482910" not in transcript.segments[0].text
    assert transcript.segments[1].redacted is False

    meta = CallRecordMetadata(
        call_id="call-1",
        caller_number="+919876543210",
        direction="INBOUND",
        started_at=t0,
        ended_at=t0 + timedelta(seconds=90),
        duration_seconds=90.0,
        final_state=CallState.CALL_ENDED,
        intent=CallIntent.ROUTINE,
        outcome="AI_HANDLED",
        recording_id="rec-1",
        transcript_id="tr-1",
    )
    service.save_metadata(meta)

    viewer = _session(Role.VIEWER)
    operator = _session(Role.OPERATOR)
    admin = _session(Role.ADMIN)

    # RBAC: only ADMIN can read decrypted recording bytes.
    with pytest.raises(AuthorizationError):
        service.get_recording_bytes(viewer, "rec-1", now=t0 + timedelta(days=1))
    with pytest.raises(AuthorizationError):
        service.get_recording_bytes(operator, "rec-1", now=t0 + timedelta(days=1))
    assert service.get_recording_bytes(admin, "rec-1", now=t0 + timedelta(days=1)) == b"audio-1234"

    # Transcript and metadata readable with calls:read.
    assert service.get_transcript(viewer, "tr-1", now=t0 + timedelta(days=1)).call_id == "call-1"
    assert service.get_metadata(viewer, "call-1", now=t0 + timedelta(days=1)).duration_seconds == 90.0

    # Retention enforcement on reads.
    with pytest.raises(RecordExpiredError):
        service.get_recording_bytes(admin, "rec-1", now=t0 + timedelta(days=8))
    with pytest.raises(RecordExpiredError):
        service.get_transcript(viewer, "tr-1", now=t0 + timedelta(days=15))
    with pytest.raises(RecordExpiredError):
        service.get_metadata(viewer, "call-1", now=t0 + timedelta(days=31))

    # Purge requires admin:retention.
    with pytest.raises(AuthorizationError):
        service.purge_expired(operator, now=t0 + timedelta(days=8))
    purged = service.purge_expired(admin, now=t0 + timedelta(days=8))
    assert purged == {"recordings": 1, "transcripts": 0, "metadata": 0}
    assert not storage.exists(record.storage_key)

    # Right-to-be-forgotten deletion cleans remaining artifacts.
    deleted = service.delete_call_artifacts(admin, "call-1")
    assert deleted == {"recordings": 0, "transcripts": 1, "metadata": 1}


def test_transcript_rejects_out_of_order_segments() -> None:
    service = RecordingTranscriptService(
        storage=EncryptedObjectStorage(cipher=FakeEnvelopeCipher())
    )
    with pytest.raises(RecordingTranscriptError, match="sequence must increase"):
        service.save_transcript(
            transcript_id="tr-bad",
            call_id="call-1",
            segments=(
                TranscriptSegmentInput("caller", "First", sequence=2),
                TranscriptSegmentInput("caller", "Second", sequence=2),
            ),
        )
