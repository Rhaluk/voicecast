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

  // Solo sound: each of the character's lines decoded into memory and started
  // by the Web Audio clock at the picture's time. Nothing has to seek or catch
  // up; the picture is the only clock.
  private audio: AudioContext | null = null;
  private soloLines: { id: string; start: number; end: number }[] = [];
  private buffers = new Map<string, Promise<AudioBuffer | null>>();
  private ready = new Map<string, AudioBuffer>();
  private voices = new Map<string, AudioBufferSourceNode>();
  private jumping = false;
  private jumpToken = 0;

  private cancelJump() {
    this.jumpToken++;
    this.jumping = false;
  }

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
      if (!this.solo) this.syncSide(true);
      clearInterval(this.timer);
      this.timer = setInterval(this.tick, 30);
    };
    video.onpause = () => {
      if (this.following) return;
      this.playing = false;
      this.side.pause();
      this.silence();
      clearInterval(this.timer);
      this.time = video.currentTime;
    };
    // The solo sound starts only once frames really move, and stops whenever
    // they do not.
    video.onplaying = () => this.voice();
    video.onwaiting = video.onseeking = () => this.silence();
    video.onseeked = () => {
      if (this.following) return;
      this.time = video.currentTime;
      if (this.solo) this.voice();
      else this.syncSide(true);
    };
  }

  detach() {
    this.video?.pause();
    this.side.pause();
    this.clip.pause();
    clearInterval(this.timer);
    this.following = false;
    this.endSolo();
    this.video = null;
    this.solo = "";
    this.monitor = "original";
    this.side.removeAttribute("src");
    this.clipUrl = "";
  }

  private tick = () => {
    if (!this.video) return;
    this.time = this.video.currentTime;
    if (this.solo) return this.soloTick();
    if (this.stopAt !== null && this.time >= this.stopAt) {
      this.stopAt = null;
      this.video.pause();
      return;
    }
    this.syncSide(false);
  };

  private soloTick() {
    const video = this.video!;
    const now = video.currentTime;
    this.prefetch(now);
    if (video.seeking || this.jumping) return;
    // Jump over everyone else's lines.
    const next = this.segments.find((s) => now < s.end);
    if (!next) {
      video.pause();
      this.endSolo();
      return;
    }
    if (now < next.start - 0.05) {
      this.jump(next.start);
      return;
    }
    // Lines decoded after the sound started join in now.
    if (!video.paused && video.readyState >= 3) this.voice();
  }

  /**
   * Moves the picture to `time` and plays on only once it stands there and the
   * sound for it is decoded. A seek while playing lets frames resume at an
   * unknown moment; a fresh play() always announces itself with "playing",
   * which is when the sound starts.
   */
  private async jump(time: number) {
    const video = this.video;
    if (!video) return;
    const token = ++this.jumpToken;
    this.jumping = true;
    this.silence();
    video.pause();
    const due = this.soloLines.filter((l) => l.end > time).slice(0, 2);
    const sound = Promise.all(due.map((l) => this.fetchLine(l.id)));
    const seeked =
      Math.abs(video.currentTime - time) < 0.01
        ? Promise.resolve()
        : new Promise((done) => video.addEventListener("seeked", done, { once: true }));
    video.currentTime = time;
    await Promise.race([Promise.all([sound, seeked]), new Promise((done) => setTimeout(done, 2500))]);
    if (token !== this.jumpToken || !this.solo || this.video !== video) return;
    this.jumping = false;
    video.play().catch((e) => notify(errorText(e), true));
  }

  /** Decodes one line of the solo character, once. */
  private fetchLine(id: string): Promise<AudioBuffer | null> {
    let job = this.buffers.get(id);
    if (job) return job;
    const project = app.project!;
    const ctx = this.audio!;
    const ready = this.ready; // a later playSolo starts a new map
    job = Service.LineClip(project.id, id)
      .then((file) => fetch(media(file)))
      .then((r) => r.arrayBuffer())
      .then((data) => ctx.decodeAudioData(data))
      .then((buffer) => {
        ready.set(id, buffer);
        return buffer;
      })
      .catch((error) => {
        console.warn("line clip", id, error);
        return null;
      });
    this.buffers.set(id, job);
    return job;
  }

  /** Keeps the next few lines decoded ahead of the picture. */
  private prefetch(now: number) {
    let ahead = 0;
    for (const line of this.soloLines) {
      if (line.end <= now) continue;
      this.fetchLine(line.id);
      if (++ahead >= 4) break;
    }
  }

  /**
   * Starts every decoded line that is due within the next seconds, timed
   * against the picture as it stands now. Lines already sounding are left alone.
   */
  private voice() {
    const video = this.video;
    const ctx = this.audio;
    if (!this.solo || !video || !ctx || video.paused || video.seeking) return;
    if (ctx.state === "suspended") ctx.resume();
    const now = video.currentTime;
    const clock = ctx.currentTime;
    for (const line of this.soloLines) {
      if (line.end <= now) continue;
      if (line.start > now + 4) break;
      if (this.voices.has(line.id)) continue;
      const buffer = this.ready.get(line.id);
      if (!buffer) continue;
      const offset = Math.max(0, now - line.start);
      if (offset >= buffer.duration) continue;
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(ctx.destination);
      source.onended = () => {
        if (this.voices.get(line.id) === source) this.voices.delete(line.id);
      };
      source.start(clock + Math.max(0, line.start - now), offset);
      this.voices.set(line.id, source);
    }
  }

  /** Stops all solo sound; voice() restarts it from the picture's time. */
  private silence() {
    for (const source of this.voices.values()) {
      source.onended = null;
      try {
        source.stop();
      } catch {}
    }
    this.voices.clear();
  }

  /**
   * Plays the film from this moment with only one character's lines audible.
   * Call it directly from a click: nothing may be awaited before play().
   */
  playSolo(characterId: string) {
    const video = this.video;
    if (!video || !app.project) return;
    this.segments = [];
    this.soloLines = [];
    for (const line of [...app.project.lines].sort((a, b) => a.start - b.start)) {
      if (line.characterId !== characterId) continue;
      this.soloLines.push({ id: line.id, start: line.start, end: line.end });
      const last = this.segments.at(-1);
      // Close neighbours play as one stretch, without a stutter between them.
      if (last && line.start - last.end < 0.4) last.end = Math.max(last.end, line.end);
      else this.segments.push({ start: line.start, end: line.end });
    }
    if (!this.segments.length) return;

    this.clip.pause();
    this.side.pause();
    this.silence();
    // Created inside the click, so the browser lets it sound.
    this.audio ??= new AudioContext();
    this.audio.resume();
    // Lines may have been retimed since: decode afresh.
    this.buffers = new Map();
    this.ready = new Map();
    this.stopAt = null;
    this.solo = characterId;
    video.muted = true;

    const next = this.segments.find((s) => video.currentTime < s.end - 0.1) ?? this.segments[0];
    const start = Math.max(next.start, video.currentTime < next.end ? video.currentTime : 0);
    // Granted now, inside the click; jump() plays again after an await.
    video.play().catch(() => {});
    this.jump(start);
  }

  /** Returns to what was audible before. */
  endSolo() {
    if (!this.solo) return;
    this.solo = "";
    this.cancelJump();
    this.silence();
    if (this.video) this.video.muted = this.monitor !== "original";
  }

  private syncSide(force: boolean) {
    const video = this.video;
    if (!video || this.monitor === "original" || this.solo) return;
    const side = this.side;
    if (force) {
      side.playbackRate = 1;
      side.currentTime = video.currentTime;
    } else if (!video.seeking && !side.seeking && side.readyState >= 3) {
      // Seeking a file takes longer than a tick, and the picture runs on in the
      // meantime: correcting every small drift with a seek kept the sound
      // seeking, and silent, for good. Small drifts are caught up with speed.
      const drift = side.currentTime - video.currentTime;
      if (Math.abs(drift) > 0.5) {
        side.playbackRate = 1;
        side.currentTime = video.currentTime;
      } else if (Math.abs(drift) > 0.04) {
        side.playbackRate = drift > 0 ? 0.95 : 1.05;
      } else {
        side.playbackRate = 1;
      }
    }
    if (!video.paused && side.paused) side.play().catch(() => {});
  }

  async setMonitor(mode: Monitor) {
    if (!this.video || !app.project) return;
    this.endSolo();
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
    this.cancelJump();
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
    this.cancelJump();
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
