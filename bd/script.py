"""Validate Claude's podcast script and make it safe and clean for a speech engine.

The script is spoken, never rendered as markup, so the risks are different from the
written digest: an injected instruction could at most make the voice say odd things.
Still, the shape is checked strictly, and anything that does not belong in speech
(URLs, markdown, handles, hashtags, emoji, control characters) is removed."""
import json
import re
import sys

LIMITS = {"title": 120, "intro": 1200, "outro": 600, "segment": 5000, "total": 45000}


class Invalid(Exception):
    pass


def speakable(text: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text)
    text = re.sub(r"(?i)\b(?:https?://|www\.)\S+", "", text)   # URLs
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)        # markdown links -> text
    text = re.sub(r"<[^>]*>?", "", text)                         # HTML
    text = re.sub(r"(?m)^\s*(?:#+|[-*•]|\d+[.)])\s+", "", text)  # headings, bullets
    text = re.sub(r"[*_`~#]+", "", text)                         # emphasis, code, hashes
    text = re.sub(r"(?<!\w)@(\w+)", r"\1", text)                 # @handle -> handle
    text = re.sub("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)  # emoji
    return " ".join(text.split())


def validate(script, digest: dict) -> dict:
    """Return a cleaned script if it fits the schema, else raise Invalid(reason)."""
    if not isinstance(script, dict) or set(script) != {"title", "intro", "segments", "outro"}:
        raise Invalid("top level must be an object with exactly: title, intro, segments, outro")
    ids = [r["id"] for r in digest["items"]]
    out = {}
    for k in ("title", "intro", "outro"):
        if not isinstance(script[k], str) or not script[k].strip():
            raise Invalid(f"'{k}' must be a non-empty string")
        out[k] = speakable(script[k])
        if not out[k] or len(out[k]) > LIMITS[k]:
            raise Invalid(f"'{k}' must be at most {LIMITS[k]} characters of speech")
    segs = script["segments"]
    if not isinstance(segs, list):
        raise Invalid("'segments' must be a list")
    seen, cleaned = set(), []
    for s in segs:
        if not isinstance(s, dict) or set(s) != {"id", "text"}:
            raise Invalid("each segment needs exactly: id, text")
        if s["id"] not in ids or s["id"] in seen:
            raise Invalid("segment ids must be the digest's ids, each once")
        seen.add(s["id"])
        if not isinstance(s["text"], str):
            raise Invalid("segment text must be a string")
        text = speakable(s["text"])
        if not text or len(text) > LIMITS["segment"]:
            raise Invalid(f"segment text must be 1 to {LIMITS['segment']} characters of speech")
        cleaned.append({"id": s["id"], "text": text})
    if seen != set(ids):
        raise Invalid("the script must have one segment for every digest item")
    total = len(out["intro"]) + len(out["outro"]) + sum(len(s["text"]) for s in cleaned)
    if total > LIMITS["total"]:
        raise Invalid(f"the whole script must be at most {LIMITS['total']} characters")
    out["segments"] = cleaned
    return out


def main(argv: list) -> int:
    """script.py SCRIPT_JSON DIGEST_JSON OUT_JSON: validate and write the cleaned script."""
    with open(argv[0]) as f:
        script = json.load(f)
    with open(argv[1]) as f:
        digest = json.load(f)
    try:
        cleaned = validate(script, digest)
    except Invalid as e:
        print(f"::error::podcast script rejected: {e}")
        return 1
    with open(argv[2], "w") as f:
        json.dump(cleaned, f, indent=2)
    words = sum(len(s["text"].split()) for s in cleaned["segments"])
    print(f"script ok: {len(cleaned['segments'])} segments, about {words} words")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
