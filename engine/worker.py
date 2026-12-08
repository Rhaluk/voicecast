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
DEFAULT_EMBEDDING = "pyannote/embedding"

# What the app's settings screen can change.
DIARIZE_DEFAULTS = {
    "pipeline": "",  # a diarization pipeline; empty means compare voice prints
    "embeddingModel": DEFAULT_EMBEDDING,
    # Cosine distance above which two groups of lines are different speakers.
    "threshold": 0.8,
    # Shorter lines cannot found a character; they join the closest one. Keep it
    # low: in an argument most lines are short.
    "minSeconds": 0.4,
    # Splits people who speak at the same time.
    "separatorModel": channels.SEPARATOR,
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

        # The copy downloaded into models/ wins over the Hub for the default.
        source = name
        if name == DEFAULT_EMBEDDING and EMBEDDING_CHECKPOINT.exists():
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
    if len(wave) < SR:  # the model needs some context: loop very short clips
        wave = wave.repeat(int(np.ceil(SR / max(len(wave), 1))))
    starts = range(0, max(len(wave) - size, 0) + 1, step)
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


def transcribe_transformers(wave, language, model_name, beam_size=5, vad=True, hints="", device="auto"):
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


def transcribe(wave, language, model_name, beam_size=5, vad=True, hints="", device="auto"):
    if _is_transformers_whisper(model_name):
        return transcribe_transformers(wave, language, model_name, beam_size, vad, hints, device)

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
        return transcribe_transformers(wave, language, model_name, beam_size, vad, hints, device)
    segments, info = model.transcribe(
        wave.numpy(),
        language=language or None,
        word_timestamps=True,
        vad_filter=vad,
        beam_size=beam_size,
        hotwords=hints or None,
        condition_on_previous_text=False,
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


def clip(wave, start, end):
    return wave[max(int(start * SR), 0) : max(int(end * SR), 0)]


def cluster_lines(wave, lines, num_speakers, options):
    """Label every line with a speaker index by comparing voice prints."""
    from sklearn.cluster import AgglomerativeClustering

    vectors = []
    for index, line in enumerate(lines):
        vectors.append(embed(clip(wave, line["start"], line["end"]), options["embeddingModel"]))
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
    found = clustering.fit_predict(vectors[anchors])

    centroids = np.stack([vectors[anchors][found == c].mean(axis=0) for c in range(found.max() + 1)])
    centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)

    # Short or odd lines go to the closest speaker.
    labels = (vectors @ centroids.T).argmax(axis=1)
    labels[anchors] = found
    return labels.tolist()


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


def pipeline_labels(wave, lines, num_speakers, repo, device="auto"):
    """Label lines with one of pyannote's own diarization pipelines."""
    pipeline = load_pipeline(repo, device)
    kwargs = {"num_speakers": num_speakers} if num_speakers > 0 else {}
    output = pipeline({"waveform": wave[None], "sample_rate": SR}, **kwargs)
    annotation = getattr(output, "speaker_diarization", output)
    turns = [(t.start, t.end, name) for t, _, name in annotation.itertracks(yield_label=True)]

    names = sorted({name for _, _, name in turns})
    if not names:
        raise RuntimeError("Model hiç konuşmacı bulamadı.")
    labels = []
    for line in lines:
        overlap = dict.fromkeys(names, 0.0)
        for start, end, name in turns:
            overlap[name] += max(0.0, min(end, line["end"]) - max(start, line["start"]))
        labels.append(names.index(max(overlap, key=overlap.get)))
    return labels


def assign_characters(wave, lines, num_speakers, options):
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
        labels = cluster_lines(wave, lines, num_speakers, options)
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
        prints[character_id] = embed(read_mono(path), model).tolist()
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


def cmd_analyze(projectDir, numSpeakers=0, language="", model="large-v3-turbo", beamSize=5, vad=True,
                hints="", device="auto", diarize=None):
    project_dir = Path(projectDir)
    options = {**DIARIZE_DEFAULTS, **(diarize or {})}
    dev = device or options.get("device", "auto")
    options["device"] = dev

    progress("Arka plan sesi ayrıştırılıyor", 0.05)
    separate(project_dir / "audio.wav", project_dir, device=dev)

    progress("Konuşmalar yazıya dökülüyor", 0.45)
    wave = read_mono(project_dir / "vocals.wav")
    words, detected = transcribe(wave, language, model, beamSize, vad, hints, device=dev)
    lines = split_lines(words)
    if not lines:
        raise RuntimeError("Dosyada konuşma bulunamadı.")
    for index, line in enumerate(lines):
        line["id"] = f"l{index + 1}"

    progress("Karakterler ayrılıyor", 0.80)
    method = assign_characters(wave, lines, numSpeakers, options)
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
    return DEFAULT_EMBEDDING, stored  # written by an earlier version


def cmd_references(projectDir, lines, separator=channels.SEPARATOR):
    project_dir = Path(projectDir)
    model, _ = voiceprints(project_dir)
    characters, warning = build_references(project_dir, lines, model, separator)
    return {"characters": characters, "warning": warning}


def cmd_match(projectDir, audio):
    """Compare a recording with every character. Returns the most similar first."""
    model, prints = voiceprints(Path(projectDir))
    wave = read_mono(audio)
    spans = speech_regions(wave)
    if spans:
        wave = torch.cat([clip(wave, s, e) for s, e in spans])
    if len(wave) < SR // 2:
        raise RuntimeError("Kayıtta yeterli konuşma yok.")
    voice = embed(wave, model)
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
