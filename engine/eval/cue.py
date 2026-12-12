"""Can cheap signals point at the lines where two people talk, so the slow separator only runs there?

  cd engine && ../.venv/bin/python -m eval.cue tr-room1 en-room1 ami-es2008a ...

For each signal: the share of overlapped reference words that fall in the best X% of the speech time.
"""
import argparse

import numpy as np
import torch

from . import data
from .run import analyze, transcript, w


def run(name, speakers, device):
    wave, ref, language = data.load(name)
    words = transcript(name, wave, language, device, False)
    lines = analyze("clus", wave, words, language, speakers, device)
    tensor = torch.from_numpy(wave)
    vectors = np.stack([w.embed(w.clip(tensor, l["start"], l["end"]), w.DEFAULT_EMBEDDING) for l in lines])
    ids = sorted({l["spk"] for l in lines})
    centers = np.stack([vectors[[i for i, l in enumerate(lines) if l["spk"] == s]].mean(axis=0) for s in ids])
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    sims = np.sort(vectors @ centers.T, axis=1)[:, ::-1]
    lengths = np.array([l["end"] - l["start"] for l in lines])
    density = np.array([len(l["text"].split()) / max(l["end"] - l["start"], 0.2) for l in lines])
    signals = {
        "far from own speaker": 1 - sims[:, 0],
        "close to two speakers": sims[:, 1] - sims[:, 0],
        "short of words": -density,
        "far + two": (1 - sims[:, 0]) + (sims[:, 1] - sims[:, 0]),
    }
    over = [(s, e) for s, e, _, _, o in ref if o]
    covered = lambda line: sum(1 for s, e in over if line["start"] - 0.2 <= (s + e) / 2 <= line["end"] + 0.2)
    gain = np.array([covered(l) for l in lines])
    return signals, lengths, gain, len(over)


def recall(signal, lengths, gain, total, share):
    order = np.argsort(-signal)
    budget, used, hit = share * lengths.sum(), 0.0, 0
    for i in order:
        if used + lengths[i] > budget:
            continue
        used += lengths[i]
        hit += gain[i]
    return hit / max(total, 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sets", nargs="+")
    parser.add_argument("--speakers", type=int, default=4)
    parser.add_argument("--device", default="auto")
    args = parser.parse_args()
    table = {}
    for name in args.sets:
        signals, lengths, gain, total = run(name, args.speakers, args.device)
        for key, signal in signals.items():
            for share in (0.2, 0.3, 0.5):
                table.setdefault((key, share), []).append(recall(signal, lengths, gain, total, share))
    print("overlapped words covered when only this share of the speech time is separated (random would give the share):")
    for (key, share), values in table.items():
        print(f"{key:24} {share:.0%}: {np.mean(values):.2f}")


if __name__ == "__main__":
    main()
