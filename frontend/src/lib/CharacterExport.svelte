<script lang="ts">
  import Icon from "./Icon.svelte";
  import { Service, app, notify, run } from "./app.svelte";

  /** text: the script as .txt; audio: one .wav for each character. */
  let { kind }: { kind: "text" | "audio" } = $props();

  const labels = {
    text: { button: "Metni dışa aktar", icon: "file-text", busy: "Metin dışa aktarılıyor", option: "Her karakter ayrı dosya olsun" },
    audio: { button: "Sesleri dışa aktar", icon: "file-audio", busy: "Sesler dışa aktarılıyor", option: "Fon müziğini ve tüm sesi de ekle" },
  } as const;
  const label = $derived(labels[kind]);

  let root: HTMLElement;
  let open = $state(false);
  let picked = $state<string[]>([]);
  let option = $state(false);

  const characters = $derived(app.project!.characters);
  const chosen = $derived(characters.filter((c) => picked.includes(c.id)).map((c) => c.id));
  const all = $derived(characters.length > 0 && chosen.length === characters.length);
  const count = (id: string) => app.project!.lines.filter((l) => l.characterId === id).length;

  function toggle(id: string) {
    picked = picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id];
  }

  async function save() {
    open = false;
    const id = app.project!.id;
    const result = await run(label.busy, () =>
      kind === "text" ? Service.ExportTranscript(id, chosen, option) : Service.ExportAssets(id, chosen, option),
    );
    if (result) notify(`Kaydedildi: ${result}`);
  }
</script>

<svelte:window
  onclick={(e) => !root.contains(e.target as Node) && (open = false)}
  onkeydown={(e) => e.key === "Escape" && (open = false)}
/>

<div class="export" bind:this={root}>
  <button onclick={() => (open = !open)} aria-haspopup="dialog" aria-expanded={open}>
    <Icon name={label.icon} />{label.button}
  </button>
  {#if open}
    <div class="pop" role="dialog" aria-label={label.button}>
      <label class="row all">
        <input
          type="checkbox"
          checked={all}
          indeterminate={chosen.length > 0 && !all}
          onchange={() => (picked = all ? [] : characters.map((c) => c.id))}
        />
        Hepsini seç
      </label>
      <ul>
        {#each characters as c (c.id)}
          <li>
            <label class="row" style:--who={c.color}>
              <input type="checkbox" checked={picked.includes(c.id)} onchange={() => toggle(c.id)} />
              <span class="swatch"></span>
              <span class="grow ellipsis">{c.name}</span>
              <span class="dim num">{count(c.id)} replik</span>
            </label>
          </li>
        {/each}
      </ul>
      <label class="row split dim">
        <input type="checkbox" bind:checked={option} />
        {label.option}
      </label>
      <button class="primary" disabled={chosen.length === 0} onclick={save}>
        <Icon name="export" />Dışa aktar
      </button>
    </div>
  {/if}
</div>

<style>
  .export { position: relative; --wails-draggable: no-drag; }
  .pop {
    position: absolute;
    right: 0;
    top: calc(100% + 6px);
    z-index: 9;
    width: 280px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px;
    border: 1px solid var(--edge);
    border-radius: 10px;
    background: var(--raised);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }
  .pop button { --wails-draggable: no-drag; justify-content: center; }
  ul { list-style: none; margin: 0; padding: 6px 0; max-height: 260px; overflow-y: auto; border-block: 1px solid var(--edge); }
  .row { gap: 8px; padding: 5px 2px; cursor: pointer; }
  .all { font-weight: 600; }
  .swatch { width: 8px; height: 8px; border-radius: 50%; background: var(--who); flex: none; }
  .split { font-size: 12px; }
</style>
