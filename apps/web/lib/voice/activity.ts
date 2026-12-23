/**
 * Is someone talking? Decided from loudness alone, so it is only used where a
 * mistake is cheap: noticing that the user talks over an answer, and noticing
 * that they have stopped. What was said is up to speech-to-text.
 *
 * The threshold follows the background: a fan or a street raises the noise
 * floor, and speech has to stand out from that.
 */

export type ActivityOptions = {
  /** Quietest level that can count as speech (RMS, 0 to 1). */
  minLevel: number;
  /** How far above the noise floor speech has to be. */
  overNoise: number;
  /** Loud for this long means talking. Long enough to ignore a click or a cough. */
  startMs: number;
  /** Quiet for this long means finished. Long enough for a pause to think. */
  endMs: number;
};

export const DEFAULTS: ActivityOptions = {
  minLevel: 0.012,
  overNoise: 3,
  startMs: 200,
  endMs: 1200,
};

/** While an answer plays, some of it leaks back into the microphone. */
export const OVER_PLAYBACK: ActivityOptions = {
  ...DEFAULTS,
  minLevel: 0.035,
  overNoise: 4,
  startMs: 250,
};

export class ActivityDetector {
  private floor = 0.004;
  private loudMs = 0;
  private quietMs = 0;
  talking = false;

  /** Feed one frame. Returns "start" or "end" when the state changes. */
  update(
    level: number,
    frameMs: number,
    options: ActivityOptions = DEFAULTS,
  ): "start" | "end" | null {
    const loud = level > Math.max(options.minLevel, this.floor * options.overNoise);
    // Fall to a quieter background quickly, rise to a louder one slowly.
    if (level < this.floor) this.floor += (level - this.floor) * 0.3;
    else if (!this.talking) this.floor += (level - this.floor) * (loud ? 0.005 : 0.05);

    if (loud) {
      this.loudMs += frameMs;
      this.quietMs = 0;
    } else {
      this.quietMs += frameMs;
      // One quiet frame between two syllables shouldn't start the count again.
      if (this.quietMs > 100) this.loudMs = 0;
    }
    if (!this.talking && this.loudMs >= options.startMs) {
      this.talking = true;
      return "start";
    }
    if (this.talking && this.quietMs >= options.endMs) {
      this.talking = false;
      this.loudMs = 0;
      return "end";
    }
    return null;
  }

  reset() {
    this.loudMs = this.quietMs = 0;
    this.talking = false;
  }
}
