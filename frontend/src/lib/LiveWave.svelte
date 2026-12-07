<script lang="ts">
  // The microphone signal scrolling by while recording.
  let { peaks }: { peaks: number[] } = $props();

  let canvas: HTMLCanvasElement;
  const COUNT = 140;

  $effect(() => {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    const g = canvas.getContext("2d")!;
    g.scale(ratio, ratio);
    const step = width / COUNT;
    const recent = peaks.slice(-COUNT);
    recent.forEach((peak, i) => {
      // Square root keeps quiet speech visible.
      const h = Math.max(1.5, Math.sqrt(Math.min(1, peak)) * height);
      g.fillStyle = peak > 0.97 ? "#ff4d5e" : "#f5b942";
      g.fillRect((COUNT - recent.length + i) * step, (height - h) / 2, Math.max(1, step - 1), h);
    });
  });
</script>

<canvas bind:this={canvas}></canvas>

<style>
  canvas { display: block; width: 100%; height: 76px; }
</style>
