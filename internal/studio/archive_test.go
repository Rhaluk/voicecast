package studio

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// archiveProjectDir makes a small analyzed project on disk.
func archiveProjectDir(t *testing.T) (string, *Project) {
	t.Helper()
	dir := t.TempDir()
	files := map[string]string{
		"audio.wav": "a", "vocals.wav": "v", "background.wav": "b", "source.wav": "s",
		"video.mp4": "video", "preview.mp4": "whole", "characters/c1.wav": "ref",
		"tracks/c1.flac": "track", "takes/t1.wav": "take", "voiceprints.json": "{}",
		// rebuilt on demand, so never packed
		"clips/c1-0-1000-1.wav": "clip", "tracks/cache/x.npy": "cache", "preview.wav": "p", "export.wav": "e",
	}
	for name, content := range files {
		full := filepath.Join(dir, filepath.FromSlash(name))
		os.MkdirAll(filepath.Dir(full), 0o755)
		if err := os.WriteFile(full, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	p := &Project{
		ID: "20260101-000000-aaaa", Name: "Sahne", Source: "/Users/someone/sahne.mp4", Duration: 10,
		Video: "video.mp4", Preview: "preview.mp4", SourceDuration: 20, RangeEnd: 10, Analyzed: true, Channels: true,
		Characters: []Character{{ID: "c1", Name: "Ali", Seconds: 3, Reference: "characters/c1.wav", Track: "tracks/c1.flac"}, {ID: "c2", Name: "Veli", Added: true}},
		Lines: []Line{
			{ID: "l1", CharacterID: "c1", Start: 0, End: 2, Text: "Merhaba dünya", TakeID: "t1"},
			{ID: "l2", CharacterID: "c1", Start: 2, End: 4, Text: "İyi misin"},
		},
		Takes: []Take{{ID: "t1", LineID: "l1", TargetID: "c1", Raw: "takes/t1.wav"}},
	}
	return dir, p
}

func packed(t *testing.T) (zipPath string, p *Project) {
	t.Helper()
	dir, p := archiveProjectDir(t)
	zipPath = filepath.Join(t.TempDir(), "sahne.zip")
	if err := writeArchive(dir, p, zipPath); err != nil {
		t.Fatal(err)
	}
	return zipPath, p
}

// rewrite copies a zip, letting change edit its entries (name -> content).
func rewrite(t *testing.T, src string, change func(entries map[string][]byte)) string {
	t.Helper()
	zr, err := zip.OpenReader(src)
	if err != nil {
		t.Fatal(err)
	}
	defer zr.Close()
	entries := map[string][]byte{}
	var order []string
	for _, f := range zr.File {
		rc, _ := f.Open()
		var b bytes.Buffer
		b.ReadFrom(rc)
		rc.Close()
		entries[f.Name] = b.Bytes()
		order = append(order, f.Name)
	}
	change(entries)
	out := filepath.Join(t.TempDir(), "bad.zip")
	f, _ := os.Create(out)
	zw := zip.NewWriter(f)
	seen := map[string]bool{}
	for _, name := range append(order, sortedKeys(entries)...) {
		data, ok := entries[name]
		if !ok || seen[name] {
			continue
		}
		seen[name] = true
		w, _ := zw.Create(name)
		w.Write(data)
	}
	zw.Close()
	f.Close()
	return out
}

func relist(t *testing.T, entries map[string][]byte, edit func(m *ArchiveManifest)) {
	t.Helper()
	m := &ArchiveManifest{}
	if err := json.Unmarshal(entries[archiveManifest], m); err != nil {
		t.Fatal(err)
	}
	edit(m)
	entries[archiveManifest], _ = json.Marshal(m)
}

func TestArchiveRoundTrip(t *testing.T) {
	zipPath, p := packed(t)

	zr, _ := zip.OpenReader(zipPath)
	names := map[string]bool{}
	for _, f := range zr.File {
		names[f.Name] = true
	}
	zr.Close()
	for _, want := range []string{"voicecast.json", "project.json", "video.mp4", "audio.wav", "takes/t1.wav", "characters/c1.wav"} {
		if !names[want] {
			t.Errorf("%s missing from %v", want, names)
		}
	}
	for _, skipped := range []string{"clips/c1-0-1000-1.wav", "tracks/cache/x.npy", "preview.wav", "export.wav"} {
		if names[skipped] {
			t.Errorf("%s must not be packed", skipped)
		}
	}

	s := &store{root: t.TempDir()}
	got, err := s.importArchive(zipPath)
	if err != nil {
		t.Fatal(err)
	}
	if got.ID == p.ID || !validID.MatchString(got.ID) {
		t.Fatalf("a new id is needed: %q", got.ID)
	}
	if got.Source != "" {
		t.Fatalf("the path of the original file must not travel: %q", got.Source)
	}
	if got.Name != "Sahne" || len(got.Characters) != 2 || len(got.Lines) != 2 || len(got.Takes) != 1 || got.Lines[0].TakeID != "t1" {
		t.Fatalf("script changed: %+v", got)
	}
	loaded, err := s.load(got.ID)
	if err != nil || loaded.Name != "Sahne" {
		t.Fatalf("not saved: %v", err)
	}
	dir, _ := s.dir(got.ID)
	if data, err := os.ReadFile(filepath.Join(dir, "takes", "t1.wav")); err != nil || string(data) != "take" {
		t.Fatalf("recording lost: %q %v", data, err)
	}
	if list, _ := s.list(); len(list) != 1 {
		t.Fatalf("the project list must show one project: %+v", list)
	}
	// No leftovers of the unpacking.
	entries, _ := os.ReadDir(s.root)
	for _, e := range entries {
		if strings.HasPrefix(e.Name(), ".import-") {
			t.Fatalf("leftover %s", e.Name())
		}
	}
	// Importing twice makes two projects.
	if again, err := s.importArchive(zipPath); err != nil || again.ID == got.ID {
		t.Fatalf("second import: %v", err)
	}
}

func TestArchiveSummaryCountsText(t *testing.T) {
	_, p := archiveProjectDir(t)
	sum := summarize(p)
	// "Merhaba dünya" 12 letters, "İyi misin" 8.
	if sum.Lines != 2 || sum.Words != 4 || sum.Letters != 20 || sum.Takes != 1 || !sum.HasVideo {
		t.Fatalf("summary: %+v", sum)
	}
	if c := sum.Characters[0]; c.ID != "c1" || c.Lines != 2 || c.Letters != 20 {
		t.Fatalf("character: %+v", c)
	}
	if c := sum.Characters[1]; c.Lines != 0 || c.Letters != 0 {
		t.Fatalf("character without lines: %+v", c)
	}
}

func TestExportRefusesBrokenProject(t *testing.T) {
	dir, p := archiveProjectDir(t)
	os.Remove(filepath.Join(dir, "takes", "t1.wav"))
	if err := writeArchive(dir, p, filepath.Join(t.TempDir(), "x.zip")); err == nil {
		t.Fatal("a recording is missing; the pack must be refused")
	}
}

func TestBadArchivesAreRefused(t *testing.T) {
	good, _ := packed(t)
	notZip := filepath.Join(t.TempDir(), "x.zip")
	os.WriteFile(notZip, []byte("bu bir zip değil"), 0o644)
	empty := filepath.Join(t.TempDir(), "e.zip")
	os.WriteFile(empty, nil, 0o644)
	truncated := filepath.Join(t.TempDir(), "t.zip")
	data, _ := os.ReadFile(good)
	os.WriteFile(truncated, data[:len(data)/2], 0o644)

	setProject := func(entries map[string][]byte, edit func(p *Project)) {
		p := &Project{}
		json.Unmarshal(entries[archiveProject], p)
		edit(p)
		entries[archiveProject], _ = json.MarshalIndent(p, "", " ")
		sum := sha256.Sum256(entries[archiveProject])
		relist(t, entries, func(m *ArchiveManifest) {
			for i := range m.Files {
				if m.Files[i].Path == archiveProject {
					m.Files[i].SHA256, m.Files[i].Size = hex.EncodeToString(sum[:]), int64(len(entries[archiveProject]))
				}
			}
		})
	}

	cases := map[string]struct {
		path string
		want string
	}{
		"not a zip":  {notZip, "zip değil"},
		"empty file": {empty, "zip değil"},
		"truncated":  {truncated, "zip"},
		"missing file": {rewrite(t, good, func(e map[string][]byte) {
			delete(e, "takes/t1.wav")
		}), "pakette eksik"},
		"tampered content": {rewrite(t, good, func(e map[string][]byte) {
			e["video.mp4"] = []byte("evil")
		}), "video.mp4"},
		"tampered same size": {rewrite(t, good, func(e map[string][]byte) {
			e["video.mp4"] = []byte("vidXo")
		}), "sağlama"},
		"extra file": {rewrite(t, good, func(e map[string][]byte) {
			e["extra.bin"] = []byte("x")
		}), "listede yok"},
		"no manifest": {rewrite(t, good, func(e map[string][]byte) {
			delete(e, archiveManifest)
		}), "VoiceCast proje paketi değil"},
		"wrong format": {rewrite(t, good, func(e map[string][]byte) {
			relist(t, e, func(m *ArchiveManifest) { m.Format = "baska" })
		}), "VoiceCast proje paketi değil"},
		"newer version": {rewrite(t, good, func(e map[string][]byte) {
			relist(t, e, func(m *ArchiveManifest) { m.Version = 99 })
		}), "güncelleyin"},
		"broken manifest": {rewrite(t, good, func(e map[string][]byte) {
			e[archiveManifest] = []byte("{bozuk")
		}), "voicecast.json bozuk"},
		"escaping name": {rewrite(t, good, func(e map[string][]byte) {
			e["../kacis.txt"] = []byte("x")
			relist(t, e, func(m *ArchiveManifest) {
				m.Files = append(m.Files, ArchiveFile{Path: "../kacis.txt", Size: 1, SHA256: "00"})
			})
		}), "güvensiz"},
		"absolute name": {rewrite(t, good, func(e map[string][]byte) {
			e["/etc/passwd"] = []byte("x")
		}), "güvensiz"},
		"broken project json": {rewrite(t, good, func(e map[string][]byte) {
			e[archiveProject] = []byte("{")
			sum := sha256.Sum256(e[archiveProject])
			relist(t, e, func(m *ArchiveManifest) {
				for i := range m.Files {
					if m.Files[i].Path == archiveProject {
						m.Files[i].SHA256, m.Files[i].Size = hex.EncodeToString(sum[:]), 1
					}
				}
			})
		}), "project.json bozuk"},
		"line of unknown character": {rewrite(t, good, func(e map[string][]byte) {
			setProject(e, func(p *Project) { p.Lines[0].CharacterID = "c9" })
		}), "olmayan bir karaktere"},
		"take of unknown line": {rewrite(t, good, func(e map[string][]byte) {
			setProject(e, func(p *Project) { p.Takes[0].LineID = "l9" })
		}), "olmayan bir repliğe"},
		"points at missing file": {rewrite(t, good, func(e map[string][]byte) {
			setProject(e, func(p *Project) { p.Video = "yok.mp4" })
		}), "pakette yok"},
		"points outside": {rewrite(t, good, func(e map[string][]byte) {
			setProject(e, func(p *Project) { p.Characters[0].Track = "../../etc/passwd" })
		}), "güvensiz yol"},
		"line backwards": {rewrite(t, good, func(e map[string][]byte) {
			setProject(e, func(p *Project) { p.Lines[1].Start, p.Lines[1].End = 5, 1 })
		}), "aralığı geçersiz"},
		"not analyzed": {rewrite(t, good, func(e map[string][]byte) {
			setProject(e, func(p *Project) { p.Analyzed = false })
		}), "analiz edilmemiş"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			s := &store{root: t.TempDir()}
			p, err := s.importArchive(c.path)
			if err == nil {
				t.Fatalf("accepted: %+v", p)
			}
			if !strings.Contains(err.Error(), c.want) {
				t.Fatalf("error %q does not mention %q", err, c.want)
			}
			// Nothing is left behind by a refused archive.
			if entries, _ := os.ReadDir(s.root); len(entries) != 0 {
				t.Fatalf("leftovers: %v", entries)
			}
			if list, _ := s.list(); len(list) != 0 {
				t.Fatalf("project listed: %+v", list)
			}
		})
	}
	// The escaping file must not have been written anywhere.
	if _, err := os.Stat(filepath.Join(os.TempDir(), "kacis.txt")); err == nil {
		t.Fatal("escaped the folder")
	}
}
