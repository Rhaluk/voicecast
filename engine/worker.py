"""VoiceCast audio engine.

A long running process that the Go app talks to with JSON lines:

    stdin   {"id": 1, "cmd": "analyze", "args": {...}}
    stdout  {"id": 1, "progress": {"stage": "...", "pct": 0.4}}
    stdout  {"id": 1, "result": {...}}   or   {"id": 1, "error": "..."}

Models load on first use and stay in memory.
"""

import json
import os
import sys
import traceback
import warnings
from pathlib import Path

# The protocol owns the real stdout. Anything a library prints goes to stderr.
PROTOCOL = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
os.dup2(2, 1)
sys.stdout = sys.stderr

os.environ.setdefault("PYANNOTE_METRICS_ENABLED", "0")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
warnings.filterwarnings("ignore")

import numpy as np
import soundfile as sf
import torch
import torchaudio.functional as AF

ROOT = Path(__file__).resolve().parent.parent
EMBEDDING_CHECKPOINT = ROOT / "models" / "pyannote-embedding" / "pytorch_model.bin"
SR = 16000

# Cosine distance above which two groups of lines count as different speakers.
CLUSTER_THRESHOLD = 0.70
# Lines shorter than this give unreliable embeddings, so they do not found a cluster.
MIN_ANCHOR_SECONDS = 1.5
MAX_REFERENCE_SECONDS = 60.0

VC_MODELS = {
    "openvoice": "voice_conversion_models/multilingual/multi-dataset/openvoice_v2",
    "freevc": "voice_conversion_models/multilingual/vctk/freevc24",
    "knnvc": "voice_conversion_models/multilingual/multi-dataset/knnvc",
}

_cache = {}
_request_id = 0


def send(message):
    PROTOCOL.write(json.dumps(message, ensure_ascii=False) + "\n")


def progress(stage, pct):
    send({"id": _request_id, "progress": {"stage": stage, "pct": pct}})


def cached(key, build):
    if key not in _cache:
        _cache[key] = build()
    return _cache[key]


def accelerator():
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


# --- audio helpers ---------------------------------------------------------


def read_mono(path, sr=SR):
    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    wave = torch.from_numpy(data.mean(axis=1))
    if rate != sr:
        wave = AF.resample(wave, rate, sr)
    return wave


def speech_regions(wave):
    """Speech spans in seconds, found with the Silero VAD that ships with faster-whisper."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_silence_duration_ms=300, speech_pad_ms=80)
    spans = get_speech_timestamps(wave.numpy(), options)
    return [(s["start"] / SR, s["end"] / SR) for s in spans]


# --- speaker embeddings ----------------------------------------------------


def embedder():
    def build():
        from pyannote.audio import Model

        if not EMBEDDING_CHECKPOINT.exists():
            raise RuntimeError(f"Embedding modeli bulunamadı: {EMBEDDING_CHECKPOINT}")
        model = Model.from_pretrained(str(EMBEDDING_CHECKPOINT))
        model.eval()
        return model

    return cached("embedder", build)


def embed(wave, window=3.0, hop=1.5):
    """Unit length speaker embedding of a 16 kHz mono clip, averaged over windows."""
    size, step = int(window * SR), int(hop * SR)
    if len(wave) < SR:  # the model needs some context: loop very short clips
        wave = wave.repeat(int(np.ceil(SR / max(len(wave), 1))))
    starts = range(0, max(len(wave) - size, 0) + 1, step)
    chunks = [wave[s : s + size] for s in starts]
    with torch.inference_mode():
        vectors = [embedder()(c[None, None, :])[0] for c in chunks]
    vectors = torch.stack(vectors)
    vectors = vectors / vectors.norm(dim=1, keepdim=True).clamp_min(1e-8)
    mean = vectors.mean(dim=0)
    return (mean / mean.norm().clamp_min(1e-8)).numpy()


# --- source separation -----------------------------------------------------


def separate(audio_path, out_dir):
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    model = cached("demucs", lambda: get_model("htdemucs").eval())
    data, rate = sf.read(str(audio_path), dtype="float32", always_2d=True)
    mix = torch.from_numpy(data.T.copy())
    if mix.shape[0] == 1:
        mix = mix.repeat(2, 1)
    if rate != model.samplerate:
        mix = AF.resample(mix, rate, model.samplerate)

    ref = mix.mean(0)
    mean, std = ref.mean(), ref.std().clamp_min(1e-8)
    normalized = (mix - mean) / std

    def run(device):
        with torch.inference_mode():
            return apply_model(model, normalized[None], device=device, split=True, overlap=0.25)[0]

    try:
        stems = run(accelerator())
    except Exception:
        traceback.print_exc()
        stems = run("cpu")
    stems = stems.cpu() * std + mean

    vocals = stems[model.sources.index("vocals")]
    background = mix - vocals
    sf.write(str(out_dir / "vocals.wav"), vocals.clamp(-1, 1).T.numpy(), model.samplerate)
    sf.write(str(out_dir / "background.wav"), background.clamp(-1, 1).T.numpy(), model.samplerate)


# --- transcription ---------------------------------------------------------


def transcribe(wave, language, model_name):
    from faster_whisper import WhisperModel

    model = cached(
        f"whisper:{model_name}",
        lambda: WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4),
    )
    segments, info = model.transcribe(
        wave.numpy(),
        language=language or None,
        word_timestamps=True,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    words = []
    total = max(len(wave) / SR, 1e-6)
    for segment in segments:
        for w in segment.words or []:
            words.append({"start": float(w.start), "end": float(w.end), "text": w.word})
        progress("Konuşmalar yazıya dökülüyor", 0.45 + 0.35 * min(segment.end / total, 1.0))
    return words, info.language


def split_lines(words, max_gap=0.5, max_length=12.0):
    """Group words into dubbing lines: break on sentence ends, pauses and very long runs."""
    lines, current = [], []
    for word in words:
        if current:
            gap = word["start"] - current[-1]["end"]
            ended = current[-1]["text"].rstrip().endswith((".", "?", "!", "…", "。", "？", "！"))
            too_long = word["end"] - current[0]["start"] > max_length
            if gap > max_gap or ended or too_long:
                lines.append(current)
                current = []
        current.append(word)
    if current:
        lines.append(current)
    return [
        {
            "start": round(group[0]["start"], 3),
            "end": round(group[-1]["end"], 3),
            "text": "".join(w["text"] for w in group).strip(),
        }
        for group in lines
        if group[-1]["end"] > group[0]["start"]
    ]


# --- who speaks when -------------------------------------------------------


def clip(wave, start, end):
    return wave[max(int(start * SR), 0) : max(int(end * SR), 0)]


def cluster_lines(wave, lines, num_speakers):
    """Label every line with a speaker index, using the local embedding model."""
    from sklearn.cluster import AgglomerativeClustering

    vectors = []
    for index, line in enumerate(lines):
        vectors.append(embed(clip(wave, line["start"], line["end"])))
        progress("Karakterler ayrılıyor", 0.80 + 0.15 * (index + 1) / len(lines))
    vectors = np.stack(vectors)

    lengths = np.array([l["end"] - l["start"] for l in lines])
    anchors = np.where(lengths >= MIN_ANCHOR_SECONDS)[0]
    if len(anchors) < max(num_speakers, 2):
        anchors = np.arange(len(lines))
    if len(anchors) < 2:
        return [0] * len(lines)

    if num_speakers > 0:
        clustering = AgglomerativeClustering(
            n_clusters=min(num_speakers, len(anchors)), metric="cosine", linkage="average"
        )
    else:
        clustering = AgglomerativeClustering(
            n_clusters=None, distance_threshold=CLUSTER_THRESHOLD, metric="cosine", linkage="average"
        )
    found = clustering.fit_predict(vectors[anchors])

    centroids = np.stack([vectors[anchors][found == c].mean(axis=0) for c in range(found.max() + 1)])
    centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)

    # Short or odd lines go to the closest speaker.
    labels = (vectors @ centroids.T).argmax(axis=1)
    labels[anchors] = found
    return labels.tolist()


def pyannote_labels(wave, lines, num_speakers):
    """Use pyannote's own diarization pipeline when the account may download it."""
    token_model = "pyannote/speaker-diarization-community-1"
    try:
        from pyannote.audio import Pipeline

        pipeline = cached("diarization", lambda: Pipeline.from_pretrained(token_model))
        if pipeline is None:
            return None
        kwargs = {"num_speakers": num_speakers} if num_speakers > 0 else {}
        output = pipeline({"waveform": wave[None], "sample_rate": SR}, **kwargs)
        annotation = getattr(output, "speaker_diarization", output)
        turns = [(t.start, t.end, name) for t, _, name in annotation.itertracks(yield_label=True)]
    except Exception as error:
        print(f"pyannote pipeline unavailable: {error}", file=sys.stderr)
        _cache.pop("diarization", None)
        return None

    names = sorted({name for _, _, name in turns})
    if not names:
        return None
    labels = []
    for line in lines:
        overlap = dict.fromkeys(names, 0.0)
        for start, end, name in turns:
            overlap[name] += max(0.0, min(end, line["end"]) - max(start, line["start"]))
        labels.append(names.index(max(overlap, key=overlap.get)))
    return labels


# --- character references --------------------------------------------------


def build_references(project_dir, lines):
    """For each character: a clean reference clip and a voice print."""
    vocals, rate = sf.read(str(project_dir / "vocals.wav"), dtype="float32", always_2d=True)
    vocals = vocals.mean(axis=1)
    wave = read_mono(project_dir / "vocals.wav")
    ref_dir = project_dir / "characters"
    ref_dir.mkdir(exist_ok=True)

    by_character = {}
    for line in lines:
        by_character.setdefault(line["characterId"], []).append(line)

    characters, prints = [], {}
    for character_id, own in by_character.items():
        pieces, pieces16, collected = [], [], 0.0
        for line in sorted(own, key=lambda l: l["end"] - l["start"], reverse=True):
            if collected >= MAX_REFERENCE_SECONDS:
                break
            pieces.append(vocals[int(line["start"] * rate) : int(line["end"] * rate)])
            pieces16.append(clip(wave, line["start"], line["end"]))
            collected += line["end"] - line["start"]
        path = ref_dir / f"{character_id}.wav"
        sf.write(str(path), np.concatenate(pieces), rate)
        prints[character_id] = embed(torch.cat(pieces16)).tolist()
        characters.append(
            {
                "id": character_id,
                "seconds": round(sum(l["end"] - l["start"] for l in own), 2),
                "reference": f"characters/{character_id}.wav",
            }
        )

    (project_dir / "voiceprints.json").write_text(json.dumps(prints))
    return characters


# --- commands --------------------------------------------------------------


def cmd_analyze(projectDir, numSpeakers=0, language="", model="large-v3-turbo"):
    project_dir = Path(projectDir)

    progress("Arka plan sesi ayrıştırılıyor", 0.05)
    separate(project_dir / "audio.wav", project_dir)

    progress("Konuşmalar yazıya dökülüyor", 0.45)
    wave = read_mono(project_dir / "vocals.wav")
    words, detected = transcribe(wave, language, model)
    lines = split_lines(words)
    if not lines:
        raise RuntimeError("Dosyada konuşma bulunamadı.")

    progress("Karakterler ayrılıyor", 0.80)
    labels = pyannote_labels(wave, lines, numSpeakers)
    method = "pyannote-community-1"
    if labels is None:
        labels = cluster_lines(wave, lines, numSpeakers)
        method = "embedding-clustering"

    # Number characters in the order they first speak.
    order = {}
    for index, (line, label) in enumerate(zip(lines, labels)):
        line["id"] = f"l{index + 1}"
        line["characterId"] = order.setdefault(label, f"c{len(order) + 1}")

    progress("Karakter sesleri çıkarılıyor", 0.96)
    characters = build_references(project_dir, lines)
    characters.sort(key=lambda c: int(c["id"][1:]))
    return {"language": detected, "method": method, "lines": lines, "characters": characters}


def cmd_references(projectDir, lines):
    return {"characters": build_references(Path(projectDir), lines)}


def cmd_match(projectDir, audio):
    """Compare a recording with every character. Returns the most similar first."""
    prints = json.loads((Path(projectDir) / "voiceprints.json").read_text())
    wave = read_mono(audio)
    spans = speech_regions(wave)
    if spans:
        wave = torch.cat([clip(wave, s, e) for s, e in spans])
    if len(wave) < SR // 2:
        raise RuntimeError("Kayıtta yeterli konuşma yok.")
    voice = embed(wave)
    # Rank before clipping, so the order stays right when scores are near zero.
    ranked = sorted(((float(np.dot(voice, np.array(p))), cid) for cid, p in prints.items()), reverse=True)
    return {"matches": [{"characterId": cid, "score": round(min(max(s, 0.0), 1.0), 4)} for s, cid in ranked]}


def cmd_bounds(audio):
    """Where speech starts and ends in a recording, and how loud it is (dBFS)."""
    wave = read_mono(audio)
    spans = speech_regions(wave)
    samples = wave.numpy()
    duration = len(samples) / SR
    frame = SR // 10
    rms = [np.sqrt(np.mean(samples[i : i + frame] ** 2)) for i in range(0, max(len(samples) - frame, 1), frame)]
    decibels = lambda v: float(20 * np.log10(max(float(v), 1e-6)))
    return {
        "start": spans[0][0] if spans else 0.0,
        "end": min(spans[-1][1], duration) if spans else duration,
        "duration": duration,
        "speech": bool(spans),
        "peak": decibels(np.abs(samples).max(initial=0)),
        # The level of the louder parts, which pauses do not drag down.
        "loud": decibels(np.percentile(rms, 90)) if rms else -120.0,
    }


def cmd_convert(source, reference, output, engine="openvoice"):
    """Speak the source performance with the voice of the reference clip."""
    if engine not in VC_MODELS:
        raise RuntimeError(f"Bilinmeyen dönüştürme motoru: {engine}")

    def build():
        from TTS.api import TTS

        return TTS(VC_MODELS[engine], progress_bar=False)

    progress("Ses modeli hazırlanıyor", 0.2)
    tts = cached(f"vc:{engine}", build)
    progress("Ses dönüştürülüyor", 0.6)
    tts.voice_conversion_to_file(source_wav=source, target_wav=reference, file_path=output)
    return {"output": output}


def main():
    global _request_id
    for raw in sys.stdin:
        if not raw.strip():
            continue
        try:
            request = json.loads(raw)
            _request_id = request["id"]
            handler = globals()[f"cmd_{request['cmd']}"]
            send({"id": _request_id, "result": handler(**request.get("args", {}))})
        except Exception as error:
            traceback.print_exc()
            send({"id": _request_id, "error": str(error) or type(error).__name__})


if __name__ == "__main__":
    main()
