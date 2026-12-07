/** Microphone capture. The processing a call app would apply is switched off. */
export class Recorder {
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private frame = 0;

  /** Input devices. Their names are known only after the microphone was allowed. */
  static async devices(): Promise<MediaDeviceInfo[]> {
    const all = (await navigator.mediaDevices?.enumerateDevices()) ?? [];
    return all.filter((d) => d.kind === "audioinput" && d.deviceId && d.label);
  }

  async start(options: { deviceId: string; autoGain: boolean }, onLevel: (level: number) => void) {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Bu pencerede mikrofon kullanılamıyor.");
    }
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: options.autoGain,
        ...(options.deviceId ? { deviceId: { ideal: options.deviceId } } : {}),
      },
    });

    this.context = new AudioContext();
    // Not awaited: without a user action WebKit may never settle this, and the
    // meter is not worth holding up the recording for.
    this.context.resume().catch(() => {});
    const analyser = this.context.createAnalyser();
    analyser.fftSize = 1024;
    this.context.createMediaStreamSource(this.stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const meter = () => {
      analyser.getFloatTimeDomainData(samples);
      let peak = 0;
      for (const s of samples) peak = Math.max(peak, Math.abs(s));
      onLevel(peak);
      this.frame = requestAnimationFrame(meter);
    };
    meter();

    this.chunks = [];
    this.recorder = new MediaRecorder(this.stream);
    this.recorder.ondataavailable = (e) => this.chunks.push(e.data);
    this.recorder.start();
  }

  /** Stops and returns the recording as base64, the form Go reads as bytes. */
  async stop(): Promise<string> {
    const recorder = this.recorder;
    if (!recorder) return "";
    await new Promise<void>((resolve) => {
      recorder.onstop = () => resolve();
      recorder.stop();
    });
    const blob = new Blob(this.chunks, { type: recorder.mimeType });
    this.release();
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  }

  release() {
    cancelAnimationFrame(this.frame);
    this.stream?.getTracks().forEach((t) => t.stop());
    this.context?.close();
    this.stream = null;
    this.context = null;
    this.recorder = null;
  }
}
