import time, unittest
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from app import firebase_auth as fa

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PID = "paywatch-test"


def tok(**over):
    c = {"iss": f"https://securetoken.google.com/{PID}", "aud": PID, "sub": "u1", "iat": int(time.time()), "exp": int(time.time()) + 600,
         "firebase": {"sign_in_provider": "phone"}, "phone_number": "+919876543210"}
    c.update(over)
    return jwt.encode(c, KEY, algorithm="RS256")


def check(t, pid=PID):
    return fa.verify_id_token(t, pid, key_resolver=lambda _t: KEY.public_key())


class FirebaseTokenTests(unittest.TestCase):
    def test_phone_gets_placeholder_email(self):
        self.assertEqual(check(tok())["email"], "+919876543210@phone.paywatch.local")

    def test_email_must_be_verified(self):
        with self.assertRaises(fa.FirebaseAuthError):
            check(tok(phone_number=None, email="a@b.com", email_verified=False))
        self.assertEqual(check(tok(phone_number=None, email="A@B.com", email_verified=True))["email"], "a@b.com")

    def test_wrong_project_expired_and_unconfigured(self):
        for bad in (lambda: check(tok(), "other-project"), lambda: check(tok(exp=int(time.time()) - 999)), lambda: check(tok(), "")):
            with self.assertRaises(fa.FirebaseAuthError):
                bad()


if __name__ == "__main__":
    unittest.main()
