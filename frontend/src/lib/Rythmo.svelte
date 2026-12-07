<script lang="ts">
  // The rythmo band of a dubbing booth: the script slides past a fixed mark,
  // and each sentence is stretched to exactly the time it takes to say.
  import { app, character } from "./app.svelte";
  import { player } from "./player.svelte";

  let { selected, onselect }: { selected: string; onselect: (id: string) => void } = $props();

  const SPEED = 150; // pixels per second
  const MARK = 0.22; // position of the sync mark, as a share of the width

  let width = $state(800);

  const visible = $derived.by(() => {
    const from = player.time - (width * MARK) / SPEED;
    const to = from + width / SPEED;
    return app.project!.lines.filter((l) => l.end > from && l.start < to);
  });

  function fit(node: HTMLElement, spec: { text: string; width: number }) {
    const stretch = ({ width }: { text: string; width: number }) => {
      node.style.transform = "none";
      const natural = node.scrollWidth;
      if (natural) node.style.transform = `scaleX(${width / natural})`;
    };
    stretch(spec);
    return { update: stretch };
  }

  function scrub(event: WheelEvent) {
    player.pause();
    player.seek(player.time + (event.deltaX + event.deltaY) / SPEED);
  }
</script>

<div class="band" bind:clientWidth={width} onwheel={scrub}>
  <div class="strip" style:transform="translateX({width * MARK - player.time * SPEED}px)">
    {#each visible as line (line.id)}
      {@const owner = character(line.characterId)}
      <button
        class="line"
        class:selected={line.id === selected}
        style:left="{line.start * SPEED}px"
        style:width="{(line.end - line.start) * SPEED}px"
        style:--who={owner?.color}
        title={owner?.name}
        onclick={() => onselect(line.id)}
      >
        <span use:fit={{ text: line.text, width: (line.end - line.start) * SPEED - 6 }}>{line.text}</span>
      </button>
    {/each}
  </div>
  <div class="mark" style:left="{MARK * 100}%"></div>
</div>

<style>
  .band {
    position: relative;
    height: 64px;
    flex: none;
    overflow: hidden;
    background: var(--film);
    border-radius: 10px;
  }
  .strip { position: absolute; inset: 0; will-change: transform; }
  .line {
    position: absolute;
    top: 8px;
    height: 48px;
    padding: 0 3px;
    justify-content: flex-start;
    overflow: hidden;
    border: 0;
    border-bottom: 3px solid var(--who);
    border-radius: 0;
    background: transparent;
    color: color-mix(in srgb, var(--who) 55%, #11131c);
    font: 600 24px/1 var(--narrow);
  }
  .line.selected { background: color-mix(in srgb, var(--who) 18%, transparent); }
  .line span { display: inline-block; transform-origin: left center; }
  .mark { position: absolute; top: 0; bottom: 0; width: 2px; background: var(--rec); pointer-events: none; }
</style>
