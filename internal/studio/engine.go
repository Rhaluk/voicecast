package studio

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sync"
)

// engine runs engine/worker.py and sends it one request at a time.
type engine struct {
	python string
	script string
	logTo  string

	call sync.Mutex // one request in flight

	mu     sync.Mutex // guards the process fields
	cmd    *exec.Cmd
	stdin  io.WriteCloser
	stdout *bufio.Reader
	nextID int
}

type progressFunc func(stage string, pct float64)

func (e *engine) start() (io.Writer, *bufio.Reader, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.cmd != nil {
		return e.stdin, e.stdout, nil
	}
	if _, err := os.Stat(e.python); err != nil {
		return nil, nil, fmt.Errorf("Python ortamı bulunamadı (%s). README'deki kurulum adımlarını çalıştırın", e.python)
	}

	logFile, err := os.Create(e.logTo)
	if err != nil {
		return nil, nil, err
	}
	cmd := exec.Command(e.python, "-u", e.script)
	cmd.Dir = filepath.Dir(filepath.Dir(e.script))
	cmd.Stderr = logFile
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, nil, err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, nil, err
	}
	if err := cmd.Start(); err != nil {
		return nil, nil, fmt.Errorf("ses motoru başlatılamadı: %w", err)
	}
	e.cmd, e.stdin, e.stdout = cmd, stdin, bufio.NewReader(stdout)
	return e.stdin, e.stdout, nil
}

// stop kills the process. It is also how a running job gets cancelled.
func (e *engine) stop() {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.cmd == nil {
		return
	}
	e.cmd.Process.Kill()
	e.cmd.Wait()
	e.cmd, e.stdin, e.stdout = nil, nil, nil
}

func (e *engine) request(command string, args any, result any, onProgress progressFunc) error {
	e.call.Lock()
	defer e.call.Unlock()

	stdin, stdout, err := e.start()
	if err != nil {
		return err
	}
	e.nextID++
	line, err := json.Marshal(map[string]any{"id": e.nextID, "cmd": command, "args": args})
	if err != nil {
		return err
	}
	if _, err := stdin.Write(append(line, '\n')); err != nil {
		e.stop()
		return fmt.Errorf("ses motoruna ulaşılamadı: %w", err)
	}

	for {
		reply, err := stdout.ReadBytes('\n')
		if err != nil {
			e.stop()
			return fmt.Errorf("ses motoru durdu. Ayrıntılar: %s", e.logTo)
		}
		var message struct {
			ID       int             `json:"id"`
			Result   json.RawMessage `json:"result"`
			Error    string          `json:"error"`
			Progress *struct {
				Stage string  `json:"stage"`
				Pct   float64 `json:"pct"`
			} `json:"progress"`
		}
		if json.Unmarshal(reply, &message) != nil || message.ID != e.nextID {
			continue
		}
		switch {
		case message.Progress != nil:
			if onProgress != nil {
				onProgress(message.Progress.Stage, message.Progress.Pct)
			}
		case message.Error != "":
			return errors.New(message.Error)
		default:
			if result == nil {
				return nil
			}
			return json.Unmarshal(message.Result, result)
		}
	}
}
