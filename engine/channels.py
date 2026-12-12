"""One audio channel per character, with simultaneous speech split apart.

Outside overlaps a channel is simply the vocal track during that character's
lines. Where two characters speak at once, a speech separation network splits
the mix and each side goes to the channel whose voice it resembles.
"""

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import soundfile as sf
import torch
import torchaudio
import torchaudio.functional as AF

if not hasattr(torchaudio, "list_audio_backends"):
    torchaudio.list_audio_backends = lambda: ["soundfile"]

SEPARATOR = "alibabasglab/MossFormer2_SS_16K"
RATE = 16000
CONTEXT = 1.0  # seconds around an overlap that the network also hears
MIN_OVERLAP = 0.15
MAX_PIECE = 12.0  # longer overlaps are separated in pieces, to bound memory
FADE = 0.02


# --- where they speak at once ----------------------------------------------


def overlaps(lines):
    """Stretches shared by lines of different characters: (start, end, [ids])."""
    points = sorted({t for l in lines for t in (l["start"], l["end"])})
    found = []
    for start, end in zip(points, points[1:]):
        who = sorted({l["characterId"] for l in lines if l["start"] <= start and l["end"] >= end})
        if len(who) < 2:
            continue
        if found and found[-1][2] == who and start - found[-1][1] < 1e-3:
            found[-1] = (found[-1][0], end, who)
        else:
            found.append((start, end, who))
    return [region for region in found if region[1] - region[0] >= MIN_OVERLAP]


def clean_spans(lines, character_id, regions):
    """The parts of a character's lines where nobody else speaks."""
    spans = []
    for line in lines:
        if line["characterId"] != character_id:
            continue
        at = line["start"]
        for start, end, _ in regions:
            if end <= at or start >= line["end"]:
                continue
            if start - at >= 0.3:
                spans.append((at, start))
            at = end
        if line["end"] - at >= 0.3:
            spans.append((at, line["end"]))
    return spans


# --- separation ------------------------------------------------------------


def model_folder(name):
    """A folder chosen from disk, or a Hugging Face model, downloaded if missing."""
    if Path(name).is_dir():
        return Path(name)
    from huggingface_hub import snapshot_download

    wanted = {"repo_id": name, "allow_patterns": ["last_best_checkpoint*", "hyperparams.yaml", "*.ckpt"]}
    try:
        folder = Path(snapshot_download(**wanted, local_files_only=True))
        if (folder / "last_best_checkpoint.pt").exists() or (
            (folder / "hyperparams.yaml").exists() and (folder / "masknet.ckpt").exists()
        ):
            return folder
    except Exception:
        pass
    return Path(snapshot_download(**wanted))


def load_separator(name=SEPARATOR):
    """Load a speech separator: SpeechBrain SepFormer or ClearerVoice MossFormer2."""
    folder = model_folder(name)
    if (folder / "hyperparams.yaml").exists() and (folder / "masknet.ckpt").exists():
        from speechbrain.inference.separation import SepformerSeparation

        sep = SepformerSeparation.from_hparams(source=str(folder), savedir=str(folder))
        return ("sepformer", sep.eval())

    # Only the network's own files are imported: the clearvoice package would
    # otherwise pull in its video and enhancement tools and an older numpy.
    source = Path(importlib.util.find_spec("clearvoice").origin).parent / "models" / "mossformer2_ss"
    spec = importlib.util.spec_from_file_location(
        "mossformer2_ss", source / "__init__.py", submodule_search_locations=[str(source)]
    )
    sys.modules["mossformer2_ss"] = package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)
    from mossformer2_ss.mossformer2 import MossFormer2_SS_16K

    network = MossFormer2_SS_16K(
        SimpleNamespace(
            encoder_embedding_dim=512, mossformer_sequence_dim=512, num_mossformer_layer=24,
            encoder_kernel_size=16, num_spks=2,
        )
    ).model
    state = torch.load(folder / "last_best_checkpoint.pt", map_location="cpu", weights_only=True)
    state = state.get("model", state)
    network.load_state_dict({k.removeprefix("module."): v for k, v in state.items()})
    network = network.eval()
    # The Apple or Nvidia graphics chip runs it about five times faster, with the same output.
    device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    try:
        network = network.to(device)
    except Exception as error:
        print(f"separator stays on the processor: {error}", file=sys.stderr)
        network = network.to("cpu")
    return ("mossformer2", network)


def run_mossformer(model, mix):
    """The two output tracks as numpy arrays, falling back to the processor if the graphics chip fails."""
    device = next(model.parameters()).device
    try:
        out = model(torch.from_numpy(mix)[None].to(device))
    except Exception as error:
        if device.type == "cpu":
            raise
        print(f"separation fell back to the processor: {error}", file=sys.stderr)
        model.to("cpu")
        out = model(torch.from_numpy(mix)[None])
    return [o.detach().cpu().numpy() for o in out]


def separate_pair(network, mix):
    """Two voices from a 16 kHz mono mix, at the level they have in it."""
    # One pass over the whole piece: decoding in short windows lets the two
    # outputs swap speakers halfway through.
    kind, model = network if isinstance(network, tuple) else ("mossformer2", network)
    with torch.inference_mode():
        if kind == "sepformer":
            out = model.separate_batch(torch.from_numpy(mix)[None])[0].cpu().numpy()
            voices = out[: len(mix), :2]
        else:
            voices = np.stack([o[0][: len(mix)] for o in run_mossformer(model, mix)], axis=1)
    voices = np.pad(voices, ((0, len(mix) - len(voices)), (0, 0)))
    gains = np.linalg.lstsq(voices, mix, rcond=None)[0]
    return (voices * gains).T.astype(np.float32)


# --- channels ---------------------------------------------------------------


def blend(channel, piece, at):
    """Replace channel[at:] with piece, fading in and out of what was there."""
    piece = piece[: max(len(channel) - at, 0)]
    if not len(piece):
        return
    ramp = min(int(FADE * 44100), len(piece) // 2)
    weight = np.ones(len(piece), dtype=np.float32)
    if ramp:
        weight[:ramp] = np.linspace(0, 1, ramp)
        weight[-ramp:] = np.linspace(1, 0, ramp)
    weight = weight[:, None]  # the same on every side of the stereo image
    channel[at : at + len(piece)] = channel[at : at + len(piece)] * (1 - weight) + piece[:, None] * weight


def build_channels(project_dir, lines, wave16, embed, network, progress, model=SEPARATOR):
    """Write tracks/<character>.flac for everyone.

    wave16 is the vocal track at 16 kHz, embed returns a unit voice print and
    network returns the separator named model. Returns the channels as arrays, their sample
    rate and a warning for the user (empty when all went well).
    """
    # Channels stay stereo, so they are as loud in a mix as the vocal track.
    vocals, rate = sf.read(str(project_dir / "vocals.wav"), dtype="float32", always_2d=True)
    out_dir = project_dir / "tracks"
    cache_dir = out_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    channels = {}
    for line in lines:
        channel = channels.setdefault(line["characterId"], np.zeros_like(vocals))
        a, b = int(line["start"] * rate), min(int(line["end"] * rate), len(vocals))
        channel[a:b] = vocals[a:b]

    regions = overlaps(lines)
    warning = ""
    if any(len(who) > 2 for _, _, who in regions):
        warning = "Üç veya daha fazla kişinin aynı anda konuştuğu yerler ayrılamadı."

    # Close stretches of the same two people are separated together, so that a
    # voice cannot change sides between them.
    joined = []
    for start, end, who in regions:
        if len(who) != 2:
            continue
        if joined and joined[-1][2] == who and start - joined[-1][1] < CONTEXT:
            joined[-1] = (joined[-1][0], end, who)
        else:
            joined.append((start, end, who))

    pairs = []
    for start, end, who in joined:
        count = int(np.ceil((end - start) / MAX_PIECE))
        edges = np.linspace(start, end, count + 1)
        pairs += [(float(a), float(b), who) for a, b in zip(edges, edges[1:])]

    # What each voice sounds like on its own tells the two outputs apart.
    known = {}
    for character_id in {c for _, _, who in pairs for c in who}:
        spans = clean_spans(lines, character_id, regions)
        if spans:
            known[character_id] = embed(torch.cat([wave16[int(a * RATE) : int(b * RATE)] for a, b in spans]))

    total = len(wave16) / RATE
    tag = hashlib.sha1(model.encode()).hexdigest()[:8]  # another model, other voices
    for index, (start, end, who) in enumerate(pairs):
        progress("Aynı anda konuşulan yerler ayrılıyor", (index + 0.2) / len(pairs))
        a, b = max(0.0, start - CONTEXT), min(total, end + CONTEXT)
        stored = cache_dir / f"{tag}-{int(a * 1000)}-{int(b * 1000)}.npy"
        try:
            if stored.exists():
                voices = np.load(stored)
            else:
                voices = separate_pair(network(), wave16[int(a * RATE) : int(b * RATE)].numpy().copy())
                np.save(stored, voices)
        except Exception as error:
            print(f"separation failed: {error}", file=sys.stderr)
            warning = f"Aynı anda konuşulan yerler ayrılamadı: {error}"
            continue

        prints = [embed(torch.from_numpy(v.copy())) for v in voices]
        score = lambda i, c: float(np.dot(prints[i], known[c])) if c in known else 0.0
        first, second = who
        if score(1, first) + score(0, second) > score(0, first) + score(1, second):
            voices = voices[::-1]
        # The user listened and found the two voices the wrong way round.
        if any(
            l.get("swapped") and l["characterId"] in who and l["start"] < end and l["end"] > start for l in lines
        ):
            voices = voices[::-1]

        for character_id, voice in zip(who, voices):
            piece = voice[int((start - a) * RATE) : int((end - a) * RATE)]
            piece = AF.resample(torch.from_numpy(piece.copy()), RATE, rate).numpy()
            blend(channels[character_id], piece, int(start * rate))

    for old in out_dir.glob("*.flac"):
        if old.stem not in channels:
            old.unlink()
    # FLAC: the long silences between lines take almost no space.
    for character_id, channel in channels.items():
        sf.write(str(out_dir / f"{character_id}.flac"), np.clip(channel, -1, 1), rate, subtype="PCM_16")
    return channels, rate, warning
