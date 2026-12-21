/**
 * Turns microphone audio into 16 kHz mono 16-bit PCM in 80 ms chunks.
 *
 * Browsers that cannot open the microphone at 16 kHz deliver 44.1 or 48 kHz. Each output sample
 * is then the average of the input samples it covers, which also filters out frequencies the
 * lower rate cannot represent.
 */
const TARGET_RATE = 16000;
const CHUNK_SAMPLES = 1280;

class PcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE;
    this.chunk = new Int16Array(CHUNK_SAMPLES);
    this.filled = 0;
    this.sum = 0;
    this.weight = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel) return true;
    for (const sample of channel) {
      // Split each input sample between the output samples it overlaps.
      let remaining = 1;
      while (remaining > 1e-9) {
        const part = Math.min(remaining, this.ratio - this.weight);
        this.sum += sample * part;
        this.weight += part;
        remaining -= part;
        if (this.ratio - this.weight < 1e-9) {
          this.write(this.sum / this.weight);
          this.sum = 0;
          this.weight = 0;
        }
      }
    }
    return true;
  }

  write(value) {
    this.chunk[this.filled++] = Math.max(-1, Math.min(1, value)) * 32767;
    if (this.filled === CHUNK_SAMPLES) {
      this.port.postMessage(this.chunk.buffer, [this.chunk.buffer]);
      this.chunk = new Int16Array(CHUNK_SAMPLES);
      this.filled = 0;
    }
  }
}

registerProcessor("pcm-processor", PcmProcessor);
