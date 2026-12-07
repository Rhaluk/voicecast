<script lang="ts">
  // The transcript as plain text. Controls appear only on the selected line.
  import type { Line } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import LineEditor from "./LineEditor.svelte";
  import { Service, app, apply, character, clock } from "./app.svelte";
  import { player } from "./player.svelte";

  // draft: the line open in the editor; its id is empty while it is new.
  let {
    selected,
    onselect,
    draft = $bindable(),
  }: { selected: string; onselect: (id: string) => void; draft: Line | null } = $props();

  let list: HTMLElement;

  $effect(() => {
    list?.querySelector(`[data-line="${selected}"]`)?.scrollIntoView({ block: "nearest" });
  });

  // A new line is edited where it will land.
  const insertAt = $derived.by(() => {
    if (!draft || draft.id) return -1;
    const index = app.project!.lines.findIndex((l) => l.start > draft!.start);
    return index < 0 ? app.project!.lines.length : index;
  });

  function close(id?: string) {
    draft = null;
    if (id !== undefined) onselect(id);
  }

  // Another character speaks during this line, so their voices were separated.
  const simultaneous = (line: Line) =>
    app.project!.lines.some((l) => l.characterId !== line.characterId && l.start < line.end && line.start < l.end);

  async function swap(lineId: string) {
    player.pause();
    player.endSolo();
    await apply("Sesler yer değiştiriyor", () => Service.SwapVoices(app.project!.id, lineId));
    player.refresh();
  }

  async function reassign(lineId: string, value: string) {
    await apply("Karakter sesleri güncelleniyor", () =>
      Service.SetLineCharacter(app.project!.id, lineId, value === "new" ? "" : value),
    );
    player.refresh();
  }
</script>

{#snippet editor()}
  {#key draft}
    <LineEditor line={draft!} onclose={close} />
  {/key}
{/snippet}

<div class="script" bind:this={list}>
  {#each app.project!.lines as line, i (line.id)}
    {@const who = character(line.characterId)}
    {@const turn = app.project!.lines[i - 1]?.characterId !== line.characterId}
    {#if insertAt === i}{@render editor()}{/if}
    {#if draft?.id === line.id}
      {@render editor()}
    {:else}
    <div class="line" class:turn class:selected={line.id === selected} data-line={line.id}>
      <span class="time num">{clock(line.start)}</span>

      <div class="grow">
        {#if turn}
          <strong style:color={who?.color}>{who?.name}</strong>
        {/if}

        <button class="text" onclick={() => onselect(line.id)} ondblclick={() => (draft = { ...line })}>
          {line.text || "(metin yok)"}
        </button>

        {#if line.id === selected}
          <div class="row tools">
            <button class="quiet" onclick={() => player.playRange(line.start, line.end)}>
              <Icon name="play-fill" size={11} />Dinle
            </button>
            <button class="quiet" onclick={() => (draft = { ...line })}>
              <Icon name="pencil-simple" />Düzelt
            </button>
            {#if simultaneous(line)}
              <button
                class="quiet"
                onclick={() => swap(line.id)}
                title="Aynı anda konuşan iki ses yanlış karakterlere gittiyse yer değiştirir"
              >
                <Icon name="arrows-left-right" />Sesleri değiştir
              </button>
            {/if}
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
    {/if}
  {/each}
  {#if insertAt === app.project!.lines.length}{@render editor()}{/if}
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
  .tools { padding: 4px 0 6px; gap: 4px; }
  .tools button { height: 26px; padding: 0 8px; font-size: 12px; }
  .tools button:first-child { margin-left: -8px; }
  .tools select { height: 26px; font-size: 12px; margin-left: auto; }
  .state { width: 16px; flex: none; padding-top: 3px; color: #4fd69c; }
</style>
