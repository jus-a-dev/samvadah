"use client";

import { type RefObject, useEffect, useRef } from "react";
import type { Status } from "./live-state";
import { BAR_COUNT } from "./use-question-audio";

interface Props {
  status: Status;
  /** Loudness of the spoken question, for the interviewer's turn. */
  peaks: number[] | null;
  progress: () => number;
  /** Recent microphone levels, newest last, for the candidate's turn. */
  levels: RefObject<number[]>;
}

/**
 * The line of sound between the two speakers. It shows real audio only: the question's own
 * waveform filling as it plays, then the candidate's microphone. Otherwise it lies flat.
 */
export function VoiceLine({ status, peaks, progress, levels }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const element = canvas.current;
    const context = element?.getContext("2d");
    if (!element || !context) return;
    let frame = 0;

    const draw = () => {
      const { clientWidth: width, clientHeight: height } = element;
      const scale = window.devicePixelRatio || 1;
      if (element.width !== width * scale || element.height !== height * scale) {
        element.width = width * scale;
        element.height = height * scale;
      }
      context.setTransform(scale, 0, 0, scale, 0, 0);
      context.clearRect(0, 0, width, height);
      const style = getComputedStyle(element);
      const colour = (name: string) => style.getPropertyValue(name).trim();
      const step = width / BAR_COUNT;
      const thickness = Math.max(2, Math.min(5, step * 0.5));
      const played = progress() * BAR_COUNT;

      for (let bar = 0; bar < BAR_COUNT; bar++) {
        let size = 0;
        let fill = colour("--line");
        if (status === "speaking") {
          size = peaks?.[bar] ?? 0.12;
          fill = colour(bar <= played ? "--interviewer" : "--field");
        } else if (status === "listening") {
          size = levels.current[levels.current.length - BAR_COUNT + bar] ?? 0;
          fill = colour("--candidate");
        } else if (status === "processing") {
          fill = colour("--thinking");
        }
        const length = Math.max(thickness, size * height);
        context.fillStyle = fill;
        context.beginPath();
        context.roundRect(bar * step + (step - thickness) / 2, (height - length) / 2, thickness, length, thickness / 2);
        context.fill();
      }
      if (status === "speaking" || status === "listening") frame = requestAnimationFrame(draw);
    };
    draw();

    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      draw();
    });
    observer.observe(element);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [status, peaks, progress, levels]);

  return <canvas ref={canvas} aria-hidden className="h-14 w-full" />;
}
