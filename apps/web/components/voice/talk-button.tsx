"use client";

import { useEffect, useRef, useState } from "react";

import { cx } from "@/lib/format";
import type { Voice } from "@/lib/voice/use-voice";

/** Released sooner than this, a press was a tap: keep recording until the next one. */
const HOLD_MS = 350;

function MicrophoneIcon() {
  return (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" aria-hidden>
      <rect x="9" y="3" width="6" height="11" rx="3" strokeWidth="1.6" />
      <path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

/** Hold to talk, or tap to start and tap again to finish. */
export function TalkButton({ voice }: { voice: Voice }) {
  const pressedAt = useRef<number | null>(null);
  const recording = voice.phase === "listening" || voice.phase === "starting";
  const label = recording ? "Finish speaking" : "Ask by voice: hold to talk, or tap to start";

  const press = () => {
    if (recording) voice.stop();
    else voice.start();
    return !recording;
  };

  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={recording}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        pressedAt.current = press() ? e.timeStamp : null;
      }}
      onPointerUp={(e) => {
        const held = pressedAt.current !== null && e.timeStamp - pressedAt.current > HOLD_MS;
        pressedAt.current = null;
        // Still waiting for permission: the hold ended in the prompt, so treat it as a tap.
        if (held && voice.phase === "listening") voice.stop();
      }}
      onPointerCancel={() => (pressedAt.current = null)}
      onKeyDown={(e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        e.preventDefault(); // no click event as well
        if (!e.repeat) press();
      }}
      onClick={(e) => {
        // Screen readers and switch devices click without pressing anything.
        if (e.detail === 0) press();
      }}
      onContextMenu={(e) => e.preventDefault()} // a long press on a phone
      className={cx(
        "relative inline-flex size-11 shrink-0 touch-none items-center justify-center rounded-full border transition-colors select-none",
        "focus-visible:outline-amber focus-visible:outline-2 focus-visible:outline-offset-2",
        recording
          ? "border-amber bg-amber text-ink"
          : "border-line text-paper hover:border-amber hover:text-amber",
      )}
    >
      {recording && (
        <span
          aria-hidden
          className="border-amber pointer-events-none absolute inset-0 rounded-full border-2 transition-transform duration-75"
          style={{ transform: `scale(${1 + Math.min(0.7, voice.level * 5)})` }}
        />
      )}
      <MicrophoneIcon />
    </button>
  );
}

function useSeconds(running: boolean) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 250);
    return () => {
      clearInterval(timer);
      setSeconds(0);
    };
  }, [running]);
  return seconds;
}

/** What voice is doing right now, in words. `step` names the agent's current step. */
export function VoiceStatus({ voice, step }: { voice: Voice; step: string | null }) {
  const seconds = useSeconds(voice.phase === "listening");
  const limit = voice.info?.max_recording_s ?? 30;
  const busy = voice.phase === "thinking" || voice.phase === "speaking";
  const text = {
    idle: null,
    starting: "Waiting for the microphone…",
    listening: "Listening…",
    thinking: step,
    speaking: "Speaking",
  }[voice.phase];

  if (!text && !voice.notice) return null;
  return (
    <div className="text-muted flex min-h-6 flex-wrap items-center gap-x-3 gap-y-1 px-4 text-xs">
      <span role="status" className={cx(!text && "text-amber")}>
        {text ?? voice.notice}
      </span>
      {voice.phase === "listening" && (
        <span className={cx("font-mono", limit - seconds <= 5 && "text-amber")}>
          {seconds}s / {limit}s
        </span>
      )}
      {busy && (
        <>
          <button type="button" className="text-amber hover:underline" onClick={voice.cancel}>
            Stop
          </button>
          {voice.interruptBySpeaking && <span>or just start talking</span>}
        </>
      )}
    </div>
  );
}
