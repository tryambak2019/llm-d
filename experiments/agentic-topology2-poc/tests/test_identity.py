from __future__ import annotations

import base64
import hashlib
import json
import unittest

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from poc.identity import ActorJWTError, ActorJWTVerifier


NOW = 1_800_000_000
ISSUER = "https://idp.ate-system.svc"
AUDIENCE = "https://llm-d.example.test"


def b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def integer(value: int) -> str:
    return b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def encode(value) -> str:
    return b64(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def actor_claims(**overrides):
    claims = {
        "iss": ISSUER,
        "sub": "actor/team-a/agent-1",
        "aud": [AUDIENCE],
        "exp": NOW + 300,
        "nbf": NOW - 300,
        "iat": NOW,
        "jti": "token-1",
        "actor.ate.dev": {
            "atespace": "team-a",
            "actorName": "agent-1",
            "actorUID": "uid-1",
        },
    }
    claims.update(overrides)
    return claims


def ec_material(kid="ec-1"):
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "use": "sig",
        "alg": "ES256",
        "kid": kid,
        "crv": "P-256",
        "x": integer(public.x),
        "y": integer(public.y),
    }
    return private, jwk


def rsa_material(kid="rsa-1"):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": integer(public.n),
        "e": integer(public.e),
    }
    return private, jwk


def sign(private, algorithm, kid, claims):
    header = encode({"typ": "JWT", "alg": algorithm, "kid": kid})
    payload = encode(claims)
    signing_input = f"{header}.{payload}".encode()
    if algorithm == "ES256":
        der = private.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    else:
        signature = private.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{b64(signature)}"


class ActorIdentityTest(unittest.TestCase):
    def verifier(self, jwks, calls=None):
        def fetch(force):
            if calls is not None:
                calls.append(force)
            return jwks

        return ActorJWTVerifier(
            ISSUER, AUDIENCE, fetch, clock=lambda: NOW, clock_skew_seconds=0
        )

    def test_es256_actor_token_derives_stable_scoped_session(self):
        private, jwk = ec_material()
        actor = self.verifier({"keys": [jwk]}).verify(
            sign(private, "ES256", jwk["kid"], actor_claims())
        )
        self.assertEqual(actor.actor_uid, "uid-1")
        self.assertEqual(actor.session_key("thread-1"), actor.session_key("thread-1"))
        self.assertNotEqual(actor.session_key("thread-1"), actor.session_key("thread-2"))
        self.assertNotIn("uid-1", actor.session_key("thread-1"))

    def test_rs256_actor_token_is_supported(self):
        private, jwk = rsa_material()
        actor = self.verifier({"keys": [jwk]}).verify(
            sign(private, "RS256", jwk["kid"], actor_claims())
        )
        self.assertEqual(actor.actor_name, "agent-1")

    def test_unknown_kid_forces_one_refresh(self):
        private, jwk = ec_material()
        calls = []

        def fetch(force):
            calls.append(force)
            return {"keys": [jwk]} if force else {"keys": []}

        verifier = ActorJWTVerifier(ISSUER, AUDIENCE, fetch, clock=lambda: NOW)
        verifier.verify(sign(private, "ES256", jwk["kid"], actor_claims()))
        self.assertEqual(calls, [False, True])

    def test_wrong_audience_fails_after_valid_signature(self):
        private, jwk = ec_material()
        token = sign(private, "ES256", jwk["kid"], actor_claims(aud=["other"]))
        with self.assertRaisesRegex(ActorJWTError, "audience"):
            self.verifier({"keys": [jwk]}).verify(token)

    def test_modified_payload_fails_signature(self):
        private, jwk = ec_material()
        token = sign(private, "ES256", jwk["kid"], actor_claims())
        header, _, signature = token.split(".")
        modified = f"{header}.{encode(actor_claims(sub='actor/team-a/other'))}.{signature}"
        with self.assertRaisesRegex(ActorJWTError, "signature"):
            self.verifier({"keys": [jwk]}).verify(modified)

    def test_worker_for_actor_token_is_rejected(self):
        private, jwk = ec_material()
        claims = actor_claims(
            sub="worker-for-actor/team-a/agent-1",
            **{
                "actor.ate.dev": None,
                "worker-for-actor.ate.dev": {
                    "atespace": "team-a",
                    "actorName": "agent-1",
                    "actorUID": "uid-1",
                },
            },
        )
        with self.assertRaisesRegex(ActorJWTError, "worker-for-actor"):
            self.verifier({"keys": [jwk]}).verify(
                sign(private, "ES256", jwk["kid"], claims)
            )

    def test_expired_token_is_rejected(self):
        private, jwk = ec_material()
        with self.assertRaisesRegex(ActorJWTError, "expired"):
            self.verifier({"keys": [jwk]}).verify(
                sign(private, "ES256", jwk["kid"], actor_claims(exp=NOW - 1))
            )

    def test_non_finite_numeric_date_is_rejected(self):
        private, jwk = ec_material()
        with self.assertRaisesRegex(ActorJWTError, "NumericDate"):
            self.verifier({"keys": [jwk]}).verify(
                sign(private, "ES256", jwk["kid"], actor_claims(exp=float("nan")))
            )

    def test_certificate_binding_is_enforced(self):
        private, jwk = ec_material()
        certificate = hashlib.sha256(b"leaf-certificate-der").digest()
        claims = actor_claims(cnf={"x5t#S256": b64(certificate)})
        token = sign(private, "ES256", jwk["kid"], claims)
        verifier = self.verifier({"keys": [jwk]})
        with self.assertRaisesRegex(ActorJWTError, "requires mTLS"):
            verifier.verify(token)
        with self.assertRaisesRegex(ActorJWTError, "mismatch"):
            verifier.verify(token, client_certificate_sha256=b"x" * 32)
        self.assertEqual(
            verifier.verify(token, client_certificate_sha256=certificate).actor_uid,
            "uid-1",
        )

    def test_non_base64url_token_is_rejected(self):
        private, jwk = ec_material()
        token = sign(private, "ES256", jwk["kid"], actor_claims())
        header, payload, signature = token.split(".")
        with self.assertRaisesRegex(ActorJWTError, "malformed JWT segment"):
            self.verifier({"keys": [jwk]}).verify(
                f"{header}.{payload}.{signature}+"
            )


if __name__ == "__main__":
    unittest.main()
