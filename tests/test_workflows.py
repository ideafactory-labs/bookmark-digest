"""Cache entries are identified by key AND path list. The X token's entry must always
hold exactly state/x.enc in every workflow, or the saved, rotated token is not found and
the run falls back to an already-used secret (this broke the daily digest once)."""
import os
import re
import unittest

WF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "workflows")


def cache_steps(text):
    """(path value, key value) for every actions/cache step."""
    steps = re.split(r"\n\s*- (?=name:|uses:)", text)
    out = []
    for st in steps:
        if "actions/cache/" not in st:
            continue
        path = re.search(r"\n\s*path:\s*(\|\n(?:\s{12,}.*\n?)+|.*)", st)
        key = re.search(r"\n\s*key:\s*(.*)", st)
        out.append(((path.group(1) if path else "").strip(), (key.group(1) if key else "").strip()))
    return out


class TokenCache(unittest.TestCase):
    def test_token_entry_holds_only_the_token_file(self):
        found = 0
        for name in os.listdir(WF):
            with open(os.path.join(WF, name)) as f:
                for path, key in cache_steps(f.read()):
                    if key.startswith("x-state-"):
                        found += 1
                        self.assertEqual(path, "state/x.enc", f"{name}: x-state cache must hold only state/x.enc")
                    if "state/x.enc" in path:
                        self.assertTrue(key.startswith("x-state-"), f"{name}: token file cached under {key}")
        self.assertGreaterEqual(found, 4)  # restore + save in probe and digest


if __name__ == "__main__":
    unittest.main()
