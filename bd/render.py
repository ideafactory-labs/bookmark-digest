"""publish: validate Claude's digest.json and render it as a safe issue body.
Claude never writes a link: every URL comes from items.json."""
import datetime
import json
import os
import re
import subprocess
import sys

VERDICTS = ("skip", "skim", "worth")
ZWSP = "​"
LIMITS = {"what": 200, "gist": 1200, "why": 300, "point": 400}
POINTS = (3, 10)  # min, max key points per story


class Invalid(Exception):
    pass


def validate(digest, items_doc: dict) -> dict:
    """Return digest if it fits the strict schema, else raise Invalid(reason)."""
    ids = [i["id"] for i in items_doc["items"]]
    if not isinstance(digest, dict) or set(digest) != {"items", "top3"}:
        raise Invalid("top level must be an object with exactly: items, top3")
    rows = digest["items"]
    if not isinstance(rows, list) or len(rows) > len(ids):
        raise Invalid("items must be a list no longer than items.json")
    seen = []
    for r in rows:
        if not isinstance(r, dict) or set(r) != {"id", "what", "gist", "points", "verdict", "why"}:
            raise Invalid("each item needs exactly: id, what, gist, points, verdict, why")
        if r["id"] not in ids:
            raise Invalid("an item id is not in items.json")
        if r["id"] in seen:
            raise Invalid("duplicate item id")
        seen.append(r["id"])
        for k in ("what", "gist", "why"):
            lim = LIMITS[k]
            if not isinstance(r[k], str) or not r[k].strip() or len(r[k]) > lim:
                raise Invalid(f"item field '{k}' must be a non-empty string of at most {lim} characters")
        pts = r["points"]
        if not isinstance(pts, list) or not POINTS[0] <= len(pts) <= POINTS[1]:
            raise Invalid(f"item 'points' must be a list of {POINTS[0]} to {POINTS[1]} strings")
        if any(not isinstance(p, str) or not p.strip() or len(p) > LIMITS["point"] for p in pts):
            raise Invalid(f"each point must be a non-empty string of at most {LIMITS['point']} characters")
        if r["verdict"] not in VERDICTS:
            raise Invalid("verdict must be one of: " + ", ".join(VERDICTS))
    if set(seen) != set(ids):
        raise Invalid("digest does not cover every item in items.json")
    top = digest["top3"]
    if not isinstance(top, list) or len(top) > 3 or len(set(map(str, top))) != len(top) or any(t not in ids for t in top):
        raise Invalid("top3 must be up to 3 distinct ids from items.json")
    return digest


def clean(text: str) -> str:
    """Neutralize anything in Claude's text that could link, embed or ping."""
    text = re.sub(r"<[^>]*>?", "", text)                      # HTML (also unclosed tags)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)      # inline links -> text
    text = re.sub(r"\[([^\]]*)\]\[[^\]]*\]", r"\1", text)     # reference links -> text
    text = re.sub(r"(?im)^\s*\[[^\]]*\]:.*$", "", text)       # reference definitions
    text = re.sub(r"(?i)\b(?:https?://|www\.)\S+", "", text)  # bare URLs
    text = text.replace("[", "(").replace("]", ")")
    text = text.replace("@", "@" + ZWSP)                       # no pings
    text = re.sub(r"#(?=\d)", "#" + ZWSP, text)               # no issue references
    return " ".join(text.split())


def safe_url(url):
    """Return url encoded for use as a markdown link target, or None unless http(s)."""
    if not isinstance(url, str) or not re.match(r"(?i)https?://", url):
        return None
    url = re.sub(r"[\x00-\x1f\x7f]", "", url)
    for ch in " ()<>\"'":
        url = url.replace(ch, "%%%02X" % ord(ch))
    return url


def title(digest: dict, today: str) -> str:
    worth = sum(1 for r in digest["items"] if r["verdict"] == "worth")
    n = len(digest["items"])
    return f"Digest — {today}: {n} new bookmark{'s' if n != 1 else ''} ({worth} worth it)"


def render(digest: dict, items_doc: dict) -> str:
    by_id = {i["id"]: i for i in items_doc["items"]}
    rows = {r["id"]: r for r in digest["items"]}

    def story(i, heading=True):
        item, r = by_id[i], rows[i]
        lines = [f"### {clean(r['what'])}" if heading else f"- {clean(r['what'])}"]
        if heading:
            lines += [f"By @{ZWSP}{clean(item['author'])}", "", clean(r["gist"]), ""]
            lines += [f"- {clean(p)}" for p in r["points"]]
            if item.get("article_truncated"):
                lines += ["", "_The article was very long; this covers roughly its first 10,000 words._"]
            lines += ["", f"**Verdict: {r['verdict']}** — {clean(r['why'])}", ""]
            links = []
            for label, key in (("the post", "url"), ("the article", "article_url")):
                u = safe_url(item.get(key))
                if u:
                    links.append(f"[{label}]({u})")
            if links:
                lines.append(" · ".join(links))
                lines.append("")
        return "\n".join(lines)

    out = ["## Top 3", ""]
    out += [f"{n}. {clean(rows[i]['what'])} — **{rows[i]['verdict']}**" for n, i in enumerate(digest["top3"], 1)]
    out += ["", "## Stories", ""]
    out += [story(i["id"]) for i in items_doc["items"]]
    n = items_doc.get("skipped_videos", 0)
    out += ["---", f"{n} video bookmark{'s' if n != 1 else ''} skipped (videos come in a later step)."]
    return "\n".join(out) + "\n"


def reject_body(reason: str) -> str:
    return f"The digest was rejected by the schema check.\n\n**Reason:** {reason}\n\nNothing from the model was published."


def owner(path=".factory/agent.json") -> str:
    """The repo owner's GitHub login, from the factory's agent config. Only this login is
    ever @mentioned or assigned: GitHub always emails the assignee and anyone mentioned,
    whether or not they watch the repository, which is how the digest reaches the inbox."""
    try:
        with open(path) as f:
            login = json.load(f).get("approver", "")
    except (OSError, ValueError):
        return ""
    return login if re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", login or "") else ""


def _gh(*args, input=None):
    return subprocess.run(["gh", *args], check=True, text=True, input=input, capture_output=True).stdout


def main(items_path="work/items.json", digest_path="work/digest.json", gh=_gh,
         login=None) -> int:
    login = owner() if login is None else login
    with open(items_path) as f:
        items_doc = json.load(f)
    today = datetime.date.today().isoformat()
    try:
        with open(digest_path) as f:
            digest = validate(json.load(f), items_doc)
        t, body = title(digest, today), render(digest, items_doc)
    except (Invalid, OSError, ValueError) as e:
        reason = str(e) if isinstance(e, Invalid) else f"digest.json unreadable ({type(e).__name__})"
        t, body = f"Digest rejected — {today}", reject_body(reason)
        rejected = True
    else:
        rejected = False
    try:
        gh("label", "create", "digest", "--description", "Bookmark digest", "--force")
    except subprocess.CalledProcessError:
        pass  # label may already exist; issue create below reports real failures
    if login:
        # Added here, never taken from Claude's text (where @mentions are disarmed).
        body = f"@{login} your digest is ready.\n\n" + body
    args = ["issue", "create", "--title", t, "--label", "digest", "--body-file", "-"]
    try:
        url = gh(*args, *(["--assignee", login] if login else []), input=body)
    except subprocess.CalledProcessError:
        url = gh(*args, input=body)  # never lose a digest over an assignment problem
    print(url.strip())
    # Non-zero on rejection: the bookmarks are then not marked seen and come back next run.
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
