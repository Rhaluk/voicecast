package studio

import (
	"errors"
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/wailsapp/wails/v3/pkg/application"
)

var youtubeIDPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{11}$`)

func validateYouTubeID(id string) error {
	if !youtubeIDPattern.MatchString(id) {
		return errors.New(msg("invalid YouTube video ID", "geçersiz YouTube video kimliği"))
	}
	return nil
}

func validateYouTubeRange(start, end float64) (float64, float64, error) {
	if math.IsNaN(start) || math.IsInf(start, 0) || math.IsNaN(end) || math.IsInf(end, 0) {
		return 0, 0, errors.New(msg("invalid time range", "geçersiz zaman aralığı"))
	}
	if start < 0 {
		start = 0
	}
	if end-start < 0.5 {
		return 0, 0, errors.New(msg("selected range must be at least 0.5 s", "seçilen aralık en az 0,5 sn olmalı"))
	}
	return start, end, nil
}

func youtubeRangeTag(start, end float64) string {
	clockTag := func(sec float64) string {
		total := int(math.Round(sec))
		return fmt.Sprintf("%02d-%02d", total/60, total%60)
	}
	return fmt.Sprintf(" %s_%s", clockTag(start), clockTag(end))
}

func youtubeSectionArg(start, end float64) string {
	return fmt.Sprintf("*%.2f-%.2f", start, end)
}

func buildYtDlpArgs(videoID string, start, end float64, audioOnly bool, outPath, ffmpegPath string) []string {
	args := []string{
		"--no-playlist",
		"--no-warnings",
		"--download-sections", youtubeSectionArg(start, end),
		"--force-keyframes-at-cuts",
		"-o", outPath,
	}
	if ffmpegPath != "" {
		args = append(args, "--ffmpeg-location", filepath.Dir(ffmpegPath))
	}
	if audioOnly {
		ext := strings.TrimPrefix(strings.ToLower(filepath.Ext(outPath)), ".")
		if ext == "" {
			ext = "wav"
		}
		args = append(args, "-x", "--audio-format", ext)
	} else {
		args = append(args,
			"-f", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
			"--merge-output-format", "mp4",
		)
	}
	args = append(args, "--", "https://www.youtube.com/watch?v="+videoID)
	return args
}

func downloadYouTubeSection(videoID string, start, end float64, audioOnly bool, outPath string) error {
	if err := validateYouTubeID(videoID); err != nil {
		return err
	}
	from, to, err := validateYouTubeRange(start, end)
	if err != nil {
		return err
	}
	ytdlp := findTool("yt-dlp")
	if ytdlp == "" {
		return errors.New(msg(
			"yt-dlp not found. Install it with: winget install yt-dlp.yt-dlp (Windows) or brew install yt-dlp (macOS)",
			"yt-dlp bulunamadı. Kurmak için: winget install yt-dlp.yt-dlp (Windows) veya brew install yt-dlp (macOS)",
		))
	}
	ff := findTool("ffmpeg")
	if ff == "" {
		return errors.New(msg("ffmpeg not found; run the installation from Settings", "ffmpeg bulunamadı; Ayarlar'dan kurulumu çalıştırın"))
	}
	// Remove an existing target so yt-dlp does not skip or append extensions.
	_ = os.Remove(outPath)
	args := buildYtDlpArgs(videoID, from, to, audioOnly, outPath, ff)
	cmd := exec.Command(ytdlp, args...)
	if out, err := cmd.CombinedOutput(); err != nil {
		text := strings.TrimSpace(string(out))
		if text == "" {
			text = err.Error()
		}
		return fmt.Errorf("yt-dlp: %s", text)
	}
	return nil
}

// DownloadYouTubeRange asks where to save and downloads only the selected time
// range of a YouTube video (no API key required). Returns empty string when cancelled.
func (s *Service) DownloadYouTubeRange(videoID, title string, start, end float64, audioOnly bool) (string, error) {
	if err := validateYouTubeID(videoID); err != nil {
		return "", err
	}
	from, to, err := validateYouTubeRange(start, end)
	if err != nil {
		return "", err
	}
	base := strings.TrimSpace(title)
	if base == "" {
		base = "youtube-" + videoID
	}
	ext := ".mp4"
	filterLabel := msg("Video (*.mp4)", "Video (*.mp4)")
	filterPattern := "*.mp4"
	if audioOnly {
		ext = ".wav"
		filterLabel = msg("Audio (*.wav)", "Ses (*.wav)")
		filterPattern = "*.wav"
	}
	filename := unsafeName.Replace(base + youtubeRangeTag(from, to) + ext)
	out, err := application.Get().Dialog.SaveFile().
		SetFilename(filename).
		AddFilter(filterLabel, filterPattern).
		PromptForSingleSelection()
	if err != nil || out == "" {
		return "", err
	}
	if filepath.Ext(out) == "" {
		out += ext
	}
	if err := downloadYouTubeSection(videoID, from, to, audioOnly, out); err != nil {
		return "", err
	}
	return out, nil
}

// ImportYouTubeRange downloads only the selected time range of a YouTube video
// into a temporary file and imports it straight into VoiceCast as a project.
func (s *Service) ImportYouTubeRange(videoID, title string, start, end float64, audioOnly bool) (*Project, error) {
	if err := validateYouTubeID(videoID); err != nil {
		return nil, err
	}
	from, to, err := validateYouTubeRange(start, end)
	if err != nil {
		return nil, err
	}
	tmpDir, err := os.MkdirTemp("", "voicecast-yt-*")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(tmpDir)

	ext := ".mp4"
	if audioOnly {
		ext = ".wav"
	}
	tmpFile := filepath.Join(tmpDir, "clip"+ext)
	if err := downloadYouTubeSection(videoID, from, to, audioOnly, tmpFile); err != nil {
		return nil, err
	}
	project, err := s.ImportMedia(tmpFile)
	if err != nil {
		return nil, err
	}
	if name := strings.TrimSpace(title); name != "" {
		if renamed, err := s.RenameProject(project.ID, name); err == nil && renamed != nil {
			project = renamed
		}
	}
	return project, nil
}
