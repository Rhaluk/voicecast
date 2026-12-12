"""Scoring of a transcript with speakers against reference words."""
import re
from collections import Counter

import numpy as np
from scipy.optimize import linear_sum_assignment

FILLERS = {"um", "uh", "mm", "hmm", "mhm", "mmm", "erm", "uhm", "huh", "ah", "oh", "eh", "uh-huh", "mm-hmm"}


def norm(token):
    token = token.replace("İ", "i").replace("I", "ı").lower().replace("’", "'")
    return re.sub(r"[^\w']", "", token)


def tokens(text):
    return [t for t in (norm(x) for x in text.split()) if t and t not in FILLERS]


def flag_overlaps(words):
    """Reference words (start, end, speaker, token) with a flag: somebody else speaks meanwhile."""
    words = sorted(words)
    flagged = []
    for i, (s, e, spk, tok) in enumerate(words):
        over = any(o[2] != spk and o[0] < e - 0.1 and o[1] > s + 0.1 for o in words[max(0, i - 40) : i + 40])
        flagged.append((s, e, spk, tok, over))
    return flagged


def hyp_tokens(lines):
    """Hypothesis tokens with times spread evenly over their line: (time, speaker, token)."""
    out = []
    for l in lines:
        toks = tokens(l["text"])
        for k, tok in enumerate(toks):
            out.append((l["start"] + (k + 0.5) * (l["end"] - l["start"]) / max(len(toks), 1), l["spk"], tok))
    return out


def score(ref, lines, window=1.5):
    """lines carry start, end, text and spk. ref comes from flag_overlaps.

    Every reference word is matched to the nearest hypothesis word with the same
    token. found: share of reference words matched. right_speaker: share matched
    and put on the right person, with hypothesis speakers mapped to reference
    speakers so that as many words as possible come out right."""
    hyp = hyp_tokens(lines)
    used = [False] * len(hyp)
    pairs = []  # (ref index, hypothesis speaker)
    for i, (s, e, spk, tok, over) in enumerate(ref):
        mid = (s + e) / 2
        best, best_d = None, window
        for j, (t, hs, ht) in enumerate(hyp):
            if not used[j] and ht == tok and abs(t - mid) < best_d:
                best, best_d = j, abs(t - mid)
        if best is not None:
            used[best] = True
            pairs.append((i, hyp[best][1]))
    ref_spk = sorted({r[2] for r in ref})
    hyp_spk = sorted({p[1] for p in pairs} | {l["spk"] for l in lines})
    table = np.zeros((len(hyp_spk), len(ref_spk)))
    for i, hs in pairs:
        table[hyp_spk.index(hs), ref_spk.index(ref[i][2])] += 1
    rows, cols = linear_sum_assignment(-table) if table.size else ([], [])
    mapping = {hyp_spk[r]: ref_spk[c] for r, c in zip(rows, cols)}

    def stats(select):
        idx = [i for i in range(len(ref)) if select(ref[i])]
        found = [(i, hs) for i, hs in pairs if select(ref[i])]
        right = sum(1 for i, hs in found if mapping.get(hs) == ref[i][2])
        n = max(len(idx), 1)
        return {"words": len(idx), "found": round(len(found) / n, 3), "right_speaker": round(right / n, 3)}

    confusion = {r: Counter() for r in ref_spk}
    for i, hs in pairs:
        confusion[ref[i][2]][hs] += 1
    return {
        "all": stats(lambda r: True),
        "overlap": stats(lambda r: r[4]),
        "alone": stats(lambda r: not r[4]),
        "lines": len(lines),
        "speakers": len({l["spk"] for l in lines}),
        "reference_speakers": len(ref_spk),
        "confusion": {r: dict(c) for r, c in confusion.items()},
    }


def table(results):
    """Text table of {name: (score, seconds)}."""
    head = f"{'variant':22} {'lines':>5} {'spk':>3} | {'found':>6} {'right':>6} | {'alone found':>11} | {'overlap found':>13} {'right':>6} | {'time':>5}"
    out = [head, "-" * len(head)]
    for name, (s, seconds) in results.items():
        out.append(
            f"{name:22} {s['lines']:5d} {s['speakers']:3d} | {s['all']['found']:6.2f} {s['all']['right_speaker']:6.2f} | "
            f"{s['alone']['found']:11.2f} | {s['overlap']['found']:13.2f} {s['overlap']['right_speaker']:6.2f} | {seconds:4.0f}s"
        )
    return "\n".join(out)


def confusion_text(s):
    """Reference speaker by found speaker, counts of matched words."""
    found = sorted({h for c in s["confusion"].values() for h in c})
    out = ["ref \\ found  " + " ".join(f"{h:>10}" for h in found)]
    for r, c in sorted(s["confusion"].items()):
        out.append(f"{r:12} " + " ".join(f"{c.get(h, 0):10d}" for h in found))
    return "\n".join(out)
