<script lang="ts">
  // Keyless YouTube preview player built on the official IFrame Player API
  // (www-widgetapi.js). No YouTube Data API key is stored or requested.
  import { onMount, untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import PlaybackSpeed from "./PlaybackSpeed.svelte";
  import { clock } from "./app.svelte";
  import { t } from "./i18n.svelte";
  import { PLAYBACK_RATES } from "./player.svelte";
  import { extractYouTubeId, fetchYouTubeMeta, loadYouTubeAPI, type YTPlayer } from "./youtube";

  let { initialId, onclose }: { initialId: string; onclose: () => void } = $props();

  let videoId = $state(untrack(() => initialId));
  let urlInput = $state(untrack(() => `https://www.youtube.com/watch?v=${initialId}`));
  let inputError = $state("");

  let hostEl: HTMLDivElement;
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

  let timer: ReturnType<typeof setInterval> | undefined;
  let destroyed = false;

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
      if (Number.isFinite(dur) && dur > 0) duration = dur;
      muted = yt.isMuted();
    } catch {
      // Ignore transient reads while the iframe reloads.
    }
  }

  async function mountPlayer(id: string) {
    loading = true;
    ready = false;
    playerError = "";
    rateNotice = "";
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
            duration = event.target.getDuration() || 0;
            muted = event.target.isMuted();
            if (rate !== 1) applyRate(rate);
            clearInterval(timer);
            timer = setInterval(syncTick, 200);
          },
          onStateChange: (event) => {
            if (destroyed) return;
            playing = event.data === YT.PlayerState.PLAYING;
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
    if (playing) yt.pauseVideo();
    else yt.playVideo();
  }

  function seek(seconds: number) {
    if (!yt || !ready) return;
    const clamped = Math.max(0, Math.min(duration || seconds, seconds));
    time = clamped;
    yt.seekTo(clamped, true);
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
      time = 0;
      duration = 0;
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

    <p class="dim hint">
      {t(
        "Streams directly via YouTube's official IFrame Player API (no download and no API key required).",
        "YouTube'un resmi IFrame Player API'si üzerinden doğrudan oynatılır (indirme ve API anahtarı gerekmez).",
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
</style>
