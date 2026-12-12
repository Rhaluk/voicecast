package studio

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"math"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"time"
	"unicode/utf8"
)

// A project archive is a zip with the whole project in it: the cut video, the
// sound, every recording, and two JSON files. voicecast.json describes the
// archive (format, summary, a checksum for each file) and project.json holds
// the script itself. Dropping the zip on the start screen restores the scene.
const (
	archiveFormat   = "voicecast-project"
	archiveVersion  = 1
	archiveManifest = "voicecast.json"
	archiveProject  = "project.json"

	maxArchiveFiles = 20000
	maxArchiveBytes = 64 << 30 // what the files may add up to once unpacked
	maxManifestSize = 8 << 20
)

// ArchiveFile is one file of the archive as listed in its manifest.
type ArchiveFile struct {
	Path   string `json:"path"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256"`
}

// CharacterSummary is what the manifest tells about each character.
type CharacterSummary struct {
	ID      string  `json:"id"`
	Name    string  `json:"name"`
	Lines   int     `json:"lines"`
	Words   int     `json:"words"`
	Letters int     `json:"letters"` // characters of text, spaces left out
	Seconds float64 `json:"seconds"`
}

// ArchiveSummary is the overview of a project kept in its manifest.
type ArchiveSummary struct {
	Duration   float64            `json:"duration"`
	Characters []CharacterSummary `json:"characters"`
	Lines      int                `json:"lines"`
	Words      int                `json:"words"`
	Letters    int                `json:"letters"`
	Takes      int                `json:"takes"`
	HasVideo   bool               `json:"hasVideo"`
}

// ArchiveManifest is voicecast.json.
type ArchiveManifest struct {
	Format     string         `json:"format"`
	Version    int            `json:"version"`
	ExportedAt string         `json:"exportedAt"`
	Name       string         `json:"name"`
	Summary    ArchiveSummary `json:"summary"`
	Files      []ArchiveFile  `json:"files"`
}

// summarize counts what the script holds, per character and in all.
func summarize(p *Project) ArchiveSummary {
	out := ArchiveSummary{
		Duration: p.Duration, Takes: len(p.Takes), HasVideo: p.Video != "",
		Characters: []CharacterSummary{},
	}
	for _, c := range p.Characters {
		cs := CharacterSummary{ID: c.ID, Name: c.Name, Seconds: c.Seconds}
		for _, l := range p.Lines {
			if l.CharacterID != c.ID {
				continue
			}
			cs.Lines++
			cs.Words += len(strings.Fields(l.Text))
			cs.Letters += utf8.RuneCountInString(strings.Join(strings.Fields(l.Text), ""))
		}
		out.Lines += cs.Lines
		out.Words += cs.Words
		out.Letters += cs.Letters
		out.Characters = append(out.Characters, cs)
	}
	return out
}

// skipInArchive tells which project files are left out: they are rebuilt on
// demand (previews, cut clips, engine caches) or are scratch files.
func skipInArchive(rel string) bool {
	switch {
	case rel == archiveProject, rel == archiveManifest, rel == "preview.wav", rel == "export.wav":
		return true
	case strings.HasPrefix(rel, "clips/"), strings.HasPrefix(rel, "tracks/cache/"):
		return true
	}
	name := path.Base(rel)
	return strings.HasPrefix(name, ".") || strings.HasSuffix(name, ".tmp") || strings.Contains(name, ".trim.")
}

// storedAsIs lists formats that are compressed already.
func storedAsIs(rel string) bool {
	switch strings.ToLower(path.Ext(rel)) {
	case ".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flac", ".mp3", ".m4a", ".aac", ".ogg":
		return true
	}
	return false
}

// writeArchive packs project dir into a zip at out.
func writeArchive(dir string, p *Project, out string) (err error) {
	// The imported file's location means nothing on another computer.
	shared := *p
	shared.Source, shared.Notice = "", ""
	projectJSON, err := json.MarshalIndent(&shared, "", "  ")
	if err != nil {
		return err
	}

	var rels []string
	err = filepath.WalkDir(dir, func(full string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() || !d.Type().IsRegular() {
			return nil
		}
		rel, err := filepath.Rel(dir, full)
		if err != nil {
			return err
		}
		if rel = filepath.ToSlash(rel); !skipInArchive(rel) {
			rels = append(rels, rel)
		}
		return nil
	})
	if err != nil {
		return err
	}
	sort.Strings(rels)

	// A project that would not open again is not worth packing.
	have := map[string]ArchiveFile{archiveProject: {}}
	for _, rel := range rels {
		have[rel] = ArchiveFile{}
	}
	if err := checkProject(&shared, have); err != nil {
		return fmt.Errorf("proje paketlenemez: %w", err)
	}

	tmp := out + ".tmp"
	file, err := os.Create(tmp)
	if err != nil {
		return err
	}
	defer func() {
		if err != nil {
			file.Close()
			os.Remove(tmp)
		}
	}()
	zw := zip.NewWriter(file)

	manifest := ArchiveManifest{
		Format: archiveFormat, Version: archiveVersion, Name: p.Name,
		ExportedAt: time.Now().Format(time.RFC3339), Summary: summarize(p),
		Files: []ArchiveFile{},
	}
	for _, rel := range rels {
		entry, err := addArchiveFile(zw, filepath.Join(dir, filepath.FromSlash(rel)), rel)
		if err != nil {
			return fmt.Errorf("%s pakete eklenemedi: %w", rel, err)
		}
		manifest.Files = append(manifest.Files, entry)
	}
	sum := sha256.Sum256(projectJSON)
	manifest.Files = append(manifest.Files, ArchiveFile{
		Path: archiveProject, Size: int64(len(projectJSON)), SHA256: hex.EncodeToString(sum[:]),
	})

	if err := addArchiveBytes(zw, archiveProject, projectJSON); err != nil {
		return err
	}
	manifestJSON, err := json.MarshalIndent(&manifest, "", "  ")
	if err != nil {
		return err
	}
	if err := addArchiveBytes(zw, archiveManifest, manifestJSON); err != nil {
		return err
	}
	if err := zw.Close(); err != nil {
		return err
	}
	if err := file.Close(); err != nil {
		return err
	}
	return os.Rename(tmp, out)
}

func archiveHeader(name string, store bool) *zip.FileHeader {
	h := &zip.FileHeader{Name: name, Method: zip.Deflate, Modified: time.Now()}
	if store {
		h.Method = zip.Store
	}
	h.SetMode(0o644)
	return h
}

func addArchiveBytes(zw *zip.Writer, name string, data []byte) error {
	w, err := zw.CreateHeader(archiveHeader(name, false))
	if err != nil {
		return err
	}
	_, err = w.Write(data)
	return err
}

func addArchiveFile(zw *zip.Writer, full, rel string) (ArchiveFile, error) {
	in, err := os.Open(full)
	if err != nil {
		return ArchiveFile{}, err
	}
	defer in.Close()
	w, err := zw.CreateHeader(archiveHeader(rel, storedAsIs(rel)))
	if err != nil {
		return ArchiveFile{}, err
	}
	hash := sha256.New()
	n, err := io.Copy(io.MultiWriter(w, hash), in)
	if err != nil {
		return ArchiveFile{}, err
	}
	return ArchiveFile{Path: rel, Size: n, SHA256: hex.EncodeToString(hash.Sum(nil))}, nil
}

// badArchive wraps every complaint about the contents of a zip.
func badArchive(format string, args ...any) error {
	return fmt.Errorf("proje paketi geçersiz: "+format, args...)
}

// readArchive checks a project zip completely and unpacks it into dst, which
// must be empty. It returns the project it holds. Nothing is trusted: names
// are checked against escaping dst, sizes and checksums against the manifest,
// and the script against the files that came with it.
func readArchive(src, dst string) (*Project, *ArchiveManifest, error) {
	zr, err := zip.OpenReader(src)
	if err != nil {
		if errors.Is(err, zip.ErrFormat) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.EOF) {
			return nil, nil, errors.New("bu dosya geçerli bir zip değil ya da bozuk")
		}
		return nil, nil, fmt.Errorf("zip açılamadı: %w", err)
	}
	defer zr.Close()

	if len(zr.File) > maxArchiveFiles {
		return nil, nil, badArchive("çok fazla dosya var (%d)", len(zr.File))
	}
	entries := map[string]*zip.File{}
	var total uint64
	for _, f := range zr.File {
		name := f.Name
		if strings.HasSuffix(name, "/") {
			continue // folders are made as needed
		}
		if !utf8.ValidString(name) || strings.Contains(name, "\\") || !filepath.IsLocal(name) || path.Clean(name) != name {
			return nil, nil, badArchive("güvensiz dosya adı: %q", name)
		}
		if !f.Mode().IsRegular() {
			return nil, nil, badArchive("%s sıradan bir dosya değil", name)
		}
		if _, dup := entries[name]; dup {
			return nil, nil, badArchive("%s paketin içinde birden çok kez var", name)
		}
		total += f.UncompressedSize64
		if total > maxArchiveBytes {
			return nil, nil, badArchive("açılmış boyutu sınırı aşıyor")
		}
		entries[name] = f
	}

	manifestFile := entries[archiveManifest]
	if manifestFile == nil {
		return nil, nil, errors.New("bu bir VoiceCast proje paketi değil (voicecast.json yok)")
	}
	if manifestFile.UncompressedSize64 > maxManifestSize {
		return nil, nil, badArchive("voicecast.json çok büyük")
	}
	manifestData, err := readEntry(manifestFile, maxManifestSize)
	if err != nil {
		return nil, nil, badArchive("voicecast.json okunamadı: %v", err)
	}
	manifest := &ArchiveManifest{}
	if err := json.Unmarshal(manifestData, manifest); err != nil {
		return nil, nil, badArchive("voicecast.json bozuk: %v", err)
	}
	if manifest.Format != archiveFormat {
		return nil, nil, errors.New("bu bir VoiceCast proje paketi değil (biçim tanınmadı)")
	}
	if manifest.Version < 1 || manifest.Version > archiveVersion {
		return nil, nil, fmt.Errorf("paket sürümü %d; bu uygulama en çok %d sürümünü açar. Uygulamayı güncelleyin", manifest.Version, archiveVersion)
	}

	// The manifest must name every file, and the zip must hold every one of them.
	listed := map[string]ArchiveFile{}
	for _, f := range manifest.Files {
		if !filepath.IsLocal(f.Path) || path.Clean(f.Path) != f.Path || strings.Contains(f.Path, "\\") {
			return nil, nil, badArchive("listede güvensiz dosya adı: %q", f.Path)
		}
		if _, dup := listed[f.Path]; dup {
			return nil, nil, badArchive("%s listede birden çok kez var", f.Path)
		}
		if f.Path == archiveManifest {
			return nil, nil, badArchive("listede voicecast.json olmamalı")
		}
		listed[f.Path] = f
	}
	for name := range entries {
		if _, ok := listed[name]; !ok && name != archiveManifest {
			return nil, nil, badArchive("%s listede yok", name)
		}
	}
	for name := range listed {
		if entries[name] == nil {
			return nil, nil, badArchive("%s pakette eksik", name)
		}
	}
	if _, ok := listed[archiveProject]; !ok {
		return nil, nil, badArchive("project.json yok")
	}

	for _, name := range sortedKeys(listed) {
		want := listed[name]
		if err := unpackEntry(entries[name], filepath.Join(dst, filepath.FromSlash(name)), want); err != nil {
			return nil, nil, badArchive("%s: %v", name, err)
		}
	}

	data, err := os.ReadFile(filepath.Join(dst, archiveProject))
	if err != nil {
		return nil, nil, err
	}
	p := &Project{}
	if err := json.Unmarshal(data, p); err != nil {
		return nil, nil, badArchive("project.json bozuk: %v", err)
	}
	if err := checkProject(p, listed); err != nil {
		return nil, nil, badArchive("%v", err)
	}
	return p, manifest, nil
}

func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// readEntry reads a whole entry, at most limit bytes of it.
func readEntry(f *zip.File, limit int64) ([]byte, error) {
	rc, err := f.Open()
	if err != nil {
		return nil, err
	}
	defer rc.Close()
	data, err := io.ReadAll(io.LimitReader(rc, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(data)) > limit {
		return nil, errors.New("beklenenden büyük")
	}
	return data, nil
}

// unpackEntry writes one file and verifies its size and checksum on the way.
func unpackEntry(f *zip.File, to string, want ArchiveFile) error {
	if want.Size < 0 || int64(f.UncompressedSize64) != want.Size {
		return errors.New("boyut listedekiyle uyuşmuyor")
	}
	if err := os.MkdirAll(filepath.Dir(to), 0o755); err != nil {
		return err
	}
	rc, err := f.Open()
	if err != nil {
		return err
	}
	defer rc.Close()
	out, err := os.OpenFile(to, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		return err
	}
	hash := sha256.New()
	// One byte past the size is read to notice an entry that claims less than it holds.
	n, err := io.Copy(io.MultiWriter(out, hash), io.LimitReader(rc, want.Size+1))
	if cerr := out.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return fmt.Errorf("okunamadı, dosya bozuk: %w", err)
	}
	if n != want.Size {
		return errors.New("boyut listedekiyle uyuşmuyor")
	}
	if hex.EncodeToString(hash.Sum(nil)) != strings.ToLower(want.SHA256) {
		return errors.New("içerik bozuk (sağlama toplamı tutmuyor)")
	}
	return nil
}

// checkProject makes sure the script is consistent and every file it points
// to came with the archive.
func checkProject(p *Project, files map[string]ArchiveFile) error {
	if strings.TrimSpace(p.Name) == "" {
		return errors.New("projenin adı yok")
	}
	if !p.Analyzed {
		return errors.New("proje analiz edilmemiş; yalnız analizi biten sahneler paketlenir")
	}
	finite := func(vs ...float64) bool {
		for _, v := range vs {
			if math.IsNaN(v) || math.IsInf(v, 0) || v < 0 {
				return false
			}
		}
		return true
	}
	if !finite(p.Duration, p.SourceDuration, p.RangeStart, p.RangeEnd) {
		return errors.New("süre bilgileri geçersiz")
	}
	has := func(label, name string) error {
		if name == "" {
			return nil
		}
		if !filepath.IsLocal(name) || path.Clean(name) != name {
			return fmt.Errorf("%s için güvensiz yol: %q", label, name)
		}
		if _, ok := files[name]; !ok {
			return fmt.Errorf("%s dosyası pakette yok: %s", label, name)
		}
		return nil
	}
	if p.Video == "" && p.Preview == "" {
		if _, ok := files[fullAudio]; !ok {
			if _, ok := files["audio.wav"]; !ok {
				return errors.New("pakette video ya da ses yok")
			}
		}
	}
	for label, name := range map[string]string{"video": p.Video, "önizleme videosu": p.Preview} {
		if err := has(label, name); err != nil {
			return err
		}
	}
	// The audio the engine reads, and the voices of the dub, are needed once the scene is analyzed.
	for _, name := range []string{"audio.wav", "vocals.wav", "background.wav"} {
		if err := has("ses", name); err != nil {
			return err
		}
	}

	chars := map[string]bool{}
	for _, c := range p.Characters {
		if c.ID == "" || chars[c.ID] {
			return fmt.Errorf("karakter kimliği geçersiz ya da tekrarlı: %q", c.ID)
		}
		chars[c.ID] = true
		if err := has("karakter örneği", c.Reference); err != nil {
			return err
		}
		if err := has("karakter ses kanalı", c.Track); err != nil {
			return err
		}
	}
	lines := map[string]bool{}
	for _, l := range p.Lines {
		if l.ID == "" || lines[l.ID] {
			return fmt.Errorf("replik kimliği geçersiz ya da tekrarlı: %q", l.ID)
		}
		lines[l.ID] = true
		if !chars[l.CharacterID] {
			return fmt.Errorf("%s repliği olmayan bir karaktere bağlı: %q", l.ID, l.CharacterID)
		}
		if !finite(l.Start, l.End) || l.End < l.Start {
			return fmt.Errorf("%s repliğinin aralığı geçersiz", l.ID)
		}
	}
	takes := map[string]bool{}
	for _, t := range p.Takes {
		if t.ID == "" || takes[t.ID] {
			return fmt.Errorf("kayıt kimliği geçersiz ya da tekrarlı: %q", t.ID)
		}
		takes[t.ID] = true
		if !lines[t.LineID] {
			return fmt.Errorf("%s kaydı olmayan bir repliğe bağlı: %q", t.ID, t.LineID)
		}
		if t.TargetID != "" && !chars[t.TargetID] {
			return fmt.Errorf("%s kaydı olmayan bir karaktere bağlı: %q", t.ID, t.TargetID)
		}
		for label, name := range map[string]string{"kayıt": t.Raw, "dönüştürülmüş kayıt": t.Converted, "işlenmiş kayıt": t.Rendered} {
			if err := has(label, name); err != nil {
				return err
			}
		}
	}
	for _, l := range p.Lines {
		if l.TakeID != "" && !takes[l.TakeID] {
			return fmt.Errorf("%s repliği olmayan bir kayda bağlı: %q", l.ID, l.TakeID)
		}
	}
	return nil
}

// importArchive unpacks a project zip as a new project of this store.
func (s *store) importArchive(src string) (*Project, error) {
	// Unpacked beside the projects, under a name the project list skips, and
	// moved into place only when everything checked out.
	tmp, err := os.MkdirTemp(s.root, ".import-")
	if err != nil {
		return nil, err
	}
	p, _, err := readArchive(src, tmp)
	if err != nil {
		os.RemoveAll(tmp)
		return nil, err
	}
	p.ID = newID()
	p.CreatedAt = time.Now().Format(time.RFC3339)
	p.Source, p.Notice = "", ""
	dir, err := s.dir(p.ID)
	if err != nil {
		os.RemoveAll(tmp)
		return nil, err
	}
	if err := os.MkdirAll(filepath.Join(tmp, "takes"), 0o755); err != nil {
		os.RemoveAll(tmp)
		return nil, err
	}
	// save writes into the final folder, so the move comes first.
	if err := os.Chmod(tmp, 0o755); err != nil { // MkdirTemp makes it private
		os.RemoveAll(tmp)
		return nil, err
	}
	if err := os.Rename(tmp, dir); err != nil {
		os.RemoveAll(tmp)
		return nil, err
	}
	if err := s.save(p); err != nil {
		os.RemoveAll(dir)
		return nil, err
	}
	return p, nil
}
