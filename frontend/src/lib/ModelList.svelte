<script lang="ts">
  // Pick one of the models found on disk.
  import type { LocalModel } from "./models";

  let {
    models,
    value = $bindable(),
    name,
    onchange,
  }: { models: LocalModel[]; value: string; name: string; onchange?: (id: string) => void } = $props();

  const size = (bytes: number) =>
    bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
  const missing = $derived(value && !models.some((m) => m.id === value));
</script>

<div class="list" role="radiogroup" aria-label={name}>
  {#each models as m (m.id)}
    <label class:on={value === m.id} title={m.path}>
      <input type="radio" {name} value={m.id} bind:group={value} onchange={() => onchange?.(m.id)} />
      <span class="grow">
        <strong>{m.name}</strong>
        <span class="dim ellipsis">{m.id}</span>
      </span>
      <span class="dim num">{size(m.size)}</span>
    </label>
  {/each}
  {#if missing}
    <label class="on">
      <input type="radio" {name} value={value} checked />
      <span class="grow">
        <strong class="warn">Seçili model diskte yok</strong>
        <span class="dim ellipsis">{value}</span>
      </span>
    </label>
  {/if}
  {#if !models.length && !missing}
    <p class="dim">Bu işe uygun indirilmiş model bulunamadı.</p>
  {/if}
</div>

<style>
  .list { display: flex; flex-direction: column; gap: 6px; }
  label { display: flex; align-items: center; gap: 10px; padding: 8px 12px; border: 1px solid var(--edge); border-radius: 10px; }
  label.on { border-color: var(--lamp); background: var(--booth); }
  input { accent-color: var(--lamp); margin: 0; flex: none; }
  .grow { display: flex; flex-direction: column; }
  .grow span { font-size: 11px; max-width: 360px; }
  .warn { color: var(--lamp); }
</style>
