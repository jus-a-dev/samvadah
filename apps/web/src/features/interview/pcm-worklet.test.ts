import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { loudness } from "./microphone";

interface Processor {
  port: { postMessage: (buffer: ArrayBuffer) => void };
  process: (inputs: Float32Array[][]) => boolean;
}

/** Run the real worklet file the way a browser would, at the given microphone rate. */
function convert(input: Float32Array, rate: number): Int16Array {
  const source = readFileSync("public/pcm-worklet.js", "utf8");
  const chunks: number[] = [];
  class Base {
    port = { postMessage: (buffer: ArrayBuffer) => chunks.push(...new Int16Array(buffer)) };
  }
  let Registered: (new () => Processor) | undefined;
  new Function("AudioWorkletProcessor", "sampleRate", "registerProcessor", source)(
    Base,
    rate,
    (_: string, processor: new () => Processor) => (Registered = processor),
  );
  const processor = new Registered!();
  for (let start = 0; start < input.length; start += 128) processor.process([[input.subarray(start, start + 128)]]);
  return Int16Array.from(chunks);
}

const tone = (rate: number, frequency: number, seconds = 1) =>
  Float32Array.from({ length: rate * seconds }, (_, i) => 0.5 * Math.sin((2 * Math.PI * frequency * i) / rate));

const crossings = (samples: Int16Array) =>
  samples.reduce((count, value, i) => count + (i > 0 && value >= 0 !== (samples[i - 1] ?? 0) >= 0 ? 1 : 0), 0);

describe("microphone conversion", () => {
  it.each([16_000, 44_100, 48_000])("keeps length and pitch from %i Hz", (rate) => {
    const output = convert(tone(rate, 440), rate);
    // One second is 16,000 samples; an unfinished last chunk of up to 1,280 stays behind.
    expect(output.length).toBeGreaterThan(16_000 - 1_281);
    expect(output.length).toBeLessThanOrEqual(16_000);
    expect(crossings(output) / (output.length / 16_000)).toBeCloseTo(880, -1);
    expect(Math.max(...output)).toBeGreaterThan(15_500);
  });

  it("limits samples that are too loud", () => {
    const output = convert(new Float32Array(1_280).fill(3), 16_000);
    expect(output[0]).toBe(32_767);
  });

  it("measures loudness", () => {
    expect(loudness(new Int16Array(1_280).buffer)).toBe(0);
    expect(loudness(new Int16Array(1_280).fill(16_000).buffer)).toBe(1);
    expect(loudness(new ArrayBuffer(0))).toBe(0);
  });
});
