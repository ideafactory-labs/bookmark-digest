"""Content that lives on X itself: pictures, quoted posts, linked X posts and X Articles,
plus the 'redo these posts' input. Offline: X and the image server are faked."""
import io
import os
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bd import article, items, xapi  # noqa: E402


def resp():
    return {
        "data": [
            {"id": "100", "author_id": "u1", "text": "https://t.co/art",
             "entities": {"urls": [{"url": "https://t.co/art", "expanded_url": "https://x.com/i/article/555"}]}},
            {"id": "200", "author_id": "u2", "text": "read this thread https://t.co/p https://t.co/q",
             "attachments": {"media_keys": ["m1", "m2", "m3", "m4", "m5", "v1"]},
             "referenced_tweets": [{"type": "quoted", "id": "300"}],
             "entities": {"urls": [
                 {"url": "https://t.co/p", "expanded_url": "https://x.com/someone/status/400"},
                 {"url": "https://t.co/q", "expanded_url": "https://x.com/u2/status/200/photo/1"}]}},
        ],
        "includes": {
            "users": [{"id": "u1", "username": "kobeissi"}, {"id": "u2", "username": "paul"},
                      {"id": "u3", "username": "quoted_one"}],
            "media": [{"media_key": f"m{i}", "type": "photo", "url": f"https://pbs.twimg.com/media/{i}.jpg"}
                      for i in range(1, 6)] + [{"media_key": "v1", "type": "video"}],
            "tweets": [{"id": "300", "author_id": "u3", "text": "short",
                        "note_tweet": {"text": "the quoted post, in full"}}],
        },
    }


class BuildItems(unittest.TestCase):
    def setUp(self):
        self.items = {i["id"]: i for i in items.build_items(resp(), limit=10)["items"]}

    def test_x_article_link_is_flagged(self):
        self.assertTrue(self.items["100"]["has_x_article"])
        self.assertIsNone(self.items["100"]["x_article"])

    def test_pictures_capped_and_photos_only(self):
        self.assertEqual(self.items["200"]["images"],
                         [f"https://pbs.twimg.com/media/{i}.jpg" for i in range(1, 5)])

    def test_quoted_post_text_is_kept(self):
        self.assertEqual(self.items["200"]["quoted"], {"author": "quoted_one", "text": "the quoted post, in full"})

    def test_linked_posts_exclude_self_photo_links_and_the_quote(self):
        self.assertEqual(self.items["200"]["linked_ids"], ["400"])
        self.assertEqual(self.items["100"]["linked_ids"], [])

    def test_a_post_with_pictures_and_a_video_is_not_skipped(self):
        self.assertIn("200", self.items)


class Enrich(unittest.TestCase):
    def test_article_and_linked_posts_are_filled_in_one_lookup(self):
        result = items.build_items(resp(), limit=10)
        calls = []

        def lookup(ids):
            calls.append(ids)
            return {"data": [
                {"id": "100", "author_id": "u1", "text": "x",
                 "article": {"title": "Markets", "content": {"text": "A long article about rates."}}},
                {"id": "400", "author_id": "u9", "text": "the linked post"}],
                "includes": {"users": [{"id": "u9", "username": "linked"}]}}

        n = items.enrich(result, lookup)
        got = {i["id"]: i for i in result["items"]}
        self.assertEqual(calls, [["100", "400"]])
        self.assertEqual(n, 2)
        self.assertEqual(got["100"]["x_article"], "Markets\n\nA long article about rates.")
        self.assertEqual(got["200"]["linked_posts"],
                         [{"author": "linked", "text": "the linked post", "article": None}])

    def test_no_lookup_when_nothing_lives_on_x(self):
        result = {"items": [{"id": "1", "has_x_article": False, "x_article": None, "linked_ids": []}]}
        self.assertEqual(items.enrich(result, lambda ids: self.fail("should not look up")), 0)
        self.assertEqual(result["items"][0]["linked_posts"], [])


class Lookup(unittest.TestCase):
    def test_retries_without_article_when_x_rejects_it(self):
        urls = []

        def fake_get(url, token):
            urls.append(url)
            if "article" in url:
                raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b""))
            return {"data": [{"id": "1"}]}

        real = xapi._get
        xapi._get = fake_get
        try:
            self.assertEqual(xapi.lookup("t", ["1", "not-a-number"])["data"], [{"id": "1"}])
        finally:
            xapi._get = real
        self.assertEqual(len(urls), 2)
        self.assertIn("ids=1", urls[1])

    def test_article_text_takes_title_and_longest_body(self):
        t = {"article": {"title": "T", "preview_text": "short", "body": {"blocks": ["much longer body"]}}}
        self.assertEqual(xapi.article_text(t), "T\n\nmuch longer body")
        self.assertEqual(xapi.article_text({"article": "not a dict"}), "")


class OnlyIds(unittest.TestCase):
    def test_accepts_ids_and_links_and_ignores_junk(self):
        raw = "https://x.com/KobeissiLetter/status/2132142721993204221, 2134866896231002615 junk;rm -rf"
        self.assertEqual(items.parse_only_ids(raw), ["2132142721993204221", "2134866896231002615"])
        self.assertEqual(items.parse_only_ids(""), [])


class Images(unittest.TestCase):
    def test_saves_x_images_only_with_known_types_and_caps(self):
        its = [{"id": "1", "images": ["https://pbs.twimg.com/a.jpg", "https://pbs.twimg.com/b.bin"]},
               {"id": "2", "images": ["https://pbs.twimg.com/c.png"]}]

        def get(url):
            return b"img", "image/png" if url.endswith(".png") else (
                "application/octet-stream" if url.endswith(".bin") else "image/jpeg")

        with tempfile.TemporaryDirectory() as d:
            n = article.fetch_images(its, d, get=get)
            self.assertEqual(n, 2)
            self.assertEqual(its[0]["image_files"], ["images/1-0.jpg"])
            self.assertEqual(its[1]["image_files"], ["images/2-0.png"])
            self.assertTrue(os.path.exists(os.path.join(d, "images", "2-0.png")))

    def test_real_downloader_refuses_other_hosts(self):
        for url in ("https://evil.example/x.jpg", "http://pbs.twimg.com/x.jpg", "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                article.download_image(url)

    def test_run_cap(self):
        its = [{"id": str(i), "images": ["https://pbs.twimg.com/x.jpg"] * 4} for i in range(10)]
        with tempfile.TemporaryDirectory() as d:
            n = article.fetch_images(its, d, get=lambda url: (b"i", "image/jpeg"))
        self.assertEqual(n, article.MAX_IMAGES_PER_RUN)


if __name__ == "__main__":
    unittest.main()
