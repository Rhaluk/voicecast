"""Test conversations: synthetic ones built from Common Voice clips, and AMI meeting excerpts.

Everything downloaded or built goes to VOICECAST_EVAL_DIR (default ~/.cache/voicecast-eval).
"""
import json
import os
import random
import re
import subprocess
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from itertools import groupby
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from .metrics import FILLERS, flag_overlaps, norm

SR = 16000
HOME = Path(os.environ.get("VOICECAST_EVAL_DIR", Path.home() / ".cache" / "voicecast-eval"))
SETS = json.loads((Path(__file__).parent / "sets.json").read_text())


def fetch(url, retries=8, timeout=120, headers=None):
    import time

    for attempt in range(retries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout).read()
        except Exception:
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"cannot fetch {url}")


def common_voice_rows(dataset, config="default", split="test", count=400):
    """Rows of a Common Voice dataset on the Hugging Face dataset server, cached."""
    cache = HOME / f"rows-{dataset.replace('/', '_')}-{split}-{count}.json"
    legacy = HOME / f"rows-{dataset.replace('/', '_')}-{split}.json"
    if not cache.exists() and legacy.exists() and count <= 400:
        cache = legacy
    if cache.exists():
        return json.loads(cache.read_text())
    rows = []
    for offset in range(0, count, 100):
        query = urllib.parse.urlencode(dict(dataset=dataset, config=config, split=split, offset=offset, length=100))
        page = json.loads(fetch(f"https://datasets-server.huggingface.co/rows?{query}"))
        for r in page["rows"]:
            row = r["row"]
            audio = row.get("audio") or [{}]
            rows.append({
                "i": r["row_idx"], "client": row.get("client_id") or "", "age": row.get("age") or "", "gender": row.get("gender") or "",
                "dur": row.get("duration") or 0.0, "text": row.get("transcription") or row.get("sentence") or row.get("text") or "",
                "url": audio[0].get("src", ""),
            })
    HOME.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(rows, ensure_ascii=False))
    return rows


def pick_speakers(rows, speakers, per_speaker, seed):
    """Runs of neighbouring rows with the same age and gender are taken as one person.
    Picks speakers whose age and gender differ from each other, so the reference is trustworthy."""
    if any(r.get("client") for r in rows):
        by_client = {}
        for r in rows:
            by_client.setdefault(r["client"], []).append(r)
        people = [g for g in by_client.values() if len(g) >= per_speaker]
        random.Random(seed).shuffle(people)
        if len(people) < speakers:
            raise RuntimeError("not enough clients with that many clips: use more rows")
        return {chr(ord("A") + k): [r["i"] for r in g[:per_speaker]] for k, g in enumerate(people[:speakers])}
    runs = []
    for key, group in groupby(rows, key=lambda r: (r["age"], r["gender"])):
        group = list(group)
        if key != ("", "") and len(group) >= per_speaker + 2:
            runs.append((key, group))
    rng = random.Random(seed)
    rng.shuffle(runs)
    chosen, seen = [], set()
    for key, group in runs:
        if key in seen:
            continue
        seen.add(key)
        chosen.append(group[1 : 1 + per_speaker])
        if len(chosen) == speakers:
            break
    if len(chosen) < speakers:
        raise RuntimeError("not enough distinct speakers in the rows")
    return {chr(ord("A") + k): [r["i"] for r in group] for k, group in enumerate(chosen)}


def clip(row, rows_dir):
    mp3, wav = rows_dir / f"c{row['i']}.mp3", rows_dir / f"c{row['i']}.wav"
    if not wav.exists():
        mp3.write_bytes(fetch(row["url"]))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mp3), "-ar", str(SR), "-ac", "1", str(wav)], check=True)
    x, _ = sf.read(wav, dtype="float32")
    env = np.convolve(np.abs(x), np.ones(320) / 320, "same")
    on = np.where(env > env.max() * 0.06)[0]
    x = x[on[0] : on[-1] + 1]
    return x * (0.06 / np.sqrt(np.mean(x**2)))  # equal loudness


def shared_room(mix, rng, snr_db=18.0, rt60=0.35):
    """One recorder and one room for every voice: band limit, reverb and noise on the whole mix.
    Without it each Common Voice clip keeps its own microphone, which is a free cue for clustering."""
    sos = signal.butter(4, [120, 6800], "bandpass", fs=SR, output="sos")
    mix = signal.sosfilt(sos, mix)
    t = np.arange(int(rt60 * SR)) / SR
    tail = rng.standard_normal(len(t)) * np.exp(-6.9 * t / rt60)
    ir = np.concatenate([[1.0], 0.12 * tail / np.abs(tail).max()])
    mix = signal.fftconvolve(mix, ir)[: len(mix)]
    pink = signal.lfilter([0.049922035, -0.095993537, 0.050612699, -0.004408786], [1, -2.494956002, 2.017265875, -0.522189400], rng.standard_normal(len(mix)))
    rms = np.sqrt(np.mean(mix[np.abs(mix) > 0.01] ** 2))
    pink *= rms / np.sqrt(np.mean(pink**2)) * 10 ** (-snr_db / 20)
    return mix + pink


def synthetic(name):
    """A conversation of Common Voice clips with controlled overlaps. Returns (wave path, reference words)."""
    spec = SETS[name]
    folder = HOME / name
    wav, meta = folder / "mix.wav", folder / "reference.json"
    if wav.exists() and meta.exists():
        return wav, flag_overlaps([tuple(w) for w in json.loads(meta.read_text())["words"]])
    rows = {r["i"]: r for r in common_voice_rows(spec["dataset"], split=spec.get("split", "test"), count=spec.get("rows", 400))}
    people = spec.get("picks") or pick_speakers(list(rows.values()), spec.get("speakers", 4), spec.get("clips", 6), spec["seed"])
    people = {k: list(range(v[0], v[1])) if len(v) == 2 and spec.get("picks") else v for k, v in people.items()}
    rng = random.Random(spec["seed"])
    folder.mkdir(parents=True, exist_ok=True)
    clips = {i: (who, clip(rows[i], HOME), rows[i]["text"]) for who, ids in people.items() for i in ids}

    turn = spec.get("turn", 1)  # clips said in a row by one person
    pool = {s: list(ids) for s, ids in people.items()}
    order, last = [], None
    while any(pool.values()):
        cand = [s for s in pool if pool[s] and s != last] or [s for s in pool if pool[s]]
        s = rng.choice(cand)
        order.append([pool[s].pop(0) for _ in range(min(turn, len(pool[s])))])
        last = s

    mix = np.zeros(SR * 400, dtype="float32")
    t, prev_end, words = 0.3, None, []
    for k, ids in enumerate(order):
        first = True
        for i in ids:
            who, x, text = clips[i]
            if spec.get("augment"):
                x = x * 10 ** (rng.uniform(-3, 3) / 20)
            dur = len(x) / SR
            if first and prev_end is not None:
                if k % 4 == 3 and dur > 1.6:  # every fourth turn starts while the previous one is still talking
                    t = prev_end - rng.uniform(0.8, 1.2)
                else:
                    t = prev_end + rng.uniform(0.2, 0.7)
            elif not first:
                t = prev_end + rng.uniform(0.2, 0.5)
            first = False
            a = int(t * SR)
            mix[a : a + len(x)] += x
            toks = re.findall(r"[\w']+", text.replace("İ", "i").replace("I", "ı").lower())
            for j, w in enumerate(toks):
                words.append((t + j * dur / len(toks), t + (j + 1) * dur / len(toks), who, w))
            prev_end = t + dur
    mix = mix[: int((prev_end + 0.3) * SR)]
    if spec.get("augment"):
        mix = shared_room(mix, np.random.default_rng(spec["seed"]))
    sf.write(wav, np.clip(mix, -1, 1), SR)
    meta.write_text(json.dumps({"words": words, "order": [[i, clips[i][0], clips[i][2]] for ids in order for i in ids]}, ensure_ascii=False))
    return wav, flag_overlaps(words)


AMI = "https://groups.inf.ed.ac.uk/ami/AMICorpusMirror/amicorpus"


def ami_audio(meeting, start, length):
    """Mixed headset audio of an AMI meeting excerpt, fetched in small ranges (the server refuses big ones)."""
    wav = HOME / f"{meeting}-{start}-{length}.wav"
    if wav.exists():
        return wav
    HOME.mkdir(parents=True, exist_ok=True)
    url = f"{AMI}/{meeting}/audio/{meeting}.Mix-Headset.wav"
    a, end, step = 44 + start * 32000, 44 + (start + length) * 32000, 400_000
    raw = HOME / f"{meeting}-{start}-{length}.raw"
    with open(raw, "wb") as out:
        while a < end:
            b = min(a + step, end) - 1
            out.write(fetch(url, headers={"Range": f"bytes={a}-{b}"}))
            a = b + 1
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", str(raw), str(wav)], check=True)
    raw.unlink()
    return wav


ANNOTATIONS = "https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip"


def ami_words(meeting):
    """Downloads the word annotations of one meeting from the remote annotation zip, reading only what it needs."""
    import io
    import zipfile

    folder = HOME / "ami-words"
    if all((folder / f"{meeting}.{who}.words.xml").exists() for who in "ABCD"):
        return

    class Remote(io.RawIOBase):
        def __init__(self):
            self.pos = 0
            self.size = int(urllib.request.urlopen(urllib.request.Request(ANNOTATIONS, method="HEAD")).headers["Content-Length"])

        def seekable(self):
            return True

        def readable(self):
            return True

        def tell(self):
            return self.pos

        def seek(self, offset, whence=0):
            self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
            return self.pos

        def readinto(self, buffer):
            n = min(len(buffer), self.size - self.pos)
            if n <= 0:
                return 0
            data = fetch(ANNOTATIONS, headers={"Range": f"bytes={self.pos}-{self.pos + n - 1}"}, timeout=600)
            buffer[: len(data)] = data
            self.pos += len(data)
            return len(data)

    folder.mkdir(parents=True, exist_ok=True)
    archive = zipfile.ZipFile(io.BufferedReader(Remote(), buffer_size=1 << 16))
    for name in archive.namelist():
        base = name.rsplit("/", 1)[-1]
        if base.startswith(f"{meeting}.") and base.endswith(".words.xml"):
            (folder / base).write_bytes(archive.read(name))


def ami_reference(meeting, t0, t1):
    """Reference words of an AMI excerpt from the manual word annotations, times relative to t0.
    """
    ami_words(meeting)
    out = []
    for who in "ABCD":
        path = HOME / "ami-words" / f"{meeting}.{who}.words.xml"
        if not path.exists():
            continue
        for w in ET.parse(path).getroot():
            if not (w.tag.endswith("}w") or w.tag == "w") or w.get("punc") == "true" or w.get("starttime") is None:
                continue
            s, e, tok = float(w.get("starttime")), float(w.get("endtime")), norm(w.text or "")
            if tok and tok not in FILLERS and s >= t0 and e <= t1:
                out.append((s - t0, e - t0, who, tok))
    return flag_overlaps(out)


TURNTURK = "https://huggingface.co/datasets/tugrulbayrak/Real-TurnTurk/resolve/main"


def turnturk(spec):
    """An excerpt of a real Turkish video call (Real-TurnTurk, Apache-2.0), two people each on their own
    recording. The excerpt is their two channels mixed, the reference is the transcript with its speaker labels.
    Returns (wave path, reference words); the words of a segment are spread evenly over its time."""
    import csv

    rec, start, length = spec["rec"], spec["start"], spec["length"]
    folder = HOME / "turnturk" / rec
    folder.mkdir(parents=True, exist_ok=True)
    wav = folder / f"mix-{start}-{length}.wav"
    text = folder / f"{rec}__text.csv"
    if not text.exists():
        text.write_bytes(fetch(f"{TURNTURK}/{rec}/{rec}__text.csv"))
    people = {}
    for row in csv.DictReader(text.open(encoding="utf-8")):
        people.setdefault(row["speaker"], []).append(row)
    if not wav.exists():
        tracks = []
        for side, person in zip("LR", spec["people"]):
            source = folder / f"{rec}__{side}_{person}.webm"
            if not source.exists():
                source.write_bytes(fetch(f"{TURNTURK}/{rec}/{rec}__{side}_{person}.webm", timeout=600))
            pcm = folder / f"{side}-{start}-{length}.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", str(length), "-i", str(source),
                            "-ar", str(SR), "-ac", "1", str(pcm)], check=True)
            tracks.append(sf.read(pcm, dtype="float32")[0])
        n = min(len(t) for t in tracks)
        mix = sum(t[:n] for t in tracks)
        sf.write(wav, np.clip(mix / max(1.0, float(np.abs(mix).max())), -1, 1), SR)

    def seconds(stamp):
        h, m, sec = stamp.split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)

    words = []
    for person, rows in people.items():
        for row in rows:
            a, b = seconds(row["start_time"]) - start, seconds(row["end_time"]) - start
            if b <= 0 or a >= length:
                continue
            toks = re.findall(r"[\w']+", row["text"].replace("İ", "i").replace("I", "ı").lower())
            for j, tok in enumerate(toks):
                words.append((a + j * (b - a) / len(toks), a + (j + 1) * (b - a) / len(toks), person, tok))
    return wav, flag_overlaps(words)


def load(name):
    """(wave, reference, language) of a named test set."""
    spec = SETS[name]
    if spec["kind"] == "ami":
        wav = ami_audio(spec["meeting"], spec["start"], spec["length"])
        ref = ami_reference(spec["meeting"], spec["start"], spec["start"] + spec["length"])
    elif spec["kind"] == "turnturk":
        wav, ref = turnturk(spec)
    else:
        wav, ref = synthetic(name)
    wave, _ = sf.read(wav, dtype="float32")
    return wave, ref, spec["language"]
