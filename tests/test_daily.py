"""Daily, new-only collection: paging stops at the first seen bookmark, the first run
takes only the newest 10, and bookmarks become seen only when committed."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bd import items, seen  # noqa: E402

KEY = "test-key"


def pages(ids, page_size=items.PAGE):
    """A fake X that serves `ids` (newest first) in pages and logs each call."""
    calls = []

    def fetch(n, token):
        calls.append((n, token))
        start = int(token or 0)
        chunk = ids[start:start + n]
        resp = {"data": [{"id": i, "author_id": "u1", "text": f"post {i}"} for i in chunk],
                "includes": {"users": [{"id": "u1", "username": "alice"}]}}
        if start + n < len(ids):
            resp["meta"] = {"next_token": str(start + n)}
        return resp

    return fetch, calls


class CollectNew(unittest.TestCase):
    def ids(self, n):
        return [str(1000 - i) for i in range(n)]  # newest first

    def test_first_run_takes_only_the_newest_ten(self):
        fetch, calls = pages(self.ids(40))
        got = items.collect_new(fetch, set(), first_run=True)
        self.assertEqual([t["id"] for t in got["data"]], self.ids(10))
        self.assertEqual(len(calls), 2)  # two pages of 5, nothing more

    def test_quiet_day_reads_one_small_page(self):
        all_ids = self.ids(40)
        fetch, calls = pages(all_ids)
        got = items.collect_new(fetch, set(all_ids), first_run=False)
        self.assertEqual(got["data"], [])
        self.assertEqual(calls, [(items.PAGE, "")])

    def test_stops_at_first_seen_across_a_page_boundary(self):
        all_ids = self.ids(40)
        fetch, calls = pages(all_ids)
        got = items.collect_new(fetch, set(all_ids[7:]), first_run=False)
        self.assertEqual([t["id"] for t in got["data"]], all_ids[:7])
        self.assertEqual(len(calls), 2)

    def test_never_more_than_max_new(self):
        fetch, _ = pages(self.ids(300))
        got = items.collect_new(fetch, {"no-match"}, first_run=False)
        self.assertEqual(len(got["data"]), items.MAX_NEW)

    def test_includes_are_merged(self):
        fetch, _ = pages(self.ids(12))
        got = items.collect_new(fetch, set(), first_run=True)
        self.assertEqual(got["includes"]["users"], [{"id": "u1", "username": "alice"}])


class Seen(unittest.TestCase):
    def test_missing_state_is_an_uninitialized_record(self):
        with tempfile.TemporaryDirectory() as d:
            r = seen.load(KEY, os.path.join(d, "seen.enc"))
        self.assertEqual(r, {"initialized": False, "user_id": None, "seen": []})

    def test_round_trip_is_encrypted(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "seen.enc")
            seen.save(KEY, {"initialized": True, "user_id": "42", "seen": ["9", "8"]}, p)
            self.assertNotIn(b'"seen"', open(p, "rb").read())
            self.assertEqual(seen.load(KEY, p)["seen"], ["9", "8"])

    def test_commit_puts_new_first_dedupes_and_caps(self):
        r = seen.commit({"initialized": False, "user_id": "42", "seen": ["5", "4"]}, ["7", "6", "5"])
        self.assertEqual(r["seen"], ["7", "6", "5", "4"])
        self.assertTrue(r["initialized"])
        big = seen.commit(seen.empty(), [str(i) for i in range(seen.CAP + 50)])
        self.assertEqual(len(big["seen"]), seen.CAP)

    def test_commit_command_marks_pending_and_keeps_user_id(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                os.environ["X_STATE_KEY"] = KEY
                with open("pending.json", "w") as f:
                    json.dump({"user_id": "42", "ids": ["3", "2"]}, f)
                import contextlib, io
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(seen.main(["commit", "pending.json"]), 0)
                r = seen.load(KEY)
            finally:
                os.chdir(cwd)
                os.environ.pop("X_STATE_KEY", None)
        self.assertEqual((r["initialized"], r["user_id"], r["seen"]), (True, "42", ["3", "2"]))


class NotSeenUntilCommitted(unittest.TestCase):
    def test_uncommitted_run_returns_the_same_items_next_time(self):
        """A run whose publish failed never commits, so the next run sees the same items."""
        all_ids = [str(1000 - i) for i in range(20)]
        record = seen.commit(seen.empty(), all_ids[3:])   # yesterday's state
        fetch, _ = pages(all_ids)
        first = items.collect_new(fetch, set(record["seen"]), first_run=False)
        # ...publish fails, nothing is committed...
        fetch, _ = pages(all_ids)
        again = items.collect_new(fetch, set(record["seen"]), first_run=False)
        self.assertEqual([t["id"] for t in first["data"]], all_ids[:3])
        self.assertEqual(first["data"], again["data"])


if __name__ == "__main__":
    unittest.main()
