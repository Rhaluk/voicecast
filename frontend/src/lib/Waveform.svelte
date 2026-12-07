<script lang="ts">
  // Draws a file's waveform. Shaded areas show what the trim removes.
  let {
    url,
    trimStart = 0,
    trimEnd = 0,
    height = 56,
    color = "#9ba1bc",
    duration = $bindable(0),
  }: {
    url: string;
    trimStart?: number;
    trimEnd?: number;
    height?: number;
    color?: string;
    duration?: number;
  } = $props();

  let canvas: HTMLCanvasElement;
  let peaks = $state<number[]>([]);

  $effect(() => {
    const source = url;
    let stale = false;
    (async () => {
      const data = await (await fetch(source)).arrayBuffer();
      const audio = await new OfflineAudioContext(1, 1, 48000).decodeAudioData(data);
      if (stale) return;
      const samples = audio.getChannelData(0);
      const count = 220;
      const size = Math.max(1, Math.floor(samples.length / count));
      const next: number[] = [];
      for (let i = 0; i < count; i++) {
        let peak = 0;
        for (let j = i * size; j < Math.min((i + 1) * size, samples.length); j++) {
          peak = Math.max(peak, Math.abs(samples[j]));
        }
        next.push(peak);
      }
      peaks = next;
      duration = audio.duration;
    })().catch(() => (peaks = []));
    return () => (stale = true);
  });

  $effect(() => {
    const width = canvas.clientWidth;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    const g = canvas.getContext("2d")!;
    g.scale(ratio, ratio);
    const loudest = Math.max(0.05, ...peaks);
    const step = width / Math.max(1, peaks.length);
    g.fillStyle = color;
    peaks.forEach((p, i) => {
      const h = Math.max(1, (p / loudest) * (height - 6));
      g.fillRect(i * step, (height - h) / 2, Math.max(1, step - 0.8), h);
    });
    if (duration > 0) {
      g.fillStyle = "rgba(27, 30, 43, 0.78)";
      g.fillRect(0, 0, (trimStart / duration) * width, height);
      const end = (trimEnd / duration) * width;
      g.fillRect(width - end, 0, end, height);
    }
  });
</script>

<canvas bind:this={canvas} style:height="{height}px"></canvas>

<style>
  canvas { width: 100%; display: block; }
</style>
