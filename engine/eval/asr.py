"""Which speech recognizer settings find the most words?

  cd engine && ../.venv/bin/python -m eval.asr --sets tr-room1,tr-room2 --configs turbo,large,beam1

Counts reference words found, speaker ignored. Only sets whose reference text is trustworthy make sense here:
the synthetic ones (Common Voice text) and AMI. The Real-TurnTurk transcripts have errors of their own.
"""
import argparse
import hashlib
import json
import pickle
import time

import numpy as np
import torch

from . import data
from .metrics import score
from .run import w

TURBO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
LARGE = "Systran/faster-whisper-large-v3"

# name: (model, device, options for faster-whisper's transcribe, preprocessing)
CONFIGS = {
    "turbo": (TURBO, "auto", {}, None),
    "turbo-cpu": (TURBO, "cpu", {}, None),
    "large": (LARGE, "auto", {}, None),
    "large-cpu": (LARGE, "cpu", {}, None),
    "beam1": (TURBO, "auto", {"beam_size": 1}, None),
    "beam10": (TURBO, "auto", {"beam_size": 10}, None),
    "patience": (TURBO, "auto", {"patience": 2.0}, None),
    "prompt": (TURBO, "auto", {"initial_prompt": "Merhaba, nasılsın? İyiyim, teşekkür ederim."}, None),
    "loud": (TURBO, "auto", {}, "normalize"),
    "nocontext-off": (TURBO, "auto", {"condition_on_previous_text": True}, None),
    "lowthreshold": (TURBO, "auto", {"log_prob_threshold": -2.0, "no_speech_threshold": 0.9}, None),
    "nolang": (TURBO, "auto", {"language": None}, None),
}


def transcribe(name, config, wave, language):
    model_name, device, options, prep = CONFIGS[config]
    key = hashlib.md5(json.dumps([config, model_name, device, options, prep, language], sort_keys=True).encode()).hexdigest()[:10]
    cache = data.HOME / name / f"asr-{key}.pkl"
    if cache.exists():
        return pickle.loads(cache.read_bytes()), 0.0
    from faster_whisper import WhisperModel

    dev, compute_type = w.whisper_device(device)
    model = w.cached(f"whisper:{model_name}:{dev}:{compute_type}", lambda: WhisperModel(model_name, device=dev, compute_type=compute_type))
    audio = wave.astype("float32")
    if prep == "normalize":
        audio = audio * (0.1 / max(float(np.sqrt(np.mean(audio**2))), 1e-6))
        audio = np.clip(audio, -1, 1)
    arguments = dict(language=language, word_timestamps=True, vad_filter=False, beam_size=5,
                     condition_on_previous_text=False, hallucination_silence_threshold=2.0)
    arguments.update(options)
    started = time.time()
    segments, _ = model.transcribe(audio, **arguments)
    words = [{"start": float(x.start), "end": float(x.end), "text": x.word} for s in segments for x in s.words or []]
    seconds = time.time() - started
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(words))
    return words, seconds


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sets", required=True)
    parser.add_argument("--configs", default="turbo")
    args = parser.parse_args()
    names = args.sets.split(",")
    loaded = {n: data.load(n) for n in names}
    print(f"{'config':14} {'found':>6} {'alone':>6} {'overlap':>7}   time per audio minute")
    for config in args.configs.split(","):
        found, alone, over, spent, audio = [], [], [], 0.0, 0.0
        for n in names:
            wave, ref, language = loaded[n]
            words, seconds = transcribe(n, config, wave, language)
            lines = [{"start": x["start"], "end": x["end"], "text": x["text"], "spk": "x"} for x in words]
            s = score(ref, lines)
            found.append(s["all"]["found"]); alone.append(s["alone"]["found"]); over.append(s["overlap"]["found"])
            spent += seconds; audio += len(wave) / 16000 if seconds else 0.0
        rate = f"{spent / (audio / 60):5.1f}s" if audio else "cached"
        print(f"{config:14} {np.mean(found):6.3f} {np.mean(alone):6.3f} {np.mean(over):7.3f}   {rate}")


if __name__ == "__main__":
    main()
