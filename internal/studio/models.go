package studio

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
)

// Kinds of model the settings screen can choose.
const (
	kindTranscribe = "transcribe" // faster-whisper (CTranslate2)
	kindVoiceprint = "voiceprint" // pyannote speaker embedding
	kindPipeline   = "pipeline"   // pyannote speaker diarization
	kindSeparator  = "separator"  // MossFormer2, splits voices speaking at once
)

// LocalModel is a model found on this computer.
type LocalModel struct {
	ID   string `json:"id"` // Hugging Face name, or a folder path
	Name string `json:"name"`
	Kind string `json:"kind"`
	Size int64  `json:"size"`
	Path string `json:"path"`
}

// modelKind tells what a folder holds, from its files. Nothing is executed.
func modelKind(dir string) string {
	exists := func(name string) bool {
		_, err := os.Stat(filepath.Join(dir, name))
		return err == nil
	}
	config, _ := os.ReadFile(filepath.Join(dir, "config.yaml"))
	if bytes.Contains(config, []byte("pipeline:")) && bytes.Contains(config, []byte("Diarization")) {
		return kindPipeline
	}
	var cfg map[string]json.RawMessage
	if data, err := os.ReadFile(filepath.Join(dir, "config.json")); err == nil && json.Unmarshal(data, &cfg) == nil {
		if exists("model.bin") && (exists("vocabulary.json") || exists("vocabulary.txt")) && cfg["alignment_heads"] != nil {
			return kindTranscribe
		}
		var modelType string
		if json.Unmarshal(cfg["model_type"], &modelType) == nil && modelType == "whisper" {
			if exists("model.safetensors") || exists("model.safetensors.index.json") ||
				exists("pytorch_model.bin") || exists("pytorch_model.bin.index.json") {
				return kindTranscribe
			}
		}
	}
	if checkpointMentions(filepath.Join(dir, "pytorch_model.bin"), "pyannote.audio.models.embedding") {
		return kindVoiceprint
	}
	if hp, err := os.ReadFile(filepath.Join(dir, "hyperparams.yaml")); err == nil {
		if (bytes.Contains(hp, []byte("Dual_Path_Model")) || bytes.Contains(hp, []byte("speechbrain.lobes.models.dual_path"))) &&
			exists("encoder.ckpt") && exists("decoder.ckpt") && exists("masknet.ckpt") {
			return kindSeparator
		}
		if (bytes.Contains(hp, []byte("ECAPA_TDNN")) || bytes.Contains(hp, []byte("Xvector")) || bytes.Contains(hp, []byte("embedding_model"))) &&
			exists("embedding_model.ckpt") {
			return kindVoiceprint
		}
	}
	if hasSpeakerONNX(dir) {
		return kindVoiceprint
	}
	if checkpointMentions(filepath.Join(dir, "last_best_checkpoint.pt"), "enc.conv1d.weight", "mask_net.mdl.intra_mdl.mossformerM") {
		return kindSeparator
	}
	return ""
}

func hasSpeakerONNX(dir string) bool {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return false
	}
	dirName := strings.ToLower(filepath.Base(dir))
	markers := []string{"wespeaker", "voxceleb", "ecapa", "eres2net", "campplus", "speaker"}
	for _, e := range entries {
		if e.IsDir() || !strings.HasSuffix(strings.ToLower(e.Name()), ".onnx") {
			continue
		}
		name := strings.ToLower(e.Name())
		for _, m := range markers {
			if strings.Contains(name, m) || strings.Contains(dirName, m) {
				return true
			}
		}
	}
	return false
}

// checkpointMentions looks for class or weight names inside a PyTorch
// checkpoint, which is a zip file, without unpickling it.
func checkpointMentions(path string, marks ...string) bool {
	archive, err := zip.OpenReader(path)
	if err != nil {
		return false
	}
	defer archive.Close()
	for _, f := range archive.File {
		if !strings.HasSuffix(f.Name, "data.pkl") {
			continue
		}
		r, err := f.Open()
		if err != nil {
			return false
		}
		defer r.Close()
		data, err := io.ReadAll(io.LimitReader(r, 32<<20))
		return err == nil && !slices.ContainsFunc(marks, func(mark string) bool { return !bytes.Contains(data, []byte(mark)) })
	}
	return false
}

func folderSize(dir string) (total int64) {
	filepath.WalkDir(dir, func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return nil
		}
		// Hugging Face snapshots are symlinks to the real files.
		if info, err := os.Stat(path); err == nil {
			total += info.Size()
		}
		return nil
	})
	return total
}

func found(id, name, dir string) (LocalModel, bool) {
	kind := modelKind(dir)
	if kind == "" {
		return LocalModel{}, false
	}
	return LocalModel{ID: id, Name: name, Kind: kind, Size: folderSize(dir), Path: dir}, true
}

func shortName(repo string) string {
	_, name, ok := strings.Cut(repo, "/")
	if !ok {
		name = repo
	}
	return strings.TrimPrefix(name, "faster-whisper-")
}

// huggingFaceCache is where `hf download` and the libraries keep models.
func huggingFaceCache() string {
	if dir := os.Getenv("HF_HUB_CACHE"); dir != "" {
		return dir
	}
	if dir := os.Getenv("HF_HOME"); dir != "" {
		return filepath.Join(dir, "hub")
	}
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".cache", "huggingface", "hub")
}

func cachedModels(cache string) (out []LocalModel) {
	entries, _ := os.ReadDir(cache)
	for _, e := range entries {
		repo, ok := strings.CutPrefix(e.Name(), "models--")
		if !ok {
			continue
		}
		repo = strings.Replace(repo, "--", "/", 1)
		snapshots := filepath.Join(cache, e.Name(), "snapshots")
		revision, _ := os.ReadFile(filepath.Join(cache, e.Name(), "refs", "main"))
		dir := filepath.Join(snapshots, strings.TrimSpace(string(revision)))
		if len(revision) == 0 {
			list, _ := os.ReadDir(snapshots)
			if len(list) == 0 {
				continue
			}
			dir = filepath.Join(snapshots, list[len(list)-1].Name())
		}
		if m, ok := found(repo, shortName(repo), dir); ok {
			out = append(out, m)
		}
	}
	return out
}

// folderModels looks in a folder and in the folders directly inside it.
func folderModels(root string) (out []LocalModel) {
	candidates := []string{root}
	entries, _ := os.ReadDir(root)
	for _, e := range entries {
		if e.IsDir() {
			candidates = append(candidates, filepath.Join(root, e.Name()))
		}
	}
	for _, dir := range candidates {
		if m, ok := found(dir, filepath.Base(dir), dir); ok {
			out = append(out, m)
		}
	}
	return out
}

// localModels lists everything usable: the app's models/ folder, the Hugging
// Face cache and the folders the user added.
func localModels(home, cache string, folders []string) []LocalModel {
	out := []LocalModel{}
	add := func(models ...LocalModel) {
		for _, m := range models {
			if !slices.ContainsFunc(out, func(o LocalModel) bool { return o.ID == m.ID }) {
				out = append(out, m)
			}
		}
	}
	if home != "" {
		if m, ok := found("pyannote/embedding", "embedding", filepath.Join(home, "models", "pyannote-embedding")); ok {
			add(m)
		}
	}
	add(cachedModels(cache)...)
	for _, folder := range folders {
		add(folderModels(folder)...)
	}
	return out
}
