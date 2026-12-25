from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


class SecurityError(ValueError):
    """Base error for security/transport validation failures."""


class AuthenticationError(SecurityError):
    """Raised when a session token is missing, invalid, expired, or revoked."""


class AuthorizationError(SecurityError):
    """Raised when an authenticated operator lacks the required permission."""


class EncryptionNotConfiguredError(RuntimeError):
    """Raised until an approved KMS/envelope encryption adapter is configured."""


class Role(StrEnum):
    VIEWER = "VIEWER"
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"


_ROLE_PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.VIEWER: frozenset({"calls:read"}),
    Role.OPERATOR: frozenset({"calls:read", "calls:control", "calls:end", "coach:use"}),
    Role.ADMIN: frozenset(
        {
            "calls:read",
            "calls:control",
            "calls:end",
            "coach:use",
            "recordings:read",
            "admin:retention",
        }
    ),
}


def has_permission(role: Role, permission: str) -> bool:
    return permission in _ROLE_PERMISSIONS.get(role, frozenset())


def require_https_url(url: str, *, allow_localhost: bool = False) -> str:
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return url.strip()
    if allow_localhost and parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}:
        return url.strip()
    raise SecurityError("HTTPS URL is required")


def require_wss_url(url: str, *, allow_localhost: bool = False) -> str:
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "wss" and host:
        return url.strip()
    if allow_localhost and parsed.scheme == "ws" and host in {"localhost", "127.0.0.1"}:
        return url.strip()
    raise SecurityError("WSS URL is required")


class SecretBox:
    """Wrap a secret so repr/str never leak its raw value."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise SecurityError("secret value must not be empty")
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "SecretBox(<REDACTED>)"

    def __str__(self) -> str:
        return "<REDACTED>"


_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s,;\"']+"),
    re.compile(r"(?i)(bearer\s+)[^\s,;\"']+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)([?&](?:token|sig|signature|key|api_key|secret)=)[^&\s]+"),
)


def redact_secrets(text: str, *, extra_secrets: Iterable[str] = ()) -> str:
    sanitized = text
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            sanitized = sanitized.replace(secret, "[REDACTED]")
    sanitized = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", sanitized)
    sanitized = _SECRET_PATTERNS[1].sub(r"\1[REDACTED]", sanitized)
    sanitized = _SECRET_PATTERNS[2].sub("[REDACTED]", sanitized)
    sanitized = _SECRET_PATTERNS[3].sub(r"\1[REDACTED]", sanitized)
    return sanitized


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


@dataclass(frozen=True)
class OperatorSession:
    subject: str
    role: Role
    device_id: str
    issued_at: datetime
    expires_at: datetime
    token_id: str

    def require(self, permission: str) -> None:
        if not has_permission(self.role, permission):
            raise AuthorizationError(
                f"role {self.role.value} lacks permission {permission}"
            )


class SessionTokenService:
    """Short-lived HMAC-SHA256 session tokens with revocation & device controls."""

    def __init__(
        self,
        signing_secret: str,
        *,
        default_ttl_seconds: float = 900.0,
        max_ttl_seconds: float = 3600.0,
    ) -> None:
        if not signing_secret or len(signing_secret.strip()) < 16:
            raise SecurityError("signing_secret must be at least 16 characters")
        if default_ttl_seconds <= 0 or max_ttl_seconds < default_ttl_seconds:
            raise SecurityError("invalid session token TTL configuration")
        self._secret = signing_secret.encode("utf-8")
        self.default_ttl_seconds = default_ttl_seconds
        self.max_ttl_seconds = max_ttl_seconds
        self._revoked_tokens: set[str] = set()
        self._revoked_devices: set[str] = set()

    def _sign(self, payload_b64: str) -> str:
        digest = hmac.new(
            self._secret,
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return _b64url_encode(digest)

    def issue(
        self,
        *,
        subject: str,
        role: Role,
        device_id: str,
        ttl_seconds: float | None = None,
        now: datetime | None = None,
    ) -> tuple[str, OperatorSession]:
        if not subject.strip():
            raise SecurityError("subject is required")
        if not device_id.strip():
            raise SecurityError("device_id is required")
        if device_id in self._revoked_devices:
            raise AuthenticationError("device is revoked")

        ttl = self.default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if ttl <= 0 or ttl > self.max_ttl_seconds:
            raise SecurityError("requested TTL exceeds configured maximum")

        issued_at = now or datetime.now(UTC)
        expires_at = issued_at + timedelta(seconds=ttl)
        token_id = secrets.token_hex(12)
        claims = {
            "sub": subject.strip(),
            "role": role.value,
            "dev": device_id.strip(),
            "iat": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": token_id,
        }
        payload_b64 = _b64url_encode(
            json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        token = f"{payload_b64}.{self._sign(payload_b64)}"
        return token, OperatorSession(
            subject=claims["sub"],
            role=role,
            device_id=claims["dev"],
            issued_at=datetime.fromtimestamp(claims["iat"], tz=UTC),
            expires_at=datetime.fromtimestamp(claims["exp"], tz=UTC),
            token_id=token_id,
        )

    def verify(self, token: str, *, now: datetime | None = None) -> OperatorSession:
        if not token or token.count(".") != 1:
            raise AuthenticationError("malformed session token")
        payload_b64, supplied_sig = token.split(".", 1)
        expected_sig = self._sign(payload_b64)
        if not hmac.compare_digest(supplied_sig, expected_sig):
            raise AuthenticationError("invalid session token signature")
        try:
            claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise AuthenticationError("invalid session token payload") from exc
        if not isinstance(claims, dict):
            raise AuthenticationError("session token payload must be an object")

        try:
            role = Role(claims["role"])
            token_id = str(claims["jti"])
            device_id = str(claims["dev"])
            subject = str(claims["sub"])
            iat = int(claims["iat"])
            exp = int(claims["exp"])
        except (KeyError, ValueError, TypeError) as exc:
            raise AuthenticationError("incomplete session token claims") from exc

        if token_id in self._revoked_tokens:
            raise AuthenticationError("session token has been revoked")
        if device_id in self._revoked_devices:
            raise AuthenticationError("device session has been revoked")

        current_ts = int((now or datetime.now(UTC)).timestamp())
        if current_ts >= exp:
            raise AuthenticationError("session token expired")

        return OperatorSession(
            subject=subject,
            role=role,
            device_id=device_id,
            issued_at=datetime.fromtimestamp(iat, tz=UTC),
            expires_at=datetime.fromtimestamp(exp, tz=UTC),
            token_id=token_id,
        )

    def revoke_token(self, token_id: str) -> None:
        self._revoked_tokens.add(token_id)

    def revoke_device(self, device_id: str) -> None:
        self._revoked_devices.add(device_id)


class AtRestCipher(Protocol):
    """Boundary for approved KMS/envelope encryption at rest."""

    def encrypt(self, plaintext: bytes) -> bytes: ...

    def decrypt(self, ciphertext: bytes) -> bytes: ...


class FailClosedCipher:
    """Default encryption boundary refusing plaintext fallback."""

    def encrypt(self, plaintext: bytes) -> bytes:
        raise EncryptionNotConfiguredError(
            "encryption at rest requires a configured KMS/envelope cipher"
        )

    def decrypt(self, ciphertext: bytes) -> bytes:
        raise EncryptionNotConfiguredError(
            "decryption at rest requires a configured KMS/envelope cipher"
        )


class SignedAudioURLService:
    """Issues and verifies short-lived HMAC-signed HTTPS URLs for recordings."""

    def __init__(
        self,
        signing_secret: str,
        *,
        max_ttl_seconds: int = 300,
    ) -> None:
        if not signing_secret or len(signing_secret.strip()) < 16:
            raise SecurityError("signing_secret must be at least 16 characters")
        if max_ttl_seconds < 1:
            raise SecurityError("max_ttl_seconds must be positive")
        self._secret = signing_secret.encode("utf-8")
        self.max_ttl_seconds = max_ttl_seconds

    def _signature(self, base_path: str, recording_id: str, exp: int) -> str:
        message = f"{base_path}|{recording_id}|{exp}".encode()
        return _b64url_encode(
            hmac.new(self._secret, message, hashlib.sha256).digest()
        )

    def sign(
        self,
        base_url: str,
        *,
        recording_id: str,
        ttl_seconds: int = 300,
        now: datetime | None = None,
    ) -> str:
        safe_base = require_https_url(base_url)
        if not recording_id.strip():
            raise SecurityError("recording_id is required")
        if ttl_seconds < 1 or ttl_seconds > self.max_ttl_seconds:
            raise SecurityError("ttl_seconds exceeds configured limit")

        parsed = urlsplit(safe_base)
        exp = int(((now or datetime.now(UTC)) + timedelta(seconds=ttl_seconds)).timestamp())
        sig = self._signature(parsed.path, recording_id, exp)
        query = urlencode({"rid": recording_id, "exp": exp, "sig": sig})
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))

    def verify(
        self,
        signed_url: str,
        *,
        expected_recording_id: str,
        now: datetime | None = None,
    ) -> bool:
        try:
            safe_url = require_https_url(signed_url)
        except SecurityError:
            return False
        parsed = urlsplit(safe_url)
        params = dict(parse_qsl(parsed.query))
        rid = params.get("rid")
        exp_raw = params.get("exp")
        sig = params.get("sig")
        if not rid or not exp_raw or not sig:
            return False
        if rid != expected_recording_id:
            return False
        try:
            exp = int(exp_raw)
        except ValueError:
            return False
        if int((now or datetime.now(UTC)).timestamp()) >= exp:
            return False
        expected_sig = self._signature(parsed.path, rid, exp)
        return hmac.compare_digest(sig, expected_sig)
