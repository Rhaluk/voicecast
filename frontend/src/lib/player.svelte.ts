import { Service, app, errorText, media, notify } from "./app.svelte";

export type Monitor = "original" | "background" | "dub";

/**
 * The picture is the clock. In "background" and "dub" modes it is muted and a
 * second audio element follows it.
 */
class Player {
  time = $state(0);
  playing = $state(false);
  monitor = $state<Monitor>("original");
  keepOriginal = $state(true);
  // The single file player: takes, character samples, original lines.
  clipUrl = $state("");
  clipTime = $state(0);
  clipPlaying = $state(false);

  video: HTMLMediaElement | null = null;
  private side = new Audio();
  private frame = 0;
  private stopAt: number | null = null;
  private clip = new Audio();

  constructor() {
    this.clip.onplay = () => {
      this.clipPlaying = true;
      this.clipTick();
    };
    this.clip.onpause = this.clip.onended = () => {
      this.clipPlaying = false;
      this.clipTime = this.clip.currentTime;
    };
  }

  private clipTick = () => {
    this.clipTime = this.clip.currentTime;
    if (!this.clip.paused) requestAnimationFrame(this.clipTick);
  };

  attach(video: HTMLMediaElement) {
    this.video = video;
    this.time = 0;
    video.onplay = () => {
      this.clip.pause();
      this.playing = true;
      this.syncSide(true);
      this.tick();
    };
    video.onpause = () => {
      this.playing = false;
      this.side.pause();
      cancelAnimationFrame(this.frame);
      this.time = video.currentTime;
    };
    video.onseeked = () => {
      this.time = video.currentTime;
      this.syncSide(true);
    };
  }

  detach() {
    this.video?.pause();
    this.side.pause();
    this.clip.pause();
    cancelAnimationFrame(this.frame);
    this.video = null;
    this.monitor = "original";
    this.side.removeAttribute("src");
    this.clipUrl = "";
  }

  private tick = () => {
    if (!this.video) return;
    this.time = this.video.currentTime;
    if (this.stopAt !== null && this.time >= this.stopAt) {
      this.stopAt = null;
      this.video.pause();
      return;
    }
    this.syncSide(false);
    this.frame = requestAnimationFrame(this.tick);
  };

  private syncSide(force: boolean) {
    const video = this.video;
    if (!video || this.monitor === "original") return;
    if (force || Math.abs(this.side.currentTime - video.currentTime) > 0.12) {
      this.side.currentTime = video.currentTime;
    }
    if (!video.paused && this.side.paused) this.side.play().catch(() => {});
  }

  async setMonitor(mode: Monitor) {
    if (!this.video || !app.project) return;
    this.side.pause();
    try {
      if (mode === "background") {
        this.side.src = media("background.wav");
      } else if (mode === "dub") {
        const file = await Service.Preview(app.project.id, this.keepOriginal);
        this.side.src = media(file, Date.now());
      }
    } catch (error) {
      notify(errorText(error), true);
      return;
    }
    this.monitor = mode;
    this.video.muted = mode !== "original";
    this.syncSide(true);
  }

  /** Rebuilds the dub preview after takes changed. */
  refresh() {
    if (this.monitor === "dub") this.setMonitor("dub");
  }

  /**
   * Call inside a click or key press, before any await. In Low Power Mode WebKit
   * starts video only from a user action; this lets it start later as well.
   */
  unlock() {
    if (this.video?.paused) {
      this.video.play().catch(() => {});
      this.video.pause();
    }
  }

  toggle() {
    if (!this.video) return;
    this.clip.pause();
    this.stopAt = null;
    if (this.video.paused) this.video.play().catch((e) => notify(errorText(e), true));
    else this.video.pause();
  }

  seek(time: number) {
    if (this.video) {
      this.video.currentTime = Math.max(0, time);
      this.time = this.video.currentTime;
    }
  }

  async playRange(start: number, end: number | null) {
    if (!this.video) return;
    this.clip.pause();
    this.seek(start);
    this.stopAt = end;
    await this.video.play();
  }

  pause() {
    this.stopAt = null;
    this.video?.pause();
  }

  private load(url: string) {
    if (this.clipUrl === url) return;
    this.clip.src = url;
    this.clipUrl = url;
    this.clipTime = 0;
  }

  /** Plays a single file from the start. */
  playClip(url: string) {
    this.pause();
    this.load(url);
    this.clip.currentTime = 0;
    this.clip.play().catch((e) => notify(errorText(e), true));
  }

  toggleClip(url: string) {
    if (this.clipUrl === url && !this.clip.paused) return this.clip.pause();
    this.pause();
    this.load(url);
    this.clip.play().catch((e) => notify(errorText(e), true));
  }

  seekClip(url: string, time: number) {
    this.load(url);
    this.clip.currentTime = time;
    this.clipTime = time;
  }

  stopClip() {
    this.clip.pause();
  }

  /** Silences the picture and its companion track, for recording in silence. */
  mute(silent: boolean) {
    this.side.muted = silent;
    if (this.video) this.video.muted = silent || this.monitor !== "original";
  }
}

export const player = new Player();
