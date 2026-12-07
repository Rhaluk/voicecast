<script lang="ts">
  // The transcript as plain text. Controls appear only on the selected line.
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
  {#each app.project!.lines as line, i (line.id)}
    {@const who = character(line.characterId)}
    {@const turn = app.project!.lines[i - 1]?.characterId !== line.characterId}
    <div class="line" class:turn class:selected={line.id === selected} data-line={line.id}>
      <span class="time num">{clock(line.start)}</span>

      <div class="grow">
        {#if turn}
          <strong style:color={who?.color}>{who?.name}</strong>
        {/if}

        {#if editing === line.id}
          <!-- svelte-ignore a11y_autofocus -->
          <textarea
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
          <button class="text" onclick={() => onselect(line.id)} ondblclick={() => edit(line.id, line.text)}>
            {line.text}
          </button>
        {/if}

        {#if line.id === selected && editing !== line.id}
          <div class="row tools">
            <button class="quiet" onclick={() => player.playRange(line.start, line.end)}>
              <Icon name="play-fill" size={11} />Dinle
            </button>
            <button class="quiet" onclick={() => edit(line.id, line.text)}>
              <Icon name="pencil-simple" />Düzelt
            </button>
            <select value={line.characterId} onchange={(e) => reassign(line.id, e.currentTarget.value)} aria-label="Repliğin karakteri">
              {#each app.project!.characters as c (c.id)}
                <option value={c.id}>{c.name}</option>
              {/each}
              <option value="new">Yeni karakter</option>
            </select>
          </div>
        {/if}
      </div>

      <span class="state" title={line.takeId ? "Dublaj kaydı var" : undefined}>
        {#if line.takeId}<Icon name="check" />{/if}
      </span>
    </div>
  {/each}
</div>

<style>
  .script { flex: 1; min-height: 0; overflow-y: auto; padding-right: 4px; }
  .line { display: flex; gap: 14px; padding: 2px 10px; border-radius: 8px; }
  .line.turn { margin-top: 10px; }
  .line.selected { background: var(--panel); }
  .time { width: 52px; flex: none; padding-top: 3px; color: var(--dim); font-size: 12px; }
  .line.turn .time { padding-top: 1px; }
  strong { display: block; font-size: 12px; }
  .text {
    display: block;
    width: 100%;
    height: auto;
    padding: 1px 0;
    border: 0;
    border-radius: 0;
    background: none;
    font-size: 15px;
    line-height: 1.55;
    text-align: left;
    white-space: normal;
  }
  textarea { width: 100%; font-size: 15px; }
  .tools { padding: 4px 0 6px; gap: 4px; }
  .tools button { height: 26px; padding: 0 8px; font-size: 12px; }
  .tools button:first-child { margin-left: -8px; }
  .tools select { height: 26px; font-size: 12px; margin-left: auto; }
  .state { width: 16px; flex: none; padding-top: 3px; color: #4fd69c; }
</style>
