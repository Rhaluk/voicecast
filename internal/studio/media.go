package studio

import (
	"crypto/rand"
	"encoding/hex"
	"net"
	"net/http"
	"path/filepath"
	"strings"
)

// startMediaServer serves project files to the webview. WebKit cannot stream
// audio and video through the app's custom URL scheme, so this listens on the
// loopback interface only, behind a random path token.
func startMediaServer(root string) (base string, closeServer func(), err error) {
	secret := make([]byte, 16)
	rand.Read(secret)
	token := hex.EncodeToString(secret)

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return "", nil, err
	}
	server := &http.Server{Handler: mediaHandler(root, token)}
	go server.Serve(listener)
	return "http://" + listener.Addr().String() + "/" + token, func() { server.Close() }, nil
}

func mediaHandler(root, token string) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rest, ok := strings.CutPrefix(r.URL.Path, "/"+token+"/")
		if !ok || !filepath.IsLocal(rest) || (r.Method != http.MethodGet && r.Method != http.MethodHead) {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Cache-Control", "no-store")
		if strings.HasSuffix(rest, ".flac") {
			w.Header().Set("Content-Type", "audio/flac") // the system table says audio/x-flac
		}
		http.ServeFile(w, r, filepath.Join(root, rest))
	})
}
