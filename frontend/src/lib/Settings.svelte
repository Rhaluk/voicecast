<script lang="ts">
  // Which of the downloaded models turn speech into text, tell characters apart
  // and split voices that speak at once.
  import { onMount } from "svelte";
  import type { Settings } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import ModelList from "./ModelList.svelte";
  import { Service, app, apply, errorText, notify } from "./app.svelte";
  import {
    LANGUAGES,
    TRANSLATE_LANGUAGES,
    TRANSLATE_PROVIDERS,
    languageLabel,
    translateProviderLabel,
    type LocalModel,
  } from "./models";
  import { i18n, plural, setLocale, t, type Locale } from "./i18n.svelte";
  import { player } from "./player.svelte";

  // project: an analyzed project is open behind this screen.
  let { project, onreanalyze }: { project: boolean; onreanalyze: () => void } = $props();

  let settings = $state<Settings | null>(null);
  let models = $state<LocalModel[]>([]);
  let checkingUpdate = $state(false);

  const of = (kind: string) => models.filter((m) => m.kind === kind);
  const fail = (error: unknown) => notify(errorText(error), true);
  const isMac = typeof navigator !== "undefined" && /Mac/i.test(navigator.userAgent);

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
      const saved = await Service.SaveSettings($state.snapshot(settings!));
      if (saved.autoUpdate) app.askAutoUpdate = false;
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
      const added = await Service.AddModelFolder();
      if (added) {
        settings = await Service.Settings();
        await scan();
        const count = models.filter(
          (m) => m.path === added || m.path.startsWith(added + "/") || m.path.startsWith(added + "\\"),
        ).length;
        notify(t(`${count} ${plural(count, "model", "models", "model")} found.`, `${count} model bulundu.`));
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
    const autoUpdate = settings!.autoUpdate;
    const translateApiKey = settings!.translateApiKey;
    settings = { ...(await Service.DefaultSettings()), modelFolders: folders, autoUpdate, translateApiKey };
  }

  async function checkUpdatesNow() {
    if (checkingUpdate) return;
    if (!(await save())) return;
    checkingUpdate = true;
    try {
      const st = await Service.CheckForUpdate(settings!.autoUpdate === "auto");
      // When autoDownload is on, the background goroutine may already have moved
      // app.update to "downloading" via the event stream before this RPC returns.
      app.update = await Service.UpdateStatus();
      if (st.state === "upToDate") {
        notify(t(`VoiceCast is up to date (v${st.current}).`, `Uygulama güncel (v${st.current}).`));
      } else if (st.state === "available" || st.state === "downloading") {
        notify(t(`New version found: v${st.latest}`, `Yeni sürüm bulundu: v${st.latest}`));
      } else if (st.state === "error") {
        notify(st.message || t("Could not check for updates.", "Güncelleme denetlenemedi."), true);
      }
    } catch (error) {
      fail(error);
    } finally {
      checkingUpdate = false;
    }
  }

  async function findCharacters() {
    const speakers = settings!.speakers;
    if (!(await save())) return;
    close();
    player.pause();
    player.endSolo();
    const done = await apply(t("Re-separating characters", "Karakterler yeniden ayrılıyor"), () =>
      Service.FindCharacters(app.project!.id, speakers),
    );
    if (done) {
      notify(t(`${done.characters.length} ${plural(done.characters.length, "character", "characters", "karakter")} found.`, `${done.characters.length} karakter bulundu.`));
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
  <div class="sheet" role="dialog" aria-modal="true" aria-label={t("Settings", "Ayarlar")}>
    <header class="row">
      <h1 class="grow">{t("Settings", "Ayarlar")}</h1>
      <button class="quiet icon" onclick={close} aria-label={t("Close", "Kapat")}><Icon name="x" size={18} /></button>
    </header>

    {#if settings}
      <div class="body">
        <section>
          <div class="fields">
            <label for="s-ui-lang">{t("Interface language", "Arayüz dili")}</label>
            <select
              id="s-ui-lang"
              value={i18n.locale}
              onchange={(e) => setLocale(e.currentTarget.value as Locale)}
            >
              <option value="en">English</option>
              <option value="tr">Türkçe</option>
            </select>
          </div>
        </section>

        <section>
          <h2 class="row"><Icon name="file-audio" />{t("Speech-to-text model", "Sesten metin çıkarma modeli")}</h2>
          <ModelList name="transcribe" models={of("transcribe")} bind:value={settings.transcribeModel} />
          <div class="fields">
            <label for="s-language">{t("Speech language", "Konuşma dili")}</label>
            <select id="s-language" bind:value={settings.language}>
              {#each LANGUAGES as l (l.id)}
                <option value={l.id}>{languageLabel(l.id)}</option>
              {/each}
            </select>
          </div>
        </section>

        <section>
          <h2 class="row"><Icon name="users-three" />{t("Voice print model", "Ses izi modeli")}</h2>
          <ModelList name="voiceprint" models={of("voiceprint")} bind:value={settings.embeddingModel} />
          <p class="dim">
            {#if settings.pipeline}
              {t(
                "When a diarization pipeline is selected, this model is used for voice similarity and overlap matching.",
                "Ayırma hattı seçiliyken bu model ses benzerliği ve çakışma eşleştirmesinde kullanılır.",
              )}
            {:else}
              {t(
                "Used to separate characters and to compare voice similarity.",
                "Karakterleri ayırmada ve ses benzerliği kıyaslamasında kullanılır.",
              )}
            {/if}
          </p>
          <div class="fields">
            <label for="s-speakers">{t("Number of characters", "Karakter sayısı")}</label>
            <select id="s-speakers" bind:value={settings.speakers}>
              <option value={0}>{t("Detect automatically", "Otomatik bul")}</option>
              {#each Array.from({ length: 12 }, (_, i) => i + 1) as n}
                <option value={n}>{n}</option>
              {/each}
            </select>
            <label for="s-pipeline">{t("Diarization pipeline", "Ayırma hattı")}</label>
            <select id="s-pipeline" bind:value={settings.pipeline} disabled={!of("pipeline").length && !settings.pipeline}>
              <option value="">{t("None, compare voice prints", "Yok, ses izlerini karşılaştır")}</option>
              {#each of("pipeline") as m (m.id)}
                <option value={m.id}>{m.name}</option>
              {/each}
            </select>
          </div>
          {#if !of("pipeline").length && !settings.pipeline}
            <p class="dim">
              {t("You can download", "Ayırma hattı için Hugging Face'ten")}
              <code>pyannote/speaker-diarization-community-1</code>
              {t("from Hugging Face for the diarization pipeline.", "indirebilirsiniz.")}
            </p>
          {/if}
        </section>

        <section>
          <h2 class="row">
            <Icon name="arrows-left-right" />{t("Overlap separation model", "Aynı anda konuşanları ayırma modeli")}
          </h2>
          <ModelList name="separator" models={of("separator")} bind:value={settings.separatorModel} />
        </section>

        <section>
          <button onclick={addFolder}><Icon name="folder-simple" />{t("Add model from folder", "Klasörden model ekle")}</button>
          {#each settings.modelFolders ?? [] as folder (folder)}
            <div class="row">
              <span class="grow dim ellipsis" title={folder}>{folder}</span>
              <button class="quiet icon" onclick={() => removeFolder(folder)}
                aria-label={t("Remove folder from list", "Klasörü listeden çıkar")}><Icon name="x" /></button
              >
            </div>
          {/each}
          <p class="dim">
            {t(
              "Models downloaded with Hugging Face are listed automatically. Only add models from sources you trust.",
              "Hugging Face ile indirdikleriniz kendiliğinden listelenir. Yalnız güvendiğiniz kaynaklardan model ekleyin.",
            )}
          </p>
        </section>

        <section>
          <h2 class="row"><Icon name="translate" />{t("Script translation", "Metin çevirisi")}</h2>
          <div class="fields">
            <label for="s-tr-provider">{t("Translation API", "Çeviri API")}</label>
            <select
              id="s-tr-provider"
              bind:value={settings.translateProvider}
              onchange={() => {
                if (settings) settings.translateEndpoint = "";
              }}
            >
              {#each TRANSLATE_PROVIDERS as p (p.id)}
                <option value={p.id}>{translateProviderLabel(p.id)}</option>
              {/each}
            </select>

            <label for="s-tr-target">{t("Default target language", "Varsayılan hedef dil")}</label>
            <select id="s-tr-target" bind:value={settings.translateTarget}>
              <option value="">{t("Automatic (by interface language)", "Otomatik (arayüz diline göre)")}</option>
              {#each TRANSLATE_LANGUAGES as l (l.id)}
                <option value={l.id}>{languageLabel(l.id)}</option>
              {/each}
            </select>

            {#if settings.translateProvider === "deepl"}
              <label for="s-tr-key">{t("DeepL API key", "DeepL API anahtarı")}</label>
              <input id="s-tr-key" type="password" bind:value={settings.translateApiKey} placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx:fx" autocomplete="off" />
              <label for="s-tr-endpoint">{t("Custom URL (optional)", "Özel adres (isteğe bağlı)")}</label>
              <input id="s-tr-endpoint" type="url" bind:value={settings.translateEndpoint} placeholder="https://api-free.deepl.com/v2/translate" />
            {:else if settings.translateProvider === "libretranslate"}
              <label for="s-tr-endpoint">{t("Server URL", "Sunucu adresi")}</label>
              <input id="s-tr-endpoint" type="url" bind:value={settings.translateEndpoint} placeholder="https://libretranslate.com" />
              <label for="s-tr-key">{t("API key (optional)", "API anahtarı (isteğe bağlı)")}</label>
              <input id="s-tr-key" type="password" bind:value={settings.translateApiKey} autocomplete="off" />
            {:else if settings.translateProvider === "openai"}
              <label for="s-tr-endpoint">{t("Base URL", "API adresi")}</label>
              <input id="s-tr-endpoint" type="url" bind:value={settings.translateEndpoint} placeholder="https://api.openai.com/v1" />
              <label for="s-tr-model">{t("Model", "Model")}</label>
              <input id="s-tr-model" type="text" bind:value={settings.translateModel} placeholder="gpt-4o-mini" />
              <label for="s-tr-key">{t("API key", "API anahtarı")}</label>
              <input id="s-tr-key" type="password" bind:value={settings.translateApiKey} placeholder="sk-..." autocomplete="off" />
            {/if}
          </div>
          <p class="dim">
            {#if settings.translateProvider === "google" || settings.translateProvider === "mymemory"}
              {t(
                "Works without an API key. Line texts are sent to the chosen external service only when you click Translate.",
                "API anahtarı olmadan çalışır. Replik metinleri yalnızca Çevir'e bastığınızda seçili harici servise gönderilir.",
              )}
            {:else if settings.translateProvider === "deepl"}
              {t(
                "Free (:fx) and Pro keys are detected automatically.",
                "Ücretsiz (:fx) ve Pro anahtarlar otomatik algılanır.",
              )}
            {:else if settings.translateProvider === "libretranslate"}
              {t(
                "Use a self-hosted instance (e.g. http://localhost:5000) to keep translations completely local.",
                "Çevirileri tamamen yerel tutmak için kendi sunucunuzu (örn. http://localhost:5000) kullanabilirsiniz.",
              )}
            {:else if settings.translateProvider === "openai"}
              {t(
                "Works with OpenAI, Gemini (OpenAI endpoint), OpenRouter, or local Ollama/LM Studio (no key needed on localhost).",
                "OpenAI, Gemini (OpenAI uç noktası), OpenRouter veya yerel Ollama/LM Studio ile çalışır (localhost için anahtar gerekmez).",
              )}
            {/if}
          </p>
        </section>

        <section>
          <div class="row">
            <h2 class="row grow"><Icon name="arrow-counter-clockwise" />{t("Updates", "Güncellemeler")}</h2>
            {#if app.update?.current}
              <span class="dim num">v{app.update.current}</span>
            {/if}
          </div>
          <div class="fields">
            <label for="s-autoupdate">{t("Automatic updates", "Otomatik güncelleme")}</label>
            <select id="s-autoupdate" bind:value={settings.autoUpdate}>
              {#if !settings.autoUpdate}
                <option value="">{t("Ask on startup", "Açılışta sor")}</option>
              {/if}
              <option value="auto">{t("Download automatically in the background", "Arka planda otomatik indir")}</option>
              <option value="notify">{t("Ask me when a new release is out", "Yeni sürüm çıktığında bana sor")}</option>
              <option value="off">{t("Off", "Kapalı")}</option>
            </select>
          </div>
          <div class="row">
            <button onclick={checkUpdatesNow} disabled={checkingUpdate}>
              <Icon name={checkingUpdate ? "circle-notch" : "arrow-counter-clockwise"} spin={checkingUpdate} />
              {checkingUpdate ? t("Checking…", "Denetleniyor…") : t("Check for updates now", "Güncellemeleri şimdi denetle")}
            </button>
          </div>
        </section>

        <details>
          <summary><Icon name="sliders-horizontal" />{t("Advanced", "Gelişmiş")}</summary>
          <div class="advanced">
          <div class="fields">
            <label for="s-beam">{t("Beam size", "Metin arama genişliği")}</label>
            <div class="row">
              <input id="s-beam" type="range" min="1" max="10" step="1" bind:value={settings.beamSize} />
              <span class="num value">{settings.beamSize}</span>
            </div>
            <label for="s-device">{t("Device", "Çalışma birimi")}</label>
            <select id="s-device" bind:value={settings.device}>
              <option value="auto">{t("Automatic (fastest)", "Otomatik (en hızlı)")}</option>
              {#if isMac || settings.device === "mps"}
                <option value="mps">Apple GPU (MPS)</option>
              {/if}
              {#if !isMac || settings.device === "cuda"}
                <option value="cuda">NVIDIA GPU (CUDA)</option>
              {/if}
              <option value="cpu">{t("CPU", "İşlemci (CPU)")}</option>
            </select>
          </div>
          <p class="dim">
            {t("Automatic mode picks the fastest device on this machine", "Otomatik mod cihazdaki en hızlı birimi seçer")}
            ({isMac ? "MPS → CPU" : "CUDA → CPU"}); {t("the CPU is used if the device is not supported.", "desteklenmiyorsa CPU kullanılır.")}
          </p>
          <label class="row"><input type="checkbox" bind:checked={settings.vad} />{t("Skip non-speech parts", "Konuşma olmayan yerleri atla")}</label>
          <p class="dim">
            {t(
              "When off, distant and quiet voices are transcribed too. Turn it on if silent parts produce invented text.",
              "Kapalıyken uzak ve kısık sesler de yazıya dökülür. Sessiz yerlerde uydurma metin çıkarsa açın.",
            )}
          </p>
          <button onclick={reset}>{t("Reset to defaults", "Varsayılanlara dön")}</button>
          </div>
        </details>
      </div>

      <footer>
        {#if project}
          <div class="row">
            <button class="grow" onclick={reanalyze}><Icon name="waveform" />{t("Analyze from scratch", "Baştan analiz et")}</button>
            <button class="grow" onclick={findCharacters}
              ><Icon name="users-three" />{t("Re-separate characters", "Karakterleri yeniden ayır")}</button
            >
          </div>
          <p class="dim">
            {t(
              "Re-separating keeps the text, the ranges and the recordings; it resets character assignments and names.",
              "Yeniden ayırma metni, aralıkları ve kayıtları korur; karakter atamalarını ve adlarını sıfırlar.",
            )}
          </p>
        {/if}
        <button class="primary" onclick={async () => (await save()) && close()}>{t("Save", "Kaydet")}</button>
      </footer>
    {:else}
      <p class="body dim">{t("Loading settings", "Ayarlar yükleniyor")}</p>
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
