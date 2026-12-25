"""Podcast feed and site for GitHub Pages. Runs with no secrets.

Each episode is stored as a GitHub release (tag `ep-...`) holding episode.mp3 and
episode.json. The pages job downloads the recent ones into DL_DIR/<tag>/ and this module
builds SITE_DIR: feed.xml (podcast RSS), index.html, cover.png and episodes/<tag>.mp3.
Pages serves the MP3s as audio/mpeg over HTTPS with range requests, which podcast apps need.

  python -m bd.feed finalize EPISODE_JSON DIGEST_JSON TAG   add tag, date, description
  python -m bd.feed build DL_DIR SITE_DIR BASE_URL          write the site
"""
import datetime
import email.utils
import html
import json
import os
import re
import shutil
import struct
import sys
import zlib

SHOW = "Bookmark Digest"
SUMMARY = ("A daily spoken digest of the posts and articles I bookmarked on X, "
           "summarized by Claude and read by an open-source voice.")
KEEP = 60  # newest episodes kept in the feed and on the site


def finalize(info: dict, digest: dict, tag: str, now=None) -> dict:
    """Add what the feed needs: a stable id (the release tag), a date and a description."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    whats = [re.sub(r"\s+", " ", r["what"]).strip() for r in digest["items"]]
    return {**info, "tag": tag, "published": now.isoformat(timespec="seconds"),
            "description": " • ".join(whats)[:3000]}


def _rfc2822(iso: str) -> str:
    return email.utils.format_datetime(datetime.datetime.fromisoformat(iso))


def _hms(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def feed_xml(episodes: list, base: str) -> str:
    e = html.escape
    items = []
    for ep in episodes:
        url = f"{base}episodes/{ep['tag']}.mp3"
        items.append(f"""    <item>
      <title>{e(ep['title'])}</title>
      <description>{e(ep['description'])}</description>
      <pubDate>{_rfc2822(ep['published'])}</pubDate>
      <guid isPermaLink="false">{e(ep['tag'])}</guid>
      <enclosure url="{e(url)}" length="{int(ep['bytes'])}" type="audio/mpeg"/>
      <itunes:duration>{_hms(int(ep['duration_s']))}</itunes:duration>
      <itunes:episodeType>full</itunes:episodeType>
      <itunes:explicit>false</itunes:explicit>
    </item>""")
    newest = _rfc2822(episodes[0]["published"]) if episodes else email.utils.format_datetime(
        datetime.datetime.now(datetime.timezone.utc))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{e(SHOW)}</title>
    <link>{e(base)}</link>
    <atom:link href="{e(base)}feed.xml" rel="self" type="application/rss+xml"/>
    <description>{e(SUMMARY)}</description>
    <language>en-us</language>
    <lastBuildDate>{newest}</lastBuildDate>
    <itunes:author>{e(SHOW)}</itunes:author>
    <itunes:summary>{e(SUMMARY)}</itunes:summary>
    <itunes:image href="{e(base)}cover.png"/>
    <itunes:category text="Technology"/>
    <itunes:explicit>false</itunes:explicit>
    <itunes:type>episodic</itunes:type>
{chr(10).join(items)}
  </channel>
</rss>
"""


def index_html(episodes: list, base: str) -> str:
    e = html.escape
    rows = "\n".join(
        f"""      <li><h2>{e(ep['title'])}</h2>
        <p class="meta">{e(ep['published'][:10])} · {int(ep['duration_s']) // 60} min</p>
        <audio controls preload="none" src="episodes/{e(ep['tag'])}.mp3"></audio>
        <p>{e(ep['description'])}</p></li>""" for ep in episodes)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(SHOW)}</title>
<link rel="alternate" type="application/rss+xml" title="{e(SHOW)}" href="feed.xml">
<style>
  body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 42rem; margin: 0 auto; padding: 1rem; }}
  code {{ background: #8882; padding: .1rem .3rem; border-radius: 4px; word-break: break-all; }}
  ul {{ list-style: none; padding: 0; }} li {{ border-top: 1px solid #8884; padding: .5rem 0 1rem; }}
  h2 {{ font-size: 1.1rem; margin: .5rem 0 .2rem; }} .meta {{ color: #888; margin: 0 0 .5rem; }}
  audio {{ width: 100%; }}
</style></head>
<body>
<h1>{e(SHOW)}</h1>
<p>{e(SUMMARY)}</p>
<p><b>Subscribe:</b> in your podcast app, add a show by URL and paste<br><code>{e(base)}feed.xml</code></p>
<ul>
{rows}
</ul>
</body></html>
"""


def cover_png(size: int = 1400) -> bytes:
    """A plain square cover (podcast apps want 1400-3000 px PNG or JPEG): a dark
    background with a lighter band. No text, so no font is needed."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = bytearray()
    for y in range(size):
        band = size * 0.42 < y < size * 0.58
        r, g, b = (236, 182, 72) if band else (24, 36, 64)
        rows += b"\x00" + bytes((r, g, b)) * size
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def load_episodes(dl_dir: str) -> list:
    """Episodes found in DL_DIR/<tag>/ (episode.json + episode.mp3), newest first."""
    eps = []
    for tag in sorted(os.listdir(dl_dir)) if os.path.isdir(dl_dir) else []:
        d = os.path.join(dl_dir, tag)
        meta, mp3 = os.path.join(d, "episode.json"), os.path.join(d, "episode.mp3")
        if not (os.path.isfile(meta) and os.path.isfile(mp3)):
            continue
        with open(meta) as f:
            ep = json.load(f)
        if ep.get("tag") != tag or not re.fullmatch(r"ep-[0-9A-Za-z.-]+", tag):
            continue
        ep["bytes"] = os.path.getsize(mp3)
        ep["_mp3"] = mp3
        eps.append(ep)
    eps.sort(key=lambda x: x["published"], reverse=True)
    return eps[:KEEP]


def build(dl_dir: str, site_dir: str, base: str) -> int:
    if not base.endswith("/"):
        base += "/"
    eps = load_episodes(dl_dir)
    os.makedirs(os.path.join(site_dir, "episodes"), exist_ok=True)
    for ep in eps:
        shutil.copyfile(ep["_mp3"], os.path.join(site_dir, "episodes", f"{ep['tag']}.mp3"))
    with open(os.path.join(site_dir, "feed.xml"), "w") as f:
        f.write(feed_xml(eps, base))
    with open(os.path.join(site_dir, "index.html"), "w") as f:
        f.write(index_html(eps, base))
    with open(os.path.join(site_dir, "cover.png"), "wb") as f:
        f.write(cover_png())
    open(os.path.join(site_dir, ".nojekyll"), "w").close()
    return len(eps)


def main(argv: list) -> int:
    if argv[:1] == ["finalize"] and len(argv) == 4:
        with open(argv[1]) as f:
            info = json.load(f)
        with open(argv[2]) as f:
            digest = json.load(f)
        with open(argv[1], "w") as f:
            json.dump(finalize(info, digest, argv[3]), f, indent=2)
        return 0
    if argv[:1] == ["build"] and len(argv) == 4:
        print(f"site built with {build(argv[1], argv[2], argv[3])} episode(s)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
