"""Tests for the parts that have no web or database dependency."""
import os
import unittest

os.environ.setdefault("PAYWATCH_SCRYPT_N", "1024")  # fast for tests; production default is 32768
os.environ.setdefault("PAYWATCH_SCRYPT_P", "1")

from app import audit_chain as ac  # noqa: E402
from app import security as sec  # noqa: E402

SECRET = "x" * 40


class PasswordTests(unittest.TestCase):
    def test_round_trip(self):
        h = sec.hash_password("correct horse battery")
        self.assertTrue(sec.verify_password("correct horse battery", h))
        self.assertFalse(sec.verify_password("correct horse batterz", h))

    def test_salted(self):
        self.assertNotEqual(sec.hash_password("same-password"), sec.hash_password("same-password"))

    def test_plaintext_not_in_hash(self):
        self.assertNotIn("hunter2hunter2", sec.hash_password("hunter2hunter2"))

    def test_malformed_hash_fails_safely(self):
        for bad in ["", "junk", "scrypt$a$b$c$d$e", "md5$1$2$3$4$5", "scrypt$1024$8$1$!!$!!"]:
            self.assertFalse(sec.verify_password("whatever1", bad))

    def test_old_params_still_verify_after_cost_change(self):
        old_n = sec._N
        try:
            sec._N = 2048
            h = sec.hash_password("password-one")
            sec._N = 4096  # cost raised later; old hashes must still work
            self.assertTrue(sec.verify_password("password-one", h))
            self.assertTrue(h.startswith("scrypt$2048$"))
        finally:
            sec._N = old_n

    def test_policy(self):
        self.assertIsNotNone(sec.validate_password("short"))
        self.assertIsNone(sec.validate_password("long-enough"))
        self.assertIsNotNone(sec.validate_password("a" * 200))

    def test_oversized_password_rejected_without_hashing(self):
        self.assertFalse(sec.verify_password("a" * 5000, sec.hash_password("password-one")))

    def test_dummy_hash_is_valid_format(self):
        self.assertFalse(sec.verify_password("anything-here", sec.dummy_hash()))


class RoleTests(unittest.TestCase):
    def test_ordering(self):
        self.assertTrue(sec.role_at_least("admin", "reviewer"))
        self.assertTrue(sec.role_at_least("reviewer", "reviewer"))
        self.assertFalse(sec.role_at_least("uploader", "reviewer"))
        self.assertFalse(sec.role_at_least("reviewer", "admin"))

    def test_unknown_role_gets_nothing(self):
        self.assertFalse(sec.role_at_least("root", "uploader"))
        self.assertFalse(sec.role_at_least("admin", "superuser"))


class TokenTests(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(sec.decode_token(sec.create_token(7, SECRET, 5), SECRET), 7)

    def test_wrong_secret(self):
        self.assertIsNone(sec.decode_token(sec.create_token(7, SECRET, 5), "y" * 40))

    def test_expired(self):
        self.assertIsNone(sec.decode_token(sec.create_token(7, SECRET, -1), SECRET))

    def test_garbage(self):
        for t in ["", "abc", "a.b.c"]:
            self.assertIsNone(sec.decode_token(t, SECRET))

    def test_alg_none_rejected(self):
        import base64, json
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        forged = f"{b({'alg': 'none', 'typ': 'JWT'})}.{b({'sub': '1', 'exp': 9999999999})}."
        self.assertIsNone(sec.decode_token(forged, SECRET))

    def test_tampered_payload(self):
        t = sec.create_token(7, SECRET, 5)
        head, body, sig = t.split(".")
        import base64, json
        evil = base64.urlsafe_b64encode(json.dumps({"sub": "1", "exp": 9999999999}).encode()).rstrip(b"=").decode()
        self.assertIsNone(sec.decode_token(f"{head}.{evil}.{sig}", SECRET))


def make_chain(n=5):
    events, prev = [], ac.GENESIS
    for i in range(1, n + 1):
        ts, actor, action, target = ac.now_iso(), f"u{i}", "test.action", f"t{i}"
        detail, trace = ac.canonical_detail({"i": i}), f"trace{i}"
        h = ac.compute_hash(prev, ts, actor, action, target, detail, trace)
        events.append(dict(id=i, prev_hash=prev, ts=ts, actor=actor, action=action, target=target,
                           detail=detail, trace_id=trace, hash=h))
        prev = h
    return events


class AuditChainTests(unittest.TestCase):
    def test_valid_chain(self):
        ok, checked, bad = ac.verify_chain(make_chain())
        self.assertTrue(ok); self.assertEqual(checked, 5); self.assertIsNone(bad)

    def test_empty_chain_is_valid(self):
        self.assertEqual(ac.verify_chain([]), (True, 0, None))

    def test_edit_detected(self):
        ev = make_chain(); ev[2]["actor"] = "someone-else"
        ok, checked, bad = ac.verify_chain(ev)
        self.assertFalse(ok); self.assertEqual(bad, 3); self.assertEqual(checked, 2)

    def test_delete_from_middle_detected(self):
        ev = make_chain(); del ev[1]
        self.assertFalse(ac.verify_chain(ev)[0])

    def test_reorder_detected(self):
        ev = make_chain(); ev[1], ev[2] = ev[2], ev[1]
        self.assertFalse(ac.verify_chain(ev)[0])

    def test_recomputed_hash_with_wrong_prev_detected(self):
        ev = make_chain(); e = ev[3]
        e["prev_hash"] = "f" * 64
        e["hash"] = ac.compute_hash(e["prev_hash"], e["ts"], e["actor"], e["action"], e["target"], e["detail"], e["trace_id"])
        self.assertFalse(ac.verify_chain(ev)[0])

    def test_detail_is_canonical(self):
        self.assertEqual(ac.canonical_detail({"b": 1, "a": 2}), ac.canonical_detail({"a": 2, "b": 1}))

    def test_timestamp_format_sorts_as_text(self):
        a = ac.now_iso(); b = ac.now_iso()
        self.assertEqual(len(a), len(b)); self.assertLessEqual(a, b)


if __name__ == "__main__":
    unittest.main()
