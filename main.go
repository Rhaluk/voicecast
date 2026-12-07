// VoiceCast is a desktop studio for dubbing artists.
package main

import (
	"embed"
	"log"

	"github.com/wailsapp/wails/v3/pkg/application"
	"github.com/wailsapp/wails/v3/pkg/events"

	"voicecast/internal/studio"
)

//go:embed all:frontend/dist
var assets embed.FS

func init() {
	application.RegisterEvent[studio.Progress]("progress")
	application.RegisterEvent[string]("file-dropped")
}

func main() {
	app := application.New(application.Options{
		Name:        "VoiceCast",
		Description: "Dublaj stüdyosu",
		Services: []application.Service{
			application.NewService(&studio.Service{}),
		},
		Assets: application.AssetOptions{
			Handler: application.AssetFileServerFS(assets),
		},
		Mac: application.MacOptions{
			ApplicationShouldTerminateAfterLastWindowClosed: true,
		},
	})

	window := app.Window.NewWithOptions(application.WebviewWindowOptions{
		Title:     "VoiceCast",
		Width:     1380,
		Height:    880,
		MinWidth:  1080,
		MinHeight: 700,
		Mac: application.MacWindow{
			InvisibleTitleBarHeight: 52,
			TitleBar:                application.MacTitleBarHiddenInset,
			// Recording starts playback after the microphone opens, which
			// WebKit no longer counts as a click.
			WebviewPreferences: application.MacWebviewPreferences{
				EnableAutoplayWithoutUserAction: application.Enabled,
			},
		},
		Permissions: map[application.PermissionType]application.Permission{
			application.PermissionMicrophone: application.PermissionAllow,
		},
		EnableFileDrop:   true,
		BackgroundColour: application.NewRGB(27, 30, 43),
		URL:              "/",
	})

	window.OnWindowEvent(events.Common.WindowFilesDropped, func(event *application.WindowEvent) {
		if files := event.Context().DroppedFiles(); len(files) > 0 {
			app.Event.Emit("file-dropped", files[0])
		}
	})

	if err := app.Run(); err != nil {
		log.Fatal(err)
	}
}
