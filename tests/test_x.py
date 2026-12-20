import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bd import xapi  # noqa: E402

try:
    from bd import state
    from probe import x as probe_x
except ImportError:  # cryptography not installed
    state = None

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "bookmarks.json")
SECRET_WORDS = ["SECRETWORD", "quoted body", "thread body", "media body"]


class ShapeTest(unittest.TestCase):
    def setUp(self):
        with open(FIXTURE) as f:
            self.data = json.load(f)
        self.shapes = xapi.shape(self.data)

    def test_no_post_text_in_output(self):
        dumped = json.dumps(self.shapes)
        for w in SECRET_WORDS:
            self.assertNotIn(w, dumped)

    def test_long_post(self):
        s = self.shapes[0]
        self.assertTrue(s["long_post"])
        self.assertEqual(s["full_text_length"], len(self.data["data"][0]["note_tweet"]["text"]))
        self.assertGreater(s["full_text_length"], 1000)
        self.assertEqual(s["links"], [{"domain": "example.com", "kind": "article"}])

    def test_quote_thread_media_links(self):
        s = self.shapes[1]
        self.assertEqual(s["quote_or_reply"], ["quoted"])
        self.assertTrue(s["in_thread"])
        self.assertEqual(s["media_count"], 2)
        kinds = [l["kind"] for l in s["links"]]
        self.assertEqual(kinds, ["youtube", "x_article", "x_post"])
        self.assertFalse(self.shapes[0]["in_thread"])


@unittest.skipIf(state is None, "cryptography not installed (pip install -r requirements.txt)")
class StateTest(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(state.decrypt("k1", state.encrypt("k1", "tok")), "tok")

    def test_wrong_key(self):
        blob = state.encrypt("k1", "tok")
        with self.assertRaises(state.WrongKeyError) as cm:
            state.decrypt("k2", blob)
        self.assertIn("X_STATE_KEY", str(cm.exception))

    def test_pick_token(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.enc")
            self.assertEqual(probe_x.pick_token("k", "secret", path), ("secret", "secret"))
            with open(path, "wb") as f:
                f.write(state.encrypt("k", "cached"))
            self.assertEqual(probe_x.pick_token("k", "secret", path), ("cached", "cache"))
            # undecryptable cache falls back to the secret
            self.assertEqual(probe_x.pick_token("other", "secret", path), ("secret", "secret"))
            with self.assertRaises(state.WrongKeyError):
                probe_x.pick_token("other", "", path)


@unittest.skipIf(state is None, "cryptography not installed (pip install -r requirements.txt)")
class MainTest(unittest.TestCase):
    ENV = {"X_CLIENT_ID": "c", "X_CLIENT_SECRET": "s", "X_REFRESH_TOKEN": "secret-tok", "X_STATE_KEY": "k"}

    def run_main(self, env, refresh, cached=None):
        calls = []

        def fake_refresh(cid, csec, token):
            calls.append(token)
            return refresh(token)

        old = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            try:
                if cached:
                    os.makedirs("state")
                    with open("state/x.enc", "wb") as f:
                        f.write(state.encrypt("k", cached))
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(xapi, "refresh", fake_refresh), \
                        mock.patch.object(xapi, "me", lambda a: {"id": "1"}), \
                        mock.patch.object(xapi, "bookmarks", lambda a, u, n: {"data": []}), \
                        mock.patch.object(xapi, "shape", lambda data: [{}]), \
                        contextlib.redirect_stdout(io.StringIO()):
                    rc = probe_x.main()
                with open("out/x.json") as f:
                    rows = json.load(f)
                saved = None
                if os.path.exists("state/x.enc"):
                    with open("state/x.enc", "rb") as f:
                        saved = state.decrypt("k", f.read())
            finally:
                os.chdir(old)
        return rc, rows, calls, saved

    def ok(self, token):
        return {"access_token": "a", "refresh_token": "new-" + token}

    def test_bad_state_key_never_calls_x(self):
        for key in ("", None):
            env = dict(self.ENV)
            if key is None:
                del env["X_STATE_KEY"]
            else:
                env["X_STATE_KEY"] = key
            rc, rows, calls, _ = self.run_main(env, self.ok)
            self.assertEqual(calls, [])
            self.assertEqual(rc, 1)
            self.assertEqual(rows[0]["status"], "fail")
            self.assertIn("X_STATE_KEY missing or unusable", rows[0]["evidence"])

    def test_stale_cache_falls_back_to_secret(self):
        def refresh(token):
            if token == "stale":
                raise RuntimeError("invalid_grant")
            return self.ok(token)

        rc, rows, calls, saved = self.run_main(self.ENV, refresh, cached="stale")
        self.assertEqual(calls[:2], ["stale", "secret-tok"])
        self.assertEqual(saved, "new-new-secret-tok")
        self.assertTrue(any("source: secret" in r["evidence"] for r in rows))

    def test_no_fallback_when_cache_works(self):
        rc, rows, calls, _ = self.run_main(self.ENV, self.ok, cached="good")
        self.assertEqual(calls, ["good", "new-good"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
