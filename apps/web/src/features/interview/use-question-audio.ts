"use client";

import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Playback } from "./live-state";

export const BAR_COUNT = 56;

/**
 * Plays the spoken question. Without sound the question is still on screen, so failures are quiet.
 * `onPlayback` must be stable.
 */
export function useQuestionAudio(
  id: string,
  turn: number | null,
  enabled: boolean,
  onPlayback: (value: Playback) => void,
) {
  const element = useRef<HTMLAudioElement | null>(null);
  const loading = useRef<AbortController | null>(null);
  const silenced = useRef(false);
  const [waveform, setWaveform] = useState<{ turn: number; peaks: number[] } | null>(null);
  const isEnabled = useEffectEvent(() => enabled);

  // One element for the whole interview: once a click has allowed it to play, it stays allowed.
  useEffect(() => {
    const audio = new Audio();
    element.current = audio;
    audio.onplaying = () => {
      silenced.current = false;
      onPlayback("playing");
    };
    audio.onended = () => onPlayback("idle");
    audio.onerror = () => audio.getAttribute("src") && onPlayback("idle");
    // Pauses can also come from outside, such as headphones being unplugged.
    audio.onpause = () => !audio.ended && !silenced.current && onPlayback("paused");
    return () => {
      silenced.current = true;
      audio.pause();
      audio.removeAttribute("src");
    };
  }, [onPlayback]);

  const stop = useCallback(() => {
    loading.current?.abort();
    silenced.current = true;
    element.current?.pause();
  }, []);

  useEffect(() => {
    const audio = element.current;
    if (turn === null || !audio) return;
    if (!isEnabled()) {
      onPlayback("idle");
      return;
    }
    const controller = new AbortController();
    loading.current = controller;
    let url: string | undefined;

    const play = async () => {
      try {
        const clip = await api.questionAudio(id, turn, controller.signal);
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(clip);
        audio.src = url;
        void readPeaks(clip).then((peaks) => !controller.signal.aborted && setWaveform({ turn, peaks }));
        await audio.play();
      } catch (error) {
        if (controller.signal.aborted) return;
        const blocked = error instanceof DOMException && error.name === "NotAllowedError";
        onPlayback(blocked ? "blocked" : "idle");
      }
    };
    void play();
    return () => {
      controller.abort();
      silenced.current = true;
      audio.pause();
      if (url) URL.revokeObjectURL(url);
    };
  }, [id, turn, onPlayback]);

  const play = useCallback(() => {
    void element.current?.play().catch(() => onPlayback("idle"));
  }, [onPlayback]);
  const pause = useCallback(() => element.current?.pause(), []);
  const replay = useCallback(() => {
    if (element.current) element.current.currentTime = 0;
    void element.current?.play().catch(() => onPlayback("idle"));
  }, [onPlayback]);
  const progress = useCallback(() => {
    const audio = element.current;
    return audio && Number.isFinite(audio.duration) ? audio.currentTime / audio.duration : 0;
  }, []);

  return { peaks: waveform?.turn === turn ? waveform.peaks : null, play, pause, replay, stop, progress };
}

/** The loudest sample in each of BAR_COUNT slices, scaled so the loudest slice is 1. */
async function readPeaks(clip: Blob): Promise<number[]> {
  try {
    const decoder = new OfflineAudioContext(1, 1, 22_050);
    const samples = (await decoder.decodeAudioData(await clip.arrayBuffer())).getChannelData(0);
    const size = Math.max(1, Math.floor(samples.length / BAR_COUNT));
    const peaks = Array.from({ length: BAR_COUNT }, (_, bar) => {
      let peak = 0;
      for (let i = bar * size; i < (bar + 1) * size; i++) peak = Math.max(peak, Math.abs(samples[i] ?? 0));
      return peak;
    });
    const loudest = Math.max(...peaks);
    return loudest > 0 ? peaks.map((peak) => peak / loudest) : peaks;
  } catch {
    return [];
  }
}
