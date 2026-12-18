package studio

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func newTestTranslateService(t *testing.T, h http.Handler) (*Service, string) {
	t.Helper()
	var s Service
	if err := s.init(t.TempDir(), ""); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.ServiceShutdown() })
	s.httpClient = &http.Client{Transport: handlerTransport{h: h}}

	id := "p-tr"
	dir, err := s.store.dir(id)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	p := &Project{
		ID:         id,
		Name:       "scene",
		Analyzed:   true,
		Language:   "en",
		Duration:   10,
		Characters: []Character{{ID: "c1", Name: "Alice"}, {ID: "c2", Name: "Bob"}},
		Lines: []Line{
			{ID: "l1", CharacterID: "c1", Start: 0, End: 2, Text: "Hello world"},
			{ID: "l2", CharacterID: "c2", Start: 2, End: 4, Text: "How are you?"},
			{ID: "l3", CharacterID: "c1", Start: 4, End: 5, Text: "   "},
		},
		Takes: []Take{},
	}
	if err := s.store.save(p); err != nil {
		t.Fatal(err)
	}
	return &s, id
}

func TestTranslateLinesGoogleBackupRetranslateAndRestore(t *testing.T) {
	var seenQueries []string
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query().Get("q")
		tl := r.URL.Query().Get("tl")
		seenQueries = append(seenQueries, tl+":"+q)
		_ = json.NewEncoder(w).Encode([]any{
			[]any{[]any{strings.ToUpper(tl) + ":" + q, q}},
		})
	})

	s, id := newTestTranslateService(t, handler)

	// 1) Translate all lines into Turkish.
	p, err := s.TranslateLines(id, nil, "tr", "google")
	if err != nil {
		t.Fatalf("TranslateLines failed: %v", err)
	}
	if got := p.line("l1"); got.Text != "TR:Hello world" || got.OriginalText != "Hello world" {
		t.Fatalf("l1 mismatch: %+v", got)
	}
	if got := p.line("l2"); got.Text != "TR:How are you?" || got.OriginalText != "How are you?" {
		t.Fatalf("l2 mismatch: %+v", got)
	}
	if got := p.line("l3"); got.OriginalText != "" {
		t.Fatalf("blank line must be skipped: %+v", got)
	}

	// 2) Re-translating l1 into German must read from OriginalText, not Turkish.
	p, err = s.TranslateLines(id, []string{"l1"}, "de", "google")
	if err != nil {
		t.Fatalf("re-translate failed: %v", err)
	}
	if got := p.line("l1"); got.Text != "DE:Hello world" || got.OriginalText != "Hello world" {
		t.Fatalf("l1 after re-translate: %+v", got)
	}
	if got := p.line("l2"); got.Text != "TR:How are you?" {
		t.Fatalf("l2 must stay untouched: %+v", got)
	}
	if len(seenQueries) != 3 || seenQueries[2] != "de:Hello world" {
		t.Fatalf("expected re-translation to read from OriginalText, got queries: %v", seenQueries)
	}

	// 3) SaveLine must preserve OriginalText when editing timing or text.
	edited := *p.line("l1")
	edited.Text = "Hallo Welt!"
	p, err = s.SaveLine(id, edited)
	if err != nil {
		t.Fatalf("SaveLine failed: %v", err)
	}
	if got := p.line("l1"); got.Text != "Hallo Welt!" || got.OriginalText != "Hello world" {
		t.Fatalf("SaveLine lost OriginalText: %+v", got)
	}

	// 4) Restore single line, then restore remaining.
	p, err = s.RestoreOriginalLines(id, []string{"l1"})
	if err != nil {
		t.Fatalf("RestoreOriginalLines l1 failed: %v", err)
	}
	if got := p.line("l1"); got.Text != "Hello world" || got.OriginalText != "" {
		t.Fatalf("l1 not restored: %+v", got)
	}
	if got := p.line("l2"); got.Text != "TR:How are you?" {
		t.Fatalf("l2 should still be translated: %+v", got)
	}

	p, err = s.RestoreOriginalLines(id, nil)
	if err != nil {
		t.Fatalf("RestoreOriginalLines all failed: %v", err)
	}
	if got := p.line("l2"); got.Text != "How are you?" || got.OriginalText != "" {
		t.Fatalf("l2 not restored: %+v", got)
	}
}

func TestTranslateProvidersDeepLLibreMyMemoryOpenAI(t *testing.T) {
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Host == "api-free.deepl.com":
			if r.Header.Get("Authorization") != "DeepL-Auth-Key secret:fx" {
				http.Error(w, "bad key", http.StatusForbidden)
				return
			}
			var body struct {
				Text       []string `json:"text"`
				TargetLang string   `json:"target_lang"`
			}
			_ = json.NewDecoder(r.Body).Decode(&body)
			resp := struct {
				Translations []struct {
					Text string `json:"text"`
				} `json:"translations"`
			}{}
			for _, item := range body.Text {
				resp.Translations = append(resp.Translations, struct {
					Text string `json:"text"`
				}{Text: "DEEPL[" + body.TargetLang + "]:" + item})
			}
			_ = json.NewEncoder(w).Encode(resp)

		case r.URL.Host == "api.mymemory.translated.net":
			q := r.URL.Query().Get("q")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"responseStatus": 200,
				"responseData":   map[string]string{"translatedText": "MM:" + q},
			})

		case r.URL.Host == "localhost:5000" && r.URL.Path == "/translate":
			var body struct {
				Q string `json:"q"`
			}
			_ = json.NewDecoder(r.Body).Decode(&body)
			_ = json.NewEncoder(w).Encode(map[string]string{"translatedText": "LT:" + body.Q})

		case r.URL.Host == "localhost:11434" && r.URL.Path == "/v1/chat/completions":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"choices": []map[string]any{
					{
						"message": map[string]string{
							"content": "```json\n{\"translations\": [\"AI:Merhaba\", \"AI:Nasilsin?\"]}\n```",
						},
					},
				},
			})

		default:
			http.NotFound(w, r)
		}
	})

	s, id := newTestTranslateService(t, handler)

	// DeepL (auto-selects api-free.deepl.com for :fx key).
	if _, err := s.SaveSettings(Settings{TranslateProvider: "deepl", TranslateAPIKey: "secret:fx"}); err != nil {
		t.Fatal(err)
	}
	p, err := s.TranslateLines(id, nil, "tr", "")
	if err != nil {
		t.Fatalf("deepl failed: %v", err)
	}
	if p.line("l1").Text != "DEEPL[TR]:Hello world" || p.line("l2").Text != "DEEPL[TR]:How are you?" {
		t.Fatalf("deepl mismatch: %+v", p.Lines)
	}

	// MyMemory (keyless).
	p, err = s.TranslateLines(id, []string{"l1"}, "tr", "mymemory")
	if err != nil {
		t.Fatalf("mymemory failed: %v", err)
	}
	if p.line("l1").Text != "MM:Hello world" {
		t.Fatalf("mymemory mismatch: %+v", p.line("l1"))
	}

	// LibreTranslate (self-hosted localhost).
	if _, err := s.SaveSettings(Settings{TranslateProvider: "libretranslate", TranslateEndpoint: "http://localhost:5000"}); err != nil {
		t.Fatal(err)
	}
	p, err = s.TranslateLines(id, []string{"l1"}, "tr", "libretranslate")
	if err != nil {
		t.Fatalf("libretranslate failed: %v", err)
	}
	if p.line("l1").Text != "LT:Hello world" {
		t.Fatalf("libretranslate mismatch: %+v", p.line("l1"))
	}

	// OpenAI-compatible local server (Ollama — no API key needed on localhost).
	if _, err := s.SaveSettings(Settings{
		TranslateProvider: "openai",
		TranslateEndpoint: "http://localhost:11434/v1",
		TranslateModel:    "llama3.2",
	}); err != nil {
		t.Fatal(err)
	}
	p, err = s.TranslateLines(id, nil, "tr", "openai")
	if err != nil {
		t.Fatalf("openai failed: %v", err)
	}
	if p.line("l1").Text != "AI:Merhaba" || p.line("l2").Text != "AI:Nasilsin?" {
		t.Fatalf("openai mismatch: %+v", p.Lines)
	}
}

func TestTranslateSettingsValidation(t *testing.T) {
	path := filepath.Join(t.TempDir(), "settings.json")
	got, err := saveSettings(path, Settings{TranslateProvider: "bogus", TranslateTarget: "  TR "})
	if err != nil {
		t.Fatal(err)
	}
	if got.TranslateProvider != "google" || got.TranslateTarget != "tr" {
		t.Fatalf("unexpected cleaned settings: %+v", got)
	}
	if _, err := newTranslator("deepl", Settings{}, http.DefaultClient); err == nil {
		t.Fatal("deepl without API key must fail")
	}
	if _, err := newTranslator("openai", Settings{TranslateProvider: "openai", TranslateEndpoint: "https://api.openai.com/v1"}, http.DefaultClient); err == nil {
		t.Fatal("remote openai without API key must fail")
	}
	if _, err := newTranslator("openai", Settings{TranslateProvider: "openai", TranslateEndpoint: "http://127.0.0.1:11434/v1"}, http.DefaultClient); err != nil {
		t.Fatalf("local openai without API key must be allowed: %v", err)
	}
	// Stale endpoint from another provider must not leak into DeepL or OpenAI.
	if _, err := newTranslator("openai", Settings{TranslateProvider: "libretranslate", TranslateEndpoint: "http://localhost:5000"}, http.DefaultClient); err == nil {
		t.Fatal("libretranslate localhost URL must not bypass OpenAI API key check")
	}
}
