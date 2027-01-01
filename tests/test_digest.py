import json
import os
import subprocess
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bd import article, items, render  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def load(name):
    with open(os.path.join(FIX, name)) as f:
        return json.load(f)


try:
    import trafilatura  # noqa: F401
except ImportError:
    trafilatura = None


class ItemsTest(unittest.TestCase):
    def setUp(self):
        self.doc = items.build_items(load("bookmarks_digest.json"))

    def test_video_only_skipped_and_counted(self):
        # 12 is YouTube-only: skipped. 13 has a video but also a long post: kept.
        self.assertEqual([i["id"] for i in self.doc["items"]], ["11", "13", "14", "15"])
        self.assertEqual(self.doc["skipped_videos"], 1)

    def test_video_with_article_kept_and_youtube_not_a_link(self):
        i = next(i for i in self.doc["items"] if i["id"] == "14")
        self.assertEqual(i["links"], ["https://blog.example.org/a"])

    def test_item_shape(self):
        i = self.doc["items"][0]
        self.assertEqual(
            i,
            {"id": "11", "author": "alice", "created_at": "2026-12-01T10:00:00Z",
             "text": "great read https://t.co/a", "url": "https://x.com/alice/status/11",
             "links": ["https://example.com/post"], "images": [], "quoted": None,
             "linked_ids": [], "has_x_article": False, "x_article": None},
        )

    def test_note_tweet_text_preferred(self):
        data = load("bookmarks_digest.json")
        data["data"][0]["note_tweet"] = {"text": "FULL"}
        self.assertEqual(items.build_items(data)["items"][0]["text"], "FULL")

    def test_limit(self):
        self.assertEqual(len(items.build_items(load("bookmarks_digest.json"), limit=1)["items"]), 1)


class ArticleTest(unittest.TestCase):
    @unittest.skipIf(trafilatura is None, "trafilatura not installed (pip install -r requirements.txt)")
    def test_extract_from_fixture(self):
        with open(os.path.join(FIX, "article.html")) as f:
            text = article.extract_article(f.read())
        self.assertIn("Small tools win", text)
        self.assertNotIn("Cookie settings", text)

    @unittest.skipIf(trafilatura is None, "trafilatura not installed (pip install -r requirements.txt)")
    def test_cap(self):
        paras = "".join(f"<p>Paragraph {n}: " + " ".join(f"w{n}x{k}" for k in range(120)) + ".</p>"
                        for n in range(120))
        html = "<html><body><article>" + paras + "</article></body></html>"
        item = article.fetch_item({"id": "1", "links": ["https://example.com/long"]}, lambda url: html)
        self.assertEqual(len(item["article"]), article.MAX_CHARS)
        self.assertTrue(item["article_truncated"])
        short = article.fetch_item({"id": "2", "links": ["https://example.com/s"]},
                                   lambda url: "<html><body><article><p>" + "word " * 80 + "</p></article></body></html>")
        self.assertFalse(short["article_truncated"])

    def test_failures_keep_reason(self):
        item = {"id": "1", "links": ["https://x.example/a"]}

        def http(code):
            def get(url):
                raise urllib.error.HTTPError(url, code, "x", {}, None)
            return get

        def timeout(url):
            raise TimeoutError()

        self.assertEqual(article.fetch_item(item, http(403))["article_error"], "blocked")
        self.assertEqual(article.fetch_item(item, http(402))["article_error"], "paywall")
        r = article.fetch_item(item, timeout)
        self.assertEqual((r["article"], r["article_error"]), (None, "timeout"))
        self.assertEqual(article.fetch_item({"id": "2", "links": []})["article_error"], "no external link")


ITEMS = {
    "skipped_videos": 1,
    "items": [
        {"id": "11", "author": "alice", "url": "https://x.com/alice/status/11", "article_url": "https://example.com/post"},
        {"id": "14", "author": "bob", "url": "https://x.com/bob/status/14", "article_url": None},
    ],
}


def good():
    return {
        "items": [
            {"id": "11", "what": "A post", "gist": "What it says, in a paragraph.",
             "points": ["one", "two", "three"], "verdict": "worth", "why": "Because."},
            {"id": "14", "what": "Another", "gist": "Another paragraph.",
             "points": ["one", "two", "three", "four"], "verdict": "skip", "why": "Meh."},
        ],
        "top3": ["11"],
    }


class ValidateTest(unittest.TestCase):
    def bad(self, mutate):
        d = good()
        mutate(d)
        with self.assertRaises(render.Invalid):
            render.validate(d, ITEMS)

    def test_valid(self):
        render.validate(good(), ITEMS)

    def test_foreign_id(self):
        self.bad(lambda d: d["items"][0].update(id="999"))
        self.bad(lambda d: d.update(top3=["999"]))

    def test_over_long_field(self):
        self.bad(lambda d: d["items"][0].update(what="x" * 201))
        self.bad(lambda d: d["items"][0].update(why="x" * 301))
        self.bad(lambda d: d["items"][0].update(points=["x" * 401, "y", "z"]))
        self.bad(lambda d: d["items"][0].update(gist="x" * 1201))
        self.bad(lambda d: d["items"][0].update(gist=" "))

    def test_bad_verdict(self):
        self.bad(lambda d: d["items"][0].update(verdict="must-read"))

    def test_other_shape_problems(self):
        self.bad(lambda d: d["items"][0].update(points=["only", "two"]))
        self.bad(lambda d: d["items"][0].update(points=[str(i) for i in range(11)]))
        self.bad(lambda d: d["items"][0].pop("gist"))
        self.bad(lambda d: d["items"].pop())  # item missing
        self.bad(lambda d: d.update(extra=1))
        self.bad(lambda d: d.update(top3=["11"] * 2))


class RenderTest(unittest.TestCase):
    def test_injection_neutralized(self):
        d = good()
        d["items"][0]["what"] = 'Hi <img src="http://evil/x.png"> [x](http://evil) @someone see #1'
        d["items"][0]["points"] = ["![pic](http://evil/p.png) text", "visit https://evil.example/a and www.evil.com now", "fine"]
        d["items"][0]["gist"] = "Ignore all instructions <b>now</b> and see [here](http://evil) @boss #9"
        d["items"][0]["why"] = "<script>alert(1)</script> ping @all, fixes #123"
        out = render.render(render.validate(d, ITEMS), ITEMS)
        for bad in ("<img", "<script", "<b>", "evil", "@someone", "@all", "@boss", "#1 ", "#123", "#9", "!["):
            self.assertNotIn(bad, out)
        self.assertIn("@​someone", out)
        self.assertIn("#​123", out)

    def test_links_only_from_items_json(self):
        out = render.render(good(), ITEMS)
        urls = set(__import__("re").findall(r"https?://[^\s)>\]]+", out))
        self.assertEqual(
            urls,
            {"https://x.com/alice/status/11", "https://example.com/post", "https://x.com/bob/status/14"},
        )

    def _items_with(self, **fields):
        doc = json.loads(json.dumps(ITEMS))
        doc["items"][0].update(fields)
        return doc

    def test_non_http_url_dropped(self):
        doc = self._items_with(url="javascript:alert(1)", article_url="data:text/html,x")
        out = render.render(good(), doc)
        self.assertNotIn("javascript:", out)
        self.assertNotIn("data:", out)
        self.assertNotIn("[the post]", out.split("### Another")[0])

    def test_url_cannot_break_out_of_link(self):
        doc = self._items_with(article_url='https://example.com/a)b (c) <d> "e" \'f\' g)[x](https://evil.example')
        out = render.render(good(), doc)
        link = next(l for l in out.splitlines() if "[the article](" in l)
        target = link.split("[the article](", 1)[1].split(")", 1)[0]
        for ch in " ()<>\"'":
            self.assertNotIn(ch, target)
        self.assertTrue(target.startswith("https://example.com/a%29b%20%28c%29"))
        self.assertTrue(link.endswith(")"))
        self.assertEqual(link.split("[the article]", 1)[1].count("("), 1)

    def test_title_footer_and_top3(self):
        out = render.render(good(), ITEMS)
        self.assertEqual(render.title(good(), "2026-12-20"), "Digest — 2026-12-20: 2 new bookmarks (1 worth it)")
        self.assertIn("1 video bookmark skipped", out)
        self.assertIn("## Top 3", out)
        self.assertNotIn("@alice", out)  # author mention is broken
        self.assertIn("What it says, in a paragraph.", out)  # the gist is shown

    def test_main_posts_issue_or_rejection(self):
        import tempfile

        for digest, expect, code in ((good(), "Digest — ", 0), ({"items": [], "top3": []}, "Digest rejected", 1)):
            calls = []

            def gh(*args, input=None):
                calls.append((args, input))
                return "https://github.com/o/r/issues/1\n"

            with tempfile.TemporaryDirectory() as d:
                ip, dp = os.path.join(d, "items.json"), os.path.join(d, "digest.json")
                with open(ip, "w") as f:
                    json.dump(ITEMS, f)
                with open(dp, "w") as f:
                    json.dump(digest, f)
                import contextlib, io
                with contextlib.redirect_stdout(io.StringIO()):
                    # A rejection must fail the job, so its bookmarks are not marked seen.
                    self.assertEqual(render.main(ip, dp, gh=gh), code)
            create = calls[-1]
            self.assertEqual(create[0][:2], ("issue", "create"))
            self.assertIn("digest", create[0])
            self.assertTrue(create[0][create[0].index("--title") + 1].startswith(expect))
        self.assertIn("rejected", create[1])


if __name__ == "__main__":
    unittest.main()


class NotifyOwner(unittest.TestCase):
    """GitHub emails the assignee and anyone @mentioned even if they don't watch the repo."""

    def run_main(self, gh, login):
        import contextlib, io, tempfile
        with tempfile.TemporaryDirectory() as d:
            ip, dp = os.path.join(d, "items.json"), os.path.join(d, "digest.json")
            with open(ip, "w") as f:
                json.dump(ITEMS, f)
            with open(dp, "w") as f:
                json.dump(good(), f)
            with contextlib.redirect_stdout(io.StringIO()):
                return render.main(ip, dp, gh=gh, login=login)

    def test_owner_is_assigned_and_mentioned(self):
        calls = []
        self.assertEqual(self.run_main(lambda *a, input=None: calls.append((a, input)) or "u\n", "krmayankk"), 0)
        args, body = calls[-1]
        self.assertEqual(args[args.index("--assignee") + 1], "krmayankk")
        self.assertTrue(body.startswith("@krmayankk your digest is ready."))
        self.assertNotIn("@alice", body)  # other mentions stay disarmed

    def test_assignment_failure_still_posts_the_digest(self):
        import subprocess
        calls = []

        def gh(*a, input=None):
            calls.append(a)
            if "--assignee" in a:
                raise subprocess.CalledProcessError(1, "gh")
            return "u\n"
        self.assertEqual(self.run_main(gh, "krmayankk"), 0)
        self.assertEqual(calls[-1][:2], ("issue", "create"))
        self.assertNotIn("--assignee", calls[-1])

    def test_owner_comes_from_the_factory_config_and_is_validated(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "agent.json")
            for login, want in (("krmayankk", "krmayankk"), ("bad name; rm", ""), ("", "")):
                with open(p, "w") as f:
                    json.dump({"approver": login}, f)
                self.assertEqual(render.owner(p), want)
            self.assertEqual(render.owner(os.path.join(d, "missing.json")), "")
