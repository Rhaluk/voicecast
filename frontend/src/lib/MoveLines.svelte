<script lang="ts">
  // Every line of one character moves to another, for a voice that was split in
  // two or that went to the wrong character.
  import type { Character } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import { Service, app, apply, notify } from "./app.svelte";
  import { player } from "./player.svelte";

  // from: the character whose lines go; onclose closes the sheet.
  let { from, onclose }: { from: Character; onclose: () => void } = $props();

  let into = $state("");

  const count = (id: string) => app.project!.lines.filter((l) => l.characterId === id).length;
  const moving = $derived(count(from.id));
  const targets = $derived(app.project!.characters.filter((c) => c.id !== from.id));
  const target = $derived(targets.find((c) => c.id === into) ?? null);

  async function move() {
    if (!target) return;
    const moved = moving;
    player.pause();
    player.endSolo();
    const project = await apply("Replikler taşınıyor", () => Service.MoveLines(app.project!.id, from.id, target.id));
    if (!project) return;
    player.refresh();
    notify(`Taşındı: ${moved} replik → ${target.name}`);
    onclose();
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
      <p>
        Bu karakterin <strong class="num">{moving} repliğinin tamamı</strong> hangi karaktere geçsin?
      </p>

      {#if targets.length}
        <ul>
          {#each targets as c (c.id)}
            <li>
              <button class="who" class:on={into === c.id} onclick={() => (into = c.id)} aria-pressed={into === c.id}>
                <span class="dot" style:background={c.color}></span>
                <strong class="grow ellipsis">{c.name}</strong>
                <span class="dim num">{count(c.id)} replik</span>
                {#if into === c.id}<Icon name="check" />{/if}
              </button>
            </li>
          {/each}
        </ul>
        <p class="dim note">
          Sesler yeni karakter için yeniden çıkarılır. Kaynak karaktere replik kalmazsa listeden kalkar.
        </p>
      {:else}
        <p class="dim">
          Taşımak için başka bir karakter yok. Repliğin altındaki karakter seçicisinden "Yeni karakter" seçerek bir tane
          oluşturabilirsiniz.
        </p>
      {/if}
    </div>

    <footer>
      {#if target}
        <p class="dim num small">{moving} replik → {target.name}</p>
      {/if}
      <div class="row">
        <span class="grow"></span>
        <button class="quiet" onclick={onclose}>Vazgeç</button>
        <button class="primary" onclick={move} disabled={!target || moving === 0 || !!app.busy}>
          <Icon name="arrows-left-right" />Taşı
        </button>
      </div>
    </footer>
  </div>
</div>

<style>
  .overlay { position: fixed; inset: 0; z-index: 8; display: grid; place-items: center; background: rgba(15, 17, 26, 0.7); }
  .sheet {
    width: min(440px, 94vw);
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
  .body { overflow-y: auto; padding: 16px 18px; display: flex; flex-direction: column; gap: 14px; min-height: 0; }
  ul { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 6px; }
  .who { width: 100%; justify-content: flex-start; gap: 10px; height: 38px; padding: 0 12px; text-align: left; }
  .who.on { border-color: var(--lamp); background: var(--raised); }
  .note { font-size: 12px; }
  footer { display: flex; flex-direction: column; gap: 8px; padding: 12px 18px; border-top: 1px solid var(--edge); }
  .small { font-size: 12px; }
</style>
