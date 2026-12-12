"""Runs the analysis on a test set and prints how well it did.

  cd engine && ../.venv/bin/python -m eval.run tr-room1 tr-room2 --variants clus,pipe,full --speakers 4

variants:
  clus   voice prints of the lines, clustered (the default of the app)
  scan   clus with the overlap scan of the app (separates everything, transcribes what was missed)
  pipe   lines labelled by a diarization pipeline
  nov    pipeline labels on words, no overlap splitting
  full   pipeline labels on words and overlap splitting
"""
import argparse
import pickle
import sys
import time
from pathlib import Path

import torch

from . import data
from .metrics import confusion_text, score, table

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import worker as w  # noqa: E402

w.progress = lambda *args, **kwargs: None  # the app reads these, nobody here does

ASR = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
PIPELINE = "pyannote/speaker-diarization-community-1"


def transcript(name, wave, language, device, vad):
    """Words of a test set, cached: the speech recognizer is the slow part."""
    cache = data.HOME / name / f"words-{device}-{'vad' if vad else 'novad'}.pkl"
    if cache.exists():
        return pickle.loads(cache.read_bytes())
    words, _ = w.transcribe(torch.from_numpy(wave), language, ASR, 5, vad, device=device)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(words))
    return words


def analyze(variant, wave, words, language, speakers, device, extra=None):
    tensor = torch.from_numpy(wave)
    options = {**w.DIARIZE_DEFAULTS, "device": device, **(extra or {})}
    base = w.split_lines(words)
    for i, line in enumerate(base):
        line["id"] = f"l{i + 1}"
    lines = [dict(l) for l in base]
    if variant == "clus":
        w.assign_characters(tensor, lines, speakers, {**options, "pipeline": ""})
    elif variant == "scan":
        o = {**options, "pipeline": ""}
        lines, clean = w.transcribe_overlaps(tensor, lines, language, ASR, 5, device, o)
        w.assign_characters(tensor, lines, speakers, o, clean_waves=clean)
    elif variant == "pipe":
        w.assign_characters(tensor, lines, speakers, {**options, "pipeline": PIPELINE})
    elif variant in ("nov", "full"):
        original = w.split_overlaps
        if variant == "nov":
            w.split_overlaps = lambda wave, words, labels, *a, **k: (words, labels)
        try:
            lines = w.diarized_lines(tensor, words, language, ASR, 5, speakers, {**options, "pipeline": PIPELINE})
        finally:
            w.split_overlaps = original
    else:
        raise SystemExit(f"unknown variant {variant}")
    return [{**l, "spk": l["characterId"]} for l in lines]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sets", nargs="+", help=f"one or more of: {', '.join(data.SETS)}")
    parser.add_argument("--variants", default="clus,full")
    parser.add_argument("--speakers", type=int, default=0, help="0 lets the analysis count")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--vad", action="store_true")
    parser.add_argument("--confusion", action="store_true")
    parser.add_argument("--option", action="append", default=[], metavar="KEY=VALUE", help="analysis option, e.g. smooth=0.15 (numbers are read as numbers)")
    args = parser.parse_args()

    extra = {}
    for item in args.option:
        key, value = item.split("=", 1)
        try:
            value = float(value) if "." in value else int(value)
        except ValueError:
            pass
        extra[key] = value

    totals = {}
    for name in args.sets:
        wave, ref, language = data.load(name)
        words = transcript(name, wave, language, args.device, args.vad)
        results, lines_of = {}, {}
        for variant in args.variants.split(","):
            started = time.time()
            lines = analyze(variant, wave, words, language, args.speakers, args.device, extra)
            results[variant] = (score(ref, lines), time.time() - started)
            totals.setdefault(variant, []).append(results[variant][0])
        overlapped = sum(r[4] for r in ref)
        print(f"\n{name}: {len(wave) / 16000:.0f} s, {len(ref)} reference words ({overlapped} overlapped), "
              f"{results[next(iter(results))][0]['reference_speakers']} speakers, asked for {args.speakers}")
        print(table(results))
        if args.confusion:
            for variant, (s, _) in results.items():
                print(f"\n{variant}\n{confusion_text(s)}")

    if len(args.sets) > 1:
        print(f"\nmean of {len(args.sets)} sets" + (f", options {extra}" if extra else ""))
        for variant, scores in totals.items():
            mean = lambda f: sum(f(s) for s in scores) / len(scores)
            print(f"{variant:8} found {mean(lambda s: s['all']['found']):.3f}  right {mean(lambda s: s['all']['right_speaker']):.3f}  "
                  f"alone right {mean(lambda s: s['alone']['right_speaker'] / max(s['alone']['found'], 1e-9)):.3f}  overlap found {mean(lambda s: s['overlap']['found']):.3f}  overlap right {mean(lambda s: s['overlap']['right_speaker']):.3f}  speakers {mean(lambda s: s['speakers']):.1f}")


if __name__ == "__main__":
    main()
