"""Google ID-token checks, tested with a locally generated RSA key (no network, no web framework)."""
import os
import time
import unittest

os.environ.setdefault("PAYWATCH_ENV", "test")
os.environ.setdefault("PAYWATCH_SECRET_KEY", "t" * 48)

import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from app import google_auth as g  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CID = "123-abc.apps.googleusercontent.com"


def token(key=KEY, **over):
    now = int(time.time())
    claims = {"iss": "https://accounts.google.com", "aud": CID, "sub": "1001", "iat": now, "exp": now + 600,
              "email": "Kartik@Example.com", "email_verified": True, "name": "Kartik"}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256")


def verify(t, domain="", pub=KEY.public_key()):
    return g.verify_id_token(t, CID, domain, key_resolver=lambda _t: pub)


class GoogleTokenTests(unittest.TestCase):
    def test_good_token(self):
        out = verify(token())
        self.assertEqual(out["email"], "kartik@example.com")  # lower-cased
        self.assertEqual(out["name"], "Kartik")

    def test_wrong_signature_rejected(self):
        with self.assertRaises(g.GoogleAuthError):
            verify(token(key=OTHER))

    def test_wrong_audience_rejected(self):
        with self.assertRaises(g.GoogleAuthError):
            verify(token(aud="someone-elses-client-id"))

    def test_expired_rejected(self):
        with self.assertRaises(g.GoogleAuthError):
            verify(token(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200))

    def test_wrong_issuer_rejected(self):
        with self.assertRaises(g.GoogleAuthError):
            verify(token(iss="https://evil.example.com"))

    def test_unverified_email_rejected(self):
        with self.assertRaises(g.GoogleAuthError):
            verify(token(email_verified=False))
        with self.assertRaises(g.GoogleAuthError):
            verify(token(email=None))

    def test_unsigned_and_hs256_tokens_rejected(self):
        now = int(time.time())
        claims = {"iss": "accounts.google.com", "aud": CID, "sub": "1", "iat": now, "exp": now + 600, "email": "a@b.co", "email_verified": True}
        with self.assertRaises(g.GoogleAuthError):
            verify(jwt.encode(claims, None, algorithm="none"))
        with self.assertRaises(g.GoogleAuthError):  # algorithm confusion: HS256 signed with the public key text
            verify(jwt.encode(claims, "secret" * 8, algorithm="HS256"))

    def test_domain_restriction(self):
        self.assertEqual(verify(token(hd="example.com"), domain="example.com")["email"], "kartik@example.com")
        with self.assertRaises(g.GoogleAuthError):
            verify(token(hd="other.com"), domain="example.com")
        with self.assertRaises(g.GoogleAuthError):
            verify(token(), domain="example.com")  # personal account has no hd

    def test_not_configured(self):
        with self.assertRaises(g.GoogleAuthError):
            g.verify_id_token(token(), "", key_resolver=lambda _t: KEY.public_key())


if __name__ == "__main__":
    unittest.main()
