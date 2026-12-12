package studio

import (
	"cmp"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"github.com/wailsapp/wails/v3/pkg/application"
)

// clockStamp writes seconds as mm:ss.cc, with hours only when there are some.
func clockStamp(seconds float64) string {
	cs := int(math.Round(seconds * 100))
	if cs < 0 {
		cs = 0
	}
	if h := cs / 360000; h > 0 {
		return fmt.Sprintf("%d:%02d:%02d.%02d", h, cs/6000%60, cs/100%60, cs%100)
	}
	return fmt.Sprintf("%02d:%02d.%02d", cs/6000, cs/100%60, cs%100)
}

// transcriptText is the script as plain text with the time of every line, as
// it stands now: edited text, moved ranges, changed characters and lines added
// by hand are all in it. characterIDs selects characters; empty means all.
// The character name is written on each line unless only one is selected.
func transcriptText(p *Project, characterIDs []string) string {
	lines := slices.Clone(p.Lines)
	slices.SortStableFunc(lines, func(a, b Line) int { return cmp.Or(cmp.Compare(a.Start, b.Start), cmp.Compare(a.End, b.End)) })

	everyone := len(characterIDs) == 0 || !slices.ContainsFunc(p.Characters, func(c Character) bool { return !slices.Contains(characterIDs, c.ID) })

	var chosen []Line
	for _, l := range lines {
		if everyone || slices.Contains(characterIDs, l.CharacterID) {
			chosen = append(chosen, l)
		}
	}

	var names []string
	for _, c := range p.Characters {
		if !everyone && slices.Contains(characterIDs, c.ID) {
			names = append(names, c.Name)
		}
	}

	var out strings.Builder
	out.WriteString(p.Name + "\n")
	if !everyone {
		out.WriteString(strings.Join(names, ", ") + "\n")
	}
	out.WriteString("\n")
	for _, l := range chosen {
		text := strings.Join(strings.Fields(l.Text), " ") // one line per entry
		if text == "" {
			text = "(metin yok)"
		}
		fmt.Fprintf(&out, "[%s - %s] ", clockStamp(l.Start), clockStamp(l.End))
		if len(names) != 1 {
			name := l.CharacterID
			if c := p.character(l.CharacterID); c != nil {
				name = c.Name
			}
			out.WriteString(name + ": ")
		}
		out.WriteString(text + "\n")
	}
	return out.String()
}

// ExportTranscript writes the text of the chosen characters (all when the list
// is empty). Together, it asks for one file; separate, it asks for a folder and
// writes one file for each character. It returns what it wrote, or an empty
// string when the dialog is cancelled.
func (s *Service) ExportTranscript(id string, characterIDs []string, separate bool) (string, error) {
	p, err := s.store.load(id)
	if err != nil {
		return "", err
	}
	for _, cid := range characterIDs {
		if p.character(cid) == nil {
			return "", fmt.Errorf("karakter bulunamadı: %s", cid)
		}
	}
	if separate {
		parent, err := application.Get().Dialog.OpenFile().
			SetTitle("Metinlerin kaydedileceği klasör").
			CanChooseDirectories(true).CanChooseFiles(false).CanCreateDirectories(true).
			PromptForSingleSelection()
		if err != nil || parent == "" {
			return "", err
		}
		folder := filepath.Join(parent, unsafeName.Replace(p.Name)+" metinler")
		return folder, writeTranscripts(p, characterIDs, folder)
	}

	name := p.Name + " metin.txt"
	if len(characterIDs) == 1 {
		name = p.Name + " " + p.character(characterIDs[0]).Name + ".txt"
	}
	out, err := application.Get().Dialog.SaveFile().SetFilename(unsafeName.Replace(name)).PromptForSingleSelection()
	if err != nil || out == "" {
		return "", err
	}
	return out, os.WriteFile(out, []byte(transcriptText(p, characterIDs)), 0o644)
}

// writeTranscripts writes one file for each chosen character (all when the
// list is empty) into folder.
func writeTranscripts(p *Project, characterIDs []string, folder string) error {
	if err := os.MkdirAll(folder, 0o755); err != nil {
		return err
	}
	for _, c := range p.Characters {
		if len(characterIDs) > 0 && !slices.Contains(characterIDs, c.ID) {
			continue
		}
		name := fmt.Sprintf("%s_%s.txt", c.ID, unsafeName.Replace(c.Name))
		if err := os.WriteFile(filepath.Join(folder, name), []byte(transcriptText(p, []string{c.ID})), 0o644); err != nil {
			return err
		}
	}
	return nil
}
