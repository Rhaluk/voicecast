<script lang="ts">
  import set from "./icons.json";

  let { name, size = 16, spin = false }: { name: keyof typeof set.icons; size?: number; spin?: boolean } = $props();
</script>

<svg class:spin width={size} height={size} viewBox="0 0 {set.width} {set.height}" aria-hidden="true">
  {@html set.icons[name].body}
</svg>

<style>
  svg { flex: none; }
  .spin { animation: spin 0.9s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
