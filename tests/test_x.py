import json
import os
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
