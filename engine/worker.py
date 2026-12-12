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
import torchaudio
import torchaudio.functional as AF

if not hasattr(torchaudio, "list_audio_backends"):
    torchaudio.list_audio_backends = lambda: ["soundfile"]

import channels

ROOT = Path(__file__).resolve().parent.parent
EMBEDDING_CHECKPOINT = ROOT / "models" / "pyannote-embedding" / "pytorch_model.bin"
SR = 16000

MAX_REFERENCE_SECONDS = 60.0
DEFAULT_EMBEDDING = "pyannote/wespeaker-voxceleb-resnet34-LM"

# What the app's settings screen can change.
DIARIZE_DEFAULTS = {
    "pipeline": "",  # a diarization pipeline; empty means compare voice prints
    "embeddingModel": DEFAULT_EMBEDDING,
    # Cosine distance above which two groups of lines are different speakers.
    "threshold": 0.70,
    # Shorter lines cannot found a character; they join the closest one. Keep it
    # low: in an argument most lines are short.
    "minSeconds": 0.4,
    # Every line counts for its length raised to this power, short ones less than long ones (k-means on
    # the voice prints). 0 goes back to grouping by the threshold and minSeconds.
    "weightPower": 1.0,
    "countBy": "silhouette",
    "maxSpeakers": 8,
    "speakerCost": 0.0,
    # Splits people who speak at the same time.
    "separatorModel": channels.SEPARATOR,
    # Its segmentation network finds where people talk together, so only those places are separated.
    # Empty, or not downloaded: every second of speech is separated, many times slower.
    "overlapDetector": "pyannote/speaker-diarization-community-1",
    # Seconds of context around each stretch the detector points at, for the separator.
    "overlapPad": 0.4,
    "device": "auto",
}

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


def accelerator(choice="auto"):
    choice = (choice or "auto").lower()
    if choice == "cpu":
        return "cpu"
    if choice == "cuda":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if choice == "mps":
        return "mps" if torch.backends.mps.is_available() else "cpu"
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def whisper_device(choice="auto"):
    dev = accelerator(choice)
    if dev in ("cuda", "mps"):
        return dev, "float16"
    return "cpu", "int8"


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


def _speech_only(wave):
    """Strip non-speech pauses symmetrically for reference and query clips.

    Falls back to the raw clip when VAD over-trims a short valid utterance.
    """
    spans = speech_regions(wave)
    if spans:
        speech = torch.cat([clip(wave, s, e) for s, e in spans])
        if len(speech) >= SR // 2:
            return speech
    return wave


def _loop_crossfade(wave, min_len):
    """Extend a short (<1 s) clip to min_len with short crossfades instead of hard clicks."""
    n = len(wave)
    if n >= min_len or n == 0:
        return wave
    fade = min(int(0.02 * SR), n // 4)
    if fade < 2:
        return wave.repeat(int(np.ceil(min_len / n)))
    out = wave.clone()
    ramp = torch.linspace(0.0, 1.0, fade, dtype=wave.dtype)
    while len(out) < min_len:
        tail = out[-fade:] * (1.0 - ramp) + wave[:fade] * ramp
        out = torch.cat([out[:-fade], tail, wave[fade:]])
    return out


# --- speaker embeddings ----------------------------------------------------


def _find_speaker_onnx(folder):
    markers = ("wespeaker", "voxceleb", "ecapa", "eres2net", "campplus", "speaker")
    dir_name = folder.name.lower()
    for p in sorted(folder.iterdir()):
        if p.is_file() and p.suffix.lower() == ".onnx":
            name = p.name.lower()
            if any(m in name or m in dir_name for m in markers):
                return p
    return None


def _onnx_embedder(onnx_path):
    import onnxruntime as ort
    from torchaudio.compliance import kaldi

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name

    def run(chunk):
        # chunk shape: (1, 1, samples) at 16 kHz
        wav = chunk[0].cpu()
        feats = kaldi.fbank(wav, num_mel_bins=80, sample_frequency=SR, dither=0.0)
        feats = feats - feats.mean(dim=0, keepdim=True)
        out = sess.run(None, {in_name: feats.unsqueeze(0).numpy().astype(np.float32)})[0]
        return torch.from_numpy(out.reshape(1, -1))

    return run


def embedder(name=DEFAULT_EMBEDDING):
    def build():
        folder = Path(name)
        if folder.is_dir():
            if (folder / "hyperparams.yaml").exists() and (folder / "embedding_model.ckpt").exists():
                from speechbrain.inference.classifiers import EncoderClassifier

                clf = EncoderClassifier.from_hparams(source=str(folder), savedir=str(folder))
                clf.eval()
                return lambda chunk: clf.encode_batch(chunk[0]).squeeze(1)
            onnx_file = _find_speaker_onnx(folder)
            if onnx_file is not None:
                return _onnx_embedder(onnx_file)

        from pyannote.audio import Model

        # The copy downloaded into models/ wins over the Hub for pyannote/embedding.
        source = name
        if name == "pyannote/embedding" and EMBEDDING_CHECKPOINT.exists():
            source = str(EMBEDDING_CHECKPOINT)
        elif os.path.isdir(name):
            source = os.path.join(name, "pytorch_model.bin")
        try:
            model = Model.from_pretrained(source)
        except Exception as error:
            raise RuntimeError(f"Ses izi modeli yüklenemedi ({name}): {error}") from error
        if model is None:
            raise RuntimeError(f"Ses izi modeline erişilemiyor: {name}")
        model.eval()
        return model

    return cached(f"embedder:{name}", build)


def embed(wave, model=DEFAULT_EMBEDDING, window=3.0, hop=1.5):
    """Unit length speaker embedding of a 16 kHz mono clip, averaged over windows."""
    size, step = int(window * SR), int(hop * SR)
    if len(wave) < SR:  # the model needs some context: extend smoothly
        wave = _loop_crossfade(wave, SR)
    starts = list(range(0, max(len(wave) - size, 0) + 1, step))
    if len(wave) > size and starts[-1] + size < len(wave):
        starts.append(len(wave) - size)
    chunks = [wave[s : s + size] for s in starts]
    network = embedder(model)
    with torch.inference_mode():
        vectors = [network(c[None, None, :])[0] for c in chunks]
    vectors = torch.stack(vectors)
    vectors = vectors / vectors.norm(dim=1, keepdim=True).clamp_min(1e-8)
    mean = vectors.mean(dim=0)
    return (mean / mean.norm().clamp_min(1e-8)).numpy()


# --- source separation -----------------------------------------------------


def separate(audio_path, out_dir, device="auto"):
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

    def run(dev):
        with torch.inference_mode():
            return apply_model(model, normalized[None], device=dev, split=True, overlap=0.25)[0]

    dev = accelerator(device)
    try:
        stems = run(dev)
    except Exception:
        if dev == "cpu":
            raise
        traceback.print_exc()
        stems = run("cpu")
    stems = stems.cpu() * std + mean

    vocals = stems[model.sources.index("vocals")]
    background = mix - vocals
    sf.write(str(out_dir / "vocals.wav"), vocals.clamp(-1, 1).T.numpy(), model.samplerate)
    sf.write(str(out_dir / "background.wav"), background.clamp(-1, 1).T.numpy(), model.samplerate)


# --- transcription ---------------------------------------------------------


def _is_transformers_whisper(model_name):
    folder = Path(model_name)
    if not folder.is_dir() or (folder / "model.bin").exists():
        return False
    cfg = folder / "config.json"
    if not cfg.exists():
        return False
    try:
        return json.loads(cfg.read_text()).get("model_type") == "whisper"
    except Exception:
        return False


def transcribe_transformers(wave, language, model_name, beam_size=5, vad=False, device="auto"):
    from transformers import pipeline as hf_pipeline

    dev = accelerator(device)

    def build():
        return hf_pipeline(
            "automatic-speech-recognition",
            model=model_name,
            device=dev if dev in ("cuda", "mps") else "cpu",
        )

    asr = cached(f"hf-whisper:{model_name}:{dev}", build)
    gen_kwargs = {"num_beams": beam_size}
    if language:
        gen_kwargs["language"] = language

    regions = speech_regions(wave) if vad else [(0.0, len(wave) / SR)]
    if not regions:
        regions = [(0.0, len(wave) / SR)]

    words = []
    total = max(len(wave) / SR, 1e-6)
    for start_s, end_s in regions:
        piece = wave[int(start_s * SR) : int(end_s * SR)].numpy()
        if len(piece) == 0:
            continue
        try:
            out = asr({"array": piece, "sampling_rate": SR}, return_timestamps="word", generate_kwargs=gen_kwargs)
        except Exception:
            out = asr({"array": piece, "sampling_rate": SR}, return_timestamps=True, generate_kwargs=gen_kwargs)
        for chunk in out.get("chunks") or []:
            ts = chunk.get("timestamp") or (0.0, 0.0)
            c0 = start_s + float(ts[0] if ts[0] is not None else 0.0)
            c1 = start_s + float(ts[1] if ts[1] is not None else c0)
            if c1 > c0 and chunk.get("text"):
                words.append({"start": c0, "end": c1, "text": chunk["text"]})
        progress("Konuşmalar yazıya dökülüyor", 0.45 + 0.35 * min(end_s / total, 1.0))
    return words, language or "tr"


def transcribe(wave, language, model_name, beam_size=5, vad=False, device="auto"):
    if _is_transformers_whisper(model_name):
        return transcribe_transformers(wave, language, model_name, beam_size, vad, device)

    from faster_whisper import WhisperModel

    dev, compute_type = whisper_device(device)

    def load(d, ct, **extra):
        kw = {"cpu_threads": os.cpu_count() or 4} if d == "cpu" else {}
        return WhisperModel(model_name, device=d, compute_type=ct, **kw, **extra)

    def build():
        for d, ct in ([(dev, compute_type), ("cpu", "int8")] if dev != "cpu" else [("cpu", "int8")]):
            try:
                try:
                    return load(d, ct, local_files_only=True)  # no network when it is already here
                except Exception:
                    return load(d, ct)
            except Exception as error:
                if "model.bin" in str(error):
                    return None
                if d != "cpu":
                    traceback.print_exc()
                    continue
                raise RuntimeError(f"Transkript modeli yüklenemedi ({model_name}): {error}") from error

    model = cached(f"whisper:{model_name}:{dev}:{compute_type}", build)
    if model is None:
        return transcribe_transformers(wave, language, model_name, beam_size, vad, device)
    segments, info = model.transcribe(
        wave.numpy(),
        language=language or None,
        word_timestamps=True,
        vad_filter=vad,
        beam_size=beam_size,
        condition_on_previous_text=False,
        # The speech filter cuts quiet or distant voices and the sentences around
        # them, so it is off by default. Without it, long silences that the model
        # fills with invented text are skipped instead.
        hallucination_silence_threshold=None if vad else 2.0,
    )
    words = []
    total = max(len(wave) / SR, 1e-6)
    for segment in segments:
        for w in segment.words or []:
            words.append({"start": float(w.start), "end": float(w.end), "text": w.word})
        progress("Konuşmalar yazıya dökülüyor", 0.45 + 0.35 * min(segment.end / total, 1.0))
    return words, info.language


def split_lines(words, max_gap=0.35, clause_gap=0.10, clause_length=1.5, max_length=8.0):
    """Group words into dubbing lines: break on sentence ends, clause pauses, gaps and long runs."""
    lines, current = [], []
    for word in words:
        if current:
            gap = word["start"] - current[-1]["end"]
            tail = current[-1]["text"].rstrip()
            ended = tail.endswith((".", "?", "!", "…", "。", "？", "！"))
            clause = tail.endswith((",", ";", ":", "،", "、", "；"))
            duration = current[-1]["end"] - current[0]["start"]
            too_long = word["end"] - current[0]["start"] > max_length
            if gap > max_gap or ended or too_long or (clause and (gap >= clause_gap or duration >= clause_length)):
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


def _merge_spans(spans, max_gap=0.5):
    merged = []
    for start, end in spans:
        if end <= start:
            continue
        if merged and start - merged[-1][1] < max_gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def overlap_hints(wave, repo, device="auto", step=0.5):
    """Stretches where the segmentation network of a diarization pipeline hears two people at once,
    or None when the network is not there. It runs hundreds of times faster than the separator,
    so the separator only has to listen where this points."""
    if not repo:
        return None
    try:
        pipeline = load_pipeline(repo, device)
        pipeline.segmentation_step = step
        scores = pipeline.get_segmentations({"waveform": wave[None].float(), "sample_rate": SR})
    except Exception:
        traceback.print_exc()
        return None
    chunks, frames, _ = scores.data.shape
    frame = scores.sliding_window.duration / frames
    votes = np.zeros(int(np.ceil(len(wave) / SR / frame)) + frames + 2)
    seen = np.zeros_like(votes)
    for chunk in range(chunks):
        first = int(round(chunk * scores.sliding_window.step / frame))
        votes[first : first + frames] += (scores.data[chunk] > 0.5).sum(axis=1) >= 2
        seen[first : first + frames] += 1
    together = votes / np.maximum(seen, 1) >= 0.5
    spans, i = [], 0
    while i < len(together):
        if not together[i]:
            i += 1
            continue
        j = i
        while j < len(together) and together[j]:
            j += 1
        spans.append((i * frame, j * frame))
        i = j
    return [(a, b) for a, b in _merge_spans(spans, max_gap=0.3) if b - a >= 0.2]


def _find_overlap_regions(wave, sep_model, embed_model, hints=None, pad=0.75):
    """Detect intervals where two distinct voices speak simultaneously.
    With hints, only the stretches around them are separated; without, all speech is."""
    total = len(wave) / SR
    if hints is not None:
        spans = _merge_spans([(max(0.0, a - pad), min(total, b + pad)) for a, b in hints], max_gap=0.5)
    else:
        spans = _merge_spans(speech_regions(wave), max_gap=0.5)
    if not spans:
        return []

    pieces = []
    for s0, s1 in spans:
        count = max(1, int(np.ceil((s1 - s0) / channels.MAX_PIECE)))
        edges = np.linspace(s0, s1, count + 1)
        pieces.extend((float(a), float(b)) for a, b in zip(edges, edges[1:]) if b - a >= 0.4)

    sep = cached(f"separator:{sep_model}", lambda: channels.load_separator(sep_model))
    found = []
    for s0, s1 in pieces:
        seg = wave[int(s0 * SR) : int(s1 * SR)].numpy().copy()
        if len(seg) < int(0.4 * SR):
            continue
        try:
            v0, v1 = channels.separate_pair(sep, seg)
        except Exception:
            traceback.print_exc()
            continue

        r0 = speech_regions(torch.from_numpy(v0))
        r1 = speech_regions(torch.from_numpy(v1))
        cands = []
        for a0, b0 in r0:
            for a1, b1 in r1:
                a, b = max(a0, a1), min(b0, b1)
                if b - a >= 0.30:
                    cands.append((a, b))
        for a, b in _merge_spans(sorted(cands), max_gap=0.4):
            i0, i1 = int(a * SR), min(len(v0), int(b * SR))
            if i1 - i0 < int(0.30 * SR):
                continue
            p0, p1 = v0[i0:i1], v1[i0:i1]
            rms0 = float(np.sqrt(np.mean(p0 * p0)))
            rms1 = float(np.sqrt(np.mean(p1 * p1)))
            if min(rms0, rms1) < 0.005 or min(rms0, rms1) / max(rms0, rms1, 1e-8) < 0.22:
                continue
            e0 = embed(torch.from_numpy(p0.copy()), embed_model)
            e1 = embed(torch.from_numpy(p1.copy()), embed_model)
            if 1.0 - float(np.dot(e0, e1)) < 0.35:
                continue
            found.append((max(0.0, s0 + a), min(total, s0 + b), s0, v0, v1))
    return found


def transcribe_overlaps(wave, base_lines, detected_lang, model, beam_size, device, options):
    """Replace mixed-audio lines inside overlaps with dual-channel transcripts."""
    hints = overlap_hints(wave, options["overlapDetector"], options.get("device", "auto"))
    regions = _find_overlap_regions(wave, options["separatorModel"], options["embeddingModel"], hints, options["overlapPad"])
    if not regions:
        return base_lines, {}

    pad = 0.25
    # One recognizer call per channel for all regions together: a call costs about a second whatever
    # its length, and a film has thousands of regions.
    cuts = []
    for ov_start, ov_end, span_start, v0, v1 in regions:
        span_dur = len(v0) / SR
        cuts.append((max(0.0, ov_start - span_start - pad), min(span_dur, ov_end - span_start + pad)))
    gap = np.zeros(int(1.0 * SR), dtype="float32")
    spoken = []  # per channel, per region: words in the time of the whole recording
    for channel in (0, 1):
        parts, starts, cursor = [], [], 0.0
        for region, (local_a, local_b) in zip(regions, cuts):
            piece = np.asarray(region[3 + channel][int(local_a * SR) : int(local_b * SR)], dtype="float32")
            starts.append(cursor)
            parts += [piece, gap]
            cursor += (len(piece) + len(gap)) / SR
        words, _ = transcribe(torch.from_numpy(np.concatenate(parts)), detected_lang, model, beam_size, vad=True, device=device)
        per_region = [[] for _ in regions]
        for word in words:
            middle = (word["start"] + word["end"]) / 2
            index = max(i for i, start in enumerate(starts) if start <= middle or i == 0)
            offset = regions[index][2] + cuts[index][0] - starts[index]
            per_region[index].append({**word, "start": word["start"] + offset, "end": word["end"] + offset})
        spoken.append(per_region)

    sep_entries = []
    accepted = []
    for index, (ov_start, ov_end, span_start, v0, v1) in enumerate(regions):
        heard = []
        for channel, v in enumerate((v0, v1)):
            found = []
            for line in split_lines(spoken[channel][index]):
                if line["end"] > ov_start - 0.1 and line["start"] < ov_end + 0.1:
                    la = max(0, int((line["start"] - span_start) * SR))
                    lb = min(len(v), int((line["end"] - span_start) * SR))
                    found.append((line, torch.from_numpy(v[la:lb].copy()) if lb > la else None))
            heard.append(found)
        texts = [" ".join(line["text"] for line, _ in found) for found in heard]
        # One voice heard twice is not an overlap.
        if not texts[0].strip() or not texts[1].strip() or same_words(*texts):
            continue
        accepted.append((ov_start, ov_end, span_start, v0, v1))
        sep_entries += heard[0] + heard[1]
    regions = accepted

    if not sep_entries:
        return base_lines, {}

    kept = []
    for line in base_lines:
        dur = max(line["end"] - line["start"], 1e-6)
        mid = 0.5 * (line["start"] + line["end"])
        replaced = any(
            (ov_s <= mid <= ov_e) or (max(0.0, min(line["end"], ov_e) - max(line["start"], ov_s)) / dur > 0.5)
            for ov_s, ov_e, _, _, _ in regions
        )
        if not replaced:
            kept.append((line, None))

    combined = kept + sep_entries
    combined.sort(key=lambda item: (item[0]["start"], item[0]["end"]))

    merged_lines = []
    clean_waves = {}
    for index, (line, clean_slice) in enumerate(combined):
        lid = f"l{index + 1}"
        entry = {"id": lid, "start": line["start"], "end": line["end"], "text": line["text"]}
        merged_lines.append(entry)
        if clean_slice is not None and len(clean_slice) > 0:
            clean_waves[lid] = clean_slice
    return merged_lines, clean_waves


def clip(wave, start, end):
    return wave[max(int(start * SR), 0) : max(int(end * SR), 0)]


def cluster_lines(wave, lines, num_speakers, options, clean_waves=None):
    """Label every line with a speaker index by comparing voice prints."""
    from sklearn.cluster import AgglomerativeClustering

    vectors = []
    for index, line in enumerate(lines):
        piece = clean_waves.get(line["id"]) if clean_waves else None
        if piece is None or len(piece) == 0:
            piece = clip(wave, line["start"], line["end"])
        vectors.append(embed(piece, options["embeddingModel"]))
        progress("Karakterler ayrılıyor", 0.80 + 0.15 * (index + 1) / len(lines))
    vectors = np.stack(vectors)

    lengths = np.array([l["end"] - l["start"] for l in lines])
    anchors = np.where(lengths >= options["minSeconds"])[0]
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
            n_clusters=None, distance_threshold=options["threshold"], metric="cosine", linkage="average"
        )
    if options["weightPower"] > 0 and (num_speakers > 1 or num_speakers == 0):
        return weighted_clusters(vectors, lengths, num_speakers, options)
    found = clustering.fit_predict(vectors[anchors])
    count = found.max() + 1

    def centers(labels, members):
        out = np.stack([vectors[members][labels[members] == c].mean(axis=0) for c in range(count)])
        return out / np.linalg.norm(out, axis=1, keepdims=True)

    # Short or odd lines go to the closest speaker.
    labels = np.zeros(len(lines), dtype=int)
    labels[anchors] = found
    scores = vectors @ centers(labels, anchors).T
    labels = scores.argmax(axis=1)
    labels[anchors] = found

    return labels.tolist()


def weighted_clusters(vectors, lengths, num_speakers, options):
    """Speakers by k-means on the voice prints of all lines, a long line counting more than a short one.
    Without a number of speakers, the number with the clearest separation is taken."""
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score

    weights = np.clip(lengths, 0.3, 3.0) ** options["weightPower"]

    def fit(k):
        return KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(vectors, sample_weight=weights)

    if num_speakers > 0:
        return fit(min(num_speakers, len(vectors))).tolist()
    if options["countBy"] == "threshold":
        # As many speakers as the longer half of the lines show at the cosine distance of the setting.
        from sklearn.cluster import AgglomerativeClustering

        longer = np.where(lengths >= np.median(lengths))[0]
        if len(longer) >= 2:
            groups = AgglomerativeClustering(
                n_clusters=None, distance_threshold=options["threshold"], metric="cosine", linkage="average"
            ).fit_predict(vectors[longer])
            return fit(min(max(int(groups.max()) + 1, 2), len(vectors))).tolist()
    best, best_score = np.zeros(len(vectors), dtype=int), -1.0
    for k in range(2, min(options["maxSpeakers"], len(vectors) - 1) + 1):
        labels = fit(k)
        if len(set(labels)) < 2:
            continue
        quality = silhouette_score(vectors, labels, metric="cosine") - options["speakerCost"] * k
        if quality > best_score:
            best, best_score = labels, quality
    return best.tolist()


def load_pipeline(name, device="auto"):
    from pyannote.audio import Pipeline

    dev = accelerator(device)

    def build():
        source = os.path.join(name, "config.yaml") if os.path.isdir(name) else name
        pipeline = Pipeline.from_pretrained(source)
        if pipeline is None:
            raise RuntimeError(f"Modele erişilemiyor: {name}")
        if dev != "cpu":
            try:
                pipeline.to(torch.device(dev))
            except Exception:
                traceback.print_exc()
        return pipeline

    return cached(f"pipeline:{name}:{dev}", build)


def pipeline_turns(wave, num_speakers, repo, device="auto"):
    """Who speaks when, from one of pyannote's own diarization pipelines.

    Returns two lists of (start, end, name): turns where only one person is
    counted at a time (for placing words), and all turns, overlaps included."""
    pipeline = load_pipeline(repo, device)
    kwargs = {"num_speakers": num_speakers} if num_speakers > 0 else {}
    output = pipeline({"waveform": wave[None], "sample_rate": SR}, **kwargs)
    everyone = getattr(output, "speaker_diarization", output)
    single = getattr(output, "exclusive_speaker_diarization", None) or everyone
    turns = lambda annotation: [(t.start, t.end, name) for t, _, name in annotation.itertracks(yield_label=True)]
    found = turns(single), turns(everyone)
    if not found[1]:
        raise RuntimeError("Model hiç konuşmacı bulamadı.")
    return found


def pipeline_labels(wave, lines, num_speakers, repo, device="auto"):
    """Label lines with one of pyannote's own diarization pipelines."""
    _, turns = pipeline_turns(wave, num_speakers, repo, device)
    names = sorted({name for _, _, name in turns})
    labels = []
    for line in lines:
        overlap = dict.fromkeys(names, 0.0)
        for start, end, name in turns:
            overlap[name] += max(0.0, min(end, line["end"]) - max(start, line["start"]))
        labels.append(names.index(max(overlap, key=overlap.get)))
    return labels


# --- words to speakers -------------------------------------------------------

OVERLAP_MIN = 0.4  # seconds two people must talk together to be split apart
NEAREST_TURN = 0.6  # a word outside every turn joins one this close


def label_words(words, turns):
    """The speaker of every word: the turn it overlaps most, else the nearest one."""
    labels = []
    for word in words:
        share = {}
        for start, end, name in turns:
            both = min(end, word["end"]) - max(start, word["start"])
            if both > 0:
                share[name] = share.get(name, 0.0) + both
        if share:
            labels.append(max(share, key=share.get))
            continue
        mid = (word["start"] + word["end"]) / 2
        near = min(turns, key=lambda t: max(t[0] - mid, mid - t[1], 0.0))
        labels.append(near[2] if max(near[0] - mid, mid - near[1], 0.0) <= NEAREST_TURN else None)
    # A word without a turn takes the speaker of the word before it, a lone
    # word between two words of one person is theirs too.
    for i, label in enumerate(labels):
        if label is None:
            labels[i] = next((l for l in reversed(labels[:i]) if l), None) or next((l for l in labels[i:] if l), None)
    for i in range(1, len(words) - 1):
        brief = words[i]["end"] - words[i]["start"] < 0.4
        if brief and labels[i - 1] == labels[i + 1] != labels[i]:
            labels[i] = labels[i - 1]
    return one_voice_per_sentence(words, labels)


def one_voice_per_sentence(words, labels, minority=0.35):
    """A sentence is said by one person. A few words at its edge that the turn
    boundaries put on somebody else go back to the main speaker."""
    start = 0
    for i in range(len(words)):
        last = i == len(words) - 1
        ends = words[i]["text"].rstrip().endswith((".", "?", "!", "…"))
        pause = not last and words[i + 1]["start"] - words[i]["end"] > 0.7
        if not (last or ends or pause):
            continue
        group = labels[start : i + 1]
        main = max(set(group), key=group.count)
        if len(group) > 2 and group.count(main) / len(group) >= 1 - minority:
            labels[start : i + 1] = [main] * len(group)
        start = i + 1
    return labels


def speaker_lines(words, labels):
    """Lines of one person each. Two people talking at once give overlapping lines."""
    by_speaker = {}
    for word, label in zip(words, labels):
        by_speaker.setdefault(label, []).append(word)
    out = []
    for label, own in by_speaker.items():
        others = sorted(w["start"] for l, ws in by_speaker.items() if l != label for w in ws)
        # Somebody else speaking in the pause between two words ends the line.
        run, runs = [], []
        for word in own:
            if run and any(run[-1]["end"] + 0.05 < t < word["start"] for t in others):
                runs.append(run)
                run = []
            run.append(word)
        if run:
            runs.append(run)
        for chunk in runs:
            out += [{**line, "speaker": label} for line in split_lines(chunk)]
    return sorted(out, key=lambda l: (l["start"], l["end"]))


def overlap_regions(turns):
    """Stretches where exactly two people speak together: (start, end, [names])."""
    points = sorted({t for s, e, _ in turns for t in (s, e)})
    found = []
    for a, b in zip(points, points[1:]):
        who = sorted({n for s, e, n in turns if s <= a and e >= b})
        if len(who) != 2:
            continue
        if found and found[-1][2] == who and a - found[-1][1] < 1e-3:
            found[-1] = (found[-1][0], b, who)
        else:
            found.append((a, b, who))
    return [r for r in found if r[1] - r[0] >= OVERLAP_MIN]


def same_words(a, b):
    """True when two transcripts say mostly the same thing (one voice heard twice)."""
    wa, wb = {x.strip(".,!?").lower() for x in a.split()}, {x.strip(".,!?").lower() for x in b.split()}
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) > 0.5


def split_overlaps(wave, words, labels, single, everyone, model, language, beam_size, embedding, options):
    """Give simultaneous speech to the right people.

    A speech recognizer writes only the louder of two voices speaking at once.
    Where the diarization finds two people together, a separation network splits
    the voices and each is transcribed on its own. Where the two halves turn out
    to say the same thing, nobody overlapped and the words stay as they were."""
    regions = overlap_regions(everyone)
    joined = []
    for start, end, who in regions:
        if joined and joined[-1][2] == who and start - joined[-1][1] < 1.0:
            joined[-1] = (joined[-1][0], end, who)
        else:
            joined.append((start, end, who))
    if not joined:
        return words, labels

    network = cached(f"separator:{options['separatorModel']}", lambda: channels.load_separator(options["separatorModel"]))
    total = len(wave) / SR
    spoken = {}
    for name in {n for _, _, who in joined for n in who}:
        # What the voice sounds like where nobody else talks.
        alone = [(s, e) for s, e, n in single if n == name and e - s >= 0.6]
        alone = [(s, e) for s, e in alone if not any(min(e, oe) - max(s, os_) > 0 for os_, oe, _ in regions)]
        if alone:
            spoken[name] = embed(torch.cat([clip(wave, s, e) for s, e in alone][:30]), embedding)

    added, taken = [], []
    for start, end, who in joined:
        pad = 1.0
        a, b = max(0.0, start - pad), min(total, end + pad)
        pieces = int(np.ceil((b - a) / channels.MAX_PIECE))
        edges = np.linspace(a, b, pieces + 1)
        for a, b in zip(edges, edges[1:]):
            try:
                voices = channels.separate_pair(network, wave[int(a * SR) : int(b * SR)].numpy().copy())
            except Exception:
                traceback.print_exc()
                continue
            prints = [embed(torch.from_numpy(v.copy()), embedding) for v in voices]
            score = lambda i, n: float(np.dot(prints[i], spoken[n])) if n in spoken else 0.0
            first, second = who
            if score(1, first) + score(0, second) > score(0, first) + score(1, second):
                voices = voices[::-1]
            heard = []
            for voice in voices:
                said, _ = transcribe(torch.from_numpy(voice.copy()), language, model, beam_size, True, device=options["device"])
                heard.append([{**w, "start": w["start"] + a, "end": w["end"] + a} for w in said])
            text = [" ".join(w["text"] for w in h) for h in heard]
            if not text[0].strip() or not text[1].strip() or same_words(*text):
                continue  # one voice only, whatever the diarization thought
            lo, hi = max(a, start), min(b, end)
            taken.append((lo, hi))
            for name, h in zip(who, heard):
                added += [(w, name) for w in h if lo - 0.05 <= (w["start"] + w["end"]) / 2 <= hi + 0.05]
    if not taken:
        return words, labels
    kept = [
        (w, l) for w, l in zip(words, labels)
        if not any(lo <= (w["start"] + w["end"]) / 2 <= hi for lo, hi in taken)
    ]
    merged = sorted(kept + added, key=lambda x: x[0]["start"])
    return [w for w, _ in merged], [l for _, l in merged]


def diarized_lines(wave, words, language, model, beam_size, num_speakers, options):
    """Lines of one speaker each, from the words and a diarization pipeline."""
    repo, device = options["pipeline"], options.get("device", "auto")
    try:
        single, everyone = pipeline_turns(wave, num_speakers, repo, device)
    except Exception as error:
        raise RuntimeError(f"Ayırma hattı kullanılamıyor ({repo}): {error}") from error
    labels = label_words(words, single)
    progress("Aynı anda konuşmalar ayrılıyor", 0.85)
    words, labels = split_overlaps(
        wave, words, labels, single, everyone, model, language, beam_size, options["embeddingModel"], options
    )
    lines = speaker_lines(words, labels)
    order = {}
    for index, line in enumerate(lines):
        line["id"] = f"l{index + 1}"
        line["characterId"] = order.setdefault(line.pop("speaker"), f"c{len(order) + 1}")
    return lines


def assign_characters(wave, lines, num_speakers, options, clean_waves=None):
    """Set characterId on every line. Returns the name of the method used."""
    pipeline = options["pipeline"]
    if pipeline:
        # Chosen by hand: fail loudly instead of quietly using something else.
        try:
            labels = pipeline_labels(wave, lines, num_speakers, pipeline, options.get("device", "auto"))
        except Exception as error:
            raise RuntimeError(f"Ayırma hattı kullanılamıyor ({pipeline}): {error}") from error
        method = pipeline
    else:
        labels = cluster_lines(wave, lines, num_speakers, options, clean_waves=clean_waves)
        method = "clustering"

    # Number characters in the order they first speak.
    order = {}
    for line, label in zip(lines, labels):
        line["characterId"] = order.setdefault(label, f"c{len(order) + 1}")
    return method


# --- character references --------------------------------------------------


def build_references(project_dir, lines, model, separator):
    """For each character: its own channel, a clean reference clip and a voice
    print. Returns the characters and a warning for the user."""
    wave = read_mono(project_dir / "vocals.wav")
    tracks, rate, warning = channels.build_channels(
        project_dir,
        lines,
        wave,
        embed=lambda piece: embed(piece, model),
        network=lambda: cached(f"separator:{separator}", lambda: channels.load_separator(separator)),
        progress=lambda stage, done: progress(stage, 0.9 + 0.08 * done),
        model=separator,
    )
    ref_dir = project_dir / "characters"
    ref_dir.mkdir(exist_ok=True)
    regions = channels.overlaps(lines)

    characters, prints = [], {}
    for character_id, track in tracks.items():
        own = [l for l in lines if l["characterId"] == character_id]
        # Prefer the moments spoken alone; separated audio only if there are none.
        spans = channels.clean_spans(lines, character_id, regions)
        if sum(b - a for a, b in spans) < 1.0:
            spans = [(l["start"], l["end"]) for l in own]
        pieces, collected = [], 0.0
        for start, end in sorted(spans, key=lambda s: s[1] - s[0], reverse=True):
            if collected >= MAX_REFERENCE_SECONDS:
                break
            pieces.append(track[int(start * rate) : int(end * rate)].mean(axis=1))
            collected += end - start
        path = ref_dir / f"{character_id}.wav"
        sf.write(str(path), np.concatenate(pieces), rate)
        prints[character_id] = embed(_speech_only(read_mono(path)), model).tolist()
        characters.append(
            {
                "id": character_id,
                "seconds": round(sum(l["end"] - l["start"] for l in own), 2),
                "reference": f"characters/{character_id}.wav",
                "track": f"tracks/{character_id}.flac",
            }
        )

    # Voice prints from different models cannot be compared, so record which.
    (project_dir / "voiceprints.json").write_text(json.dumps({"model": model, "prints": prints}))
    return characters, warning


# --- commands --------------------------------------------------------------


def finish_characters(project_dir, lines, method, options):
    progress("Karakter sesleri çıkarılıyor", 0.9)
    characters, warning = build_references(
        project_dir, lines, options["embeddingModel"], options["separatorModel"]
    )
    characters.sort(key=lambda c: int(c["id"][1:]))
    return {"method": method, "lines": lines, "characters": characters, "warning": warning}


def cmd_analyze(projectDir, numSpeakers=0, language="", model="large-v3-turbo", beamSize=5, vad=False,
                device="auto", diarize=None):
    project_dir = Path(projectDir)
    options = {**DIARIZE_DEFAULTS, **(diarize or {})}
    dev = device or options.get("device", "auto")
    options["device"] = dev

    progress("Arka plan sesi ayrıştırılıyor", 0.05)
    separate(project_dir / "audio.wav", project_dir, device=dev)

    progress("Konuşmalar yazıya dökülüyor", 0.45)
    wave = read_mono(project_dir / "vocals.wav")
    words, detected = transcribe(wave, language, model, beamSize, vad, device=dev)
    base_lines = split_lines(words)
    if not base_lines:
        raise RuntimeError("Dosyada konuşma bulunamadı.")
    for index, line in enumerate(base_lines):
        line["id"] = f"l{index + 1}"

    if options["pipeline"]:
        # Speakers first, then the words are handed to them: a line never mixes two people.
        progress("Karakterler ayrılıyor", 0.75)
        lines = diarized_lines(wave, words, detected, model, beamSize, numSpeakers, options)
        method = options["pipeline"]
    else:
        progress("Aynı anda konuşmalar taranıyor", 0.72)
        lines, clean_waves = transcribe_overlaps(wave, base_lines, detected, model, beamSize, dev, options)
        progress("Karakterler ayrılıyor", 0.80)
        method = assign_characters(wave, lines, numSpeakers, options, clean_waves=clean_waves)
    return {"language": detected, **finish_characters(project_dir, lines, method, options)}


def cmd_recluster(projectDir, lines, numSpeakers=0, diarize=None):
    """Find the characters again, keeping the transcript."""
    project_dir = Path(projectDir)
    options = {**DIARIZE_DEFAULTS, **(diarize or {})}
    progress("Karakterler ayrılıyor", 0.05)
    wave = read_mono(project_dir / "vocals.wav")
    method = assign_characters(wave, lines, numSpeakers, options)
    return finish_characters(project_dir, lines, method, options)


def voiceprints(project_dir):
    stored = json.loads((project_dir / "voiceprints.json").read_text())
    if "prints" in stored:
        return stored["model"], stored["prints"]
    return "pyannote/embedding", stored  # written by an earlier version


def calibrate_match(raw, model):
    """Map raw cosine similarity onto a model-calibrated [0, 1] scale.

    Values below the model's typical impostor p95 (`floor`) stay <= 0.20;
    values above `floor` stretch smoothly to 1.0 at `ceil`.
    """
    if raw <= 0.0:
        return 0.0
    lower = (model or "").lower()
    if any(m in lower for m in ("wespeaker", "ecapa", "eres2net", "campplus", "speechbrain")):
        floor, ceil = 0.25, 0.78
    else:
        floor, ceil = 0.22, 0.65
    if raw <= floor:
        return 0.20 * (raw / floor)
    return 0.20 + 0.80 * min(1.0, (raw - floor) / (ceil - floor))


def cmd_references(projectDir, lines, separator=channels.SEPARATOR):
    project_dir = Path(projectDir)
    model, _ = voiceprints(project_dir)
    characters, warning = build_references(project_dir, lines, model, separator)
    return {"characters": characters, "warning": warning}


def cmd_match(projectDir, audio):
    """Compare a recording with every character. Returns the most similar first."""
    model, prints = voiceprints(Path(projectDir))
    wave = _speech_only(read_mono(audio))
    if len(wave) < SR // 2:
        raise RuntimeError("Kayıtta yeterli konuşma yok.")
    voice = embed(wave, model)
    # Rank by raw cosine before calibration, so the order stays exact.
    ranked = sorted(((float(np.dot(voice, np.array(p))), cid) for cid, p in prints.items()), reverse=True)
    return {"matches": [{"characterId": cid, "score": round(calibrate_match(s, model), 4)} for s, cid in ranked]}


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
