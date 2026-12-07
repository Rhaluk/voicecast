/** Choices offered by the settings and analysis screens. */

export const TRANSCRIBE_MODELS = [
  { id: "large-v3-turbo", label: "large-v3-turbo (önerilen, 1,6 GB)" },
  { id: "large-v3", label: "large-v3 (en yavaş, 3 GB)" },
  { id: "medium", label: "medium (1,5 GB)" },
  { id: "small", label: "small (hızlı, Türkçede hata yapar, 480 MB)" },
  { id: "base", label: "base (en hızlı, 145 MB)" },
];

export const EMBEDDING_MODELS = [
  { id: "pyannote/embedding", label: "pyannote/embedding (önerilen)" },
  { id: "pyannote/wespeaker-voxceleb-resnet34-LM", label: "WeSpeaker ResNet34" },
];

export const METHODS = [
  { id: "auto", label: "Otomatik" },
  { id: "clustering", label: "Ses izi kümeleme (bu bilgisayarda)" },
  { id: "pyannote-community", label: "pyannote community-1" },
  { id: "pyannote-3.1", label: "pyannote 3.1" },
];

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
