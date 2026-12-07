<script lang="ts">
  // Play, pause and seek one file, with its waveform.
  import Icon from "./Icon.svelte";
  import Waveform from "./Waveform.svelte";
  import { clock } from "./app.svelte";
  import { player } from "./player.svelte";

  // `at`: film time where this file begins; the picture then plays along.
  let { url, color, at = null }: { url: string; color?: string; at?: number | null } = $props();

  let duration = $state(0);

  const current = $derived(player.clipUrl === url);
  const playing = $derived(current && player.clipPlaying);
  const time = $derived(current ? player.clipTime : 0);

  function seek(event: MouseEvent) {
    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
    player.seekClip(url, ((event.clientX - box.left) / box.width) * duration, at);
  }
</script>

<div class="player">
  <button class="primary toggle" onclick={() => player.toggleClip(url, at)} aria-label={playing ? "Duraklat" : "Dinle"}>
    <Icon name={playing ? "pause-fill" : "play-fill"} size={18} />
  </button>
  <div class="grow">
    <button class="wave" onclick={seek} aria-label="Konuma atla">
      <Waveform {url} {color} height={52} bind:duration />
      {#if current && duration}
        <span class="head" style:left="{Math.min(100, (time / duration) * 100)}%"></span>
      {/if}
    </button>
    <div class="row dim num times">
      <span class="grow">{clock(time)}</span>
      <span>{clock(duration)}</span>
    </div>
  </div>
</div>

<style>
  .player { display: flex; align-items: flex-start; gap: 10px; }
  .toggle { width: 44px; height: 44px; margin-top: 4px; padding: 0; border-radius: 50%; flex: none; }
  .wave { position: relative; display: block; width: 100%; height: 52px; padding: 0; border: 0; background: none; }
  .head { position: absolute; top: 0; bottom: 0; width: 2px; background: var(--lamp); pointer-events: none; }
  .times { font-size: 11px; }
</style>
