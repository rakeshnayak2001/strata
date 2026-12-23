/** The microphone as a stream of 16 kHz PCM frames. */

export const FRAME_MS = 50;

export type Frame = { pcm: ArrayBuffer; level: number };

/** Why voice can't work in this browser, or null if it can. */
export function unsupportedReason(): string | null {
  if (typeof window === "undefined") return null;
  if (!window.isSecureContext) return "The microphone needs a secure (https) page.";
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === "undefined")
    return "This browser can't record audio.";
  return null;
}

export function microphoneError(error: unknown): string {
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError")
    return "Microphone access is blocked. Allow it in your browser's site settings, or type your question.";
  if (name === "NotFoundError") return "No microphone found. You can type your question instead.";
  if (name === "NotReadableError")
    return "Another app is using the microphone. Close it, or type your question.";
  return "The microphone couldn't be started. You can type your question instead.";
}

export class Microphone {
  private stream: MediaStream | null = null;
  private nodes: AudioNode[] = [];

  constructor(
    private readonly context: AudioContext,
    private readonly onFrame: (frame: Frame) => void,
    private readonly onEnded: () => void,
  ) {}

  get open() {
    return this.stream !== null;
  }

  async start() {
    if (this.stream) return;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        // Echo cancellation is what makes talking over the answer possible.
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    try {
      await this.context.audioWorklet.addModule("/voice-worklet.js");
    } catch (error) {
      stream.getTracks().forEach((t) => t.stop());
      throw error;
    }
    const source = this.context.createMediaStreamSource(stream);
    const capture = new AudioWorkletNode(this.context, "strata-capture", { numberOfOutputs: 0 });
    capture.port.onmessage = (e: MessageEvent<Frame>) => this.onFrame(e.data);
    source.connect(capture);
    // Unplugged, or permission taken back while recording.
    stream.getAudioTracks()[0].addEventListener("ended", () => {
      this.stop();
      this.onEnded();
    });
    this.stream = stream;
    this.nodes = [source, capture];
  }

  /** Release the device, so the browser's recording indicator goes off. */
  stop() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.nodes.forEach((n) => {
      if (n instanceof AudioWorkletNode) n.port.onmessage = null;
      n.disconnect();
    });
    this.stream = null;
    this.nodes = [];
  }
}
