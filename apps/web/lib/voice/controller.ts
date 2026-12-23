/**
 * One voice conversation in the browser: microphone, WebSocket and speaker.
 *
 *   idle ─ start() ─► listening ─ stop() ─► thinking ─► speaking ─► idle
 *            ▲                                  │           │
 *            └──── start(), or the user talks ──┴───────────┘
 *
 * Interrupting works in this order: silence the speaker, tell the server, then
 * record. The first step is local, so it doesn't wait for the network. Audio
 * that was already on its way belongs to a turn that is no longer current and
 * is dropped.
 */

import { API_URL, credentials } from "@/lib/api";
import type { AskEvent, RetrievalMode, SpokenAnswer } from "@/lib/types";
import { ActivityDetector, DEFAULTS, OVER_PLAYBACK } from "@/lib/voice/activity";
import { FRAME_MS, Microphone, microphoneError, type Frame } from "@/lib/voice/microphone";
import { SpeechPlayer } from "@/lib/voice/player";

export type VoicePhase = "idle" | "starting" | "listening" | "thinking" | "speaking";

export type VoiceEvent =
  | AskEvent
  | { type: "transcript"; text: string; final: boolean; needs_confirmation?: boolean }
  | { type: "no_speech"; message: string }
  | { type: "recording_limit"; seconds: number }
  | { type: "step"; step: "preparing_speech" }
  | ({ type: "spoken" } & SpokenAnswer)
  | { type: "interrupted"; conversation_id: string | null };

type ServerMessage =
  | { type: "ready" }
  | (VoiceEvent & { turn: string })
  | { type: "speech"; turn: string; index: number; sample_rate: number }
  | { type: "speech_end"; turn: string };

export type VoiceHandlers = {
  phase: (phase: VoicePhase) => void;
  /** A turn began. `question` is null until it has been transcribed. */
  turn: (id: string, question: string | null) => void;
  event: (turn: string, event: VoiceEvent) => void;
  /** The sentence being heard right now, or null once the answer is over. */
  sentence: (turn: string, index: number | null) => void;
  firstAudio: (turn: string, ms: number) => void;
  level: (level: number) => void;
  notice: (message: string) => void;
};

type TurnOptions = { conversationId: string | null; mode: RetrievalMode };

const PRE_ROLL_FRAMES = 10; // half a second, so the first syllable isn't lost

export class VoiceController {
  /** Listen for the user talking over the answer. */
  interruptBySpeaking = true;
  options: () => TurnOptions = () => ({ conversationId: null, mode: "hybrid_rerank" });

  private phase: VoicePhase = "idle";
  private turn: string | null = null;
  private socket: WebSocket | null = null;
  private greeted = false;
  private outbox: (string | ArrayBuffer)[] = [];
  private context: AudioContext | null = null;
  private microphone: Microphone | null = null;
  private player: SpeechPlayer | null = null;
  private detector = new ActivityDetector();
  private preRoll: ArrayBuffer[] = [];
  private speech: { turn: string; index: number; rate: number } | null = null;
  private stopWhenQuiet = false;
  /** start() was pressed over an answer, and the new recording hasn't begun yet. */
  private replacing = false;
  private askedAt: number | null = null;
  private disposed = false;

  constructor(
    private readonly collectionId: string,
    private readonly on: VoiceHandlers,
  ) {}

  get active() {
    return this.phase !== "idle";
  }

  /** Start recording. Call from a click or key press: browsers only allow sound after one. */
  async start() {
    this.replacing = this.phase === "thinking" || this.phase === "speaking";
    this.silence();
    this.setPhase("starting");
    const { context } = this.audio();
    void context.resume();
    try {
      await this.microphone!.start();
    } catch (error) {
      this.interruptServer();
      this.setPhase("idle");
      this.on.notice(microphoneError(error));
      return;
    }
    // Cancelled, or the page was left, while the permission prompt was open.
    if (this.disposed || this.phase !== "starting") return this.microphone?.stop();
    this.listen([], false);
  }

  /** Finished speaking. */
  stop() {
    if (this.phase === "starting") return this.cancel();
    if (this.phase !== "listening") return;
    this.askedAt = performance.now();
    this.sendJSON({ type: "stop" });
    this.setPhase("thinking");
  }

  /** Ask in text, hear the answer: used for corrected transcripts. */
  ask(question: string) {
    this.silence();
    void this.audio().context.resume();
    const turn = this.newTurn(question);
    this.askedAt = performance.now();
    this.sendJSON({ type: "ask", turn, question, ...this.turnOptions() });
    this.setPhase("thinking");
  }

  /** Stop everything: recording, answering and speaking. */
  cancel() {
    this.silence();
    this.markInterrupted();
    this.interruptServer();
    this.finish();
  }

  dispose() {
    this.disposed = true;
    this.player?.stop();
    this.microphone?.stop();
    if (this.socket) this.socket.onclose = null;
    this.socket?.close();
    void this.context?.close();
  }

  // --- turns -------------------------------------------------------------------

  private listen(preRoll: ArrayBuffer[], stopWhenQuiet: boolean) {
    const turn = this.newTurn(null);
    this.stopWhenQuiet = stopWhenQuiet;
    // The server treats a new turn as an interruption of the current one.
    this.sendJSON({ type: "listen", turn, ...this.turnOptions() });
    preRoll.forEach((pcm) => this.send(pcm));
    this.setPhase("listening");
  }

  private newTurn(question: string | null) {
    this.markInterrupted();
    this.turn = crypto.randomUUID();
    this.speech = null;
    this.on.turn(this.turn, question);
    return this.turn;
  }

  private turnOptions() {
    const { conversationId, mode } = this.options();
    return { conversation_id: conversationId, mode };
  }

  /**
   * Show the interruption at once. The server confirms with the same event, but
   * only if it was still working: it sends audio faster than it is heard, so it
   * has often finished while the answer is playing.
   */
  private markInterrupted() {
    if (this.turn && (this.phase === "thinking" || this.phase === "speaking" || this.replacing))
      this.on.event(this.turn, { type: "interrupted", conversation_id: null });
    this.replacing = false;
  }

  /** Silence the speaker now, without waiting for the server. */
  private silence() {
    this.player?.stop();
    this.speech = null;
    if (this.turn && this.phase === "speaking") this.on.sentence(this.turn, null);
  }

  private interruptServer() {
    if (this.active && this.socket) this.sendJSON({ type: "interrupt" });
  }

  private finish() {
    this.microphone?.stop();
    this.detector.reset();
    this.preRoll = [];
    this.setPhase("idle");
    this.on.level(0);
  }

  private setPhase(phase: VoicePhase) {
    if (phase === this.phase) return;
    this.phase = phase;
    if (phase === "thinking" && !this.interruptBySpeaking) this.microphone?.stop();
    this.on.phase(phase);
  }

  // --- microphone ----------------------------------------------------------------

  private audio() {
    if (!this.context) {
      this.context = new AudioContext();
      this.microphone = new Microphone(
        this.context,
        (frame) => this.hear(frame),
        () => {
          if (this.phase !== "listening") return;
          this.on.notice("The microphone was disconnected.");
          this.stop();
        },
      );
      this.player = new SpeechPlayer(this.context, {
        sentence: (index) => {
          if (!this.turn) return;
          if (index === 0 && this.askedAt !== null) {
            this.on.firstAudio(this.turn, performance.now() - this.askedAt);
            this.askedAt = null;
          }
          this.setPhase("speaking");
          this.on.sentence(this.turn, index);
        },
        drained: () => {
          if (this.turn) this.on.sentence(this.turn, null);
          this.finish();
        },
      });
    }
    return { context: this.context };
  }

  private hear({ pcm, level }: Frame) {
    if (this.phase === "listening") {
      this.on.level(level);
      this.send(pcm);
      const change = this.detector.update(level, FRAME_MS, DEFAULTS);
      if (this.stopWhenQuiet && change === "end") this.stop();
      return;
    }
    if (this.phase !== "thinking" && this.phase !== "speaking") return;
    this.preRoll.push(pcm);
    if (this.preRoll.length > PRE_ROLL_FRAMES) this.preRoll.shift();
    const options = this.phase === "speaking" ? OVER_PLAYBACK : DEFAULTS;
    if (this.detector.update(level, FRAME_MS, options) === "start") {
      this.silence();
      // No button is held, so this recording ends when the user goes quiet.
      this.listen(this.preRoll, true);
      this.preRoll = [];
    }
  }

  // --- server ----------------------------------------------------------------------

  private receive(message: ServerMessage | ArrayBuffer) {
    if (message instanceof ArrayBuffer) {
      if (this.speech && this.speech.turn === this.turn)
        this.player?.push(message, this.speech.rate, this.speech.index);
      return;
    }
    if (message.type === "ready") return;
    const current = message.turn === this.turn;
    switch (message.type) {
      case "speech":
        if (current)
          this.speech = { turn: message.turn, index: message.index, rate: message.sample_rate };
        return;
      case "speech_end":
        if (current) this.player?.end();
        return;
      case "recording_limit":
        if (current && this.phase === "listening") {
          this.askedAt = performance.now();
          this.setPhase("thinking");
        }
        break;
      case "no_speech":
      case "error":
        if (current) this.finish();
        break;
      case "transcript":
        if (current && message.final && message.needs_confirmation) this.finish();
        break;
    }
    this.on.event(message.turn, message);
  }

  private connect() {
    const socket = new WebSocket(
      `${API_URL.replace(/^http/, "ws")}/collections/${this.collectionId}/voice`,
    );
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    this.greeted = false;
    socket.onopen = async () => {
      const hello = JSON.stringify({ type: "hello", ...(await credentials()) });
      if (socket.readyState !== WebSocket.OPEN) return;
      socket.send(hello);
      this.greeted = true;
      this.outbox.forEach((m) => socket.send(m));
      this.outbox = [];
    };
    socket.onmessage = (e: MessageEvent<string | ArrayBuffer>) =>
      this.receive(typeof e.data === "string" ? (JSON.parse(e.data) as ServerMessage) : e.data);
    socket.onclose = (e) => {
      if (this.socket !== socket) return;
      this.socket = null;
      this.outbox = [];
      // Closing between turns is normal: the server drops idle sockets.
      if (!this.active) return;
      if (this.speech) return this.player?.end(); // finish what has already arrived
      const turn = this.turn;
      this.finish();
      const message =
        e.code === 4503
          ? "Voice isn't available right now. You can type your question."
          : "The voice connection was lost. Try again, or type your question.";
      if (turn) this.on.event(turn, { type: "error", message });
    };
  }

  private sendJSON(message: object) {
    this.send(JSON.stringify(message));
  }

  private send(message: string | ArrayBuffer) {
    if (!this.socket || this.socket.readyState > WebSocket.OPEN) this.connect();
    // Until the greeting has been sent, everything waits in order.
    if (this.greeted) this.socket!.send(message);
    else this.outbox.push(message);
  }
}
