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
  /** The character whose voice is heard alone, in step with the picture. */
  solo = $state("");

  private segments: { start: number; end: number }[] = [];
  private monitorSrc = ""; // what the companion track plays outside solo

  video: HTMLMediaElement | null = null;
  private side = new Audio();
  // A timer, not animation frames: those stop when the window is not painting,
  // and the sound would then lose the picture.
  private timer: ReturnType<typeof setInterval> | undefined;
  private stopAt: number | null = null;
  private clip = new Audio();
  /** Film time where the loaded clip begins, when it belongs to a moment of the film. */
  private clipAt: number | null = null;
  /** The picture is silently following the clip. */
  private following = false;

  constructor() {
    this.clip.onplay = () => {
      this.clipPlaying = true;
      this.follow();
      this.clipTick();
    };
    this.clip.onpause = this.clip.onended = () => {
      this.clipPlaying = false;
      this.clipTime = this.clip.currentTime;
      this.unfollow();
    };
    this.clip.onseeked = () => {
      if (this.following) this.syncPicture(true);
    };
  }

  private clipTick = () => {
    this.clipTime = this.clip.currentTime;
    if (this.following) this.syncPicture(false);
    if (!this.clip.paused) requestAnimationFrame(this.clipTick);
  };

  /** Starts the muted picture at the clip's moment of the film. */
  private follow() {
    const video = this.video;
    if (!video || this.clipAt === null) return;
    this.endSolo();
    this.stopAt = null;
    this.side.pause();
    this.following = true;
    video.muted = true;
    this.syncPicture(true);
    video.play().catch(() => {});
  }

  private unfollow() {
    if (!this.following) return;
    this.following = false;
    const video = this.video;
    if (!video) return;
    video.pause();
    video.muted = this.monitor !== "original";
    this.time = video.currentTime;
  }

  private syncPicture(force: boolean) {
    const video = this.video;
    if (!video || this.clipAt === null) return;
    const want = Math.max(0, this.clipAt + this.clip.currentTime);
    if (force || (!video.seeking && Math.abs(video.currentTime - want) > 0.15)) video.currentTime = want;
    this.time = video.currentTime;
  }

  attach(video: HTMLMediaElement) {
    this.video = video;
    this.time = 0;
    video.onplay = () => {
      if (this.following) return; // the clip is the clock
      this.clip.pause();
      this.playing = true;
      this.syncSide(true);
      clearInterval(this.timer);
      this.timer = setInterval(this.tick, 30);
    };
    video.onpause = () => {
      if (this.following) return;
      this.playing = false;
      this.side.pause();
      clearInterval(this.timer);
      this.time = video.currentTime;
    };
    video.onseeked = () => {
      if (this.following) return;
      this.time = video.currentTime;
      this.syncSide(true);
    };
  }

  detach() {
    this.video?.pause();
    this.side.pause();
    this.clip.pause();
    clearInterval(this.timer);
    this.following = false;
    this.video = null;
    this.solo = "";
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
    if (this.solo && !this.followSolo()) return;
    this.syncSide(false);
  };

  /** Jumps over everyone else's lines. Returns false after the last one. */
  private followSolo(): boolean {
    const video = this.video!;
    if (video.seeking) return true;
    const next = this.segments.find((s) => video.currentTime < s.end);
    if (!next) {
      video.pause();
      this.endSolo();
      return false;
    }
    if (video.currentTime < next.start - 0.05) {
      this.side.pause();
      video.currentTime = next.start;
    }
    return true;
  }

  /**
   * Plays the film from this moment with only one character's lines audible.
   * Call it directly from a click: nothing may be awaited before play().
   */
  playSolo(characterId: string) {
    const video = this.video;
    if (!video || !app.project) return;
    this.segments = [];
    for (const line of app.project.lines) {
      if (line.characterId !== characterId) continue;
      const last = this.segments.at(-1);
      // Close neighbours play as one stretch, without a stutter between them.
      if (last && line.start - last.end < 0.4) last.end = Math.max(last.end, line.end);
      else this.segments.push({ start: line.start, end: line.end });
    }
    if (!this.segments.length) return;

    this.clip.pause();
    this.side.pause();
    const track = app.project.characters.find((c) => c.id === characterId)?.track;
    this.side.src = media(track || "vocals.wav", Date.now());
    this.stopAt = null;
    this.solo = characterId;
    video.muted = true;

    const next = this.segments.find((s) => video.currentTime < s.end - 0.1) ?? this.segments[0];
    video.currentTime = Math.max(next.start, video.currentTime < next.end ? video.currentTime : 0);
    video.play().catch((e) => notify(errorText(e), true));
  }

  /** Returns to what was audible before. */
  endSolo() {
    if (!this.solo) return;
    this.solo = "";
    this.side.pause();
    if (this.monitorSrc) this.side.src = this.monitorSrc;
    if (this.video) this.video.muted = this.monitor !== "original";
  }

  private syncSide(force: boolean) {
    const video = this.video;
    if (!video || (this.monitor === "original" && !this.solo)) return;
    if (video.seeking && !force) return;
    if (force || Math.abs(this.side.currentTime - video.currentTime) > 0.12) {
      this.side.currentTime = video.currentTime;
    }
    if (!video.paused && this.side.paused) this.side.play().catch(() => {});
  }

  async setMonitor(mode: Monitor) {
    if (!this.video || !app.project) return;
    this.solo = "";
    this.side.pause();
    try {
      if (mode === "background") {
        this.side.src = this.monitorSrc = media("background.wav");
      } else if (mode === "dub") {
        const file = await Service.Preview(app.project.id, this.keepOriginal);
        this.side.src = this.monitorSrc = media(file, Date.now());
      } else {
        this.monitorSrc = "";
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
    this.endSolo();
    this.clip.pause();
    this.seek(start);
    this.stopAt = end;
    await this.video.play();
  }

  pause() {
    this.stopAt = null;
    this.video?.pause();
  }

  private load(url: string, at: number | null) {
    this.clipAt = at;
    if (this.clipUrl === url) return;
    this.clip.src = url;
    this.clipUrl = url;
    this.clipTime = 0;
  }

  /**
   * Plays a single file from the start. With `at`, the picture plays along
   * silently from that film time.
   */
  playClip(url: string, at: number | null = null) {
    this.pause();
    this.load(url, at);
    this.clip.currentTime = 0;
    this.clip.play().catch((e) => notify(errorText(e), true));
  }

  toggleClip(url: string, at: number | null = null) {
    if (this.clipUrl === url && !this.clip.paused) return this.clip.pause();
    this.pause();
    this.load(url, at);
    this.clip.play().catch((e) => notify(errorText(e), true));
  }

  seekClip(url: string, time: number, at: number | null = null) {
    this.load(url, at);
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
