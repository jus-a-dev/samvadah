/** Captures the microphone as 16 kHz mono PCM. The microphone is released after every answer. */

const SAMPLE_RATE = 16_000;

export interface Recording {
  stop: () => void;
}

export async function openMicrophone(onAudio: (pcm: ArrayBuffer, level: number) => void): Promise<Recording> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error(
      window.isSecureContext
        ? "This browser can't record audio. Please type your answers."
        : "Browsers only allow the microphone on HTTPS or localhost. Please type your answers.",
    );
  }
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (error) {
    throw new Error(explain(error), { cause: error });
  }

  let context: AudioContext | null = null;
  const stop = () => {
    stream.getTracks().forEach((track) => track.stop());
    void context?.close().catch(() => undefined);
    context = null;
  };
  try {
    let source: MediaStreamAudioSourceNode;
    [context, source] = connect(stream);
    await context.audioWorklet.addModule("/pcm-worklet.js");
    if (context.state === "suspended") await context.resume();
    const node = new AudioWorkletNode(context, "pcm-processor", { numberOfOutputs: 0 });
    node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => onAudio(data, loudness(data));
    source.connect(node);
    return { stop };
  } catch (error) {
    stop();
    throw new Error("The microphone could not be started. Please type your answers.", { cause: error });
  }
}

/** Ask for 16 kHz, which resamples best. Firefox refuses to mix rates, so fall back to its own. */
function connect(stream: MediaStream): [AudioContext, MediaStreamAudioSourceNode] {
  const preferred = new AudioContext({ sampleRate: SAMPLE_RATE });
  try {
    return [preferred, preferred.createMediaStreamSource(stream)];
  } catch {
    void preferred.close();
    const native = new AudioContext();
    return [native, native.createMediaStreamSource(stream)];
  }
}

/** 0 for silence to 1 for loud speech, on a scale close to how loudness is perceived. */
export function loudness(pcm: ArrayBuffer): number {
  const samples = new Int16Array(pcm);
  if (samples.length === 0) return 0;
  let sum = 0;
  for (const sample of samples) sum += sample * sample;
  const decibels = 20 * Math.log10(Math.sqrt(sum / samples.length) / 32768 + 1e-6);
  return Math.min(1, Math.max(0, (decibels + 60) / 50));
}

function explain(error: unknown): string {
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError") {
    return "Microphone access is blocked. Allow it in your browser's site settings, or type your answers.";
  }
  if (name === "NotFoundError") return "No microphone was found. Connect one, or type your answers.";
  if (name === "NotReadableError") return "Another app is using the microphone. Close it, or type your answers.";
  return "The microphone could not be started. Please type your answers.";
}
