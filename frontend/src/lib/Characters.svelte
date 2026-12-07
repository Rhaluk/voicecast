<script lang="ts">
  import Icon from "./Icon.svelte";
  import { Service, app, apply, clock } from "./app.svelte";
  import { player } from "./player.svelte";

  let { onreanalyze }: { onreanalyze: () => void } = $props();

  let merging = $state("");

  async function merge(into: string) {
    const from = merging;
    merging = "";
    await apply("Karakterler birleştiriliyor", () => Service.MergeCharacters(app.project!.id, from, into));
  }
</script>

<aside>
  <div class="row head">
    <Icon name="users-three" size={18} />
    <h2 class="grow">{app.project!.characters.length} karakter</h2>
    <button class="quiet icon" onclick={onreanalyze} title="Yeniden analiz et" aria-label="Yeniden analiz et">
      <Icon name="arrow-counter-clockwise" />
    </button>
  </div>

  {#if merging}
    <p class="dim hint">Birleştirilecek karakteri seçin.</p>
  {/if}

  <ul>
    {#each app.project!.characters as c (c.id)}
      <li style:--who={c.color}>
        <button
          class="quiet icon sample"
          onclick={() => (player.solo === c.id ? player.toggle() : player.playSolo(c.id))}
          title="Videoyla birlikte yalnız bu karakteri dinle"
          aria-label="{c.name} repliklerini videoyla dinle"
        >
          <Icon name={player.solo === c.id && player.playing ? "pause-fill" : "play-fill"} size={12} />
        </button>
        <div class="grow">
          <input
            type="text"
            value={c.name}
            aria-label="Karakter adı"
            onchange={(e) => apply("Ad kaydediliyor", () => Service.RenameCharacter(app.project!.id, c.id, e.currentTarget.value))}
            onkeydown={(e) => e.key === "Enter" && e.currentTarget.blur()}
          />
          <span class="dim num">{app.project!.lines.filter((l) => l.characterId === c.id).length} replik, {clock(c.seconds)}</span>
        </div>
        {#if !merging}
          <button class="quiet icon" onclick={() => (merging = c.id)} title="Başka karakterle birleştir" aria-label="Birleştir">
            <Icon name="git-merge" />
          </button>
        {:else if merging === c.id}
          <button class="quiet icon" onclick={() => (merging = "")} aria-label="Vazgeç"><Icon name="x" /></button>
        {:else}
          <button class="primary icon" onclick={() => merge(c.id)} aria-label="{c.name} ile birleştir"><Icon name="check" /></button>
        {/if}
      </li>
    {/each}
  </ul>

  <button class="again" onclick={() => (app.settingsOpen = true)}>
    <Icon name="users-three" />Karakterleri yeniden ayır
  </button>
</aside>

<style>
  aside { display: flex; flex-direction: column; min-height: 0; border-right: 1px solid var(--edge); }
  .head { padding: 12px 8px 8px 14px; }
  .hint { padding: 0 14px 8px; }
  ul { margin: 0; padding: 0 8px 12px; list-style: none; overflow-y: auto; }
  .again { margin: auto 10px 12px; flex: none; }
  li { display: flex; align-items: center; gap: 4px; padding: 8px 2px 8px 0; border-bottom: 1px solid var(--edge); }
  .sample { background: var(--who) !important; color: #11131c !important; border-radius: 50%; width: 30px; height: 30px; margin-right: 4px; }
  input { width: 100%; height: 24px; padding: 0 4px; border-color: transparent; background: transparent; font-weight: 600; }
  span { display: block; padding-left: 5px; font-size: 12px; }
</style>
