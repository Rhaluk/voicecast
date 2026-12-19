<script lang="ts">
  import Icon from "./Icon.svelte";
  import { t } from "./i18n.svelte";
  import { PLAYBACK_RATES } from "./player.svelte";

  let { value, onchange }: { value: number; onchange: (rate: number) => void } = $props();

  let open = $state(false);
  let root: HTMLDivElement;

  function format(rate: number): string {
    return `${rate}×`;
  }

  function pick(rate: number) {
    onchange(rate);
    open = false;
  }

  function outside(event: PointerEvent) {
    if (open && !root.contains(event.target as Node)) open = false;
  }

  function onkey(event: KeyboardEvent) {
    if (open && event.key === "Escape") {
      open = false;
      event.stopPropagation();
      event.preventDefault();
    }
  }
</script>

<svelte:window onpointerdown={outside} onkeydowncapture={onkey} />

<div class="speed" bind:this={root}>
  <button
    class="trigger num"
    class:active={value !== 1}
    type="button"
    aria-haspopup="menu"
    aria-expanded={open}
    aria-label={t("Playback speed", "Oynatma hızı")}
    title={t("Playback speed (Shift + , / .)", "Oynatma hızı (Shift + , / .)")}
    onclick={() => (open = !open)}
  >
    <span>{format(value)}</span>
    <Icon name="caret-down" size={12} />
  </button>

  {#if open}
    <div class="menu" role="menu" aria-label={t("Playback speed", "Oynatma hızı")}>
      <div class="head dim">{t("Playback speed", "Oynatma hızı")}</div>
      {#each PLAYBACK_RATES as rate (rate)}
        {@const selected = rate === value}
        <button
          class="item num"
          class:selected
          type="button"
          role="menuitemradio"
          aria-checked={selected}
          onclick={() => pick(rate)}
        >
          <span class="mark">
            {#if selected}
              <Icon name="check" size={14} />
            {/if}
          </span>
          <span class="grow label">{rate === 1 ? t("Normal", "Normal") : format(rate)}</span>
          {#if rate === 1}
            <span class="dim tag">1×</span>
          {/if}
        </button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .speed { position: relative; flex: none; }
  .trigger {
    min-width: 58px;
    padding: 0 9px;
    gap: 4px;
    font-size: 12px;
    font-weight: 600;
  }
  .trigger.active {
    color: var(--lamp);
    border-color: var(--lamp);
  }
  .menu {
    position: absolute;
    right: 0;
    bottom: calc(100% + 6px);
    z-index: 30;
    min-width: 152px;
    padding: 6px;
    border: 1px solid var(--edge);
    border-radius: 10px;
    background: var(--panel);
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .head {
    padding: 4px 8px 6px;
    margin-bottom: 2px;
    border-bottom: 1px solid var(--edge);
    font-size: 11px;
    font-weight: 600;
  }
  .item {
    width: 100%;
    height: 28px;
    padding: 0 8px;
    border: 0;
    border-radius: 6px;
    background: transparent;
    justify-content: flex-start;
    gap: 8px;
    font-size: 13px;
  }
  .item:hover { background: var(--raised); }
  .item.selected { background: var(--raised); color: var(--lamp); font-weight: 600; }
  .mark { width: 14px; display: inline-flex; align-items: center; justify-content: center; flex: none; }
  .label { text-align: left; }
  .tag { font-size: 11px; font-weight: 500; }
</style>
