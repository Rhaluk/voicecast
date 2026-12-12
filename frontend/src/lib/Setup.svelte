<script lang="ts">
  import Icon from "./Icon.svelte";
  import { Service, app, asProject, clock, errorText, notify, run } from "./app.svelte";
  import { LANGUAGES, type LocalModel } from "./models";

  let {
    range,
    onback,
    oncancel,
    ondone,
  }: {
    range: { start: number; end: number } | null; // the part the picker confirmed
    onback: () => void;
    oncancel: (() => void) | null;
    ondone: () => void;
  } = $props();

  let speakers = $state(0);
  let language = $state("");
  let model = $state("");
  let models = $state<LocalModel[]>([]);

  const total = $derived(app.project!.sourceDuration || app.project!.duration);
  // A fresh import has no video for the analysis yet, only the copy to pick from.
  const hasVideo = $derived(!!(app.project!.video || app.project!.preview));
  // The part this run covers: the picker's choice, else what the project already had.
  const part = $derived(
    range ?? {
      start: app.project!.rangeStart ?? 0,
      end: app.project!.rangeEnd > 0 ? app.project!.rangeEnd : total,
    },
  );
  const whole = $derived(part.start <= 0.05 && part.end >= total - 0.05);

  const sentence = $derived(
    whole
      ? `Dosyanın tamamı (${clock(total)}) analiz edilir.`
      : `Dosyanın ${clock(part.start)} – ${clock(part.end)} arası (${clock(part.end - part.start)}) analiz edilir.`,
  );

  // Start from the saved settings, and again after the settings screen closes.
  $effect(() => {
    if (app.settingsOpen) return;
    Promise.all([Service.Settings(), Service.LocalModels()]).then(
      ([s, found]) => {
        [speakers, language, model] = [s.speakers, s.language, s.transcribeModel];
        models = (found ?? []).filter((m) => m.kind === "transcribe");
      },
      (error) => notify(errorText(error), true),
    );
  });

  async function analyze() {
    const project = await run(
      "Analiz başlıyor",
      () => Service.Analyze(app.project!.id, speakers, language, model, part.start, part.end),
      true,
    );
    if (project) {
      app.project = asProject(project);
      ondone();
    }
  }
</script>

<div class="setup">
  <div class="box">
    <Icon name={hasVideo ? "file-video" : "file-audio"} size={34} />
    <h1 class="ellipsis">{app.project!.name}</h1>
    <p class="dim">{sentence} Arka plan sesi ayrılır, konuşmalar yazıya dökülür ve karakterler bulunur.</p>

    <div class="fields">
      <label for="speakers">Karakter sayısı</label>
      <select id="speakers" bind:value={speakers}>
        <option value={0}>Otomatik bul</option>
        {#each Array.from({ length: 12 }, (_, i) => i + 1) as n}
          <option value={n}>{n}</option>
        {/each}
      </select>

      <label for="language">Konuşma dili</label>
      <select id="language" bind:value={language}>
        {#each LANGUAGES as l (l.id)}
          <option value={l.id}>{l.label}</option>
        {/each}
      </select>

      <label for="model">Transkript modeli</label>
      <select id="model" bind:value={model}>
        {#each models as m (m.id)}
          <option value={m.id}>{m.name}</option>
        {/each}
        {#if model && !models.some((m) => m.id === model)}
          <option value={model}>{model} (indirilecek)</option>
        {/if}
      </select>
    </div>
    <div class="row">
      <button class="quiet" onclick={() => (app.settingsOpen = true)}>
        <Icon name="gear-six" />Model ayarları
      </button>
      <button class="quiet" onclick={onback} disabled={!!app.busy}><Icon name="arrows-left-right" />Aralığı değiştir</button>
    </div>

    {#if app.project!.analyzed}
      <p class="warn row"><Icon name="warning-circle" />Yeniden analiz, bu projedeki tüm kayıtları ve düzeltmeleri siler.</p>
    {/if}

    <div class="row">
      {#if oncancel}<button onclick={oncancel}>Vazgeç</button>{/if}
      <button class="primary grow" onclick={analyze}>
        <Icon name="waveform" />{app.project!.analyzed ? "Sil ve yeniden analiz et" : "Analiz et"}
      </button>
    </div>
    <p class="dim small">İlk analizde modeller indirilir, bu birkaç dakika sürebilir.</p>
  </div>
</div>

<style>
  .setup { flex: 1; display: grid; place-items: center; padding: 24px; }
  .box { width: 440px; display: flex; flex-direction: column; gap: 14px; }
  h1 { font-size: 24px; }
  .fields { display: grid; grid-template-columns: auto 1fr; align-items: center; gap: 10px 16px; }
  .warn { color: var(--lamp); }
  .small { font-size: 12px; }
</style>
