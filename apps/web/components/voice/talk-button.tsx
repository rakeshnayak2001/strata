"use client";

import { useEffect, useRef, useState } from "react";

import { Icon } from "@/components/ui/icons";
import { cx } from "@/lib/format";
import type { Voice } from "@/lib/voice/use-voice";

/** Released sooner than this, a press was a tap: keep recording until the next one. */
const HOLD_MS = 350;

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
        "relative inline-flex size-11 shrink-0 touch-none items-center justify-center rounded-md transition-colors select-none",
        recording ? "bg-evidence text-ink" : "hover:bg-tint",
      )}
    >
      {recording && (
        <span
          aria-hidden
          className="bg-ink pointer-events-none absolute inset-x-1.5 bottom-1 h-1 origin-left rounded-full transition-transform duration-75"
          style={{ transform: `scaleX(${0.08 + Math.min(0.92, voice.level * 6)})` }}
        />
      )}
      <Icon name="mic" className="size-5" />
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
    <div className="flex min-h-7 flex-wrap items-center gap-x-3 gap-y-1 text-[15px]">
      <span role="status" className={cx("font-semibold", !text && "text-warn")}>
        {text ?? voice.notice}
      </span>
      {voice.phase === "listening" && (
        <span
          className={cx(
            "text-soft tabular-nums",
            limit - seconds <= 5 && "text-warn font-semibold",
          )}
        >
          {seconds} of {limit} seconds
        </span>
      )}
      {busy && (
        <>
          <button type="button" className="underline underline-offset-4" onClick={voice.cancel}>
            Stop
          </button>
          {voice.interruptBySpeaking && <span className="text-soft">or just start talking</span>}
        </>
      )}
    </div>
  );
}
