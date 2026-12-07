<script lang="ts">
  // Which models turn speech into text and tell the characters apart.
  import { onMount } from "svelte";
  import type { Settings } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import { Service, app, apply, errorText, notify } from "./app.svelte";
  import { EMBEDDING_MODELS, LANGUAGES, METHODS, TRANSCRIBE_MODELS } from "./models";
  import { player } from "./player.svelte";

  // project: an analyzed project is open behind this screen.
  let { project, onreanalyze }: { project: boolean; onreanalyze: () => void } = $props();

  let settings = $state<Settings | null>(null);
  let access = $state<Record<string, boolean | undefined>>({});
  let ownTranscriber = $state(false);
  let ownEmbedding = $state(false);

  function show(loaded: Settings) {
    settings = loaded;
    ownTranscriber = !TRANSCRIBE_MODELS.some((m) => m.id === loaded.transcribeModel);
    ownEmbedding = !EMBEDDING_MODELS.some((m) => m.id === loaded.embeddingModel);
  }

  const fail = (error: unknown) => notify(errorText(error), true);

  onMount(() => {
    Service.Settings().then(show, fail);
    Service.PipelineAccess().then((a) => (access = a ?? {}), () => {});
  });

  const close = () => (app.settingsOpen = false);

  async function save(): Promise<boolean> {
    try {
      await Service.SaveSettings($state.snapshot(settings!));
      return true;
    } catch (error) {
      fail(error);
      return false;
    }
  }

  async function saveAndClose() {
    if (await save()) close();
  }

  async function findCharacters() {
    const speakers = settings!.speakers;
    if (!(await save())) return;
    close();
    player.pause();
    player.endSolo();
    const done = await apply("Karakterler yeniden ayrılıyor", () => Service.FindCharacters(app.project!.id, speakers));
    if (done) {
      notify(`${done.characters.length} karakter bulundu.`);
      player.refresh();
    }
  }

  async function reanalyze() {
    if (!(await save())) return;
    close();
    onreanalyze();
  }
</script>

<svelte:window onkeydown={(e) => e.key === "Escape" && close()} />

<div class="overlay">
  <div class="sheet" role="dialog" aria-modal="true" aria-label="Ayarlar">
    <header class="row">
      <h1 class="grow">Ayarlar</h1>
      <button class="quiet icon" onclick={close} aria-label="Kapat"><Icon name="x" size={18} /></button>
    </header>

    {#if settings}
      <div class="body">
        <section>
          <h2 class="row"><Icon name="file-audio" />Sesten metin çıkarma</h2>
          <div class="fields">
            <label for="s-model">Model</label>
            <select
              id="s-model"
              value={ownTranscriber ? "own" : settings.transcribeModel}
              onchange={(e) => {
                ownTranscriber = e.currentTarget.value === "own";
                if (!ownTranscriber) settings!.transcribeModel = e.currentTarget.value;
              }}
            >
              {#each TRANSCRIBE_MODELS as m (m.id)}
                <option value={m.id}>{m.label}</option>
              {/each}
              <option value="own">Başka bir model</option>
            </select>
            {#if ownTranscriber}
              <label for="s-model-own">Model adı</label>
              <input id="s-model-own" type="text" bind:value={settings.transcribeModel} placeholder="kullanıcı/model (faster-whisper biçimi)" />
            {/if}

            <label for="s-language">Konuşma dili</label>
            <select id="s-language" bind:value={settings.language}>
              {#each LANGUAGES as l (l.id)}
                <option value={l.id}>{l.label}</option>
              {/each}
            </select>

            <label for="s-hints">İsimler ve terimler</label>
            <input id="s-hints" type="text" bind:value={settings.hints} placeholder="Abdülhamit, Menderes, Kemalizm" />

            <label for="s-beam">Arama genişliği</label>
            <div class="row">
              <input id="s-beam" type="range" min="1" max="10" step="1" bind:value={settings.beamSize} />
              <span class="num value">{settings.beamSize}</span>
            </div>
          </div>
          <label class="row"><input type="checkbox" bind:checked={settings.vad} />Konuşma olmayan yerleri atla</label>
          <p class="dim">Bağırışlı sahnede replik kayboluyorsa bunu kapatın. Metin ayarları yeniden analizde uygulanır.</p>
        </section>

        <section>
          <h2 class="row"><Icon name="users-three" />Karakterleri ayırma</h2>
          <div class="fields">
            <label for="s-method">Yöntem</label>
            <select id="s-method" bind:value={settings.method}>
              {#each METHODS as m (m.id)}
                <option value={m.id}>{m.label}{access[m.id] === false ? " (erişim yok)" : ""}</option>
              {/each}
            </select>

            <label for="s-embedding">Ses izi modeli</label>
            <select
              id="s-embedding"
              value={ownEmbedding ? "own" : settings.embeddingModel}
              onchange={(e) => {
                ownEmbedding = e.currentTarget.value === "own";
                if (!ownEmbedding) settings!.embeddingModel = e.currentTarget.value;
              }}
            >
              {#each EMBEDDING_MODELS as m (m.id)}
                <option value={m.id}>{m.label}</option>
              {/each}
              <option value="own">Başka bir model</option>
            </select>
            {#if ownEmbedding}
              <label for="s-embedding-own">Model adı</label>
              <input id="s-embedding-own" type="text" bind:value={settings.embeddingModel} placeholder="kullanıcı/model (pyannote biçimi)" />
            {/if}

            <label for="s-speakers">Karakter sayısı</label>
            <select id="s-speakers" bind:value={settings.speakers}>
              <option value={0}>Otomatik bul</option>
              {#each Array.from({ length: 12 }, (_, i) => i + 1) as n}
                <option value={n}>{n}</option>
              {/each}
            </select>

            <label for="s-threshold">Ayırma eşiği</label>
            <div class="row">
              <input id="s-threshold" type="range" min="0.5" max="1" step="0.01" bind:value={settings.threshold} disabled={settings.speakers > 0} />
              <span class="num value">{settings.threshold.toFixed(2)}</span>
            </div>

            <label for="s-min">En kısa belirleyici replik</label>
            <div class="row">
              <input id="s-min" type="range" min="0" max="2" step="0.1" bind:value={settings.minSeconds} />
              <span class="num value">{settings.minSeconds.toFixed(1)} sn</span>
            </div>
          </div>
          <p class="dim">
            Farklı kişiler tek karakterde toplanıyorsa eşiği düşürün ya da sayıyı elle verin. Bir kişi birçok
            karaktere bölünüyorsa eşiği yükseltin. Eşik, model ve kısa replik ayarı yalnız kümelemede geçerlidir.
          </p>
          {#if Object.values(access).includes(false)}
            <p class="dim">
              "Erişim yok" görünen modeller için huggingface.co adresindeki model sayfasında koşulları kabul edin.
            </p>
          {/if}
        </section>

        {#if ownTranscriber || ownEmbedding}
          <p class="warn row"><Icon name="warning-circle" />Yalnız güvendiğiniz modelleri yazın. Model dosyaları bu bilgisayarda kod çalıştırabilir.</p>
        {/if}
      </div>

      <footer>
        <div class="row">
          <button class="quiet" onclick={async () => show(await Service.DefaultSettings())}>Varsayılanlar</button>
          <span class="grow"></span>
          <button onclick={saveAndClose}>Kaydet</button>
        </div>
        {#if project}
          <div class="row">
            <button class="grow" onclick={reanalyze}><Icon name="waveform" />Kaydet ve baştan analiz et</button>
            <button class="primary grow" onclick={findCharacters}><Icon name="users-three" />Karakterleri yeniden ayır</button>
          </div>
          <p class="dim">Yeniden ayırma metni ve kayıtları korur, karakter adlarını sıfırlar.</p>
        {/if}
      </footer>
    {:else}
      <p class="body dim">Ayarlar yükleniyor</p>
    {/if}
  </div>
</div>

<style>
  .overlay { position: fixed; inset: 0; z-index: 8; display: grid; place-items: center; background: rgba(15, 17, 26, 0.7); }
  .sheet {
    width: min(600px, 94vw);
    max-height: 92vh;
    display: flex;
    flex-direction: column;
    border: 1px solid var(--edge);
    border-radius: 14px;
    background: var(--panel);
  }
  header { padding: 12px 12px 12px 20px; border-bottom: 1px solid var(--edge); }
  h1 { font-size: 17px; }
  .body { overflow-y: auto; padding: 16px 20px; display: flex; flex-direction: column; gap: 22px; min-height: 0; }
  section { display: flex; flex-direction: column; gap: 10px; }
  .fields { display: grid; grid-template-columns: 168px minmax(0, 1fr); align-items: center; gap: 8px 12px; }
  .value { width: 52px; flex: none; text-align: right; }
  .warn { color: var(--lamp); }
  footer { display: flex; flex-direction: column; gap: 8px; padding: 12px 20px; border-top: 1px solid var(--edge); }
</style>
