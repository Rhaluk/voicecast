package studio

import (
	"slices"
	"testing"
)

func TestValidateYouTubeID(t *testing.T) {
	for _, good := range []string{"dQw4w9WgXcQ", "abc_123-XYZ"} {
		if err := validateYouTubeID(good); err != nil {
			t.Fatalf("expected valid ID %q, got %v", good, err)
		}
	}
	for _, bad := range []string{"", "short", "waytoolongvideoid", "https://evil.com", "../etc/pass", "--exec=calc"} {
		if err := validateYouTubeID(bad); err == nil {
			t.Fatalf("expected error for invalid ID %q", bad)
		}
	}
}

func TestValidateYouTubeRange(t *testing.T) {
	from, to, err := validateYouTubeRange(-2, 5.5)
	if err != nil || from != 0 || to != 5.5 {
		t.Fatalf("unexpected result: %v %v %v", from, to, err)
	}
	if _, _, err := validateYouTubeRange(10, 10.2); err == nil {
		t.Fatal("expected error for range shorter than 0.5s")
	}
	if _, _, err := validateYouTubeRange(10, 5); err == nil {
		t.Fatal("expected error for inverted range")
	}
}

func TestBuildYtDlpArgs(t *testing.T) {
	args := buildYtDlpArgs("dQw4w9WgXcQ", 12.5, 28.0, false, "clip.mp4", "/usr/bin/ffmpeg")
	if !slices.Contains(args, "*12.50-28.00") {
		t.Fatalf("missing section arg: %v", args)
	}
	if !slices.Contains(args, "--force-keyframes-at-cuts") {
		t.Fatalf("missing force-keyframes-at-cuts: %v", args)
	}
	if args[len(args)-2] != "--" || args[len(args)-1] != "https://www.youtube.com/watch?v=dQw4w9WgXcQ" {
		t.Fatalf("expected -- before URL: %v", args)
	}

	audioArgs := buildYtDlpArgs("dQw4w9WgXcQ", 1, 5, true, "clip.wav", "")
	if !slices.Contains(audioArgs, "-x") || !slices.Contains(audioArgs, "wav") {
		t.Fatalf("expected audio extraction args: %v", audioArgs)
	}
}
