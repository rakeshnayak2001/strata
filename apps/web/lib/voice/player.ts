/**
 * Plays PCM as it arrives, without gaps, and stops at once.
 *
 * Every chunk is scheduled to begin exactly when the previous one ends. The
 * server sends faster than real time, so audio waits here, and interrupting is
 * instant because it only has to silence what is scheduled locally.
 */

const LEAD_S = 0.06; // a little slack for the first chunk

export class SpeechPlayer {
  private playing = new Set<AudioBufferSourceNode>();
  private timers = new Set<ReturnType<typeof setTimeout>>();
  private next = 0;
  private spare: Uint8Array | null = null;
  private index = -1;
  private finished = false;

  constructor(
    private readonly context: AudioContext,
    private readonly on: {
      /** A sentence has started to be heard. */
      sentence: (index: number) => void;
      /** Everything has been heard. */
      drained: () => void;
    },
  ) {}

  push(pcm: ArrayBuffer, sampleRate: number, index: number) {
    // A chunk may end half way through a sample.
    let bytes = new Uint8Array(pcm);
    if (this.spare) {
      const joined = new Uint8Array(this.spare.length + bytes.length);
      joined.set(this.spare);
      joined.set(bytes, this.spare.length);
      bytes = joined;
      this.spare = null;
    }
    if (bytes.length % 2) {
      this.spare = bytes.slice(-1);
      bytes = bytes.slice(0, -1);
    }
    if (!bytes.length) return;

    const samples = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const buffer = this.context.createBuffer(1, bytes.length / 2, sampleRate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < channel.length; i++) channel[i] = samples.getInt16(i * 2, true) / 32768;

    const at = Math.max(this.next, this.context.currentTime + LEAD_S);
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.context.destination);
    source.onended = () => {
      this.playing.delete(source);
      this.checkDrained();
    };
    source.start(at);
    this.playing.add(source);
    this.next = at + buffer.duration;

    if (index !== this.index) {
      this.index = index;
      const timer = setTimeout(
        () => {
          this.timers.delete(timer);
          this.on.sentence(index);
        },
        Math.max(0, (at - this.context.currentTime) * 1000),
      );
      this.timers.add(timer);
    }
  }

  /** No more audio will come for this answer. */
  end() {
    this.finished = true;
    this.checkDrained();
  }

  private checkDrained() {
    if (!this.finished || this.playing.size) return;
    this.finished = false;
    this.index = -1;
    this.on.drained();
  }

  stop() {
    for (const source of this.playing) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.timers.forEach(clearTimeout);
    this.playing.clear();
    this.timers.clear();
    this.next = 0;
    this.spare = null;
    this.index = -1;
    this.finished = false;
  }
}
