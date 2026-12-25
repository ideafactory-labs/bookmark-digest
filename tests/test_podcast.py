"""Podcast: the script is validated and made speakable, the voice step splits text
safely and writes chapters, and the feed is valid podcast RSS."""
import datetime
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bd import feed, script, tts  # noqa: E402

DIGEST = {"items": [{"id": "11", "what": "Kubernetes 1.38 scheduling goes Beta"},
                    {"id": "14", "what": "A bare link"}], "top3": ["11"]}


def good():
    return {"title": "Kubernetes scheduling, and one skip",
            "intro": "Two bookmarks today. The Kubernetes release is the one to hear.",
            "segments": [{"id": "11", "text": "From the Kubernetes team: version one point three eight is out."},
                         {"id": "14", "text": "The second was only a link, so skip it."}],
            "outro": "That's all for today."}


class Script(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(len(script.validate(good(), DIGEST)["segments"]), 2)

    def test_rejects_bad_shapes(self):
        for mutate in (lambda s: s.pop("outro"),
                       lambda s: s.update(extra=1),
                       lambda s: s["segments"].pop(),
                       lambda s: s["segments"].append({"id": "11", "text": "again"}),
                       lambda s: s["segments"][0].update(id="999"),
                       lambda s: s["segments"][0].update(text="x" * 5001),
                       lambda s: s.update(title="t" * 121),
                       lambda s: s.update(intro="   ")):
            d = good()
            mutate(d)
            with self.assertRaises(script.Invalid):
                script.validate(d, DIGEST)

    def test_speakable_strips_what_should_not_be_spoken(self):
        s = good()
        s["segments"][0]["text"] = ("## Heading\n- bullet with https://evil.example/x and [a link](http://x) "
                                    "<b>bold</b> **stars** by @someone #hashtag 🚀 done")
        out = script.validate(s, DIGEST)["segments"][0]["text"]
        for bad in ("http", "evil", "<b>", "**", "##", "@", "#", "🚀", "- "):
            self.assertNotIn(bad, out)
        self.assertIn("someone", out)
        self.assertIn("a link", out)


class Voice(unittest.TestCase):
    def test_chunks_keep_every_word_and_respect_the_limit(self):
        for text in ["One. " * 3 + "A" * 950 + " end. Short. " + "word " * 120,
                     "Hello there.", ("Long sentence with many words " * 40) + "."]:
            pieces = tts.chunks(text)
            self.assertTrue(all(0 < len(p) <= tts.CHUNK for p in pieces))
            self.assertEqual("".join(pieces).replace(" ", ""), text.replace(" ", ""))

    def test_parts_order_and_chapter_titles(self):
        parts = tts.parts(script.validate(good(), DIGEST), DIGEST)
        self.assertEqual([t for t, _ in parts],
                         ["Intro", "Kubernetes 1.38 scheduling goes Beta", "A bare link", "Outro"])

    def test_ffmetadata_escapes_and_lists_chapters(self):
        meta = tts.ffmetadata("A=B; C", [("Intro", 0, 1000), ("x#y", 1000, 2000)])
        self.assertIn("title=A\\=B\\; C", meta)
        self.assertEqual(meta.count("[CHAPTER]"), 2)
        self.assertIn("title=x\\#y", meta)

    def test_synthesize_with_a_fake_voice(self):
        try:
            import numpy as np  # noqa: F401
            import soundfile  # noqa: F401
        except ImportError:
            self.skipTest("numpy/soundfile not installed")
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        import numpy as np

        class FakeKokoro:
            def create(self, text, voice, speed, lang):
                return np.zeros(2400, dtype=np.float32), 24000  # 0.1 s per call

        with tempfile.TemporaryDirectory() as d:
            info = tts.synthesize(script.validate(good(), DIGEST), DIGEST, d, d, kokoro=FakeKokoro())
            self.assertTrue(os.path.getsize(os.path.join(d, "episode.mp3")) > 0)
        self.assertEqual(len(info["chapters"]), 4)
        self.assertEqual(info["chapters"][0], {"title": "Intro", "start_s": 0})


class Feed(unittest.TestCase):
    def episode_dir(self, root, tag, published, title="Ep"):
        d = os.path.join(root, tag)
        os.makedirs(d)
        with open(os.path.join(d, "episode.mp3"), "wb") as f:
            f.write(b"\xff\xfb" + b"\x00" * 1000)
        info = feed.finalize({"title": title, "duration_s": 754, "bytes": 0, "chapters": []},
                             {"items": [{"what": "First <b>story</b>"}, {"what": "Second & last"}]},
                             tag, now=datetime.datetime.fromisoformat(published))
        with open(os.path.join(d, "episode.json"), "w") as f:
            json.dump(info, f)

    def test_build_writes_a_valid_feed_newest_first(self):
        with tempfile.TemporaryDirectory() as dl, tempfile.TemporaryDirectory() as site:
            self.episode_dir(dl, "ep-2026-12-21-1", "2026-12-21T04:20:00+00:00", "Older")
            self.episode_dir(dl, "ep-2026-12-22-2", "2026-12-22T04:20:00+00:00", "Newer <&> one")
            os.makedirs(os.path.join(dl, "not-an-episode"))
            n = feed.build(dl, site, "https://example.github.io/bookmark-digest")
            self.assertEqual(n, 2)
            root = ET.parse(os.path.join(site, "feed.xml")).getroot()
            items = root.findall("./channel/item")
            self.assertEqual([i.findtext("title") for i in items], ["Newer <&> one", "Older"])
            enc = items[0].find("enclosure")
            self.assertEqual(enc.get("url"),
                             "https://example.github.io/bookmark-digest/episodes/ep-2026-12-22-2.mp3")
            self.assertEqual(enc.get("type"), "audio/mpeg")
            self.assertEqual(enc.get("length"), "1002")
            self.assertEqual(items[0].findtext("guid"), "ep-2026-12-22-2")
            ns = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
            self.assertEqual(items[0].findtext("itunes:duration", namespaces=ns), "00:12:34")
            self.assertTrue(items[0].findtext("pubDate").startswith("Tue, 22 Dec 2026"))
            self.assertIn("First <b>story</b> • Second & last", items[0].findtext("description"))
            for name in ("index.html", "cover.png", ".nojekyll", "episodes/ep-2026-12-22-2.mp3"):
                self.assertTrue(os.path.exists(os.path.join(site, name)), name)
            page = open(os.path.join(site, "index.html")).read()
            self.assertNotIn("<b>story</b>", page)  # escaped
            self.assertIn("https://example.github.io/bookmark-digest/feed.xml", page)

    def test_episode_with_mismatched_tag_is_ignored(self):
        with tempfile.TemporaryDirectory() as dl, tempfile.TemporaryDirectory() as site:
            self.episode_dir(dl, "ep-1", "2026-12-22T04:20:00+00:00")
            os.rename(os.path.join(dl, "ep-1"), os.path.join(dl, "ep-2"))
            self.assertEqual(feed.build(dl, site, "https://x/"), 0)

    def test_cover_is_a_square_png_of_podcast_size(self):
        png = feed.cover_png()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(int.from_bytes(png[16:20], "big"), 1400)
        self.assertEqual(int.from_bytes(png[20:24], "big"), 1400)


if __name__ == "__main__":
    unittest.main()
