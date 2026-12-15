"""Verify Agent Substrate actor JWTs and derive llm-d session identities.

The verifier follows Agent Substrate's actor JWT contract.  It deliberately
does not accept worker-for-actor tokens and never treats a caller-provided
session header as an authenticated actor identity.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature


class ActorJWTError(ValueError):
    """The supplied token did not authenticate an Agent Substrate actor."""


BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


def _decode_segment(value: str) -> bytes:
    if not value or BASE64URL_PATTERN.fullmatch(value) is None:
        raise ActorJWTError("malformed JWT segment")
    try:
        return base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
        )
    except Exception as error:
        raise ActorJWTError("malformed JWT base64url") from error


def _json_segment(value: str, label: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise ActorJWTError(f"duplicate key in JWT {label}")
            result[key] = item
        return result

    try:
        decoded = json.loads(_decode_segment(value), object_pairs_hook=unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ActorJWTError(f"malformed JWT {label}") from error
    if not isinstance(decoded, dict):
        raise ActorJWTError(f"JWT {label} must be an object")
    return decoded


def _required_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ActorJWTError(f"{label} must be a non-empty string")
    return value


def _numeric_date(value: Any, label: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ActorJWTError(f"{label} must be a NumericDate")
    return float(value)


@dataclass(frozen=True)
class AuthenticatedActor:
    issuer: str
    atespace: str
    actor_name: str
    actor_uid: str
    subject: str
    token_id: str

    @property
    def tenant_root(self) -> str:
        return _digest_identity("tenant", self.issuer, self.atespace)

    @property
    def actor_root(self) -> str:
        return _digest_identity(
            "actor", self.issuer, self.atespace, self.actor_uid
        )

    def session_key(self, conversation_session_id: str) -> str:
        """Bind an untrusted conversation leaf to this authenticated actor."""
        if not isinstance(conversation_session_id, str):
            raise ActorJWTError("conversation session ID must be a string")
        encoded = conversation_session_id.encode("utf-8")
        if (
            not encoded
            or len(encoded) > 512
            or any(byte < 0x20 or byte == 0x7F for byte in encoded)
        ):
            raise ActorJWTError("invalid conversation session ID")
        leaf = _digest_identity("conversation", conversation_session_id)
        return f"{self.actor_root}.{leaf}"


def _digest_identity(kind: str, *parts: str) -> str:
    framed = bytearray(f"topology2/{kind}/v1".encode())
    for part in parts:
        encoded = part.encode("utf-8")
        framed.extend(len(encoded).to_bytes(4, "big"))
        framed.extend(encoded)
    digest = base64.urlsafe_b64encode(hashlib.sha256(framed).digest()).rstrip(b"=")
    return f"{kind[:1]}1_{digest.decode()}"


JWKFetcher = Callable[[bool], dict[str, Any]]


class ActorJWTVerifier:
    """Fail-closed verifier with an injectable OIDC/JWKS cache boundary.

    ``fetch_jwks(force_refresh)`` owns TLS, OIDC discovery, caching, and
    unknown-kid refresh rate limiting.  Keeping that boundary outside this
    class lets an ingress reuse its existing OIDC implementation instead of
    introducing a second network trust stack.
    """

    def __init__(
        self,
        trusted_issuer: str,
        expected_audience: str,
        fetch_jwks: JWKFetcher,
        *,
        clock: Callable[[], float] = time.time,
        clock_skew_seconds: float = 30,
    ) -> None:
        if not trusted_issuer.startswith("https://"):
            raise ValueError("trusted issuer must use HTTPS")
        if not expected_audience:
            raise ValueError("expected audience is required")
        if clock_skew_seconds < 0:
            raise ValueError("clock skew cannot be negative")
        self._issuer = trusted_issuer
        self._audience = expected_audience
        self._fetch_jwks = fetch_jwks
        self._clock = clock
        self._skew = clock_skew_seconds

    def verify(
        self,
        token: str,
        *,
        client_certificate_sha256: bytes | None = None,
    ) -> AuthenticatedActor:
        if not isinstance(token, str) or len(token) > 16_384:
            raise ActorJWTError("invalid JWT size")
        segments = token.split(".")
        if len(segments) != 3:
            raise ActorJWTError("JWT must contain three segments")
        header = _json_segment(segments[0], "header")
        claims = _json_segment(segments[1], "claims")
        algorithm = _required_string(header.get("alg"), "alg")
        key_id = _required_string(header.get("kid"), "kid")
        if header.get("typ") not in (None, "JWT"):
            raise ActorJWTError("unsupported JWT type")
        if algorithm not in {"ES256", "RS256"}:
            raise ActorJWTError("unsupported signing algorithm")

        jwk = self._find_key(self._fetch_jwks(False), key_id, algorithm)
        if jwk is None:
            jwk = self._find_key(self._fetch_jwks(True), key_id, algorithm)
        if jwk is None:
            raise ActorJWTError("unknown signing key")
        self._verify_signature(
            algorithm,
            jwk,
            f"{segments[0]}.{segments[1]}".encode("ascii"),
            _decode_segment(segments[2]),
        )
        return self._validate_claims(claims, client_certificate_sha256)

    @staticmethod
    def _find_key(
        document: dict[str, Any], key_id: str, algorithm: str
    ) -> dict[str, Any] | None:
        keys = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(keys, list):
            raise ActorJWTError("JWKS keys must be an array")
        matches = [
            key
            for key in keys
            if isinstance(key, dict)
            and key.get("kid") == key_id
            and key.get("alg") == algorithm
            and key.get("use", "sig") == "sig"
        ]
        if len(matches) > 1:
            raise ActorJWTError("JWKS contains duplicate signing keys")
        return matches[0] if matches else None

    @staticmethod
    def _verify_signature(
        algorithm: str, jwk: dict[str, Any], signing_input: bytes, signature: bytes
    ) -> None:
        try:
            if algorithm == "ES256":
                if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
                    raise ActorJWTError("ES256 key must be EC P-256")
                if len(signature) != 64:
                    raise ActorJWTError("invalid ES256 signature length")
                x = int.from_bytes(_decode_segment(_required_string(jwk.get("x"), "x")), "big")
                y = int.from_bytes(_decode_segment(_required_string(jwk.get("y"), "y")), "big")
                public_key = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
                der_signature = encode_dss_signature(
                    int.from_bytes(signature[:32], "big"),
                    int.from_bytes(signature[32:], "big"),
                )
                public_key.verify(der_signature, signing_input, ec.ECDSA(hashes.SHA256()))
            else:
                if jwk.get("kty") != "RSA":
                    raise ActorJWTError("RS256 key must be RSA")
                modulus = int.from_bytes(
                    _decode_segment(_required_string(jwk.get("n"), "n")), "big"
                )
                exponent = int.from_bytes(
                    _decode_segment(_required_string(jwk.get("e"), "e")), "big"
                )
                public_key = rsa.RSAPublicNumbers(exponent, modulus).public_key()
                public_key.verify(
                    signature, signing_input, padding.PKCS1v15(), hashes.SHA256()
                )
        except InvalidSignature as error:
            raise ActorJWTError("invalid JWT signature") from error
        except (ValueError, TypeError) as error:
            raise ActorJWTError("invalid signing key") from error

    def _validate_claims(
        self, claims: dict[str, Any], client_certificate_sha256: bytes | None
    ) -> AuthenticatedActor:
        if claims.get("iss") != self._issuer:
            raise ActorJWTError("untrusted issuer")
        audiences = claims.get("aud")
        if not isinstance(audiences, list) or self._audience not in audiences:
            raise ActorJWTError("expected audience is absent")
        now = self._clock()
        if _numeric_date(claims.get("exp"), "exp") <= now - self._skew:
            raise ActorJWTError("token expired")
        if _numeric_date(claims.get("nbf"), "nbf") > now + self._skew:
            raise ActorJWTError("token is not active")
        if _numeric_date(claims.get("iat"), "iat") > now + self._skew:
            raise ActorJWTError("token was issued in the future")

        if "worker-for-actor.ate.dev" in claims:
            raise ActorJWTError("worker-for-actor token is not an actor token")
        substrate = claims.get("actor.ate.dev")
        if not isinstance(substrate, dict):
            raise ActorJWTError("actor claims are absent")
        atespace = _required_string(substrate.get("atespace"), "atespace")
        actor_name = _required_string(substrate.get("actorName"), "actorName")
        actor_uid = _required_string(substrate.get("actorUID"), "actorUID")
        subject = _required_string(claims.get("sub"), "sub")
        if subject != f"actor/{atespace}/{actor_name}":
            raise ActorJWTError("subject does not match actor claims")

        confirmation = claims.get("cnf")
        if confirmation is not None:
            if not isinstance(confirmation, dict):
                raise ActorJWTError("cnf must be an object")
            expected = _required_string(confirmation.get("x5t#S256"), "x5t#S256")
            if client_certificate_sha256 is None:
                raise ActorJWTError("certificate-bound token requires mTLS certificate")
            if len(client_certificate_sha256) != hashlib.sha256().digest_size:
                raise ActorJWTError("client certificate digest must be SHA-256")
            actual = base64.urlsafe_b64encode(client_certificate_sha256).rstrip(b"=").decode()
            if actual != expected:
                raise ActorJWTError("client certificate binding mismatch")

        return AuthenticatedActor(
            issuer=self._issuer,
            atespace=atespace,
            actor_name=actor_name,
            actor_uid=actor_uid,
            subject=subject,
            token_id=_required_string(claims.get("jti"), "jti"),
        )
