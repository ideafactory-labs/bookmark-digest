"""Voice a cleaned podcast script with Kokoro (open source, runs on the CPU) and encode
it as a mono MP3 with one chapter per story. Runs with no secrets.

Usage: python -m bd.tts SCRIPT_JSON DIGEST_JSON MODEL_DIR OUT_DIR
Writes OUT_DIR/episode.mp3 and OUT_DIR/episode.json (title, duration, chapters)."""
import json
import os
import re
import subprocess
import sys
import tempfile

VOICE = "af_heart"
PAUSE_S = 0.9          # between stories
CHUNK = 400            # characters per synthesis call, split on sentence ends
BITRATE = "64k"


def chunks(text: str, size: int = CHUNK) -> list:
    """Split speech into sentence-aligned pieces of at most `size` characters. A sentence
    longer than that is cut at word boundaries (a single over-long word is hard-cut)."""
    pieces = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        words, cur = sentence.split(), ""
        for w in words:
            while len(w) > size:
                if cur:
                    pieces.append(cur)
                    cur = ""
                pieces.append(w[:size])
                w = w[size:]
            if cur and len(cur) + 1 + len(w) > size:
                pieces.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        if cur:
            pieces.append(cur)
    out, cur = [], ""
    for p in pieces:  # pack short sentences together
        if cur and len(cur) + 1 + len(p) > size:
            out.append(cur)
            cur = p
        else:
            cur = (cur + " " + p).strip()
    if cur:
        out.append(cur)
    return out


def parts(script: dict, digest: dict) -> list:
    """(chapter title, text) in speaking order."""
    what = {r["id"]: r["what"] for r in digest["items"]}
    out = [("Intro", script["intro"])]
    for s in script["segments"]:
        title = re.sub(r"\s+", " ", what.get(s["id"], "Story"))[:100]
        out.append((title, s["text"]))
    out.append(("Outro", script["outro"]))
    return out


def ffmetadata(title: str, chapters: list) -> str:
    """FFmpeg metadata with one CHAPTER per (title, start_ms, end_ms)."""
    def esc(v):
        return re.sub(r"([=;#\\\n])", r"\\\1", v)
    lines = [";FFMETADATA1", f"title={esc(title)}", "artist=Bookmark Digest"]
    for t, start, end in chapters:
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}", f"title={esc(t)}"]
    return "\n".join(lines) + "\n"


def synthesize(script: dict, digest: dict, model_dir: str, out_dir: str, kokoro=None) -> dict:
    import numpy as np
    import soundfile as sf
    if kokoro is None:
        from kokoro_onnx import Kokoro
        kokoro = Kokoro(os.path.join(model_dir, "kokoro-v1.0.onnx"),
                        os.path.join(model_dir, "voices-v1.0.bin"))
    audio, chapters, sr = [], [], 24000
    pos = 0
    for title, text in parts(script, digest):
        start = pos
        for piece in chunks(text):
            samples, sr = kokoro.create(piece, voice=VOICE, speed=1.0, lang="en-us")
            audio.append(samples)
            pos += len(samples)
        gap = np.zeros(int(PAUSE_S * sr), dtype=np.float32)
        audio.append(gap)
        pos += len(gap)
        chapters.append((title, int(start * 1000 / sr), int(pos * 1000 / sr)))
    os.makedirs(out_dir, exist_ok=True)
    mp3 = os.path.join(out_dir, "episode.mp3")
    with tempfile.TemporaryDirectory() as d:
        wav, meta = os.path.join(d, "episode.wav"), os.path.join(d, "meta.txt")
        sf.write(wav, np.concatenate(audio), sr)
        with open(meta, "w") as f:
            f.write(ffmetadata(script["title"], chapters))
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-i", meta,
                        "-map_metadata", "1", "-map_chapters", "1", "-ac", "1",
                        "-b:a", BITRATE, "-id3v2_version", "3", mp3], check=True)
    info = {"title": script["title"], "duration_s": round(pos / sr),
            "bytes": os.path.getsize(mp3),
            "chapters": [{"title": t, "start_s": round(s / 1000)} for t, s, _ in chapters]}
    with open(os.path.join(out_dir, "episode.json"), "w") as f:
        json.dump(info, f, indent=2)
    return info


def main(argv: list) -> int:
    with open(argv[0]) as f:
        script = json.load(f)
    with open(argv[1]) as f:
        digest = json.load(f)
    info = synthesize(script, digest, argv[2], argv[3])
    print(f"episode: {info['duration_s'] // 60} min {info['duration_s'] % 60} s, "
          f"{info['bytes'] // 1024} KB, {len(info['chapters'])} chapters")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
