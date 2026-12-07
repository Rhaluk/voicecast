<script lang="ts">
  import type { Edits } from "../../bindings/voicecast/internal/studio";
  import Icon from "./Icon.svelte";
  import Waveform from "./Waveform.svelte";
  import { Service, app, apply, media, type Take } from "./app.svelte";
  import { player } from "./player.svelte";

  let { take, vcEngine }: { take: Take; vcEngine: string } = $props();

  let edits = $state<Edits>(null!);
  let target = $state("");

  // Reload the controls whenever another take, or a new render, arrives.
  $effect.pre(() => {
    take.revision;
    edits = { ...take.edits };
    target = take.targetId;
  });

  const changed = $derived(JSON.stringify(edits) !== JSON.stringify(take.edits));
  const source = $derived(edits.useConverted && take.converted ? take.converted : take.raw);

  async function save() {
    await apply("Kayıt işleniyor", () => Service.UpdateTake(app.project!.id, take.id, edits));
    player.refresh();
  }

  async function convert() {
    await apply("Ses dönüştürülüyor", () => Service.ConvertTake(app.project!.id, take.id, target, vcEngine));
    player.refresh();
  }

  function reset() {
    edits = {
      useConverted: take.converted !== "", trimStart: 0, trimEnd: 0, offset: 0, gainDb: 0, pitch: 0,
      speed: 1, fitLine: false, denoise: false, compress: false, normalize: false, echo: 0,
    };
  }

  const sliders = [
    { key: "trimStart", label: "Baştan kes", min: 0, step: 0.01, unit: "sn" },
    { key: "trimEnd", label: "Sondan kes", min: 0, step: 0.01, unit: "sn" },
    { key: "offset", label: "Kaydır", min: -2, max: 2, step: 0.01, unit: "sn" },
    { key: "gainDb", label: "Ses düzeyi", min: -18, max: 18, step: 0.5, unit: "dB" },
    { key: "pitch", label: "Perde", min: -12, max: 12, step: 0.5, unit: "yarım ses" },
    { key: "speed", label: "Hız", min: 0.5, max: 2, step: 0.01, unit: "×" },
    { key: "echo", label: "Yankı", min: 0, max: 1, step: 0.05, unit: "" },
  ] as const;
</script>

<section>
  <div class="row">
    <Icon name="sliders-horizontal" />
    <h2 class="grow">Kayıt ayarları</h2>
    <button class="quiet" onclick={reset}>Sıfırla</button>
  </div>

  <Waveform url={media(source, take.revision)} trimStart={edits.trimStart} trimEnd={edits.trimEnd} />

  <div class="row">
    <button class="grow" onclick={() => player.playClip(media(take.raw, take.revision))}>Ham</button>
    <button class="grow" disabled={!take.converted} onclick={() => player.playClip(media(take.converted, take.revision))}>Dönüşmüş</button>
    <button class="grow" onclick={() => player.playClip(media(take.rendered, take.revision))}>Son hali</button>
  </div>

  <div class="row">
    <select class="grow" bind:value={target} aria-label="Dönüştürülecek karakter">
      {#each app.project!.characters as c (c.id)}
        <option value={c.id}>{c.name}</option>
      {/each}
    </select>
    <button disabled={!target} onclick={convert}><Icon name="magic-wand" />Bu sese çevir</button>
  </div>

  {#each sliders as s (s.key)}
    <label class="slider">
      <span class="row">
        <span class="grow">{s.label}</span>
        <span class="dim num">{edits[s.key].toFixed(2)} {s.unit}</span>
      </span>
      <input
        type="range"
        min={s.min}
        max={"max" in s ? s.max : Math.max(0.1, take.rawLength)}
        step={s.step}
        bind:value={edits[s.key]}
        disabled={s.key === "speed" && edits.fitLine}
      />
    </label>
  {/each}

  <div class="checks">
    <label><input type="checkbox" bind:checked={edits.useConverted} disabled={!take.converted} />Karakter sesi</label>
    <label><input type="checkbox" bind:checked={edits.fitLine} disabled={!take.lineId} />Repliğe sığdır</label>
    <label><input type="checkbox" bind:checked={edits.denoise} />Gürültü azalt</label>
    <label><input type="checkbox" bind:checked={edits.compress} />Kompresör</label>
    <label><input type="checkbox" bind:checked={edits.normalize} />Düzeyi eşitle</label>
  </div>

  <button class="primary" disabled={!changed} onclick={save}>Değişiklikleri uygula</button>
</section>

<style>
  section { display: flex; flex-direction: column; gap: 10px; }
  .slider { display: block; }
  .checks { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .checks label { display: flex; align-items: center; gap: 7px; }
</style>
