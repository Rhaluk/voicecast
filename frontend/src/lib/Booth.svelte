<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import AudioPlayer from "./AudioPlayer.svelte";
  import Icon from "./Icon.svelte";
  import LiveWave from "./LiveWave.svelte";
  import TakeEditor from "./TakeEditor.svelte";
  import { Service, app, apply, character, clock, errorText, notify, media } from "./app.svelte";
  import { player, type Monitor } from "./player.svelte";
  import { Recorder } from "./recorder";

  let { selected }: { selected: string } = $props();

  const TAIL = 1.2; // seconds recorded after the line ends

  const saved = (key: string, fallback: string) => localStorage.getItem(key) ?? fallback;

  let free = $state(false); // record without a line, to test a voice
  let target = $state(""); // empty: automatic
  let auto = $state(saved("auto", "1") === "1");
  let vcEngine = $state(saved("vcEngine", "knnvc"));
  let deviceId = $state(saved("mic", ""));
  let autoGain = $state(saved("autoGain", "0") === "1");
  let guide = $state(saved("guide", "background") as Monitor | "silent");
  let preroll = $state(Number(saved("preroll", "2")));
  let devices = $state<MediaDeviceInfo[]>([]);

  let recording = $state(false);
  let starting = $state(false);
  let peaks = $state<number[]>([]);
  let elapsed = $state(0);
  let takeId = $state("");
  let source = $state<"original" | "raw" | "voice" | "final">("final");
  let original = $state("");

  const recorder = new Recorder();
  let monitorBefore: Monitor = "original";
  let stopTimer: ReturnType<typeof setInterval> | undefined;
  let startedAt = 0;

  const line = $derived(free ? undefined : app.project!.lines.find((l) => l.id === selected));
  const takes = $derived(app.project!.takes.filter((t) => (line ? t.lineId === line.id : !t.lineId)));
  const take = $derived(
    takes.find((t) => t.id === takeId) ?? takes.find((t) => t.id === line?.takeId) ?? takes.at(-1),
  );
  // A take longer than its line can run into the one spoken after it.
  const spill = $derived.by(() => {
    if (!line || !take) return 0;
    const until = line.start + take.edits.offset + take.duration;
    const next = app.project!.lines.find((l) => l.id !== line.id && l.start >= line.end - 0.05);
    return next ? Math.max(0, until - next.start) : 0;
  });
  const countdown = $derived(recording && line ? Math.ceil(line.start - player.time) : 0);

  // Level over the last second or so, in dBFS.
  const recentPeak = $derived(Math.max(0, ...peaks.slice(-8)));
  const loudest = $derived(Math.max(0, ...peaks.slice(-90)));
  const decibels = $derived(recentPeak > 0 ? Math.max(-60, 20 * Math.log10(recentPeak)) : -60);
  const advice = $derived.by(() => {
    if (!recording || elapsed < 1.5 || countdown > 0) return "";
    if (loudest < 0.06) return "Sesiniz çok kısık, mikrofona yaklaşın.";
    if (loudest > 0.97) return "Ses patlıyor, biraz uzaklaşın.";
    return "";
  });

  const tabs = $derived(
    [
      { id: "original" as const, label: "Orijinal", url: line && original ? media(original) : "" },
      { id: "raw" as const, label: "Kaydım", url: take ? media(take.raw, take.revision) : "" },
      { id: "voice" as const, label: "Karakter sesi", url: take?.converted ? media(take.converted, take.revision) : "" },
      { id: "final" as const, label: "Son hali", url: take ? media(take.rendered, take.revision) : "" },
    ],
  );
  const shown = $derived(tabs.find((t) => t.id === source && t.url) ?? tabs.findLast((t) => t.url));
  // Where in the film the shown file begins, so the picture can play along.
  const shownAt = $derived(
    !line || !shown ? null : shown.id === "original" ? line.start : take ? line.start + take.edits.offset : null,
  );

  $effect(() => {
    localStorage.setItem("auto", auto ? "1" : "0");
    localStorage.setItem("vcEngine", vcEngine);
    localStorage.setItem("mic", deviceId);
    localStorage.setItem("autoGain", autoGain ? "1" : "0");
    localStorage.setItem("guide", guide);
    localStorage.setItem("preroll", String(preroll));
  });

  $effect(() => {
    const id = line?.id;
    original = "";
    if (!id) return;
    let stale = false;
    Service.LineClip(app.project!.id, id).then(
      (file) => !stale && (original = file),
      (error) => notify(errorText(error), true),
    );
    return () => (stale = true);
  });

  // Finding the characters again can remove the chosen target.
  $effect(() => {
    if (target && !character(target)) target = "";
  });

  // A character added by hand has no voice to convert to yet.
  const voices = $derived(app.project!.characters.filter((c) => c.reference));

  async function listDevices() {
    devices = await Recorder.devices().catch(() => []);
  }

  onMount(listDevices);

  export async function toggleRecord() {
    if (recording) return stop();
    if (starting || app.busy || (!free && !line)) return;
    starting = true;
    player.stopClip();
    player.unlock();
    try {
      peaks = [];
      await recorder.start({ deviceId, autoGain }, (level) => {
        peaks = [...peaks.slice(-139), level];
        elapsed = (performance.now() - startedAt) / 1000;
      });
      startedAt = performance.now();
      elapsed = 0;
      recording = true;
      listDevices();
      if (line) {
        monitorBefore = player.monitor;
        // By default the artist hears the background only, so the old voice does not lead.
        await player.setMonitor(guide === "silent" ? "background" : guide);
        if (guide === "silent") player.mute(true);
        const end = line.end + TAIL;
        await player.playRange(Math.max(0, line.start - preroll), end);
        stopTimer = setInterval(() => {
          if (player.time >= end - 0.05 || (!player.playing && player.time > line!.start)) stop();
        }, 100);
      }
    } catch (error) {
      discard();
      notify(errorText(error), true);
    } finally {
      starting = false;
    }
  }

  function restorePicture() {
    clearInterval(stopTimer);
    if (!line) return;
    player.pause();
    player.mute(false);
    player.setMonitor(monitorBefore);
  }

  async function stop() {
    if (!recording) return;
    recording = false;
    const lineId = line?.id ?? "";
    restorePicture();
    const data = await recorder.stop();
    const project = await apply(auto ? "Kayıt dublaja hazırlanıyor" : "Kayıt kaydediliyor", () =>
      Service.SaveRecording(app.project!.id, lineId, target, data, auto, vcEngine),
    );
    if (project) added(project.takes.at(-1)!);
  }

  /** Throws away the recording in progress. */
  export function discard() {
    if (recording) restorePicture();
    recording = false;
    recorder.release();
  }

  async function addFile() {
    try {
      const path = await Service.PickAudio();
      if (!path) return;
      const lineId = line?.id ?? "";
      const project = await apply("Ses dosyası ekleniyor", () =>
        Service.AddTakeFromFile(app.project!.id, lineId, target, path, auto, vcEngine),
      );
      if (project) added(project.takes.at(-1)!);
    } catch (error) {
      notify(errorText(error), true);
    }
  }

  function added(newest: { id: string; warning: string; converted: string }) {
    takeId = newest.id;
    source = newest.converted ? "final" : "raw";
    if (newest.warning) notify(newest.warning, true);
    player.refresh();
  }

  onDestroy(discard);

  async function use(id: string) {
    await apply("Kayıt seçiliyor", () => Service.SelectTake(app.project!.id, line!.id, id));
    player.refresh();
  }

  async function remove(id: string) {
    player.stopClip();
    await apply("Kayıt siliniyor", () => Service.DeleteTake(app.project!.id, id));
    player.refresh();
  }

  /** Puts the shown take on the line and plays that moment of the film with it. */
  async function watch() {
    if (!line || !take) return;
    player.unlock();
    const { start, end } = line;
    if (line.takeId !== take.id) await use(take.id);
    await player.setMonitor("dub");
    await player.playRange(Math.max(0, start - 0.6), end + 0.8).catch((e) => notify(errorText(e), true));
  }
</script>

<aside>
  <div class="tabs" role="tablist">
    <button role="tab" aria-selected={!free} class:on={!free} disabled={recording} onclick={() => (free = false)}>Replik dublajı</button>
    <button role="tab" aria-selected={free} class:on={free} disabled={recording} onclick={() => (free = true)}>Ses testi</button>
  </div>

  {#if line}
    <blockquote style:--who={character(line.characterId)?.color}>
      <div class="row">
        <strong class="grow">{character(line.characterId)?.name}</strong>
        <span class="dim num">{clock(line.start)}, {(line.end - line.start).toFixed(1)} sn</span>
      </div>
      <p>{line.text}</p>
    </blockquote>
  {:else if free}
    <p class="dim">Serbest bir kayıt alın; sesinizin hangi karaktere ne kadar benzediği ölçülür.</p>
  {:else}
    <p class="dim">Dublajlamak için bir replik seçin.</p>
  {/if}

  <div class="deck" class:live={recording}>
    <div class="screen">
      <LiveWave {peaks} />
      {#if countdown > 0}
        <span class="count num">{countdown}</span>
      {:else if !recording}
        <span class="idle dim">
          {starting ? "Mikrofon açılıyor" : "Kayda başlayınca sesiniz burada görünür"}
        </span>
      {/if}
    </div>

    <div class="meter" title="Mikrofon seviyesi">
      <div style:width="{recording ? ((decibels + 60) / 60) * 100 : 0}%" class:hot={decibels > -3} class:low={decibels < -30}></div>
    </div>
    <p class="status num">
      {#if advice}
        <span class="advice">{advice}</span>
      {:else if recording}
        {countdown > 0 ? "Hazırlanın" : "Kayıtta"}, {elapsed.toFixed(1)} sn
      {:else}
        <span class="dim row center"><Icon name="headphones" />Kulaklık takın. R kaydeder, Esc iptal eder.</span>
      {/if}
    </p>

    <div class="controls">
      {#if recording}
        <button onclick={discard}><Icon name="x" />İptal</button>
      {:else}
        <button disabled={!free && !line} onclick={addFile}><Icon name="upload-simple" />Dosyadan</button>
      {/if}
      <button
        class="mic"
        disabled={(!free && !line) || starting}
        onclick={toggleRecord}
        aria-label={recording ? "Kaydı bitir" : "Kayda başla"}
      >
        <Icon name={recording ? "stop-fill" : "microphone-fill"} size={28} />
      </button>
      <button disabled={!line || recording} onclick={() => line && player.playRange(line.start, line.end)}>
        <Icon name="film-strip" />Sahneyi izle
      </button>
    </div>
  </div>

  {#if shown}
    <section class="listen">
      <div class="tabs four" role="tablist">
        {#each tabs as t (t.id)}
          <button role="tab" aria-selected={shown.id === t.id} class:on={shown.id === t.id} disabled={!t.url} onclick={() => (source = t.id)}>
            {t.label}
          </button>
        {/each}
      </div>
      {#key shown.url}
        <AudioPlayer url={shown.url} at={shownAt} color={shown.id === "original" ? character(line!.characterId)?.color : undefined} />
      {/key}
      {#if take && line}
        <button onclick={watch}><Icon name="film-strip" />Bu kayıtla sahneyi izle</button>
      {/if}
    </section>
  {/if}

  {#if takes.length}
    <section>
      <h2>Kayıtlar</h2>
      {#each takes as t, i (t.id)}
        {@const url = media(t.rendered, t.revision)}
        <div class="take" class:on={t.id === take?.id}>
          <button class="quiet icon" onclick={() => player.toggleClip(url, line ? line.start + t.edits.offset : null)} aria-label="Dinle">
            <Icon name={player.clipUrl === url && player.clipPlaying ? "pause-fill" : "play-fill"} size={12} />
          </button>
          <button class="quiet grow name" onclick={() => (takeId = t.id)}>
            <span class="ellipsis">Kayıt {i + 1}</span>
            <span class="dim ellipsis">{t.duration.toFixed(1)} sn{t.converted ? `, ${character(t.targetId)?.name ?? ""}` : ""}</span>
          </button>
          {#if line}
            {#if line.takeId === t.id}
              <button class="quiet" onclick={() => use("")} title="Orijinal sese dön"><Icon name="check" />Dublajda</button>
            {:else}
              <button onclick={() => use(t.id)}>Kullan</button>
            {/if}
          {/if}
          <button class="quiet icon" onclick={() => remove(t.id)} aria-label="Kaydı sil"><Icon name="trash" /></button>
        </div>
      {/each}
      {#if spill > 0.15}
        <p class="advice row">
          <Icon name="warning-circle" />Bu kayıt sonraki replikle {spill.toFixed(1)} sn çakışıyor. Kırpın, hızlandırın ya
          da yeniden kaydedin.
        </p>
      {/if}
      {#if take?.warning}
        <p class="advice row"><Icon name="warning-circle" />{take.warning}</p>
      {/if}
    </section>
  {/if}

  {#if take?.matches.length}
    <section>
      <h2>Sesiniz kime benziyor</h2>
      {#if take.matches[0].score < 0.15}
        <p class="dim">Hiçbir karaktere belirgin bir benzerlik yok.</p>
      {/if}
      {#each take.matches as m, i (m.characterId)}
        {@const c = character(m.characterId)}
        {#if c}
          {@const best = i === 0 && m.score >= 0.15}
          <div class="match" style:--who={c.color}>
            <span class="ellipsis" class:best>{c.name}{best ? " (en benzer)" : ""}</span>
            <span class="num">%{Math.round(m.score * 100)}</span>
            <div class="bar"><div style:width="{m.score * 100}%"></div></div>
          </div>
        {/if}
      {/each}
    </section>
  {/if}

  <details>
    <summary><Icon name="user-sound" />Dönüştürme ayarları</summary>
    <div class="settings">
      <label for="target">Hedef ses</label>
      <select id="target" bind:value={target}>
        <option value="">{free ? "En benzer karakter" : "Repliğin karakteri"}</option>
        {#each voices as c (c.id)}
          <option value={c.id}>{c.name}</option>
        {/each}
      </select>
      <label for="engine">Yöntem</label>
      <select id="engine" bind:value={vcEngine}>
        <option value="knnvc">kNN-VC: hedefe en yakın tını</option>
        <option value="openvoice">OpenVoice: oyunculuğu korur</option>
        <option value="freevc">FreeVC</option>
      </select>
    </div>
    <label class="row"><input type="checkbox" bind:checked={auto} />Kayıttan sonra otomatik dönüştür ve yerleştir</label>
  </details>

  <details>
    <summary><Icon name="microphone-fill" />Kayıt ayarları</summary>
    <div class="settings">
      <label for="mic">Mikrofon</label>
      <select id="mic" bind:value={deviceId}>
        <option value="">Sistem varsayılanı</option>
        {#each devices as d (d.deviceId)}
          <option value={d.deviceId}>{d.label}</option>
        {/each}
      </select>
      <label for="guide">Kayıtta duy</label>
      <select id="guide" bind:value={guide}>
        <option value="background">Fon sesi</option>
        <option value="original">Orijinal ses</option>
        <option value="silent">Hiçbir şey</option>
      </select>
      <label for="preroll">Geri sayım</label>
      <select id="preroll" bind:value={preroll}>
        {#each [1, 2, 3, 5] as n}
          <option value={n}>{n} saniye</option>
        {/each}
      </select>
    </div>
    <label class="row"><input type="checkbox" bind:checked={autoGain} />Mikrofon seviyesini otomatik ayarla</label>
  </details>

  {#if take}
    <details>
      <summary><Icon name="sliders-horizontal" />Sesi düzenle</summary>
      <TakeEditor {take} {vcEngine} />
    </details>
  {/if}
</aside>

<style>
  aside {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-height: 0;
    overflow-y: auto;
    padding: 12px 14px 20px;
    border-left: 1px solid var(--edge);
    background: var(--panel);
  }
  aside > :global(*) { flex-shrink: 0; }
  .tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 3px; border-radius: 10px; background: var(--booth); }
  .tabs.four { grid-template-columns: repeat(4, auto); }
  .tabs button { border: 0; background: transparent; color: var(--dim); height: 28px; padding: 0 6px; }
  .tabs button.on { background: var(--raised); color: var(--ink); }
  blockquote { margin: 0; padding-left: 12px; border-left: 4px solid var(--who); }
  blockquote strong { color: var(--who); }
  blockquote p { font-size: 18px; line-height: 1.4; user-select: text; }

  .deck { display: flex; flex-direction: column; gap: 8px; padding: 12px; border: 1px solid var(--edge); border-radius: 12px; background: var(--booth); }
  .deck.live { border-color: var(--rec); }
  .screen { position: relative; }
  .count, .idle { position: absolute; inset: 0; display: grid; place-items: center; text-align: center; }
  .count { font: 700 56px/1 var(--narrow); }
  .meter { height: 6px; border-radius: 3px; overflow: hidden; background: var(--raised); }
  .meter div { height: 100%; background: #4fd69c; }
  .meter div.low { background: var(--lamp); }
  .meter div.hot { background: var(--rec); }
  .status { text-align: center; min-height: 19px; }
  .center { justify-content: center; }
  .advice { color: var(--lamp); }
  .controls { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 10px; }
  .mic { width: 68px; height: 68px; padding: 0; border-radius: 50%; border: 0; background: var(--rec); color: #fff; }

  section { display: flex; flex-direction: column; gap: 8px; }
  .take { display: flex; align-items: center; gap: 2px; border-radius: 9px; border: 1px solid transparent; }
  .take.on { border-color: var(--edge); background: var(--booth); }
  .name { flex-direction: column; align-items: flex-start; gap: 0; height: 40px; padding: 0 4px; line-height: 1.3; color: var(--ink) !important; }
  .name span { max-width: 100%; }
  .match { display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; }
  .best { font-weight: 700; }
  .bar { grid-column: 1 / -1; height: 6px; border-radius: 3px; background: var(--booth); overflow: hidden; }
  .bar div { height: 100%; background: var(--who); }

  details { border-top: 1px solid var(--edge); padding-top: 10px; }
  summary { display: flex; align-items: center; gap: 8px; font-weight: 600; list-style: none; cursor: pointer; }
  summary::-webkit-details-marker { display: none; }
  details[open] summary { margin-bottom: 10px; }
  .settings { display: grid; grid-template-columns: auto 1fr; align-items: center; gap: 8px 10px; margin-bottom: 10px; }
</style>
