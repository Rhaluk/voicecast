<script lang="ts">
  import { onDestroy } from "svelte";
  import Icon from "./Icon.svelte";
  import TakeEditor from "./TakeEditor.svelte";
  import { Service, app, apply, character, errorText, notify, media } from "./app.svelte";
  import { player, type Monitor } from "./player.svelte";
  import { Recorder } from "./recorder";

  let { selected }: { selected: string } = $props();

  const PREROLL = 2; // seconds of picture before the line starts
  const TAIL = 1.2; // seconds recorded after the line ends

  let free = $state(false); // record without a line, to test a voice
  let target = $state(""); // empty: automatic
  let auto = $state(true);
  let vcEngine = $state(localStorage.getItem("vcEngine") || "knnvc");
  let recording = $state(false);
  let starting = $state(false);
  let level = $state(0);
  let takeId = $state("");

  const recorder = new Recorder();
  let monitorBefore: Monitor = "original";
  let stopTimer: ReturnType<typeof setInterval> | undefined;

  const line = $derived(free ? undefined : app.project!.lines.find((l) => l.id === selected));
  const takes = $derived(app.project!.takes.filter((t) => (line ? t.lineId === line.id : !t.lineId)));
  const take = $derived(
    takes.find((t) => t.id === takeId) ?? takes.find((t) => t.id === line?.takeId) ?? takes.at(-1),
  );
  const countdown = $derived(recording && line ? Math.ceil(line.start - player.time) : 0);

  $effect(() => localStorage.setItem("vcEngine", vcEngine));

  export async function toggleRecord() {
    if (recording) return stop();
    if (starting || app.busy) return;
    starting = true;
    player.unlock();
    try {
      await recorder.start((l) => (level = l));
      recording = true;
      if (line) {
        // The artist hears the background only, so the old voice does not lead.
        monitorBefore = player.monitor;
        await player.setMonitor("background");
        const end = line.end + TAIL;
        await player.playRange(Math.max(0, line.start - PREROLL), end);
        stopTimer = setInterval(() => {
          if (player.time >= end - 0.05 || (!player.playing && player.time > line!.start)) stop();
        }, 100);
      }
    } catch (error) {
      cancel();
      notify(errorText(error), true);
    } finally {
      starting = false;
    }
  }

  async function stop() {
    if (!recording) return;
    recording = false;
    clearInterval(stopTimer);
    const lineId = line?.id ?? "";
    if (line) {
      player.pause();
      player.setMonitor(monitorBefore);
    }
    const data = await recorder.stop();
    level = 0;
    const project = await apply(auto ? "Kayıt dublaja hazırlanıyor" : "Kayıt kaydediliyor", () =>
      Service.SaveRecording(app.project!.id, lineId, target, data, auto, vcEngine),
    );
    if (!project) return;
    const saved = project.takes.at(-1)!;
    takeId = saved.id;
    if (saved.warning) notify(saved.warning, true);
    player.refresh();
  }

  function cancel() {
    recording = false;
    clearInterval(stopTimer);
    recorder.release();
    level = 0;
  }

  onDestroy(cancel);

  async function use(id: string) {
    await apply("Kayıt seçiliyor", () => Service.SelectTake(app.project!.id, line!.id, id));
    player.refresh();
  }

  async function remove(id: string) {
    await apply("Kayıt siliniyor", () => Service.DeleteTake(app.project!.id, id));
    player.refresh();
  }
</script>

<aside>
  <div class="tabs" role="tablist">
    <button role="tab" aria-selected={!free} class:on={!free} disabled={recording} onclick={() => (free = false)}>Replik dublajı</button>
    <button role="tab" aria-selected={free} class:on={free} disabled={recording} onclick={() => (free = true)}>Ses testi</button>
  </div>

  {#if line}
    <blockquote style:--who={character(line.characterId)?.color}>
      <strong>{character(line.characterId)?.name}</strong>
      <p>{line.text}</p>
    </blockquote>
  {:else if free}
    <p class="dim">Serbest bir kayıt alın; sesinizin hangi karaktere ne kadar benzediği ölçülür.</p>
  {:else}
    <p class="dim">Dublajlamak için bir replik seçin.</p>
  {/if}

  <div class="record">
    <button
      class="mic"
      class:live={recording}
      style:--level={Math.min(1, level * 1.6)}
      disabled={(!free && !line) || starting}
      onclick={toggleRecord}
      aria-label={recording ? "Kaydı bitir" : "Kayda başla"}
    >
      <Icon name={recording ? "stop-fill" : "microphone-fill"} size={28} />
    </button>
    <p class="num">
      {#if starting && !recording}
        Mikrofon açılıyor
      {:else if countdown > 0}
        {countdown} saniye sonra söyleyin
      {:else if recording}
        Kayıtta
      {:else}
        <span class="dim row"><Icon name="headphones" />Kulaklık takın, R ile kaydedin</span>
      {/if}
    </p>
  </div>

  <div class="settings">
    <label for="target">Hedef ses</label>
    <select id="target" bind:value={target}>
      <option value="">{free ? "En benzer karakter" : "Repliğin karakteri"}</option>
      {#each app.project!.characters as c (c.id)}
        <option value={c.id}>{c.name}</option>
      {/each}
    </select>
    <label for="engine">Dönüştürme</label>
    <select id="engine" bind:value={vcEngine}>
      <option value="knnvc">kNN-VC: hedefe en yakın tını</option>
      <option value="openvoice">OpenVoice: oyunculuğu korur</option>
      <option value="freevc">FreeVC</option>
    </select>
  </div>
  <label class="row">
    <input type="checkbox" bind:checked={auto} />
    Kayıttan sonra otomatik dönüştür ve yerleştir
  </label>

  {#if takes.length}
    <section>
      <h2>Kayıtlar</h2>
      {#each takes as t, i (t.id)}
        <div class="take" class:on={t.id === take?.id}>
          <button class="quiet icon" onclick={() => player.playClip(media(t.rendered, t.revision))} aria-label="Dinle">
            <Icon name="play-fill" size={12} />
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
    </section>
  {/if}

  {#if take?.matches.length}
    <section>
      <h2>Sesiniz kime benziyor</h2>
      {#each take.matches as m, i (m.characterId)}
        {@const c = character(m.characterId)}
        {#if c}
          <div class="match" style:--who={c.color}>
            <span class="ellipsis" class:best={i === 0}>{c.name}{i === 0 ? " (en benzer)" : ""}</span>
            <span class="num">%{Math.round(m.score * 100)}</span>
            <div class="bar"><div style:width="{m.score * 100}%"></div></div>
          </div>
        {/if}
      {/each}
    </section>
  {/if}

  {#if take}
    <TakeEditor {take} {vcEngine} />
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
  .tabs button { border: 0; background: transparent; color: var(--dim); height: 28px; }
  .tabs button.on { background: var(--raised); color: var(--ink); }
  blockquote { margin: 0; padding-left: 12px; border-left: 4px solid var(--who); }
  blockquote strong { color: var(--who); }
  blockquote p { font-size: 17px; line-height: 1.35; }
  .record { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 8px 0 0; }
  .mic {
    width: 76px;
    height: 76px;
    border-radius: 50%;
    border: 0;
    background: var(--rec);
    color: #fff;
    box-shadow: 0 0 0 6px rgba(255, 77, 94, 0.18);
  }
  .mic.live { box-shadow: 0 0 0 calc(6px + var(--level) * 22px) rgba(255, 77, 94, 0.32); }
  .settings { display: grid; grid-template-columns: auto 1fr; align-items: center; gap: 8px 10px; }
  section { display: flex; flex-direction: column; gap: 6px; }
  .take { display: flex; align-items: center; gap: 2px; border-radius: 9px; border: 1px solid transparent; }
  .take.on { border-color: var(--edge); background: var(--booth); }
  .name {
    flex-direction: column;
    align-items: flex-start;
    gap: 0;
    height: 40px;
    padding: 0 4px;
    line-height: 1.3;
    color: var(--ink) !important;
  }
  .name span { max-width: 100%; }
  .match { display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; }
  .best { font-weight: 700; }
  .bar { grid-column: 1 / -1; height: 6px; border-radius: 3px; background: var(--booth); overflow: hidden; }
  .bar div { height: 100%; background: var(--who); }
</style>
