"""Which stage loses the words and the speakers? Each stage is run once with a perfect input.

  cd engine && ../.venv/bin/python -m eval.oracle tr-room1 tr-room2 --speakers 4

rows:
  ours-clus / ours-full   the analysis as it is (clustering, pipeline with overlap splitting)
  ours-lines+truth        our lines, each labelled with the speaker who talks most in it: what the line cutting allows
  asr+oracle-turns        our recognizer, perfect speaker turns: what the recognizer alone allows
  ref-words+pipeline      perfect words, the pipeline's turns: what the pipeline alone costs
  ref-lines+clustering    perfect lines (one per turn), our clustering: what clustering alone costs
"""
import argparse
import shutil
import time

import torch

from . import data
from .metrics import score, table
from .run import PIPELINE, analyze, transcript, w


def reference_turns(ref, gap=0.6):
    """(start, end, speaker) spans of continuous speech of each reference speaker."""
    spans = []
    for s, e, who, tok, _ in sorted(ref):
        if spans and spans[-1][2] == who and s - spans[-1][1] < gap:
            spans[-1] = (spans[-1][0], max(spans[-1][1], e), who)
        else:
            spans.append((s, e, who))
    # a speaker's span may continue after another speaker's started: merge per speaker
    merged = []
    for who in sorted({x[2] for x in spans}):
        own = sorted(x for x in spans if x[2] == who)
        cur = list(own[0])
        for s, e, _ in own[1:]:
            if s - cur[1] < gap:
                cur[1] = max(cur[1], e)
            else:
                merged.append(tuple(cur))
                cur = [s, e, who]
        merged.append(tuple(cur))
    return sorted(merged)


def reference_words(ref):
    return [{"start": s, "end": e, "text": " " + tok} for s, e, who, tok, _ in sorted(ref)], [who for _, _, who, _, _ in sorted(ref)]


def lines_from(words, labels):
    return [{**l, "spk": l["speaker"]} for l in w.speaker_lines(words, labels)]


def run(name, speakers, device, variants):
    wave, ref, language = data.load(name)
    words = transcript(name, wave, language, device, False)
    tensor = torch.from_numpy(wave)
    options = {**w.DIARIZE_DEFAULTS, "device": device}
    turns = reference_turns(ref)
    out = {}

    def timed(label, make):
        started = time.time()
        out[label] = (score(ref, make()), time.time() - started)

    if "ours" in variants:
        timed("ours-clus", lambda: analyze("clus", wave, words, language, speakers, device))
        timed("ours-full", lambda: analyze("full", wave, words, language, speakers, device))
    timed("asr+oracle-turns", lambda: lines_from(words, w.label_words(words, turns)))

    def purest():
        lines = w.split_lines(words)
        for line in lines:
            share = {}
            for a, b, who, tok, _ in ref:
                d = min(line["end"], b) - max(line["start"], a)
                if d > 0:
                    share[who] = share.get(who, 0.0) + d
            line["spk"] = max(share, key=share.get) if share else "?"
        return lines

    timed("ours-lines+truth", purest)

    ref_words, ref_who = reference_words(ref)
    exclusive, _ = w.pipeline_turns(tensor, speakers, PIPELINE, device)
    timed("ref-words+pipeline", lambda: lines_from(ref_words, w.label_words(ref_words, exclusive)))

    def clustering():
        lines = [{"id": f"r{i}", "start": s, "end": e,
                  "text": " ".join(x["text"].strip() for x, who in zip(ref_words, ref_who) if who == spk and s - 0.01 <= x["start"] and x["end"] <= e + 0.01)}
                 for i, (s, e, spk) in enumerate(turns)]
        labels = w.cluster_lines(tensor, lines, speakers, {**options, "pipeline": ""})
        return [{**l, "spk": f"c{lab}"} for l, lab in zip(lines, labels)]

    timed("ref-lines+clustering", clustering)
    return wave, ref, out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sets", nargs="+")
    parser.add_argument("--speakers", type=int, default=4)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--mean", action="store_true", help="print the mean over the sets")
    parser.add_argument("--no-ours", action="store_true", help="skip the two slow rows that run the whole analysis")
    args = parser.parse_args()
    totals = {}
    for name in args.sets:
        wave, ref, out = run(name, args.speakers, args.device, set() if args.no_ours else {"ours"})
        print(f"\n{name}: {len(wave) / 16000:.0f} s, {len(ref)} reference words ({sum(r[4] for r in ref)} overlapped), asked for {args.speakers} speakers")
        print(table(out))
        for label, (s, _) in out.items():
            totals.setdefault(label, []).append(s)
    if args.mean:
        print(f"\nmean of {len(args.sets)} sets")
        for label, scores in totals.items():
            print(f"{label:22} found {sum(s['all']['found'] for s in scores) / len(scores):.3f}  right {sum(s['all']['right_speaker'] for s in scores) / len(scores):.3f}  alone right/found {sum(s['alone']['right_speaker'] / max(s['alone']['found'], 1e-9) for s in scores) / len(scores):.3f}")


if __name__ == "__main__":
    main()
