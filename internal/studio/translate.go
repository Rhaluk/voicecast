package studio

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"time"
)

const (
	defaultGoogleTranslateURL = "https://translate.googleapis.com/translate_a/single"
	defaultMyMemoryURL        = "https://api.mymemory.translated.net/get"
	defaultDeepLFreeURL       = "https://api-free.deepl.com/v2/translate"
	defaultDeepLProURL        = "https://api.deepl.com/v2/translate"
	defaultLibreTranslateURL  = "https://libretranslate.com"
	defaultOpenAIBaseURL      = "https://api.openai.com/v1"
	defaultOpenAIModel        = "gpt-4o-mini"
)

type lineTranslator interface {
	batchSize() int
	translate(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error)
}

func (s *Service) translateHTTPClient() *http.Client {
	if s.httpClient != nil {
		return s.httpClient
	}
	return &http.Client{Timeout: 45 * time.Second}
}

func (s *Service) beginTranslation() (context.Context, func()) {
	s.translateMu.Lock()
	if s.cancelTranslate != nil {
		s.cancelTranslate()
	}
	ctx, cancel := context.WithCancel(context.Background())
	s.cancelTranslate = cancel
	s.translateMu.Unlock()
	return ctx, func() {
		s.translateMu.Lock()
		s.cancelTranslate = nil
		s.translateMu.Unlock()
		cancel()
	}
}

func (s *Service) cancelTranslation() {
	s.translateMu.Lock()
	cancel := s.cancelTranslate
	s.cancelTranslate = nil
	s.translateMu.Unlock()
	if cancel != nil {
		cancel()
	}
}

// TranslateLines translates the chosen lines (all when lineIDs is empty) into
// targetLang using the requested provider (or the saved default when empty).
// The original text of each line is backed up in OriginalText on first
// translation, and re-translating always reads from OriginalText so quality
// does not degrade across languages.
func (s *Service) TranslateLines(id string, lineIDs []string, targetLang, provider string) (*Project, error) {
	p, err := s.store.load(id)
	if err != nil {
		return nil, err
	}
	if len(p.Lines) == 0 {
		return nil, errors.New(msg("there are no lines to translate", "çevrilecek replik yok"))
	}

	settings := s.Settings()
	provider = strings.ToLower(strings.TrimSpace(provider))
	if provider == "" {
		provider = settings.TranslateProvider
	}
	targetLang = strings.ToLower(strings.TrimSpace(targetLang))
	if targetLang == "" {
		targetLang = settings.TranslateTarget
	}
	if targetLang == "" {
		return nil, errors.New(msg("choose a target language", "hedef dil seçin"))
	}

	tr, err := newTranslator(provider, settings, s.translateHTTPClient())
	if err != nil {
		return nil, err
	}

	type workItem struct {
		id   string
		text string
	}
	var items []workItem
	for _, l := range p.Lines {
		if len(lineIDs) > 0 && !slices.Contains(lineIDs, l.ID) {
			continue
		}
		src := strings.TrimSpace(l.OriginalText)
		if src == "" {
			src = strings.TrimSpace(l.Text)
		}
		if src == "" {
			continue
		}
		items = append(items, workItem{id: l.ID, text: src})
	}
	if len(items) == 0 {
		return nil, errors.New(msg("there is no text to translate", "çevrilecek metin yok"))
	}

	sourceLang := strings.ToLower(strings.TrimSpace(p.Language))
	if sourceLang == targetLang {
		// Let the API auto-detect when project language matches target (e.g. edited lines).
		sourceLang = ""
	}

	ctx, done := s.beginTranslation()
	defer done()

	s.report(msg("Translating lines", "Replikler çevriliyor"), 0.05)

	translated := make(map[string]string, len(items))
	step := max(1, tr.batchSize())
	for start := 0; start < len(items); start += step {
		if ctx.Err() != nil {
			return nil, errors.New(msg("translation cancelled", "çeviri iptal edildi"))
		}
		end := min(start+step, len(items))
		batch := make([]string, end-start)
		for i, item := range items[start:end] {
			batch[i] = item.text
		}
		out, err := tr.translate(ctx, batch, sourceLang, targetLang)
		if err != nil {
			if errors.Is(err, context.Canceled) || ctx.Err() != nil {
				return nil, errors.New(msg("translation cancelled", "çeviri iptal edildi"))
			}
			return nil, err
		}
		if len(out) != len(batch) {
			return nil, fmt.Errorf(
				msg("translation API returned %d lines instead of %d", "çeviri API'si %d satır döndürdü (beklenen: %d)"),
				len(out), len(batch),
			)
		}
		for i, item := range items[start:end] {
			if text := strings.TrimSpace(out[i]); text != "" {
				translated[item.id] = text
			}
		}
		s.report(msg("Translating lines", "Replikler çevriliyor"), 0.05+0.90*float64(end)/float64(len(items)))
	}

	return s.store.update(id, func(p *Project) error {
		for i := range p.Lines {
			l := &p.Lines[i]
			next, ok := translated[l.ID]
			if !ok {
				continue
			}
			if l.OriginalText == "" {
				l.OriginalText = l.Text
			}
			l.Text = next
		}
		return nil
	})
}

// RestoreOriginalLines reverts translated lines back to their backed-up
// original text. An empty lineIDs restores every translated line in the project.
func (s *Service) RestoreOriginalLines(id string, lineIDs []string) (*Project, error) {
	return s.store.update(id, func(p *Project) error {
		for i := range p.Lines {
			l := &p.Lines[i]
			if l.OriginalText == "" {
				continue
			}
			if len(lineIDs) > 0 && !slices.Contains(lineIDs, l.ID) {
				continue
			}
			l.Text = l.OriginalText
			l.OriginalText = ""
		}
		return nil
	})
}

func newTranslator(provider string, settings Settings, client *http.Client) (lineTranslator, error) {
	switch provider {
	case "google":
		return &googleTranslator{client: client, endpoint: defaultGoogleTranslateURL}, nil
	case "mymemory":
		return &myMemoryTranslator{client: client, endpoint: defaultMyMemoryURL}, nil
	case "deepl":
		key := strings.TrimSpace(settings.TranslateAPIKey)
		if key == "" {
			return nil, errors.New(msg("enter a DeepL API key in Settings", "Ayarlar'dan bir DeepL API anahtarı girin"))
		}
		endpoint := defaultDeepLProURL
		if strings.HasSuffix(key, ":fx") {
			endpoint = defaultDeepLFreeURL
		}
		if custom := strings.TrimSpace(settings.TranslateEndpoint); custom != "" && settings.TranslateProvider == "deepl" {
			var err error
			endpoint, err = normalizeEndpoint(custom, "/v2/translate", "/translate")
			if err != nil {
				return nil, err
			}
		}
		return &deepLTranslator{client: client, endpoint: endpoint, apiKey: key}, nil
	case "libretranslate":
		base := ""
		if settings.TranslateProvider == "libretranslate" {
			base = strings.TrimSpace(settings.TranslateEndpoint)
		}
		if base == "" {
			base = defaultLibreTranslateURL
		}
		endpoint, err := normalizeEndpoint(base, "/translate", "/translate")
		if err != nil {
			return nil, err
		}
		return &libreTranslator{client: client, endpoint: endpoint, apiKey: strings.TrimSpace(settings.TranslateAPIKey)}, nil
	case "openai":
		base := ""
		if settings.TranslateProvider == "openai" {
			base = strings.TrimSpace(settings.TranslateEndpoint)
		}
		if base == "" {
			base = defaultOpenAIBaseURL
		}
		endpoint, err := normalizeEndpoint(base, "/chat/completions", "/chat/completions")
		if err != nil {
			return nil, err
		}
		key := strings.TrimSpace(settings.TranslateAPIKey)
		if key == "" && !isLocalURL(endpoint) {
			return nil, errors.New(msg("enter an API key in Settings (or use a local OpenAI-compatible server)", "Ayarlar'dan bir API anahtarı girin (veya yerel OpenAI-uyumlu bir sunucu kullanın)"))
		}
		model := strings.TrimSpace(settings.TranslateModel)
		if model == "" {
			model = defaultOpenAIModel
		}
		return &openAITranslator{client: client, endpoint: endpoint, apiKey: key, model: model}, nil
	default:
		return nil, fmt.Errorf(msg("unknown translation provider: %s", "bilinmeyen çeviri sağlayıcısı: %s"), provider)
	}
}

func normalizeEndpoint(raw, suffix, alreadyEndsWith string) (string, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return "", errors.New(msg("invalid translation API URL in Settings", "Ayarlar'daki çeviri API adresi geçersiz"))
	}
	clean := strings.TrimRight(u.String(), "/")
	if strings.HasSuffix(strings.ToLower(u.Path), alreadyEndsWith) {
		return clean, nil
	}
	return clean + suffix, nil
}

func isLocalURL(raw string) bool {
	u, err := url.Parse(raw)
	if err != nil {
		return false
	}
	host := strings.ToLower(u.Hostname())
	return host == "localhost" || host == "127.0.0.1" || host == "::1"
}

func readBodyLimited(r io.Reader) ([]byte, error) {
	return io.ReadAll(io.LimitReader(r, 4<<20))
}

var errAIFormat = errors.New("unexpected AI response format")

func httpError(provider string, status int, body []byte) error {
	detail := strings.TrimSpace(string(body))
	if r := []rune(detail); len(r) > 200 {
		detail = string(r[:200]) + "…"
	}
	if status == http.StatusTooManyRequests {
		return fmt.Errorf(msg("%s rate limit exceeded (HTTP 429). Try again shortly or switch provider.", "%s istek sınırı aşıldı (HTTP 429). Kısa süre sonra tekrar deneyin veya başka sağlayıcı seçin."), provider)
	}
	if status == http.StatusUnauthorized || status == http.StatusForbidden {
		return fmt.Errorf(msg("%s authentication failed (HTTP %d). Check your API key in Settings.", "%s kimlik doğrulaması başarısız (HTTP %d). Ayarlar'daki API anahtarınızı kontrol edin."), provider, status)
	}
	if detail != "" && !strings.HasPrefix(detail, "<") {
		return fmt.Errorf("%s (HTTP %d): %s", provider, status, detail)
	}
	return fmt.Errorf(msg("%s request failed (HTTP %d)", "%s isteği başarısız (HTTP %d)"), provider, status)
}

// --- Google Translate (free / keyless) -------------------------------------

type googleTranslator struct {
	client   *http.Client
	endpoint string
}

func (g *googleTranslator) batchSize() int { return 1 }

func (g *googleTranslator) translate(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error) {
	sl := sourceLang
	if sl == "" {
		sl = "auto"
	}
	out := make([]string, len(texts))
	for i, text := range texts {
		params := url.Values{}
		params.Set("client", "gtx")
		params.Set("sl", sl)
		params.Set("tl", targetLang)
		params.Set("dt", "t")
		params.Set("q", text)

		req, err := http.NewRequestWithContext(ctx, http.MethodGet, g.endpoint+"?"+params.Encode(), nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("User-Agent", "VoiceCast/"+Version)

		resp, err := g.client.Do(req)
		if err != nil {
			return nil, fmt.Errorf(msg("Google Translate could not be reached: %w", "Google Translate'e ulaşılamadı: %w"), err)
		}
		body, rerr := readBodyLimited(resp.Body)
		resp.Body.Close()
		if rerr != nil {
			return nil, rerr
		}
		if resp.StatusCode != http.StatusOK {
			return nil, httpError("Google Translate", resp.StatusCode, body)
		}

		var raw []any
		if err := json.Unmarshal(body, &raw); err != nil || len(raw) == 0 {
			return nil, errors.New(msg("Google Translate returned an unexpected response", "Google Translate beklenmeyen bir yanıt döndürdü"))
		}
		segments, ok := raw[0].([]any)
		if !ok {
			return nil, errors.New(msg("Google Translate returned an unexpected response", "Google Translate beklenmeyen bir yanıt döndürdü"))
		}
		var b strings.Builder
		for _, seg := range segments {
			parts, ok := seg.([]any)
			if !ok || len(parts) == 0 {
				continue
			}
			if s, ok := parts[0].(string); ok {
				b.WriteString(s)
			}
		}
		out[i] = strings.TrimSpace(b.String())
	}
	return out, nil
}

// --- MyMemory (free / keyless) ---------------------------------------------

type myMemoryTranslator struct {
	client   *http.Client
	endpoint string
}

func (m *myMemoryTranslator) batchSize() int { return 1 }

func (m *myMemoryTranslator) translate(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error) {
	sl := sourceLang
	if sl == "" {
		sl = "autodetect"
	}
	out := make([]string, len(texts))
	for i, text := range texts {
		params := url.Values{}
		params.Set("q", text)
		params.Set("langpair", sl+"|"+targetLang)

		req, err := http.NewRequestWithContext(ctx, http.MethodGet, m.endpoint+"?"+params.Encode(), nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("User-Agent", "VoiceCast/"+Version)

		resp, err := m.client.Do(req)
		if err != nil {
			return nil, fmt.Errorf(msg("MyMemory could not be reached: %w", "MyMemory'ye ulaşılamadı: %w"), err)
		}
		body, rerr := readBodyLimited(resp.Body)
		resp.Body.Close()
		if rerr != nil {
			return nil, rerr
		}
		if resp.StatusCode != http.StatusOK {
			return nil, httpError("MyMemory", resp.StatusCode, body)
		}

		var res struct {
			ResponseStatus  any    `json:"responseStatus"`
			ResponseDetails string `json:"responseDetails"`
			ResponseData    struct {
				TranslatedText string `json:"translatedText"`
			} `json:"responseData"`
		}
		if err := json.Unmarshal(body, &res); err != nil {
			return nil, errors.New(msg("MyMemory returned an unexpected response", "MyMemory beklenmeyen bir yanıt döndürdü"))
		}
		if status := fmt.Sprint(res.ResponseStatus); status != "200" && status != "<nil>" {
			detail := strings.TrimSpace(res.ResponseDetails)
			if detail == "" {
				detail = "status " + status
			}
			return nil, fmt.Errorf("MyMemory: %s", detail)
		}
		out[i] = strings.TrimSpace(res.ResponseData.TranslatedText)
	}
	return out, nil
}

// --- DeepL API (Free & Pro) ------------------------------------------------

type deepLTranslator struct {
	client   *http.Client
	endpoint string
	apiKey   string
}

func (d *deepLTranslator) batchSize() int { return 25 }

func deeplTargetCode(lang string) string {
	switch strings.ToLower(strings.TrimSpace(lang)) {
	case "en":
		return "EN-US"
	case "pt":
		return "PT-BR"
	default:
		return strings.ToUpper(strings.TrimSpace(lang))
	}
}

func deeplSourceCode(lang string) string {
	lang = strings.TrimSpace(lang)
	if base, _, ok := strings.Cut(lang, "-"); ok {
		lang = base
	}
	return strings.ToUpper(lang)
}

func (d *deepLTranslator) translate(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error) {
	payload := map[string]any{
		"text":        texts,
		"target_lang": deeplTargetCode(targetLang),
	}
	if sourceLang != "" {
		payload["source_lang"] = deeplSourceCode(sourceLang)
	}
	data, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, d.endpoint, bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "DeepL-Auth-Key "+d.apiKey)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "VoiceCast/"+Version)

	resp, err := d.client.Do(req)
	if err != nil {
		return nil, fmt.Errorf(msg("DeepL could not be reached: %w", "DeepL'e ulaşılamadı: %w"), err)
	}
	body, rerr := readBodyLimited(resp.Body)
	resp.Body.Close()
	if rerr != nil {
		return nil, rerr
	}
	if resp.StatusCode != http.StatusOK {
		return nil, httpError("DeepL", resp.StatusCode, body)
	}

	var res struct {
		Translations []struct {
			Text string `json:"text"`
		} `json:"translations"`
	}
	if err := json.Unmarshal(body, &res); err != nil {
		return nil, errors.New(msg("DeepL returned an unexpected response", "DeepL beklenmeyen bir yanıt döndürdü"))
	}
	out := make([]string, len(res.Translations))
	for i, item := range res.Translations {
		out[i] = strings.TrimSpace(item.Text)
	}
	return out, nil
}

// --- LibreTranslate (self-hosted or hosted) --------------------------------

type libreTranslator struct {
	client   *http.Client
	endpoint string
	apiKey   string
}

func (l *libreTranslator) batchSize() int { return 1 }

func (l *libreTranslator) translate(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error) {
	sl := sourceLang
	if sl == "" {
		sl = "auto"
	}
	out := make([]string, len(texts))
	for i, text := range texts {
		payload := map[string]any{
			"q":      text,
			"source": sl,
			"target": targetLang,
			"format": "text",
		}
		if l.apiKey != "" {
			payload["api_key"] = l.apiKey
		}
		data, err := json.Marshal(payload)
		if err != nil {
			return nil, err
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, l.endpoint, bytes.NewReader(data))
		if err != nil {
			return nil, err
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("User-Agent", "VoiceCast/"+Version)

		resp, err := l.client.Do(req)
		if err != nil {
			return nil, fmt.Errorf(msg("LibreTranslate could not be reached: %w", "LibreTranslate'e ulaşılamadı: %w"), err)
		}
		body, rerr := readBodyLimited(resp.Body)
		resp.Body.Close()
		if rerr != nil {
			return nil, rerr
		}
		if resp.StatusCode != http.StatusOK {
			return nil, httpError("LibreTranslate", resp.StatusCode, body)
		}
		var res struct {
			TranslatedText string `json:"translatedText"`
			Error          string `json:"error"`
		}
		if err := json.Unmarshal(body, &res); err != nil {
			return nil, errors.New(msg("LibreTranslate returned an unexpected response", "LibreTranslate beklenmeyen bir yanıt döndürdü"))
		}
		if res.Error != "" {
			return nil, fmt.Errorf("LibreTranslate: %s", res.Error)
		}
		out[i] = strings.TrimSpace(res.TranslatedText)
	}
	return out, nil
}

// --- OpenAI-compatible Chat Completions (OpenAI, Gemini, Ollama, etc.) -----

type openAITranslator struct {
	client   *http.Client
	endpoint string
	apiKey   string
	model    string
}

func (o *openAITranslator) batchSize() int { return 15 }

func (o *openAITranslator) translate(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error) {
	out, err := o.translateBatch(ctx, texts, sourceLang, targetLang)
	if err == nil && len(out) == len(texts) {
		return out, nil
	}
	// Only retry line-by-line on format/length mismatches, never on HTTP/auth/network errors.
	if err != nil && !errors.Is(err, errAIFormat) {
		return nil, err
	}
	if len(texts) <= 1 {
		if err != nil {
			return nil, errors.New(msg("AI translation returned an unexpected JSON format", "Yapay zeka çevirisi beklenmeyen bir JSON biçimi döndürdü"))
		}
		return out, nil
	}
	single := make([]string, len(texts))
	for i, text := range texts {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		res, rerr := o.translateBatch(ctx, []string{text}, sourceLang, targetLang)
		if rerr != nil {
			if errors.Is(rerr, errAIFormat) {
				return nil, errors.New(msg("AI translation returned an unexpected JSON format", "Yapay zeka çevirisi beklenmeyen bir JSON biçimi döndürdü"))
			}
			return nil, rerr
		}
		if len(res) != 1 {
			return nil, errors.New(msg("AI translation returned an unexpected format", "Yapay zeka çevirisi beklenmeyen bir biçim döndürdü"))
		}
		single[i] = res[0]
	}
	return single, nil
}

func (o *openAITranslator) translateBatch(ctx context.Context, texts []string, sourceLang, targetLang string) ([]string, error) {
	sl := sourceLang
	if sl == "" {
		sl = "auto-detect"
	}
	userJSON, err := json.Marshal(map[string]any{
		"sourceLanguage": sl,
		"targetLanguage": targetLang,
		"lines":          texts,
	})
	if err != nil {
		return nil, err
	}
	payload := map[string]any{
		"model":       o.model,
		"temperature": 0.3,
		"messages": []map[string]string{
			{
				"role":    "system",
				"content": `You are a professional dubbing script translator. Translate each spoken line naturally and concisely into the target language so it matches the speaker's tone and fits dubbing timing. Return ONLY a valid JSON object {"translations": [...]} with the exact same number of strings in the exact same order, with no extra text.`,
			},
			{
				"role":    "user",
				"content": string(userJSON),
			},
		},
	}
	data, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, o.endpoint, bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "VoiceCast/"+Version)
	if o.apiKey != "" {
		req.Header.Set("Authorization", "Bearer "+o.apiKey)
	}

	resp, err := o.client.Do(req)
	if err != nil {
		return nil, fmt.Errorf(msg("OpenAI-compatible API could not be reached: %w", "OpenAI-uyumlu API'ye ulaşılamadı: %w"), err)
	}
	body, rerr := readBodyLimited(resp.Body)
	resp.Body.Close()
	if rerr != nil {
		return nil, rerr
	}
	if resp.StatusCode != http.StatusOK {
		return nil, httpError("OpenAI API", resp.StatusCode, body)
	}

	var res struct {
		Choices []struct {
			Message struct {
				Content string `json:"content"`
			} `json:"message"`
		} `json:"choices"`
	}
	if err := json.Unmarshal(body, &res); err != nil || len(res.Choices) == 0 {
		return nil, errors.New(msg("AI translation returned an empty response", "Yapay zeka çevirisi boş yanıt döndürdü"))
	}
	return parseAITranslations(res.Choices[0].Message.Content)
}

func parseAITranslations(content string) ([]string, error) {
	cleaned := strings.TrimSpace(content)
	if strings.HasPrefix(cleaned, "```") {
		if nl := strings.IndexByte(cleaned, '\n'); nl >= 0 {
			cleaned = cleaned[nl+1:]
		}
		if end := strings.LastIndex(cleaned, "```"); end >= 0 {
			cleaned = cleaned[:end]
		}
		cleaned = strings.TrimSpace(cleaned)
	}
	var obj struct {
		Translations []string `json:"translations"`
	}
	if err := json.Unmarshal([]byte(cleaned), &obj); err == nil && len(obj.Translations) > 0 {
		return obj.Translations, nil
	}
	var arr []string
	if err := json.Unmarshal([]byte(cleaned), &arr); err == nil && len(arr) > 0 {
		return arr, nil
	}
	return nil, errAIFormat
}
