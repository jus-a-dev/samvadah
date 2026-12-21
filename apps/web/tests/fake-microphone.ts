import { writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export const FAKE_MICROPHONE = join(tmpdir(), "samvadah-fake-microphone.wav");

/** Three seconds of voice-like sound, then ten of silence, so silence detection has work to do. */
export default function writeFakeMicrophone(): void {
  const rate = 48_000;
  const samples = new Int16Array(rate * 13);
  for (let i = 0; i < rate * 3; i++) {
    const syllable = Math.max(0, Math.sin((2 * Math.PI * 4 * i) / rate));
    samples[i] = 12_000 * syllable * Math.sin((2 * Math.PI * 180 * i) / rate);
  }
  const header = Buffer.alloc(44);
  header.write("RIFF", 0);
  header.writeUInt32LE(36 + samples.byteLength, 4);
  header.write("WAVEfmt ", 8);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(1, 22);
  header.writeUInt32LE(rate, 24);
  header.writeUInt32LE(rate * 2, 28);
  header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34);
  header.write("data", 36);
  header.writeUInt32LE(samples.byteLength, 40);
  writeFileSync(FAKE_MICROPHONE, Buffer.concat([header, Buffer.from(samples.buffer)]));
}
