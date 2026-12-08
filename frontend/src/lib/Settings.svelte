<script lang="ts">
  // Which of the downloaded models turn speech into text, tell characters apart
  // and split voices that speak at once.
  import { onMount } from "svelte";
  import type { Settings } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import ModelList from "./ModelList.svelte";
  import { Service, app, apply, errorText, notify } from "./app.svelte";
  import { LANGUAGES, defaultThreshold, type LocalModel } from "./models";
  import { player } from "./player.svelte";

  // project: an analyzed project is open behind this screen.
  let { project, onreanalyze }: { project: boolean; onreanalyze: () => void } = $props();

  let settings = $state<Settings | null>(null);
  let models = $state<LocalModel[]>([]);

  const of = (kind: string) => models.filter((m) => m.kind === kind);
  const fail = (error: unknown) => notify(errorText(error), true);

  async function scan() {
    models = (await Service.LocalModels()) ?? [];
  }

  onMount(() => {
    Service.Settings().then((s) => (settings = s), fail);
    scan().catch(fail);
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

  async function addFolder() {
    try {
      // Keep unsaved choices: the folder is added on top of them.
      if (!(await save())) return;
      if (await Service.AddModelFolder()) {
        settings = await Service.Settings();
        await scan();
        const added = (settings.modelFolders ?? []).at(-1);
        const count = added ? models.filter((m) => m.path === added || m.path.startsWith(added + "/")).length : 0;
        notify(`${count} model bulundu.`);
      }
    } catch (error) {
      fail(error);
    }
  }

  async function removeFolder(folder: string) {
    settings!.modelFolders = (settings!.modelFolders ?? []).filter((f) => f !== folder);
    if (await save()) await scan();
  }

  async function reset() {
    const folders = settings!.modelFolders;
    settings = { ...(await Service.DefaultSettings()), modelFolders: folders };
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
          <h2 class="row"><Icon name="file-audio" />Sesten metin çıkarma modeli</h2>
          <ModelList name="transcribe" models={of("transcribe")} bind:value={settings.transcribeModel} />
          <div class="fields">
            <label for="s-language">Konuşma dili</label>
            <select id="s-language" bind:value={settings.language}>
              {#each LANGUAGES as l (l.id)}
                <option value={l.id}>{l.label}</option>
              {/each}
            </select>
            <label for="s-hints">İsimler ve terimler</label>
            <input id="s-hints" type="text" bind:value={settings.hints} placeholder="Sahnede geçen özel adlar" />
          </div>
        </section>

        <section>
          <h2 class="row"><Icon name="users-three" />Karakterleri ayırma modeli</h2>
          <ModelList
            name="voiceprint"
            models={of("voiceprint")}
            bind:value={settings.embeddingModel}
            onchange={(id) => {
              settings!.threshold = defaultThreshold(id);
            }}
          />
          <div class="fields">
            <label for="s-speakers">Karakter sayısı</label>
            <select id="s-speakers" bind:value={settings.speakers}>
              <option value={0}>Otomatik bul</option>
              {#each Array.from({ length: 12 }, (_, i) => i + 1) as n}
                <option value={n}>{n}</option>
              {/each}
            </select>
            <label for="s-pipeline">Ayırma hattı</label>
            <select id="s-pipeline" bind:value={settings.pipeline} disabled={!of("pipeline").length && !settings.pipeline}>
              <option value="">Yok, ses izlerini karşılaştır</option>
              {#each of("pipeline") as m (m.id)}
                <option value={m.id}>{m.name}</option>
              {/each}
            </select>
          </div>
          {#if !of("pipeline").length && !settings.pipeline}
            <p class="dim">
              Ayırma hattı için Hugging Face'ten <code>pyannote/speaker-diarization-community-1</code> indirebilirsiniz.
            </p>
          {/if}
        </section>

        <section>
          <h2 class="row"><Icon name="arrows-left-right" />Aynı anda konuşanları ayırma modeli</h2>
          <ModelList name="separator" models={of("separator")} bind:value={settings.separatorModel} />
        </section>

        <section>
          <button onclick={addFolder}><Icon name="folder-simple" />Klasörden model ekle</button>
          {#each settings.modelFolders ?? [] as folder (folder)}
            <div class="row">
              <span class="grow dim ellipsis" title={folder}>{folder}</span>
              <button class="quiet icon" onclick={() => removeFolder(folder)} aria-label="Klasörü listeden çıkar"><Icon name="x" /></button>
            </div>
          {/each}
          <p class="dim">
            Hugging Face ile indirdikleriniz kendiliğinden listelenir. Yalnız güvendiğiniz kaynaklardan model ekleyin.
          </p>
        </section>

        <details>
          <summary><Icon name="sliders-horizontal" />Gelişmiş</summary>
          <div class="advanced">
          <div class="fields">
            <label for="s-threshold" class:dim={!!settings.pipeline}>Karakter ayırma eşiği</label>
            <div class="row" class:dim={!!settings.pipeline}>
              <input id="s-threshold" type="range" min="0.3" max="1.2" step="0.01" disabled={!!settings.pipeline} bind:value={settings.threshold} />
              <span class="num value">{settings.threshold.toFixed(2)}</span>
            </div>
            <label for="s-min" class:dim={!!settings.pipeline}>En kısa belirleyici replik</label>
            <div class="row" class:dim={!!settings.pipeline}>
              <input id="s-min" type="range" min="0" max="2" step="0.1" disabled={!!settings.pipeline} bind:value={settings.minSeconds} />
              <span class="num value">{settings.minSeconds.toFixed(1)} sn</span>
            </div>
            <label for="s-beam">Metin arama genişliği</label>
            <div class="row">
              <input id="s-beam" type="range" min="1" max="10" step="1" bind:value={settings.beamSize} />
              <span class="num value">{settings.beamSize}</span>
            </div>
            <label for="s-device">Çalışma birimi</label>
            <select id="s-device" bind:value={settings.device}>
              <option value="auto">Otomatik (en hızlı)</option>
              <option value="mps">Apple GPU (MPS)</option>
              <option value="cuda">NVIDIA GPU (CUDA)</option>
              <option value="cpu">İşlemci (CPU)</option>
            </select>
          </div>
          <p class="dim">Otomatik mod cihazdaki en hızlı birimi seçer (CUDA → MPS → CPU); desteklenmiyorsa CPU kullanılır.</p>
          <label class="row"><input type="checkbox" bind:checked={settings.vad} />Konuşma olmayan yerleri atla</label>
          {#if settings.pipeline}
            <p class="dim">Ayırma hattı seçiliyken karakter ayırma eşiği ve en kısa replik ayarları kullanılmaz.</p>
          {:else}
            <p class="dim">
              Farklı kişiler tek karakterde toplanıyorsa eşiği düşürün, bir kişi bölünüyorsa yükseltin.
              Bu model için önerilen eşik: {defaultThreshold(settings.embeddingModel).toFixed(2)}.
            </p>
          {/if}
          <button onclick={reset}>Varsayılanlara dön</button>
          </div>
        </details>
      </div>

      <footer>
        {#if project}
          <div class="row">
            <button class="grow" onclick={reanalyze}><Icon name="waveform" />Baştan analiz et</button>
            <button class="grow" onclick={findCharacters}><Icon name="users-three" />Karakterleri yeniden ayır</button>
          </div>
          <p class="dim">Yeniden ayırma metni, aralıkları ve kayıtları korur; karakter atamalarını ve adlarını sıfırlar.</p>
        {/if}
        <button class="primary" onclick={async () => (await save()) && close()}>Kaydet</button>
      </footer>
    {:else}
      <p class="body dim">Ayarlar yükleniyor</p>
    {/if}
  </div>
</div>

<style>
  .overlay { position: fixed; inset: 0; z-index: 8; display: grid; place-items: center; background: rgba(15, 17, 26, 0.7); }
  .sheet {
    width: min(560px, 94vw);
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
  .body > :global(*) { flex-shrink: 0; }
  section, .advanced { display: flex; flex-direction: column; gap: 10px; }
  .advanced { margin-top: 10px; }
  summary { display: flex; align-items: center; gap: 8px; font-weight: 600; list-style: none; cursor: pointer; }
  summary::-webkit-details-marker { display: none; }
  .fields { display: grid; grid-template-columns: 168px minmax(0, 1fr); align-items: center; gap: 8px 12px; }
  .value { width: 52px; flex: none; text-align: right; }
  footer { display: flex; flex-direction: column; gap: 8px; padding: 12px 20px; border-top: 1px solid var(--edge); }
</style>
