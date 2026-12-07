<script lang="ts">
  import Icon from "./Icon.svelte";
  import { Service, app, asProject, clock, run } from "./app.svelte";

  let { oncancel, ondone }: { oncancel: (() => void) | null; ondone: () => void } = $props();

  let speakers = $state(0);
  let language = $state("");
  let model = $state("small");

  async function analyze() {
    const project = await run(
      "Analiz başlıyor",
      () => Service.Analyze(app.project!.id, speakers, language, model),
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
    <Icon name={app.project!.video ? "file-video" : "file-audio"} size={34} />
    <h1 class="ellipsis">{app.project!.name}</h1>
    <p class="dim">{clock(app.project!.duration)}. Arka plan sesi ayrılır, konuşmalar yazıya dökülür ve karakterler bulunur.</p>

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
        <option value="">Otomatik algıla</option>
        <option value="tr">Türkçe</option>
        <option value="en">İngilizce</option>
        <option value="de">Almanca</option>
        <option value="fr">Fransızca</option>
        <option value="es">İspanyolca</option>
        <option value="it">İtalyanca</option>
        <option value="ja">Japonca</option>
        <option value="ko">Korece</option>
      </select>

      <label for="model">Transkript kalitesi</label>
      <select id="model" bind:value={model}>
        <option value="base">Hızlı (base)</option>
        <option value="small">Dengeli (small)</option>
        <option value="medium">İyi (medium)</option>
        <option value="large-v3-turbo">En iyi (large-v3-turbo)</option>
      </select>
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
