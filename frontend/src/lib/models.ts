export type { LocalModel } from "../../bindings/voicecast/internal/studio";

export function defaultThreshold(modelId: string): number {
  const lower = modelId.toLowerCase();
  if (["wespeaker", "ecapa", "eres2net", "campplus", "speechbrain"].some((m) => lower.includes(m))) {
    return 0.7;
  }
  return 0.8;
}

export const LANGUAGES = [
  { id: "", label: "Otomatik algıla" },
  { id: "tr", label: "Türkçe" },
  { id: "en", label: "İngilizce" },
  { id: "de", label: "Almanca" },
  { id: "fr", label: "Fransızca" },
  { id: "es", label: "İspanyolca" },
  { id: "it", label: "İtalyanca" },
  { id: "ja", label: "Japonca" },
  { id: "ko", label: "Korece" },
];
