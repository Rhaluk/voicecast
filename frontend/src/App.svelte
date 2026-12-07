<script lang="ts">
  import { onMount } from "svelte";
  import { Events } from "@wailsio/runtime";
  import Home from "./lib/Home.svelte";
  import Icon from "./lib/Icon.svelte";
  import Settings from "./lib/Settings.svelte";
  import Setup from "./lib/Setup.svelte";
  import Studio from "./lib/Studio.svelte";
  import { Service, app, asProject, errorText, notify, run } from "./lib/app.svelte";
  import { player, type Monitor } from "./lib/player.svelte";

  let reanalyzing = $state(false);

  const inStudio = $derived(!!app.project?.analyzed && !reanalyzing);
  const monitors: { id: Monitor; label: string; icon: "film-strip" | "music-notes" | "user-sound" }[] = [
    { id: "original", label: "Orijinal", icon: "film-strip" },
    { id: "background", label: "Fon", icon: "music-notes" },
    { id: "dub", label: "Dublaj", icon: "user-sound" },
  ];

  async function importFile(path: string) {
    const project = await run("Dosya hazırlanıyor", () => Service.ImportMedia(path));
    if (project) {
      reanalyzing = false;
      app.project = asProject(project);
    }
  }

  async function exportDub() {
    const path = await run("Dublaj dışa aktarılıyor", () => Service.ExportDub(app.project!.id, player.keepOriginal));
    if (path) notify(`Kaydedildi: ${path}`);
  }

  async function exportAssets() {
    const path = await run("Sesler dışa aktarılıyor", () => Service.ExportAssets(app.project!.id));
    if (path) notify(`Kaydedildi: ${path}`);
  }

  function close() {
    app.project = null;
    reanalyzing = false;
  }

  onMount(() => {
    Service.Status()
      .then((status) => {
        app.mediaBase = status?.mediaBase ?? "";
        app.problems = status?.problems ?? [];
      })
      .catch((error) => notify(errorText(error), true));

    const offProgress = Events.On("progress", (event: any) => {
      if (app.busy) {
        app.busy.label = event.data.stage;
        app.busy.pct = event.data.pct;
      }
    });
    // Dropped files are only accepted on the start screen.
    const offDrop = Events.On("file-dropped", (event: any) => {
      if (!app.project) importFile(event.data);
    });
    return () => {
      offProgress();
      offDrop();
    };
  });
</script>

<div class="window">
  <header>
    {#if app.project}
      <button class="quiet" onclick={close}><Icon name="caret-left" />Projeler</button>
      <span class="title ellipsis">{app.project.name}</span>
    {:else}
      <span class="title brand"><Icon name="user-sound" size={20} />VoiceCast</span>
    {/if}
    <span class="grow"></span>

    {#if inStudio}
      <div class="segmented" role="group" aria-label="Dinleme">
        {#each monitors as m (m.id)}
          <button class:on={player.monitor === m.id} aria-pressed={player.monitor === m.id} onclick={() => player.setMonitor(m.id)}>
            <Icon name={m.icon} />{m.label}
          </button>
        {/each}
      </div>
      <label class="row dim" title="Kaydı olmayan repliklerde orijinal ses kalır">
        <input type="checkbox" bind:checked={player.keepOriginal} onchange={() => player.refresh()} />
        Eksikte orijinal
      </label>
      <button onclick={exportAssets}><Icon name="folder-simple" />Sesleri çıkar</button>
      <button class="primary" onclick={exportDub}><Icon name="export" />Dublajı dışa aktar</button>
    {/if}
    <button class="quiet icon" onclick={() => (app.settingsOpen = true)} title="Ayarlar" aria-label="Ayarlar">
      <Icon name="gear-six" size={18} />
    </button>
  </header>

  {#if !app.project}
    <Home onimport={importFile} />
  {:else if !inStudio}
    <Setup oncancel={reanalyzing ? () => (reanalyzing = false) : null} ondone={() => (reanalyzing = false)} />
  {:else}
    {#key app.project.id}
      <Studio onreanalyze={() => (reanalyzing = true)} />
    {/key}
  {/if}
</div>

{#if app.settingsOpen}
  <Settings project={inStudio} onreanalyze={() => (reanalyzing = true)} />
{/if}

{#if app.busy}
  <div class="overlay" role="status" aria-live="polite">
    <div class="busy">
      <div class="row"><Icon name="circle-notch" size={20} spin /><strong>{app.busy.label}</strong></div>
      {#if app.busy.pct > 0}
        <div class="bar"><div style:width="{app.busy.pct * 100}%"></div></div>
      {/if}
      {#if app.busy.cancellable}
        <button onclick={() => Service.Cancel()}>İptal et</button>
      {/if}
    </div>
  </div>
{/if}

{#if app.toast}
  <div class="toast" class:error={app.toast.error} role="alert">
    <Icon name={app.toast.error ? "warning-circle" : "check"} size={18} />
    <span class="grow">{app.toast.text}</span>
    <button class="quiet icon" onclick={() => (app.toast = null)} aria-label="Kapat"><Icon name="x" /></button>
  </div>
{/if}

<style>
  .window { height: 100%; display: flex; flex-direction: column; min-height: 0; }
  header {
    --wails-draggable: drag;
    height: 52px;
    flex: none;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 12px 0 86px; /* room for the macOS window buttons */
    border-bottom: 1px solid var(--edge);
  }
  header button, header label, .segmented { --wails-draggable: no-drag; }
  .title { font-weight: 600; font-size: 14px; max-width: 260px; }
  .brand { display: flex; align-items: center; gap: 8px; }
  .segmented { display: flex; gap: 2px; padding: 3px; border-radius: 10px; background: var(--panel); }
  .segmented button { height: 28px; border: 0; background: transparent; color: var(--dim); }
  .segmented button.on { background: var(--raised); color: var(--ink); }
  .overlay { position: fixed; inset: 0; display: grid; place-items: center; background: rgba(15, 17, 26, 0.7); z-index: 10; }
  .busy { width: 360px; display: flex; flex-direction: column; gap: 14px; padding: 20px; border-radius: 14px; background: var(--raised); }
  .bar { height: 6px; border-radius: 3px; background: var(--booth); overflow: hidden; }
  .bar div { height: 100%; background: var(--lamp); transition: width 0.3s; }
  .toast {
    position: fixed;
    left: 50%;
    bottom: 18px;
    transform: translateX(-50%);
    z-index: 20;
    width: min(620px, 92vw);
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 8px 8px 14px;
    border: 1px solid var(--edge);
    border-radius: 12px;
    background: var(--raised);
    user-select: text;
  }
  .toast.error { border-color: var(--rec); }
</style>
