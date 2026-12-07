<script lang="ts">
  import { onMount, untrack } from "svelte";
  import Booth from "./Booth.svelte";
  import Characters from "./Characters.svelte";
  import Icon from "./Icon.svelte";
  import Rythmo from "./Rythmo.svelte";
  import Script from "./Script.svelte";
  import Waveform from "./Waveform.svelte";
  import { app, clock, media } from "./app.svelte";
  import { player } from "./player.svelte";

  let { onreanalyze }: { onreanalyze: () => void } = $props();

  let selected = $state(app.project!.lines[0]?.id ?? "");
  let screen: HTMLVideoElement;
  let booth: Booth;

  const lines = $derived(app.project!.lines);

  onMount(() => {
    player.attach(screen);
    return () => player.detach();
  });

  // While the film plays, the selection follows the line being spoken.
  $effect(() => {
    const time = player.time;
    if (!player.playing) return;
    untrack(() => {
      if (player.monitor === "background") return; // recording keeps its line
      const current = lines.find((l) => time >= l.start && time < l.end);
      if (current) selected = current.id;
    });
  });

  function select(id: string) {
    selected = id;
    const line = lines.find((l) => l.id === id);
    if (line && !player.playing) player.seek(line.start);
  }

  function step(by: number) {
    const index = lines.findIndex((l) => l.id === selected);
    const next = lines[Math.min(lines.length - 1, Math.max(0, index + by))];
    if (next) select(next.id);
  }

  function keys(event: KeyboardEvent) {
    const tag = (event.target as HTMLElement).tagName;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(tag) || event.metaKey || event.ctrlKey || app.busy) return;
    if (event.code === "Space") player.toggle();
    else if (event.code === "KeyR" && !event.repeat) booth.toggleRecord();
    else if (event.code === "ArrowUp") step(-1);
    else if (event.code === "ArrowDown") step(1);
    else return;
    event.preventDefault();
  }
</script>

<svelte:window onkeydown={keys} />

<div class="studio">
  <Characters {onreanalyze} />

  <main>
    <div class="screen" class:audio={!app.project!.video}>
      <!-- svelte-ignore a11y_media_has_caption -->
      <video bind:this={screen} src={media(app.project!.video || "audio.wav")} playsinline preload="auto" onclick={() => player.toggle()}></video>
      {#if !app.project!.video}
        <div class="wave"><Waveform url={media("audio.wav")} height={90} color="#f5b942" /></div>
      {/if}
    </div>

    <div class="row transport">
      <button class="icon quiet" onclick={() => step(-1)} aria-label="Önceki replik"><Icon name="skip-back-fill" /></button>
      <button class="icon primary" onclick={() => player.toggle()} aria-label={player.playing ? "Duraklat" : "Oynat"}>
        <Icon name={player.playing ? "pause-fill" : "play-fill"} />
      </button>
      <button class="icon quiet" onclick={() => step(1)} aria-label="Sonraki replik"><Icon name="skip-forward-fill" /></button>
      <input
        class="grow"
        type="range"
        min="0"
        max={app.project!.duration}
        step="0.01"
        value={player.time}
        oninput={(e) => player.seek(Number(e.currentTarget.value))}
        aria-label="Zaman"
      />
      <span class="num time">{clock(player.time)} / {clock(app.project!.duration)}</span>
    </div>

    <Rythmo {selected} onselect={select} />
    <Script {selected} onselect={select} />
  </main>

  <Booth bind:this={booth} {selected} />
</div>

<style>
  .studio { display: grid; grid-template-columns: 236px minmax(0, 1fr) 344px; min-height: 0; flex: 1; }
  main { display: flex; flex-direction: column; gap: 10px; min-height: 0; padding: 12px; }
  .screen { position: relative; flex: none; height: 38%; min-height: 160px; border-radius: 10px; overflow: hidden; background: #000; }
  .screen.audio { height: 120px; min-height: 120px; background: var(--panel); }
  video { width: 100%; height: 100%; object-fit: contain; display: block; }
  .audio video { display: none; }
  .wave { padding: 14px 16px; }
  .time { font-family: var(--narrow); font-size: 15px; }
</style>
