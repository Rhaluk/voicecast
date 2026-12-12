<script lang="ts">
  import Icon from "./Icon.svelte";
  import { Service, app, apply, clock } from "./app.svelte";
  import { player } from "./player.svelte";

  let { onreanalyze }: { onreanalyze: () => void } = $props();

  let list: HTMLUListElement;

  const count = (id: string) => app.project!.lines.filter((l) => l.characterId === id).length;

  /** Asks which character the lines of this one should go to. */
  function offerMove(id: string) {
    player.pause();
    player.endSolo();
    app.moving = id;
  }

  /** For a voice the analysis missed or put together with another one. */
  async function add() {
    player.pause();
    player.endSolo();
    const before = app.project!.characters.length;
    const project = await apply("Karakter ekleniyor", () => Service.AddCharacter(app.project!.id));
    const id = project && project.characters.length > before ? project.characters.at(-1)!.id : "";
    // Scroll the new row into view and select its name, so it can be typed over.
    requestAnimationFrame(() => {
      const row = id ? list?.querySelector<HTMLElement>(`[data-who="${id}"]`) : null;
      row?.scrollIntoView({ block: "nearest" });
      row?.querySelector<HTMLInputElement>("input")?.select();
    });
  }

  async function remove(id: string) {
    await apply("Karakter siliniyor", () => Service.DeleteCharacter(app.project!.id, id));
  }
</script>

<aside>
  <div class="row head">
    <Icon name="users-three" size={18} />
    <h2 class="grow">{app.project!.characters.length} karakter</h2>
    <button class="quiet icon" onclick={add} title="Yeni karakter ekle" aria-label="Yeni karakter ekle">
      <Icon name="plus" />
    </button>
    <button class="quiet icon" onclick={onreanalyze} title="Yeniden analiz et" aria-label="Yeniden analiz et">
      <Icon name="arrow-counter-clockwise" />
    </button>
  </div>

  <ul bind:this={list}>
    {#each app.project!.characters as c (c.id)}
      <li style:--who={c.color} data-who={c.id}>
        <button
          class="quiet icon sample"
          disabled={count(c.id) === 0}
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
          <span class="dim num">
            {count(c.id) ? `${count(c.id)} replik, ${clock(c.seconds)}` : "henüz replik yok"}
          </span>
        </div>
        {#if count(c.id) === 0}
          <button
            class="quiet icon"
            onclick={() => remove(c.id)}
            title="Boş karakteri sil"
            aria-label="{c.name} karakterini sil"
          >
            <Icon name="trash" />
          </button>
        {:else}
          <button
            class="quiet icon"
            onclick={() => offerMove(c.id)}
            title="Bütün repliklerini başka bir karaktere taşı"
            aria-label="{c.name} karakterinin bütün repliklerini başka karaktere taşı"
          >
            <Icon name="git-merge" />
          </button>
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
  ul { margin: 0; padding: 0 8px 12px; list-style: none; overflow-y: auto; }
  .again { margin: auto 10px 12px; flex: none; }
  li { display: flex; align-items: center; gap: 4px; padding: 8px 2px 8px 0; border-bottom: 1px solid var(--edge); }
  .sample { background: var(--who) !important; color: #11131c !important; border-radius: 50%; width: 30px; height: 30px; margin-right: 4px; }
  input { width: 100%; height: 24px; padding: 0 4px; border-color: transparent; background: transparent; font-weight: 600; }
  span { display: block; padding-left: 5px; font-size: 12px; }
</style>
