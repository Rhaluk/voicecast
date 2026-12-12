<script lang="ts">
  // Every line of one character moves to another: all of them at once, or just
  // the ones ticked here, for a character that holds two voices.
  import type { Character } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import { Service, app, apply, clock, notify } from "./app.svelte";
  import { player } from "./player.svelte";

  // from: the character whose lines go; onclose closes the sheet.
  let { from, onclose }: { from: Character; onclose: () => void } = $props();

  let into = $state("");
  let picked = $state<string[]>([]);
  let allBox: HTMLInputElement;

  const count = (id: string) => app.project!.lines.filter((l) => l.characterId === id).length;
  // The lines still belonging to this character, in time order.
  const lines = $derived(app.project!.lines.filter((l) => l.characterId === from.id));
  const moving = $derived(lines.length);
  const targets = $derived(app.project!.characters.filter((c) => c.id !== from.id));
  const target = $derived(targets.find((c) => c.id === into) ?? null);
  const all = $derived(moving > 0 && picked.length === moving);

  // Half ticked lines show a dash rather than a tick.
  $effect(() => {
    if (allBox) allBox.indeterminate = picked.length > 0 && !all;
  });

  function toggle(id: string) {
    picked = picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id];
  }

  function toggleAll() {
    picked = all ? [] : lines.map((l) => l.id);
  }

  /** Moves the given lines, then leaves the sheet open for the rest. */
  async function move(ids: string[]) {
    if (!target || !ids.length) return;
    const chosen = [...ids];
    const whole = chosen.length === moving;
    player.pause();
    player.endSolo();
    const project = await apply("Replikler taşınıyor", () =>
      whole
        ? Service.MoveLines(app.project!.id, from.id, target.id)
        : Service.MoveSelectedLines(app.project!.id, target.id, chosen),
    );
    if (!project) return;
    player.refresh();
    notify(`Taşındı: ${chosen.length} replik → ${target.name}`);
    picked = [];
    // The sheet closes itself when this character has no line left.
  }

  function keys(event: KeyboardEvent) {
    if (event.key === "Escape" && !app.busy) onclose();
  }
</script>

<svelte:window onkeydown={keys} />

<div class="overlay" role="dialog" aria-modal="true" aria-label="Replikleri taşı">
  <div class="sheet">
    <header class="row">
      <span class="dot" style:background={from.color}></span>
      <h1>Replikleri taşı</h1>
      <span class="dim ellipsis grow">{from.name}</span>
      <button class="quiet icon" onclick={onclose} aria-label="Kapat"><Icon name="x" /></button>
    </header>

    <div class="body">
      <p>Hangi karaktere geçsin?</p>

      {#if targets.length}
        <div class="row chips">
          {#each targets as c (c.id)}
            <button class="chip" class:on={into === c.id} onclick={() => (into = c.id)} aria-pressed={into === c.id}>
              <span class="dot" style:background={c.color}></span>
              {c.name}
              <span class="dim num" title="{count(c.id)} repliği var">{count(c.id)} replik</span>
            </button>
          {/each}
        </div>
      {:else}
        <p class="dim">
          Taşımak için başka bir karakter yok. Repliğin altındaki karakter seçicisinden "Yeni karakter" seçerek bir tane
          oluşturabilirsiniz.
        </p>
      {/if}

      <div class="row head">
        <label class="row tick">
          <input type="checkbox" bind:this={allBox} checked={all} onchange={toggleAll} />
          Tümünü seç
        </label>
        <span class="grow"></span>
        <span class="dim num">{moving} replik</span>
      </div>

      <ul>
        {#each lines as l (l.id)}
          <li>
            <label class="pick">
              <input type="checkbox" checked={picked.includes(l.id)} onchange={() => toggle(l.id)} />
              <span class="time num dim">{clock(l.start)}</span>
              <span class="text" class:none={!l.text}>{l.text || "(metin yok)"}</span>
            </label>
          </li>
        {/each}
      </ul>

      <p class="dim note">
        Seçtiklerinin sesi yeni karakter için yeniden çıkarılır. Bu karaktere replik kalmazsa listeden kalkar.
      </p>
    </div>

    <footer class="row">
      <span class="grow"></span>
      <button class="quiet" onclick={onclose}>Vazgeç</button>
      {#if picked.length}
        <button class="quiet" onclick={() => move(lines.map((l) => l.id))} disabled={!target || !!app.busy}>
          Tümünü taşı
        </button>
        <button class="primary" onclick={() => move(picked)} disabled={!target || !!app.busy}>
          <Icon name="arrows-left-right" />Seçilenleri taşı ({picked.length})
        </button>
      {:else}
        <button class="primary" onclick={() => move(lines.map((l) => l.id))} disabled={!target || !!app.busy}>
          <Icon name="arrows-left-right" />Tümünü taşı ({moving})
        </button>
      {/if}
    </footer>
  </div>
</div>

<style>
  .overlay { position: fixed; inset: 0; z-index: 8; display: grid; place-items: center; background: rgba(15, 17, 26, 0.7); }
  .sheet {
    width: min(520px, 94vw);
    max-height: 88vh;
    display: flex;
    flex-direction: column;
    border: 1px solid var(--edge);
    border-radius: 14px;
    background: var(--panel);
  }
  header { gap: 10px; padding: 12px 12px 12px 18px; border-bottom: 1px solid var(--edge); }
  h1 { font-size: 17px; }
  .dot { width: 10px; height: 10px; flex: none; border-radius: 50%; }
  .body { display: flex; flex-direction: column; gap: 12px; padding: 14px 18px 6px; min-height: 0; }
  .chips { flex-wrap: wrap; gap: 6px; }
  .chip { height: 30px; padding: 0 11px; gap: 7px; font-size: 13px; }
  .chip.on { border-color: var(--lamp); background: var(--raised); }
  .head { gap: 8px; }
  .tick { gap: 7px; color: var(--dim); font-size: 12px; }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
    min-height: 0;
    overflow-y: auto;
    border: 1px solid var(--edge);
    border-radius: 10px;
    background: var(--booth);
  }
  li + li { border-top: 1px solid var(--edge); }
  .pick { display: flex; align-items: center; gap: 9px; padding: 6px 10px; cursor: pointer; }
  .pick:hover { background: var(--raised); }
  .time { flex: none; font-size: 12px; }
  .text { min-width: 0; overflow: hidden; font-size: 13px; white-space: nowrap; text-overflow: ellipsis; }
  .text.none { color: var(--dim); font-style: italic; }
  .note { font-size: 12px; padding-bottom: 8px; }
  footer { gap: 8px; padding: 12px 18px; border-top: 1px solid var(--edge); }
</style>
