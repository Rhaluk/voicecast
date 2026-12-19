<script lang="ts">
  // Keyless YouTube preview & range downloader built on the official IFrame
  // Player API (www-widgetapi.js). No YouTube Data API key is stored or requested.
  import { onMount, untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import PlaybackSpeed from "./PlaybackSpeed.svelte";
  import { Service, asProject, clock, notify, run, type Project } from "./app.svelte";
  import { t } from "./i18n.svelte";
  import { PLAYBACK_RATES } from "./player.svelte";
  import { extractYouTubeId, fetchYouTubeMeta, loadYouTubeAPI, type YTPlayer } from "./youtube";

  let {
    initialId,
    onclose,
    onopenproject,
  }: {
    initialId: string;
    onclose: () => void;
    onopenproject: (project: Project) => void;
  } = $props();

  const MIN_RANGE = 0.5;

  let videoId = $state(untrack(() => initialId));
  let urlInput = $state(untrack(() => `https://www.youtube.com/watch?v=${initialId}`));
  let inputError = $state("");

  let hostEl: HTMLDivElement;
  let bar = $state<HTMLDivElement | null>(null);
  let yt: YTPlayer | null = null;
  let ready = $state(false);
  let loading = $state(true);
  let playerError = $state("");
  let playing = $state(false);
  let muted = $state(false);
  let time = $state(0);
  let duration = $state(0);
  let rate = $state(1);
  let rateNotice = $state("");
  let meta = $state<{ title: string; author: string } | null>(null);

  // Range selection for downloading only a specific clip.
  let rangeStart = $state(0);
  let rangeEnd = $state(0);
  let rangeListening = $state(false);
  let audioOnly = $state(false);
  let drag = $state<"" | "start" | "end">("");
  let editing = $state<"" | "start" | "end">("");
  let startText = $state("0:00.0");
  let endText = $state("0:00.0");

  let timer: ReturnType<typeof setInterval> | undefined;
  let destroyed = false;

  const span = $derived(Math.max(0, rangeEnd - rangeStart));
  const canDownload = $derived(ready && duration > 0 && span >= MIN_RANGE);

  const clamp = (value: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, value));
  const snap = (seconds: number) => Math.round(seconds * 10) / 10;
  const percent = (seconds: number) => (duration > 0 ? clamp((seconds / duration) * 100, 0, 100) : 0);

  function setStart(value: number) {
    if (duration <= 0) return;
    rangeStart = clamp(snap(value), 0, Math.max(0, rangeEnd - MIN_RANGE));
  }

  function setEnd(value: number) {
    if (duration <= 0) return;
    rangeEnd = clamp(snap(value), Math.min(rangeStart + MIN_RANGE, duration), duration);
  }

  function resetRange(total = duration) {
    rangeStart = 0;
    rangeEnd = total;
  }

  function parseClock(text: string): number | null {
    const trimmed = text.trim().replace(",", ".");
    if (!trimmed) return null;
    const parts = trimmed.split(":");
    if (parts.length > 3) return null;
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      const ok = i === parts.length - 1 ? /^\d+(?:\.\d+)?$/.test(part) : /^\d+$/.test(part);
      if (!ok) return null;
    }
    return parts.reduce((sum, part) => sum * 60 + Number(part), 0);
  }

  function commit(which: "start" | "end") {
    const value = parseClock(which === "start" ? startText : endText);
    if (value !== null) {
      if (which === "start" && value <= rangeEnd - MIN_RANGE) setStart(value);
      else if (which === "end" && value >= rangeStart + MIN_RANGE && value <= duration) setEnd(value);
    }
    editing = "";
  }

  function commitKey(event: KeyboardEvent) {
    if (event.key === "Enter") (event.currentTarget as HTMLInputElement).blur();
  }

  function grab(event: PointerEvent, which: "start" | "end") {
    event.preventDefault();
    drag = which;
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  function slide(event: PointerEvent) {
    const box = bar?.getBoundingClientRect();
    if (!drag || !box || duration <= 0) return;
    const seconds = clamp(((event.clientX - box.left) / box.width) * duration, 0, duration);
    if (drag === "start") setStart(seconds);
    else setEnd(seconds);
  }

  function drop(event: PointerEvent) {
    if (!drag) return;
    drag = "";
    const handle = event.currentTarget as HTMLElement;
    if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
  }

  function errorMessage(code: number): string {
    switch (code) {
      case 2:
        return t("Invalid YouTube video ID.", "Geçersiz YouTube video kimliği.");
      case 5:
        return t("The video could not be played in this player.", "Video bu oynatıcıda oynatılamadı.");
      case 100:
        return t("Video not found or private.", "Video bulunamadı veya gizli.");
      case 101:
      case 150:
        return t(
          "The video owner has disabled playback outside YouTube.",
          "Video sahibi YouTube dışında oynatmayı devre dışı bırakmış.",
        );
      default:
        return t(`YouTube playback error (code ${code}).`, `YouTube oynatma hatası (kod ${code}).`);
    }
  }

  function refreshMeta(id: string) {
    meta = null;
    fetchYouTubeMeta(id).then((found) => {
      if (!destroyed && videoId === id) meta = found;
    });
  }

  function syncTick() {
    if (!yt || !ready) return;
    try {
      const cur = yt.getCurrentTime();
      const dur = yt.getDuration();
      if (Number.isFinite(cur)) time = cur;
      if (Number.isFinite(dur) && dur > 0) {
        if (duration === 0 || rangeEnd === 0 || rangeEnd > dur) {
          duration = dur;
          resetRange(dur);
        } else {
          duration = dur;
        }
      }
      muted = yt.isMuted();
      if (rangeListening && time >= rangeEnd) {
        rangeListening = false;
        yt.pauseVideo();
      }
    } catch {
      // Ignore transient reads while the iframe reloads.
    }
  }

  async function mountPlayer(id: string) {
    loading = true;
    ready = false;
    playerError = "";
    rateNotice = "";
    rangeListening = false;
    duration = 0;
    rangeStart = 0;
    rangeEnd = 0;
    refreshMeta(id);

    try {
      const YT = await loadYouTubeAPI();
      if (destroyed) return;

      if (yt) {
        yt.destroy();
        yt = null;
      }
      hostEl.innerHTML = "";
      const slot = document.createElement("div");
      hostEl.appendChild(slot);

      yt = new YT.Player(slot, {
        videoId: id,
        host: "https://www.youtube-nocookie.com",
        width: "100%",
        height: "100%",
        playerVars: {
          autoplay: 1,
          rel: 0,
          modestbranding: 1,
          playsinline: 1,
        },
        events: {
          onReady: (event) => {
            if (destroyed) return;
            ready = true;
            loading = false;
            const dur = event.target.getDuration() || 0;
            duration = dur;
            if (dur > 0) resetRange(dur);
            muted = event.target.isMuted();
            if (rate !== 1) applyRate(rate);
            clearInterval(timer);
            timer = setInterval(syncTick, 150);
          },
          onStateChange: (event) => {
            if (destroyed) return;
            playing = event.data === YT.PlayerState.PLAYING;
            if (!playing) rangeListening = false;
            if (event.data === YT.PlayerState.PLAYING || event.data === YT.PlayerState.PAUSED) {
              loading = false;
              syncTick();
            }
          },
          onPlaybackRateChange: (event) => {
            if (destroyed) return;
            rate = event.data;
          },
          onError: (event) => {
            if (destroyed) return;
            loading = false;
            playing = false;
            rangeListening = false;
            playerError = errorMessage(event.data);
          },
        },
      });
    } catch {
      if (destroyed) return;
      loading = false;
      playerError = t(
        "Could not connect to YouTube Player API. Check your internet connection.",
        "YouTube oynatıcı API'sine bağlanılamadı. İnternet bağlantınızı kontrol edin.",
      );
    }
  }

  onMount(() => {
    mountPlayer(videoId);
    return () => {
      destroyed = true;
      clearInterval(timer);
      try {
        yt?.destroy();
      } catch {}
      yt = null;
    };
  });

  $effect(() => {
    const value = rangeStart;
    if (editing !== "start") startText = clock(value);
  });

  $effect(() => {
    const value = rangeEnd;
    if (editing !== "end") endText = clock(value);
  });

  function applyRate(next: number) {
    rateNotice = "";
    if (!yt || !ready) {
      rate = next;
      return;
    }
    const supported = yt.getAvailablePlaybackRates?.() ?? [];
    const maxSupported = supported.length ? Math.max(...supported) : 2;
    const chosen = supported.length && next > maxSupported ? maxSupported : next;
    yt.setPlaybackRate(chosen);
    rate = chosen;
    if (next > maxSupported) {
      rateNotice = t(
        `YouTube IFrame player supports up to ${maxSupported}× speed.`,
        `YouTube gömülü oynatıcısı en fazla ${maxSupported}× hızı destekliyor.`,
      );
    }
  }

  function stepRate(delta: -1 | 1) {
    const current = PLAYBACK_RATES.findIndex((r) => r >= rate);
    const index = current === -1 ? PLAYBACK_RATES.length - 1 : current;
    const next = PLAYBACK_RATES[Math.min(PLAYBACK_RATES.length - 1, Math.max(0, index + delta))];
    if (next !== undefined) applyRate(next);
  }

  function togglePlay() {
    if (!yt || !ready) return;
    rangeListening = false;
    if (playing) yt.pauseVideo();
    else yt.playVideo();
  }

  function seek(seconds: number) {
    if (!yt || !ready) return;
    rangeListening = false;
    const clamped = Math.max(0, Math.min(duration || seconds, seconds));
    time = clamped;
    yt.seekTo(clamped, true);
  }

  function listenRange() {
    if (!yt || !canDownload) return;
    rangeListening = true;
    time = rangeStart;
    yt.seekTo(rangeStart, true);
    yt.playVideo();
  }

  function toggleMute() {
    if (!yt || !ready) return;
    if (muted) {
      yt.unMute();
      muted = false;
    } else {
      yt.mute();
      muted = true;
    }
  }

  async function downloadClip() {
    if (!canDownload) return;
    yt?.pauseVideo();
    const path = await run(t("Downloading selected YouTube range", "Seçilen YouTube aralığı indiriliyor"), () =>
      Service.DownloadYouTubeRange(videoId, meta?.title ?? "", rangeStart, rangeEnd, audioOnly),
    );
    if (path) notify(`${t("Saved", "Kaydedildi")}: ${path}`);
  }

  async function importClip() {
    if (!canDownload) return;
    yt?.pauseVideo();
    const project = await run(t("Downloading and importing YouTube range", "YouTube aralığı indirilip aktarılıyor"), () =>
      Service.ImportYouTubeRange(videoId, meta?.title ?? "", rangeStart, rangeEnd, audioOnly),
    );
    if (project) onopenproject(asProject(project));
  }

  function loadAnother(event: SubmitEvent) {
    event.preventDefault();
    const id = extractYouTubeId(urlInput);
    if (!id) {
      inputError = t("Enter a valid YouTube link or 11-character video ID.", "Geçerli bir YouTube bağlantısı veya 11 karakterli video kimliği girin.");
      return;
    }
    inputError = "";
    videoId = id;
    if (yt && ready) {
      playerError = "";
      rateNotice = "";
      rangeListening = false;
      time = 0;
      duration = 0;
      rangeStart = 0;
      rangeEnd = 0;
      loading = true;
      refreshMeta(id);
      yt.loadVideoById(id);
    } else {
      mountPlayer(id);
    }
  }

  function keys(event: KeyboardEvent) {
    const tag = (event.target as HTMLElement | null)?.tagName;
    if (tag && ["INPUT", "TEXTAREA", "SELECT"].includes(tag)) return;
    if (event.metaKey || event.ctrlKey) return;
    if (event.code === "Space") togglePlay();
    else if (event.code === "ArrowLeft") seek(time - 5);
    else if (event.code === "ArrowRight") seek(time + 5);
    else if (event.code === "KeyM") toggleMute();
    else if (event.code === "KeyI") setStart(time);
    else if (event.code === "KeyO") setEnd(time);
    else if (event.shiftKey && event.code === "Comma") stepRate(-1);
    else if (event.shiftKey && event.code === "Period") stepRate(1);
    else return;
    event.preventDefault();
  }
</script>

<svelte:window onkeydown={keys} />

<div class="watch">
  <div class="column">
    <form class="row url-bar" onsubmit={loadAnother}>
      <input
        class="grow"
        type="text"
        bind:value={urlInput}
        placeholder={t("Paste a YouTube URL or video ID…", "YouTube bağlantısı veya video kimliği yapıştırın…")}
        aria-label={t("YouTube URL", "YouTube bağlantısı")}
        spellcheck="false"
      />
      <button type="submit" class="primary"><Icon name="play-fill" size={14} />{t("Watch", "İzle")}</button>
      <button type="button" class="quiet" onclick={onclose}>{t("Close", "Kapat")}</button>
    </form>

    {#if inputError}
      <p class="notice error row"><Icon name="warning-circle" size={15} />{inputError}</p>
    {/if}

    {#if meta?.title}
      <div class="meta">
        <h2 class="ellipsis">{meta.title}</h2>
        {#if meta.author}
          <span class="dim">{meta.author}</span>
        {/if}
      </div>
    {/if}

    <div class="stage">
      <div class="iframe-host" bind:this={hostEl}></div>
      {#if loading && !playerError}
        <div class="state">
          <Icon name="circle-notch" size={24} spin />
          <span>{t("Loading YouTube player…", "YouTube oynatıcı yükleniyor…")}</span>
        </div>
      {/if}
      {#if playerError}
        <div class="state error">
          <Icon name="warning-circle" size={24} />
          <span>{playerError}</span>
          <button type="button" onclick={() => mountPlayer(videoId)}>{t("Retry", "Tekrar dene")}</button>
        </div>
      {/if}
    </div>

    <div class="row transport">
      <button class="icon quiet" type="button" disabled={!ready} onclick={() => seek(time - 5)} title={t("Back 5 s", "5 sn geri")} aria-label={t("Back 5 s", "5 sn geri")}>
        <Icon name="skip-back-fill" />
      </button>
      <button class="icon primary" type="button" disabled={!ready} onclick={togglePlay} aria-label={playing ? t("Pause", "Duraklat") : t("Play", "Oynat")}>
        <Icon name={playing ? "pause-fill" : "play-fill"} />
      </button>
      <button class="icon quiet" type="button" disabled={!ready} onclick={() => seek(time + 5)} title={t("Forward 5 s", "5 sn ileri")} aria-label={t("Forward 5 s", "5 sn ileri")}>
        <Icon name="skip-forward-fill" />
      </button>
      <input
        class="grow"
        type="range"
        min="0"
        max={duration || 1}
        step="0.1"
        value={time}
        disabled={!ready || !duration}
        oninput={(e) => seek(Number(e.currentTarget.value))}
        aria-label={t("Time", "Zaman")}
      />
      <span class="num time">{clock(time)} / {clock(duration)}</span>
      <PlaybackSpeed value={rate} onchange={applyRate} />
      <button class="icon quiet" type="button" disabled={!ready} onclick={toggleMute} title={muted ? t("Unmute (M)", "Sesi aç (M)") : t("Mute (M)", "Sesi kapat (M)")} aria-label={muted ? t("Unmute", "Sesi aç") : t("Mute", "Sesi kapat")}>
        <Icon name={muted ? "x" : "speaker-high"} />
      </button>
    </div>

    {#if rateNotice}
      <p class="notice dim row"><Icon name="warning-circle" size={14} />{rateNotice}</p>
    {/if}

    <section class="clip-card">
      <div class="row clip-head">
        <strong>{t("Download selected range", "Seçilen aralığı indir")}</strong>
        <span class="dim num span">{t(`Selected: ${clock(span)}`, `Seçili: ${clock(span)}`)}</span>
        <button type="button" class="quiet mini" disabled={!canDownload} onclick={listenRange}>
          <Icon name="headphones" size={14} />{t("Listen to range", "Aralığı dinle")}
        </button>
        <button type="button" class="quiet mini" disabled={!duration} onclick={() => resetRange()}>{t("All", "Tümü")}</button>
      </div>

      <div class="bar" bind:this={bar}>
        <div class="track"></div>
        <div class="picked" style:left="{percent(rangeStart)}%" style:width="{percent(span)}%"></div>
        <div class="head" style:left="{percent(time)}%"></div>
        <button
          type="button"
          class="handle"
          style:left="{percent(rangeStart)}%"
          disabled={!duration}
          aria-label={t("Start", "Başlangıç")}
          onpointerdown={(e) => grab(e, "start")}
          onpointermove={slide}
          onpointerup={drop}
          onpointercancel={drop}
        ></button>
        <button
          type="button"
          class="handle"
          style:left="{percent(rangeEnd)}%"
          disabled={!duration}
          aria-label={t("End", "Bitiş")}
          onpointerdown={(e) => grab(e, "end")}
          onpointermove={slide}
          onpointerup={drop}
          onpointercancel={drop}
        ></button>
      </div>

      <div class="row fields">
        <label for="yt-start">{t("Start", "Başlangıç")}</label>
        <input
          id="yt-start"
          class="field num"
          type="text"
          inputmode="decimal"
          spellcheck="false"
          disabled={!duration}
          bind:value={startText}
          onfocus={() => (editing = "start")}
          oninput={() => (editing = "start")}
          onblur={() => commit("start")}
          onkeydown={commitKey}
        />
        <button type="button" class="quiet mini" disabled={!duration || time >= rangeEnd - MIN_RANGE} onclick={() => setStart(time)} title={t("Shortcut: I", "Kısayol: I")}>
          {t("= playhead", "= imleç")}
        </button>

        <label for="yt-end">{t("End", "Bitiş")}</label>
        <input
          id="yt-end"
          class="field num"
          type="text"
          inputmode="decimal"
          spellcheck="false"
          disabled={!duration}
          bind:value={endText}
          onfocus={() => (editing = "end")}
          oninput={() => (editing = "end")}
          onblur={() => commit("end")}
          onkeydown={commitKey}
        />
        <button type="button" class="quiet mini" disabled={!duration || time <= rangeStart + MIN_RANGE} onclick={() => setEnd(time)} title={t("Shortcut: O", "Kısayol: O")}>
          {t("= playhead", "= imleç")}
        </button>
      </div>

      <div class="row actions">
        <label class="row check">
          <input type="checkbox" bind:checked={audioOnly} />
          <span>{t("Audio only (.wav)", "Sadece ses (.wav)")}</span>
        </label>
        <span class="grow"></span>
        <button type="button" disabled={!canDownload} onclick={downloadClip}>
          <Icon name="export" size={14} />{t("Download clip", "Kesiti indir")}
        </button>
        <button type="button" class="primary" disabled={!canDownload} onclick={importClip}>
          <Icon name="waveform" size={14} />{t("Open in studio", "Stüdyoda aç")}
        </button>
      </div>
    </section>

    <p class="dim hint">
      {t(
        "Streams via YouTube's official IFrame Player API (no API key). Range download uses yt-dlp + ffmpeg locally.",
        "YouTube'un resmi IFrame Player API'si üzerinden oynatılır (API anahtarı gerekmez). Aralık indirme yerelde yt-dlp + ffmpeg kullanır.",
      )}
    </p>
  </div>
</div>

<style>
  .watch { flex: 1; min-height: 0; overflow-y: auto; display: flex; justify-content: center; padding: 18px 24px 28px; }
  .column { width: min(920px, 100%); display: flex; flex-direction: column; gap: 12px; }
  .url-bar { gap: 8px; }
  .meta { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
  .meta h2 { font-size: 16px; }
  .stage {
    position: relative;
    width: 100%;
    aspect-ratio: 16 / 9;
    border-radius: 12px;
    overflow: hidden;
    background: #000;
    border: 1px solid var(--edge);
  }
  .iframe-host, .iframe-host :global(iframe) { width: 100%; height: 100%; display: block; border: 0; }
  .state {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 10px;
    padding: 20px;
    text-align: center;
    background: rgba(15, 17, 26, 0.88);
  }
  .state.error { color: var(--rec); }
  .time { font-family: var(--narrow); font-size: 15px; }
  .notice { font-size: 12px; }
  .notice.error { color: var(--rec); }
  .hint { font-size: 12px; }

  .clip-card {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px 14px;
    border: 1px solid var(--edge);
    border-radius: 12px;
    background: var(--panel);
  }
  .clip-head { gap: 8px; flex-wrap: wrap; }
  .span { margin-right: auto; font-size: 12px; }
  .bar { position: relative; height: 26px; }
  .track { position: absolute; left: 0; right: 0; top: 9px; height: 8px; border-radius: 4px; background: var(--booth); border: 1px solid var(--edge); }
  .picked { position: absolute; top: 9px; height: 8px; border-radius: 4px; background: rgba(245, 185, 66, 0.45); border-left: 2px solid var(--lamp); border-right: 2px solid var(--lamp); pointer-events: none; }
  .head { position: absolute; top: 4px; bottom: 4px; width: 2px; background: var(--film); pointer-events: none; }
  .handle {
    position: absolute;
    top: 50%;
    width: 16px;
    height: 16px;
    padding: 0;
    border: 2px solid var(--booth);
    border-radius: 50%;
    background: var(--lamp);
    transform: translate(-50%, -50%);
    cursor: ew-resize;
  }
  .fields { flex-wrap: wrap; gap: 8px; }
  .fields label { font-size: 12px; color: var(--dim); }
  .field { width: 88px; height: 28px; text-align: center; font: 600 13px var(--narrow); }
  .mini { height: 26px; padding: 0 8px; font-size: 12px; }
  .actions { flex-wrap: wrap; gap: 8px; }
  .check { gap: 6px; cursor: pointer; font-size: 13px; }
</style>
