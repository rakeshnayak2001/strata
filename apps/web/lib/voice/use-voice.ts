"use client";

import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { api } from "@/lib/api";
import type { RetrievalMode, VoiceInfo } from "@/lib/types";
import { VoiceController, type VoiceEvent, type VoicePhase } from "@/lib/voice/controller";
import { unsupportedReason } from "@/lib/voice/microphone";

const PREFERENCE = "strata:interrupt-by-speaking";

function readPreference() {
  try {
    return localStorage.getItem(PREFERENCE) !== "off";
  } catch {
    return true; // storage is blocked
  }
}

const noSubscription = () => () => {};

export type Voice = {
  /** Null while loading, and when the server has no speech providers. */
  info: VoiceInfo | null;
  unsupported: string | null;
  phase: VoicePhase;
  level: number;
  notice: string | null;
  interruptBySpeaking: boolean;
  setInterruptBySpeaking: (on: boolean) => void;
  start: () => void;
  stop: () => void;
  ask: (question: string) => void;
  cancel: () => void;
};

/**
 * Voice for one collection. The conversation itself stays in the chat: this
 * reports what happened to each turn through the handlers.
 */
export function useVoice(
  collectionId: string | undefined,
  options: { conversationId: string | null; mode: RetrievalMode },
  handlers: {
    turn: (id: string, question: string | null) => void;
    event: (turn: string, event: VoiceEvent) => void;
    sentence: (turn: string, index: number | null) => void;
    firstAudio: (turn: string, ms: number) => void;
  },
): Voice {
  const { data } = useQuery({ queryKey: ["voice"], queryFn: api.voice, staleTime: Infinity });
  const unsupported = useSyncExternalStore(noSubscription, unsupportedReason, () => null);
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [level, setLevel] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [interruptBySpeaking, setPreference] = useState(true);
  const controller = useRef<VoiceController | null>(null);

  // The controller outlives renders, so it reads the latest values from here.
  const latest = useRef({ options, handlers, interruptBySpeaking });
  useEffect(() => {
    latest.current = { options, handlers, interruptBySpeaking };
    if (controller.current) controller.current.interruptBySpeaking = interruptBySpeaking;
  });

  useEffect(
    () => () => {
      controller.current?.dispose();
      controller.current = null;
      setPhase("idle");
      setNotice(null);
    },
    [collectionId],
  );

  const get = useCallback(() => {
    setNotice(null);
    if (!controller.current && collectionId) {
      const created = new VoiceController(collectionId, {
        phase: setPhase,
        level: setLevel,
        notice: setNotice,
        turn: (...args) => latest.current.handlers.turn(...args),
        event: (...args) => latest.current.handlers.event(...args),
        sentence: (...args) => latest.current.handlers.sentence(...args),
        firstAudio: (...args) => latest.current.handlers.firstAudio(...args),
      });
      created.options = () => latest.current.options;
      created.interruptBySpeaking = readPreference();
      setPreference(created.interruptBySpeaking);
      controller.current = created;
    }
    return controller.current;
  }, [collectionId]);

  return {
    info: data?.enabled ? data : null,
    unsupported,
    phase,
    level,
    notice,
    interruptBySpeaking,
    setInterruptBySpeaking: (on) => {
      setPreference(on);
      try {
        localStorage.setItem(PREFERENCE, on ? "on" : "off");
      } catch {
        // storage is blocked: the choice lasts for this visit
      }
    },
    start: () => void get()?.start(),
    stop: () => controller.current?.stop(),
    ask: (question) => get()?.ask(question),
    cancel: () => controller.current?.cancel(),
  };
}
