package studio

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Version is the running application version (overridable at build time via -ldflags).
var Version = "0.3.0"

const defaultReleaseAPI = "https://api.github.com/repos/Rhaluk/voicecast/releases/latest"

// UpdateStatus describes the state of the background GitHub Releases updater.
// State values: "idle", "checking", "available", "downloading", "installing", "ready", "upToDate", "error".
type UpdateStatus struct {
	State      string  `json:"state"`
	Current    string  `json:"current"`
	Latest     string  `json:"latest"`
	Pct        float64 `json:"pct"`
	Downloaded int64   `json:"downloaded"`
	Total      int64   `json:"total"`
	Notes      string  `json:"notes"`
	Message    string  `json:"message"`
}

type ghAsset struct {
	Name               string `json:"name"`
	Size               int64  `json:"size"`
	Digest             string `json:"digest"`
	BrowserDownloadURL string `json:"browser_download_url"`
}

type ghRelease struct {
	TagName    string    `json:"tag_name"`
	Name       string    `json:"name"`
	Body       string    `json:"body"`
	Draft      bool      `json:"draft"`
	Prerelease bool      `json:"prerelease"`
	Assets     []ghAsset `json:"assets"`
}

type updater struct {
	mu          sync.Mutex
	apiURL      string
	goos        string
	current     string
	stageRoot   string // directory holding extracted staged updates before restart
	status      UpdateStatus
	asset       *ghAsset
	stagedPath  string
	targetPath  string
	restarting  bool
	emit        func(UpdateStatus)
	quit        func()
	stageFn     func(assetPath string) (stagedPath, targetPath string, err error)
	restartFn   func(stagedPath, targetPath string, relaunch bool) error
	client      *http.Client
	busy        bool
}

func newUpdater(stageRoot string, emit func(UpdateStatus), quit func()) *updater {
	return &updater{
		apiURL:    defaultReleaseAPI,
		goos:      runtime.GOOS,
		current:   Version,
		stageRoot: stageRoot,
		status:    UpdateStatus{State: "idle", Current: Version},
		emit:      emit,
		quit:      quit,
		client:    &http.Client{Timeout: 20 * time.Minute},
	}
}

func (u *updater) snapshot() UpdateStatus {
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.status.Current == "" {
		u.status.Current = u.current
	}
	return u.status
}

func (u *updater) setStatus(st UpdateStatus) UpdateStatus {
	u.mu.Lock()
	if st.Current == "" {
		st.Current = u.current
	}
	u.status = st
	emit := u.emit
	u.mu.Unlock()
	if emit != nil {
		emit(st)
	}
	return st
}

// cleanVersion strips leading "v" and any pre-release/build suffix.
func cleanVersion(v string) (parts [3]int, pre string, ok bool) {
	v = strings.TrimSpace(v)
	v = strings.TrimPrefix(strings.TrimPrefix(v, "v"), "V")
	if v == "" {
		return parts, "", false
	}
	if idx := strings.IndexByte(v, '+'); idx >= 0 {
		v = v[:idx]
	}
	if idx := strings.IndexByte(v, '-'); idx >= 0 {
		pre = v[idx+1:]
		v = v[:idx]
	}
	segs := strings.Split(v, ".")
	if len(segs) == 0 || len(segs) > 4 {
		return parts, "", false
	}
	for i := 0; i < len(segs) && i < 3; i++ {
		n, err := strconv.Atoi(segs[i])
		if err != nil || n < 0 {
			return parts, "", false
		}
		parts[i] = n
	}
	return parts, pre, true
}

// isNewerVersion reports whether candidate > current in semver order.
func isNewerVersion(candidate, current string) bool {
	ca, cPre, ok1 := cleanVersion(candidate)
	cu, uPre, ok2 := cleanVersion(current)
	if !ok1 || !ok2 {
		return false
	}
	for i := 0; i < 3; i++ {
		if ca[i] != cu[i] {
			return ca[i] > cu[i]
		}
	}
	return cPre == "" && uPre != ""
}

func pickReleaseAsset(assets []ghAsset, goos string) *ghAsset {
	var fallback *ghAsset
	for i := range assets {
		a := &assets[i]
		lower := strings.ToLower(a.Name)
		if a.BrowserDownloadURL == "" {
			continue
		}
		switch goos {
		case "darwin":
			if strings.HasSuffix(lower, ".dmg") {
				if strings.Contains(lower, "voicecast") {
					return a
				}
				if fallback == nil {
					fallback = a
				}
			}
		case "windows":
			if strings.HasSuffix(lower, ".exe") && !strings.Contains(lower, "webview2") {
				if strings.Contains(lower, "voicecast") {
					return a
				}
				if fallback == nil {
					fallback = a
				}
			}
		}
	}
	return fallback
}

func (u *updater) check(autoDownload bool) (UpdateStatus, error) {
	u.mu.Lock()
	if u.busy || u.status.State == "ready" {
		st := u.status
		u.mu.Unlock()
		return st, nil
	}
	u.busy = true
	apiURL := u.apiURL
	goos := u.goos
	current := u.current
	u.mu.Unlock()

	finishBusy := func() {
		u.mu.Lock()
		u.busy = false
		u.mu.Unlock()
	}

	u.setStatus(UpdateStatus{State: "checking", Current: current})

	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, apiURL, nil)
	if err != nil {
		finishBusy()
		st := u.setStatus(UpdateStatus{State: "error", Current: current, Message: msg("Invalid update URL.", "Güncelleme adresi geçersiz.")})
		return st, err
	}
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("User-Agent", "VoiceCast/"+current)

	resp, err := u.client.Do(req)
	if err != nil {
		finishBusy()
		st := u.setStatus(UpdateStatus{State: "error", Current: current, Message: msg("Could not reach the update server.", "Güncelleme sunucusuna ulaşılamadı.")})
		return st, err
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusNotFound {
		finishBusy()
		st := u.setStatus(UpdateStatus{State: "upToDate", Current: current, Latest: current})
		return st, nil
	}
	if resp.StatusCode != http.StatusOK {
		finishBusy()
		text := msg(
			fmt.Sprintf("Could not read GitHub release info (HTTP %d).", resp.StatusCode),
			fmt.Sprintf("GitHub sürüm bilgisi alınamadı (HTTP %d).", resp.StatusCode),
		)
		st := u.setStatus(UpdateStatus{State: "error", Current: current, Message: text})
		return st, errors.New(text)
	}

	var rel ghRelease
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(&rel); err != nil {
		finishBusy()
		st := u.setStatus(UpdateStatus{State: "error", Current: current, Message: msg("Could not parse release info.", "Sürüm yanıtı okunamadı.")})
		return st, err
	}

	latest := strings.TrimPrefix(strings.TrimPrefix(strings.TrimSpace(rel.TagName), "v"), "V")
	if rel.Draft || rel.Prerelease || !isNewerVersion(rel.TagName, current) {
		finishBusy()
		if latest == "" {
			latest = current
		}
		st := u.setStatus(UpdateStatus{State: "upToDate", Current: current, Latest: latest})
		return st, nil
	}

	asset := pickReleaseAsset(rel.Assets, goos)
	if asset == nil {
		finishBusy()
		text := msg(
			fmt.Sprintf("Version v%s is available, but has no installer for this OS.", latest),
			fmt.Sprintf("Yeni sürüm (v%s) bulundu ancak bu işletim sistemi için kurulum paketi yok.", latest),
		)
		st := u.setStatus(UpdateStatus{State: "error", Current: current, Latest: latest, Message: text})
		return st, errors.New(text)
	}

	copied := *asset
	u.mu.Lock()
	u.asset = &copied
	u.mu.Unlock()

	notes := strings.TrimSpace(rel.Body)
	st := u.setStatus(UpdateStatus{
		State:   "available",
		Current: current,
		Latest:  latest,
		Total:   copied.Size,
		Notes:   notes,
	})

	if autoDownload {
		go func() {
			defer finishBusy()
			_ = u.downloadAndStage(copied, latest, notes)
		}()
		return st, nil
	}

	finishBusy()
	return st, nil
}

func (u *updater) startDownload() error {
	u.mu.Lock()
	if u.busy || u.status.State == "ready" {
		u.mu.Unlock()
		return nil
	}
	if u.asset == nil || u.status.Latest == "" {
		u.mu.Unlock()
		return errors.New(msg("no new release available to download", "indirilecek yeni sürüm bulunamadı"))
	}
	u.busy = true
	asset := *u.asset
	latest := u.status.Latest
	notes := u.status.Notes
	u.mu.Unlock()

	go func() {
		defer func() {
			u.mu.Lock()
			u.busy = false
			u.mu.Unlock()
		}()
		_ = u.downloadAndStage(asset, latest, notes)
	}()
	return nil
}

func (u *updater) downloadAndStage(asset ghAsset, latest, notes string) error {
	fail := func(text string, err error) error {
		if err != nil && text == "" {
			text = err.Error()
		}
		u.setStatus(UpdateStatus{
			State:   "error",
			Current: u.current,
			Latest:  latest,
			Notes:   notes,
			Message: text,
		})
		if err != nil {
			return err
		}
		return errors.New(text)
	}

	u.setStatus(UpdateStatus{
		State:   "downloading",
		Current: u.current,
		Latest:  latest,
		Total:   asset.Size,
		Notes:   notes,
	})

	req, err := http.NewRequest(http.MethodGet, asset.BrowserDownloadURL, nil)
	if err != nil {
		return fail(msg("Invalid download URL.", "İndirme bağlantısı geçersiz."), err)
	}
	req.Header.Set("User-Agent", "VoiceCast/"+u.current)

	resp, err := u.client.Do(req)
	if err != nil {
		return fail(msg("Could not download the update package.", "Güncelleme paketi indirilemedi."), err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return fail(msg(
			fmt.Sprintf("Could not download the update (HTTP %d).", resp.StatusCode),
			fmt.Sprintf("Güncelleme indirilemedi (HTTP %d).", resp.StatusCode),
		), nil)
	}

	total := resp.ContentLength
	if total <= 0 {
		total = asset.Size
	}

	ext := filepath.Ext(asset.Name)
	if ext == "" {
		if u.goos == "darwin" {
			ext = ".dmg"
		} else {
			ext = ".exe"
		}
	}
	tmpFile, err := os.CreateTemp("", "voicecast-update-*"+ext)
	if err != nil {
		return fail(msg("Could not create temporary update file.", "Geçici güncelleme dosyası oluşturulamadı."), err)
	}
	tmpPath := tmpFile.Name()
	cleanupTmp := true
	defer func() {
		tmpFile.Close()
		if cleanupTmp {
			os.Remove(tmpPath)
		}
	}()

	hasher := sha256.New()
	buf := make([]byte, 64<<10)
	var downloaded int64
	lastEmit := time.Now()

	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := tmpFile.Write(buf[:n]); werr != nil {
				return fail(msg("Could not write update to disk.", "Güncelleme diske yazılamadı."), werr)
			}
			hasher.Write(buf[:n])
			downloaded += int64(n)
			if time.Since(lastEmit) >= 80*time.Millisecond || rerr == io.EOF {
				var pct float64
				if total > 0 {
					pct = clamp(float64(downloaded)/float64(total), 0, 1)
				}
				u.setStatus(UpdateStatus{
					State:      "downloading",
					Current:    u.current,
					Latest:     latest,
					Pct:        pct,
					Downloaded: downloaded,
					Total:      total,
					Notes:      notes,
				})
				lastEmit = time.Now()
			}
		}
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			return fail(msg("Download connection was interrupted.", "İndirme bağlantısı kesildi."), rerr)
		}
	}

	if resp.ContentLength > 0 && downloaded != resp.ContentLength {
		return fail(msg("Downloaded file is incomplete.", "İndirilen dosya eksik kaldı."), nil)
	}
	if wantHex, ok := strings.CutPrefix(strings.ToLower(strings.TrimSpace(asset.Digest)), "sha256:"); ok && wantHex != "" {
		gotHex := hex.EncodeToString(hasher.Sum(nil))
		if gotHex != wantHex {
			return fail(msg("Checksum verification (SHA-256) failed for the downloaded package.", "İndirilen paketin bütünlük doğrulaması (SHA-256) başarısız."), nil)
		}
	}
	if err := tmpFile.Close(); err != nil {
		return fail(msg("Could not finalize update file.", "Güncelleme dosyası kapatılamadı."), err)
	}

	u.setStatus(UpdateStatus{
		State:      "installing",
		Current:    u.current,
		Latest:     latest,
		Pct:        1,
		Downloaded: downloaded,
		Total:      max(total, downloaded),
		Notes:      notes,
		Message:    msg("Preparing update…", "Güncelleme hazırlanıyor…"),
	})

	cleanupTmp = false
	var staged, target string
	if u.stageFn != nil {
		staged, target, err = u.stageFn(tmpPath)
	} else {
		staged, target, err = u.stageDownloadedAsset(tmpPath)
	}
	os.Remove(tmpPath)
	if err != nil {
		return fail(err.Error(), err)
	}

	u.mu.Lock()
	u.stagedPath = staged
	u.targetPath = target
	u.mu.Unlock()

	u.setStatus(UpdateStatus{
		State:      "ready",
		Current:    u.current,
		Latest:     latest,
		Pct:        1,
		Downloaded: downloaded,
		Total:      max(total, downloaded),
		Notes:      notes,
		Message: msg(
			"Update successful — restart the app to apply updates.",
			"Güncelleme başarılı — güncellemeler için uygulamayı yeniden başlatın.",
		),
	})
	return nil
}

func (u *updater) stageDownloadedAsset(assetPath string) (stagedPath, targetPath string, err error) {
	exePath, err := os.Executable()
	if err == nil {
		if resolved, rerr := filepath.EvalSymlinks(exePath); rerr == nil {
			exePath = resolved
		}
	}
	if err != nil {
		return "", "", errors.New(msg("Could not locate running executable.", "Çalışan uygulama yolu bulunamadı."))
	}

	stageDir := u.stageRoot
	if stageDir == "" {
		stageDir = filepath.Join(os.TempDir(), "voicecast-staged-update")
	}
	if err := os.MkdirAll(stageDir, 0o755); err != nil {
		return "", "", errors.New(msg("Could not create update staging folder.", "Güncelleme hazırlık klasörü oluşturulamadı."))
	}

	switch u.goos {
	case "darwin":
		return stageMacUpdate(assetPath, exePath, stageDir)
	case "windows":
		return stageWindowsUpdate(assetPath, exePath, stageDir)
	default:
		return "", "", errors.New(msg("Automatic updates are not supported on this OS.", "Otomatik güncelleme bu işletim sisteminde desteklenmiyor."))
	}
}

// restartAndApply triggers the post-exit swap and relaunches the updated app.
func (u *updater) restartAndApply() error {
	if err := u.spawnApplyHelper(true); err != nil {
		return err
	}
	if u.quit != nil {
		go func() {
			time.Sleep(150 * time.Millisecond)
			u.quit()
		}()
	}
	return nil
}

// applyOnShutdown installs any already-staged update silently when the user
// closes the app normally, so the next launch opens the updated version.
func (u *updater) applyOnShutdown() {
	_ = u.spawnApplyHelper(false)
}

func (u *updater) spawnApplyHelper(relaunch bool) error {
	u.mu.Lock()
	if u.restarting {
		u.mu.Unlock()
		return nil
	}
	staged := u.stagedPath
	target := u.targetPath
	if staged == "" {
		u.mu.Unlock()
		if relaunch {
			return errors.New(msg("No downloaded update is waiting to be installed.", "Kurulmaya hazır bir güncelleme bulunamadı."))
		}
		return nil
	}
	u.restarting = true
	u.stagedPath = ""
	u.mu.Unlock()

	if u.restartFn != nil {
		return u.restartFn(staged, target, relaunch)
	}

	// Dev mode without a real packaged target: clean up staged bundle and quit/reopen dev app cleanly.
	if target == "" {
		os.RemoveAll(staged)
		return nil
	}

	switch u.goos {
	case "darwin":
		return spawnMacSwap(staged, target, relaunch)
	case "windows":
		return spawnWindowsSwap(staged, target, relaunch)
	}
	return nil
}

// enclosingAppBundle returns the .app bundle path containing exePath on macOS,
// or "" when running outside an .app bundle.
func enclosingAppBundle(exePath string) string {
	dir := filepath.Clean(exePath)
	for {
		parent := filepath.Dir(dir)
		if parent == dir {
			return ""
		}
		if strings.HasSuffix(strings.ToLower(dir), ".app") {
			return dir
		}
		dir = parent
	}
}

func isDirWritable(dir string) bool {
	f, err := os.CreateTemp(dir, ".voicecast-write-check-*")
	if err != nil {
		return false
	}
	name := f.Name()
	f.Close()
	os.Remove(name)
	return true
}

// stageMacUpdate mounts the downloaded DMG silently in the background (no Finder
// window, no manual dragging), extracts voicecast.app into stageDir, and unmounts.
func stageMacUpdate(dmgPath, exePath, stageDir string) (stagedPath, targetPath string, err error) {
	appBundle := enclosingAppBundle(exePath)
	if appBundle != "" && !strings.HasSuffix(strings.ToLower(appBundle), ".dev.app") {
		if !isDirWritable(filepath.Dir(appBundle)) {
			return "", "", errors.New(msg(
				"No write permission for the application folder.",
				"Uygulamanın bulunduğu klasöre yazma izni yok.",
			))
		}
		targetPath = appBundle
	}

	mntDir, err := os.MkdirTemp("", "voicecast-dmg-*")
	if err != nil {
		return "", "", errors.New(msg("Could not create DMG mount directory.", "DMG bağlama klasörü oluşturulamadı."))
	}
	defer os.Remove(mntDir)

	if out, err := exec.Command("hdiutil", "attach", dmgPath, "-nobrowse", "-readonly", "-mountpoint", mntDir).CombinedOutput(); err != nil {
		return "", "", fmt.Errorf("%s: %s", msg("Could not unpack update package", "Güncelleme paketi açılamadı"), strings.TrimSpace(string(out)))
	}
	detach := func() {
		_ = exec.Command("hdiutil", "detach", mntDir, "-force").Run()
	}

	entries, err := os.ReadDir(mntDir)
	if err != nil {
		detach()
		return "", "", errors.New(msg("Could not read update package.", "Güncelleme paketi okunamadı."))
	}
	var srcApp string
	for _, e := range entries {
		if strings.HasSuffix(strings.ToLower(e.Name()), ".app") {
			candidate := filepath.Join(mntDir, e.Name())
			if info, err := os.Stat(filepath.Join(candidate, "Contents", "MacOS")); err == nil && info.IsDir() {
				srcApp = candidate
				break
			}
		}
	}
	if srcApp == "" {
		detach()
		return "", "", errors.New(msg("No valid .app bundle found inside update package.", "Güncelleme paketinde geçerli uygulama bulunamadı."))
	}

	stagedApp := filepath.Join(stageDir, "voicecast.app")
	os.RemoveAll(stagedApp)
	if out, err := exec.Command("ditto", srcApp, stagedApp).CombinedOutput(); err != nil {
		detach()
		os.RemoveAll(stagedApp)
		return "", "", fmt.Errorf("%s: %s", msg("Could not stage updated app", "Yeni sürüm hazırlanamadı"), strings.TrimSpace(string(out)))
	}
	detach()
	_ = exec.Command("xattr", "-cr", stagedApp).Run()
	return stagedApp, targetPath, nil
}

func spawnMacSwap(stagedApp, targetApp string, relaunch bool) error {
	reopenFlag := "0"
	if relaunch {
		reopenFlag = "1"
	}
	script := `pid="$1"; staged="$2"; target="$3"; reopen="$4"
i=0
while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 150 ]; do
  sleep 0.1
  i=$((i + 1))
done
tmp="${target}.updating.$$"
rm -rf "$tmp"
if ditto "$staged" "$tmp"; then
  rm -rf "$target" && mv "$tmp" "$target" && rm -rf "$staged"
  if [ "$reopen" = "1" ]; then
    open "$target"
  fi
else
  rm -rf "$tmp"
fi
`
	cmd := exec.Command("/bin/sh", "-c", script, "--", strconv.Itoa(os.Getpid()), stagedApp, targetApp, reopenFlag)
	if err := cmd.Start(); err != nil {
		return fmt.Errorf("%s: %w", msg("Could not start restart helper", "Yeniden başlatma yardımcısı çalıştırılamadı"), err)
	}
	_ = cmd.Process.Release()
	return nil
}

func stageWindowsUpdate(newExePath, currentExePath, stageDir string) (stagedPath, targetPath string, err error) {
	f, err := os.Open(newExePath)
	if err != nil {
		return "", "", errors.New(msg("Could not read downloaded executable.", "İndirilen uygulama okunamadı."))
	}
	var magic [2]byte
	_, rerr := io.ReadFull(f, magic[:])
	f.Close()
	if rerr != nil || magic[0] != 'M' || magic[1] != 'Z' {
		return "", "", errors.New(msg("Downloaded file is not a valid Windows executable.", "İndirilen dosya geçerli bir Windows uygulaması değil."))
	}

	stagedExe := filepath.Join(stageDir, "voicecast-update.exe")
	os.Remove(stagedExe)
	if err := copyFile(newExePath, stagedExe); err != nil {
		return "", "", fmt.Errorf("%s: %w", msg("Could not stage update executable", "Güncelleme dosyası hazırlanamadı"), err)
	}
	return stagedExe, currentExePath, nil
}

func spawnWindowsSwap(stagedExe, currentExe string, relaunch bool) error {
	scriptFile, err := os.CreateTemp("", "voicecast-updater-*.cmd")
	if err != nil {
		return errors.New(msg("Could not create updater script.", "Güncelleme betiği oluşturulamadı."))
	}
	scriptPath := scriptFile.Name()
	reopenFlag := "0"
	if relaunch {
		reopenFlag = "1"
	}
	bat := "@echo off\r\n" +
		"setlocal\r\n" +
		"set \"SRC=%~1\"\r\n" +
		"set \"DST=%~2\"\r\n" +
		"set \"REOPEN=%~3\"\r\n" +
		"for /L %%i in (1,1,60) do (\r\n" +
		"    move /Y \"%SRC%\" \"%DST%\" >nul 2>&1 && goto swapped\r\n" +
		"    ping -n 2 127.0.0.1 >nul 2>&1\r\n" +
		")\r\n" +
		"del \"%~f0\"\r\n" +
		"exit /b 1\r\n" +
		":swapped\r\n" +
		"if \"%REOPEN%\"==\"1\" start \"\" \"%DST%\"\r\n" +
		"del \"%~f0\"\r\n"
	if _, err := scriptFile.WriteString(bat); err != nil {
		scriptFile.Close()
		os.Remove(scriptPath)
		return errors.New(msg("Could not write updater script.", "Güncelleme betiği yazılamadı."))
	}
	scriptFile.Close()

	cmd := exec.Command("cmd.exe", "/C", scriptPath, stagedExe, currentExe, reopenFlag)
	if err := cmd.Start(); err != nil {
		os.Remove(scriptPath)
		return fmt.Errorf("%s: %w", msg("Could not start updater", "Güncelleme başlatılamadı"), err)
	}
	_ = cmd.Process.Release()
	return nil
}
