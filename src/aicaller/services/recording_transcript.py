from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from aicaller.ai.intent import CallIntent
from aicaller.domain.call import CallState
from aicaller.security.controls import (
    AtRestCipher,
    FailClosedCipher,
    OperatorSession,
)
from aicaller.security.policy import RetentionPolicy, SensitiveDataPolicy


class RecordingTranscriptError(ValueError):
    """Raised when recording, storage, or transcript inputs are invalid."""


class RecordExpiredError(RecordingTranscriptError):
    """Raised when attempting to read an artifact past its retention window."""


class ObjectStorageBackend(Protocol):
    """Provider-neutral interface for S3-compatible object storage."""

    def put(self, key: str, data: bytes) -> None: ...

    def get(self, key: str) -> bytes | None: ...

    def delete(self, key: str) -> bool: ...

    def exists(self, key: str) -> bool: ...


class InMemoryObjectStorage:
    """Ephemeral object storage implementation for unit/integration tests."""

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}

    def put(self, key: str, data: bytes) -> None:
        self._objects[key] = data

    def get(self, key: str) -> bytes | None:
        return self._objects.get(key)

    def delete(self, key: str) -> bool:
        return self._objects.pop(key, None) is not None

    def exists(self, key: str) -> bool:
        return key in self._objects


def _validate_storage_key(key: str) -> str:
    cleaned = key.strip()
    if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
        raise RecordingTranscriptError("invalid object storage key")
    return cleaned


class EncryptedObjectStorage:
    """Encrypts objects via AtRestCipher before writing to object storage."""

    def __init__(
        self,
        backend: ObjectStorageBackend | None = None,
        cipher: AtRestCipher | None = None,
    ) -> None:
        self.backend = backend or InMemoryObjectStorage()
        self.cipher = cipher or FailClosedCipher()

    def put_encrypted(self, key: str, plaintext: bytes) -> str:
        safe_key = _validate_storage_key(key)
        ciphertext = self.cipher.encrypt(plaintext)
        self.backend.put(safe_key, ciphertext)
        return safe_key

    def get_decrypted(self, key: str) -> bytes | None:
        safe_key = _validate_storage_key(key)
        ciphertext = self.backend.get(safe_key)
        if ciphertext is None:
            return None
        return self.cipher.decrypt(ciphertext)

    def delete(self, key: str) -> bool:
        safe_key = _validate_storage_key(key)
        return self.backend.delete(safe_key)

    def exists(self, key: str) -> bool:
        safe_key = _validate_storage_key(key)
        return self.backend.exists(safe_key)


@dataclass(frozen=True)
class RecordingRecord:
    recording_id: str
    call_id: str
    stream_sid: str
    storage_key: str
    byte_length: int
    sha256: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class TranscriptSegmentInput:
    speaker: str
    text: str
    sequence: int
    language: str | None = None


@dataclass(frozen=True)
class StoredTranscriptSegment:
    speaker: str
    text: str
    sequence: int
    redacted: bool
    language: str | None = None


@dataclass(frozen=True)
class StoredTranscript:
    transcript_id: str
    call_id: str
    segments: tuple[StoredTranscriptSegment, ...]
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class CallRecordMetadata:
    call_id: str
    caller_number: str | None
    direction: str
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: float | None
    final_state: CallState
    intent: CallIntent
    outcome: str
    recording_id: str | None = None
    transcript_id: str | None = None

    def __post_init__(self) -> None:
        if not self.call_id.strip():
            raise RecordingTranscriptError("call_id is required")
        if self.direction not in {"INBOUND", "OUTBOUND"}:
            raise RecordingTranscriptError("direction must be INBOUND or OUTBOUND")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise RecordingTranscriptError("duration_seconds must be non-negative")
        if not self.outcome.strip():
            raise RecordingTranscriptError("outcome is required")


class RecordingPipeline:
    """Consent-gated bounded recording buffer finalizing to encrypted storage."""

    def __init__(
        self,
        *,
        recording_id: str,
        call_id: str,
        stream_sid: str,
        storage: EncryptedObjectStorage,
        retention_policy: RetentionPolicy | None = None,
        consent_granted: bool = False,
        max_bytes: int = 20 * 1024 * 1024,
    ) -> None:
        if not recording_id.strip():
            raise RecordingTranscriptError("recording_id is required")
        if not call_id.strip():
            raise RecordingTranscriptError("call_id is required")
        if not stream_sid.strip():
            raise RecordingTranscriptError("stream_sid is required")
        if max_bytes < 1:
            raise RecordingTranscriptError("max_bytes must be positive")
        self.recording_id = recording_id
        self.call_id = call_id
        self.stream_sid = stream_sid
        self.storage = storage
        self.retention_policy = retention_policy or RetentionPolicy()
        self.consent_granted = consent_granted
        self.max_bytes = max_bytes
        self._chunks: list[bytes] = []
        self._byte_count = 0
        self._finalized = False

    def append_chunk(self, *, stream_sid: str, payload: bytes) -> None:
        if not self.consent_granted:
            raise RecordingTranscriptError("recording consent has not been granted")
        if self._finalized:
            raise RecordingTranscriptError("recording pipeline is already finalized")
        if stream_sid != self.stream_sid:
            raise RecordingTranscriptError("recording chunk stream_sid mismatch")
        if not payload:
            raise RecordingTranscriptError("recording chunk must not be empty")
        if self._byte_count + len(payload) > self.max_bytes:
            raise RecordingTranscriptError("recording exceeds max_bytes limit")
        self._chunks.append(payload)
        self._byte_count += len(payload)

    def finalize(self, *, now: datetime | None = None) -> RecordingRecord:
        if not self.consent_granted:
            raise RecordingTranscriptError("recording consent has not been granted")
        if self._finalized:
            raise RecordingTranscriptError("recording pipeline is already finalized")
        if not self._chunks:
            raise RecordingTranscriptError("cannot finalize empty recording")

        raw = b"".join(self._chunks)
        digest = hashlib.sha256(raw).hexdigest()
        storage_key = f"calls/{self.call_id}/recordings/{self.recording_id}.bin"
        self.storage.put_encrypted(storage_key, raw)

        created_at = now or datetime.now(UTC)
        expires_at = created_at + timedelta(days=self.retention_policy.audio_retention_days)
        self._chunks.clear()
        self._byte_count = 0
        self._finalized = True
        return RecordingRecord(
            recording_id=self.recording_id,
            call_id=self.call_id,
            stream_sid=self.stream_sid,
            storage_key=storage_key,
            byte_length=len(raw),
            sha256=digest,
            created_at=created_at,
            expires_at=expires_at,
        )

    @property
    def buffered_bytes(self) -> int:
        return self._byte_count


class RecordingTranscriptService:
    """Stores call artifacts with redaction, retention, and RBAC retrieval."""

    def __init__(
        self,
        *,
        storage: EncryptedObjectStorage | None = None,
        retention_policy: RetentionPolicy | None = None,
        sensitive_policy: SensitiveDataPolicy | None = None,
    ) -> None:
        self.storage = storage or EncryptedObjectStorage()
        self.retention_policy = retention_policy or RetentionPolicy()
        self.sensitive_policy = sensitive_policy or SensitiveDataPolicy()
        self._recordings: dict[str, RecordingRecord] = {}
        self._transcripts: dict[str, StoredTranscript] = {}
        self._metadata: dict[str, CallRecordMetadata] = {}

    def register_recording(self, record: RecordingRecord) -> RecordingRecord:
        self._recordings[record.recording_id] = record
        return record

    def save_transcript(
        self,
        *,
        transcript_id: str,
        call_id: str,
        segments: tuple[TranscriptSegmentInput, ...],
        redact_sensitive: bool = True,
        now: datetime | None = None,
    ) -> StoredTranscript:
        if not transcript_id.strip():
            raise RecordingTranscriptError("transcript_id is required")
        if not call_id.strip():
            raise RecordingTranscriptError("call_id is required")

        last_sequence = -1
        stored_segments: list[StoredTranscriptSegment] = []
        for segment in segments:
            if segment.sequence <= last_sequence:
                raise RecordingTranscriptError("transcript segment sequence must increase")
            if not segment.text.strip():
                raise RecordingTranscriptError("transcript segment text must not be empty")
            last_sequence = segment.sequence
            text = segment.text.strip()
            redacted = False
            if redact_sensitive:
                assessment = self.sensitive_policy.evaluate(text)
                if assessment.contains_sensitive_data:
                    text = assessment.redacted_text
                    redacted = True
            stored_segments.append(
                StoredTranscriptSegment(
                    speaker=segment.speaker,
                    text=text,
                    sequence=segment.sequence,
                    redacted=redacted,
                    language=segment.language,
                )
            )

        created_at = now or datetime.now(UTC)
        expires_at = created_at + timedelta(days=self.retention_policy.transcript_retention_days)
        stored = StoredTranscript(
            transcript_id=transcript_id,
            call_id=call_id,
            segments=tuple(stored_segments),
            created_at=created_at,
            expires_at=expires_at,
        )
        self._transcripts[transcript_id] = stored
        return stored

    def save_metadata(self, metadata: CallRecordMetadata) -> CallRecordMetadata:
        self._metadata[metadata.call_id] = metadata
        return metadata

    def get_recording_bytes(
        self,
        session: OperatorSession,
        recording_id: str,
        *,
        now: datetime | None = None,
    ) -> bytes:
        session.require("recordings:read")
        record = self._recordings.get(recording_id)
        if record is None:
            raise KeyError(recording_id)
        if self.retention_policy.is_expired("audio", record.created_at, now=now):
            raise RecordExpiredError("recording has exceeded retention window")
        plaintext = self.storage.get_decrypted(record.storage_key)
        if plaintext is None:
            raise KeyError(record.storage_key)
        return plaintext

    def get_transcript(
        self,
        session: OperatorSession,
        transcript_id: str,
        *,
        now: datetime | None = None,
    ) -> StoredTranscript:
        session.require("calls:read")
        transcript = self._transcripts.get(transcript_id)
        if transcript is None:
            raise KeyError(transcript_id)
        if self.retention_policy.is_expired("transcript", transcript.created_at, now=now):
            raise RecordExpiredError("transcript has exceeded retention window")
        return transcript

    def get_metadata(
        self,
        session: OperatorSession,
        call_id: str,
        *,
        now: datetime | None = None,
    ) -> CallRecordMetadata:
        session.require("calls:read")
        metadata = self._metadata.get(call_id)
        if metadata is None:
            raise KeyError(call_id)
        if self.retention_policy.is_expired("metadata", metadata.started_at, now=now):
            raise RecordExpiredError("call metadata has exceeded retention window")
        return metadata

    def purge_expired(
        self,
        session: OperatorSession,
        *,
        now: datetime | None = None,
    ) -> dict[str, int]:
        session.require("admin:retention")
        counts = {"recordings": 0, "transcripts": 0, "metadata": 0}
        for rid in list(self._recordings):
            record = self._recordings[rid]
            if self.retention_policy.is_expired("audio", record.created_at, now=now):
                self.storage.delete(record.storage_key)
                self._recordings.pop(rid, None)
                counts["recordings"] += 1
        for tid in list(self._transcripts):
            transcript = self._transcripts[tid]
            if self.retention_policy.is_expired("transcript", transcript.created_at, now=now):
                self._transcripts.pop(tid, None)
                counts["transcripts"] += 1
        for cid in list(self._metadata):
            metadata = self._metadata[cid]
            if self.retention_policy.is_expired("metadata", metadata.started_at, now=now):
                self._metadata.pop(cid, None)
                counts["metadata"] += 1
        return counts

    def delete_call_artifacts(
        self,
        session: OperatorSession,
        call_id: str,
    ) -> dict[str, int]:
        session.require("admin:retention")
        if not self.retention_policy.delete_on_request:
            raise RecordingTranscriptError("delete_on_request is disabled by retention policy")
        counts = {"recordings": 0, "transcripts": 0, "metadata": 0}
        for rid in [k for k, v in self._recordings.items() if v.call_id == call_id]:
            record = self._recordings.pop(rid)
            self.storage.delete(record.storage_key)
            counts["recordings"] += 1
        for tid in [k for k, v in self._transcripts.items() if v.call_id == call_id]:
            self._transcripts.pop(tid)
            counts["transcripts"] += 1
        if self._metadata.pop(call_id, None) is not None:
            counts["metadata"] = 1
        return counts
