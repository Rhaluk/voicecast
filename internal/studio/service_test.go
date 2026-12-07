package studio

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestTakeFiltersFitIsClamped(t *testing.T) {
	// 6 s of speech on a 2 s line would need 3x; it must stop at 1.35.
	got := takeFilters(Edits{FitLine: true}, 6, 2)
	if !strings.Contains(got, "atempo=1.3500") {
		t.Fatalf("fit not clamped: %s", got)
	}
}

func TestSettingsSurviveBadValues(t *testing.T) {
	path := filepath.Join(t.TempDir(), "settings.json")
	if got := loadSettings(path); got != defaultSettings() {
		t.Fatalf("missing file: %+v", got)
	}
	os.WriteFile(path, []byte(`{"transcribeModel":"medium"}`), 0o644)
	if got := loadSettings(path); got.TranscribeModel != "medium" || !got.VAD || got.Threshold != 0.8 {
		t.Fatalf("partial file must keep other defaults: %+v", got)
	}
	got, err := saveSettings(path, Settings{Method: "nonsense", BeamSize: 99, Threshold: 5})
	if err != nil || got.Method != "auto" || got.BeamSize != 5 || got.Threshold != 1.2 {
		t.Fatalf("bad values: %+v %v", got, err)
	}
}

func TestRecordingGain(t *testing.T) {
	if _, silent := recordingGain(false, -3, -10); !silent {
		t.Error("a recording without speech must count as silent")
	}
	if _, silent := recordingGain(true, -40, -62); !silent {
		t.Error("barely audible noise must count as silent")
	}
	if gain, silent := recordingGain(true, -21, -43); silent || gain != 18 {
		t.Errorf("quiet speech: gain %v silent %v, want 18 false", gain, silent)
	}
	if gain, _ := recordingGain(true, -3, -16); gain != 0 {
		t.Errorf("healthy level must be left alone, got %v", gain)
	}
}

func TestMediaHandlerStaysInsideRoot(t *testing.T) {
	root := t.TempDir()
	os.WriteFile(filepath.Join(root, "ok.txt"), []byte("ok"), 0o644)
	handler := mediaHandler(root, "tok")
	for path, want := range map[string]int{
		"/tok/ok.txt":           http.StatusOK,
		"/wrong/ok.txt":         http.StatusNotFound,
		"/tok/../../etc/passwd": http.StatusNotFound,
	} {
		w := httptest.NewRecorder()
		request := httptest.NewRequest(http.MethodGet, "/", nil)
		request.URL.Path = path
		handler.ServeHTTP(w, request)
		if w.Code != want {
			t.Errorf("%s: got %d, want %d", path, w.Code, want)
		}
	}
}

// TestPipeline runs the whole flow with the real engine. It is slow and needs
// the Python environment, so it only runs when a sample file is given:
//
//	VOICECAST_SAMPLE=/path/video.mp4 VOICECAST_RECORDING=/path/me.wav go test ./internal/studio -run Pipeline -v
func TestPipeline(t *testing.T) {
	sample, recording := os.Getenv("VOICECAST_SAMPLE"), os.Getenv("VOICECAST_RECORDING")
	if sample == "" || recording == "" {
		t.Skip("set VOICECAST_SAMPLE and VOICECAST_RECORDING")
	}
	s := &Service{}
	if err := s.init(t.TempDir(), findHome()); err != nil {
		t.Fatal(err)
	}
	defer s.ServiceShutdown()

	p, err := s.ImportMedia(sample)
	if err != nil {
		t.Fatal(err)
	}
	if p, err = s.Analyze(p.ID, 0, "", "small"); err != nil {
		t.Fatal(err)
	}
	t.Logf("%d characters, %d lines, video=%q", len(p.Characters), len(p.Lines), p.Video)

	data, err := os.ReadFile(recording)
	if err != nil {
		t.Fatal(err)
	}
	if p, err = s.SaveRecording(p.ID, p.Lines[0].ID, "", data, true, "knnvc"); err != nil {
		t.Fatal(err)
	}
	take := p.Takes[0]
	if take.Warning != "" || take.Converted == "" {
		t.Fatalf("conversion failed: %q", take.Warning)
	}
	t.Logf("matches %+v, duration %.2f, line %.2f", take.Matches, take.Duration, p.Lines[0].End-p.Lines[0].Start)

	edits := take.Edits
	edits.Pitch, edits.Echo, edits.Denoise, edits.Compress, edits.GainDB = 2, 0.4, true, true, 3
	if p, err = s.UpdateTake(p.ID, take.ID, edits); err != nil {
		t.Fatal(err)
	}
	if p, err = s.FindCharacters(p.ID, 0); err != nil {
		t.Fatal(err)
	}
	t.Logf("found again: %d characters by %s, takes kept %d", len(p.Characters), p.Method, len(p.Takes))
	if p, err = s.SetLineCharacter(p.ID, p.Lines[1].ID, ""); err != nil {
		t.Fatal(err)
	}
	added := p.Lines[1].CharacterID
	if p, err = s.MergeCharacters(p.ID, added, p.Lines[0].CharacterID); err != nil {
		t.Fatal(err)
	}

	out := filepath.Join(t.TempDir(), "dub.mp4")
	for _, keep := range []bool{true, false} {
		if err := s.exportDub(p.ID, keep, out); err != nil {
			t.Fatal(err)
		}
	}
	info, err := probe(out)
	if err != nil || !info.HasAudio {
		t.Fatalf("bad export: %+v %v", info, err)
	}
	dir, _ := s.store.dir(p.ID)
	assets := t.TempDir()
	if err := exportAssets(dir, p, assets); err != nil {
		t.Fatal(err)
	}
	files, _ := os.ReadDir(assets)
	for _, f := range files {
		t.Log("exported", f.Name())
	}
}
