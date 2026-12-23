/**
 * Microphone capture on the audio thread: resample to 16 kHz mono, convert to
 * 16-bit PCM and post 50 ms frames with their loudness.
 *
 * The context runs at the hardware's own rate because Firefox refuses to
 * connect a microphone to a context at a different one, so the resampling
 * happens here. Each output sample averages the input samples it covers, which
 * is also a cheap low-pass filter.
 */
const TARGET_RATE = 16000;
const FRAME = 800; // 50 ms

class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE;
    this.frame = new Int16Array(FRAME);
    this.filled = 0;
    this.energy = 0;
    this.sum = 0; // weighted sum of input samples for the current output sample
    this.weight = 0;
  }

  emit(value) {
    const v = Math.max(-1, Math.min(1, value));
    this.frame[this.filled++] = v * 32767;
    this.energy += v * v;
    if (this.filled === FRAME) {
      const pcm = this.frame.buffer;
      this.port.postMessage({ pcm, level: Math.sqrt(this.energy / FRAME) }, [pcm]);
      this.frame = new Int16Array(FRAME);
      this.filled = 0;
      this.energy = 0;
    }
  }

  process(inputs) {
    const channels = inputs[0];
    if (!channels.length) return true;
    const input = channels[0];
    for (let i = 0; i < input.length; i++) {
      let left = 1; // the part of this input sample not yet used
      while (this.weight + left >= this.ratio) {
        const take = this.ratio - this.weight;
        this.emit((this.sum + input[i] * take) / this.ratio);
        left -= take;
        this.sum = 0;
        this.weight = 0;
      }
      this.sum += input[i] * left;
      this.weight += left;
    }
    return true;
  }
}

registerProcessor("strata-capture", Capture);
