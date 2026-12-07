<script lang="ts">
  import Icon from "./Icon.svelte";
  import { Service, app, apply, character, clock } from "./app.svelte";
  import { player } from "./player.svelte";

  let { selected, onselect }: { selected: string; onselect: (id: string) => void } = $props();

  let editing = $state("");
  let draft = $state("");
  let list: HTMLElement;

  $effect(() => {
    list?.querySelector(`[data-line="${selected}"]`)?.scrollIntoView({ block: "nearest" });
  });

  function edit(id: string, text: string) {
    editing = id;
    draft = text;
  }

  async function save() {
    const id = editing;
    if (!id) return;
    editing = "";
    const line = app.project!.lines.find((l) => l.id === id);
    if (line && draft.trim() !== line.text) {
      await apply("Metin kaydediliyor", () => Service.SetLineText(app.project!.id, id, draft));
    }
  }

  async function reassign(lineId: string, value: string) {
    await apply("Karakter sesleri güncelleniyor", () =>
      Service.SetLineCharacter(app.project!.id, lineId, value === "new" ? "" : value),
    );
    player.refresh();
  }
</script>

<div class="script" bind:this={list}>
  {#each app.project!.lines as line (line.id)}
    <div class="line" class:selected={line.id === selected} data-line={line.id}>
      <button class="quiet time num" onclick={() => { onselect(line.id); player.playRange(line.start, line.end); }} title="Bu repliği oynat">
        <Icon name="play-fill" size={10} />{clock(line.start)}
      </button>

      <select
        class="who"
        style:--who={character(line.characterId)?.color}
        value={line.characterId}
        onchange={(e) => reassign(line.id, e.currentTarget.value)}
        aria-label="Repliğin karakteri"
      >
        {#each app.project!.characters as c (c.id)}
          <option value={c.id}>{c.name}</option>
        {/each}
        <option value="new">Yeni karakter</option>
      </select>

      {#if editing === line.id}
        <!-- svelte-ignore a11y_autofocus -->
        <textarea
          class="grow"
          rows="2"
          autofocus
          bind:value={draft}
          onblur={save}
          onkeydown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); save(); }
            if (e.key === "Escape") editing = "";
          }}
        ></textarea>
      {:else}
        <button class="quiet grow text" onclick={() => onselect(line.id)} ondblclick={() => edit(line.id, line.text)}>
          {line.text}
        </button>
        <button class="quiet icon" onclick={() => edit(line.id, line.text)} aria-label="Metni düzelt" title="Metni düzelt">
          <Icon name="pencil-simple" />
        </button>
      {/if}

      <span class="state" title={line.takeId ? "Dublaj kaydı var" : "Henüz kayıt yok"}>
        {#if line.takeId}<Icon name="check" />{/if}
      </span>
    </div>
  {/each}
</div>

<style>
  .script { flex: 1; min-height: 0; overflow-y: auto; border-top: 1px solid var(--edge); }
  .line { display: flex; align-items: center; gap: 8px; padding: 3px 6px; border-bottom: 1px solid var(--edge); }
  .line.selected { background: var(--panel); box-shadow: inset 3px 0 0 var(--lamp); }
  .time { width: 84px; flex: none; justify-content: flex-start; font-family: var(--narrow); font-size: 14px; }
  .who { width: 128px; flex: none; height: 28px; border-left: 4px solid var(--who); }
  .text {
    height: auto;
    min-height: 32px;
    padding: 5px 8px;
    justify-content: flex-start;
    text-align: left;
    white-space: normal;
    color: var(--ink) !important;
  }
  .state { width: 16px; flex: none; color: #4fd69c; }
</style>
