"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useEffectEvent, useRef, useState, useSyncExternalStore } from "react";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Wordmark } from "@/components/site-header";
import { Button, buttonClass, Loading, Notice } from "@/components/ui";
import { formatClock } from "@/lib/format";
import { type AnswerMode, loadAnswerMode, saveAnswerMode } from "@/lib/preferences";
import type { Interview } from "@/lib/types";
import { AnswerPanel } from "./answer-panel";
import { hasStalled, type LiveState, questionOf, shouldAutoListen, type Status, statusOf } from "./live-state";
import { openMicrophone, type Recording } from "./microphone";
import { useInterviewSocket } from "./use-interview-socket";
import { useQuestionAudio } from "./use-question-audio";
import { VoiceLine } from "./voice-line";

const subscribeNever = () => () => undefined;

export function LiveInterview({ id }: { id: string }) {
  // The saved answer mode exists only in the browser, so nothing is rendered until then.
  const mode = useSyncExternalStore<AnswerMode | null>(subscribeNever, loadAnswerMode, () => null);
  return mode === null ? <Loading>Connecting to your interview</Loading> : <Room id={id} initialMode={mode} />;
}

function Room({ id, initialMode }: { id: string; initialMode: AnswerMode }) {
  const router = useRouter();
  const { state, dispatch, send, sendAudio } = useInterviewSocket(id, initialMode);
  const [handsFree, setHandsFree] = useState(true);
  const [voiceOn, setVoiceOn] = useState(true);
  const [ending, setEnding] = useState(false);
  const levels = useRef<number[]>([]);

  const reportPlayback = useCallback(
    (value: LiveState["playback"]) => dispatch({ type: "playback", value }),
    [dispatch],
  );
  const audio = useQuestionAudio(id, state.speakTurn, voiceOn, reportPlayback);

  const { interview, finished, answerTurn } = state;
  const status = statusOf(state);
  const connected = state.connection === "open";
  const recording = state.answer === "opening" || state.answer === "listening";

  // --- Leaving -----------------------------------------------------------------------------
  const notStarted = interview?.status === "created" || interview?.status === "planning" || interview?.status === "ready";
  useEffect(() => {
    if (finished) router.replace(`/interview/${id}/complete`);
    else if (notStarted) router.replace(`/interview/${id}/prepare`);
  }, [finished, notStarted, router, id]);

  // --- Microphone --------------------------------------------------------------------------
  const listen = () => {
    audio.stop();
    levels.current = [];
    dispatch({ type: "listen" });
  };
  const startRecording = useEffectEvent((isCurrent: () => boolean, keep: (recording: Recording) => void) => {
    if (answerTurn === null) return;
    let asked = false;
    openMicrophone((pcm, level) => {
      if (!asked) return;
      levels.current.push(level);
      sendAudio(pcm);
    }).then(
      (opened) => {
        if (!isCurrent()) return opened.stop();
        keep(opened);
        // The server queues audio until its transcription service is ready, so no words are lost.
        send({ type: "listen_start", turn_index: answerTurn });
        asked = true;
      },
      (error: Error) => isCurrent() && dispatch({ type: "microphone_failed", message: error.message }),
    );
  });
  useEffect(() => {
    if (!recording) return;
    let current = true;
    let microphone: Recording | null = null;
    startRecording(
      () => current,
      (opened) => (microphone = opened),
    );
    return () => {
      current = false;
      microphone?.stop();
    };
  }, [recording]);

  const autoListen = shouldAutoListen(state, handsFree);
  const listenNow = useEffectEvent(listen);
  useEffect(() => {
    if (autoListen) listenNow();
  }, [autoListen]);

  useEffect(() => {
    if (connected) send({ type: "auto_finish", enabled: handsFree });
  }, [connected, handsFree, send]);

  // --- Sending -----------------------------------------------------------------------------
  const submit = () => {
    const text = state.draft.trim();
    if (!text || answerTurn === null || !connected) return;
    send({ type: "submit", turn_index: answerTurn, text, source: state.draftSource });
    dispatch({ type: "sent", text });
  };
  const counting = state.autoSubmit !== null;
  const due = state.autoSubmit === 0;
  const submitNow = useEffectEvent(submit);
  useEffect(() => {
    if (!counting) return;
    const timer = setInterval(() => dispatch({ type: "tick" }), 1000);
    return () => clearInterval(timer);
  }, [counting, dispatch]);
  useEffect(() => {
    if (due) submitNow();
  }, [due]);

  const setMode = (mode: AnswerMode) => {
    if (mode === "text") {
      audio.stop();
      reportPlayback("idle");
      if (recording) send({ type: "listen_cancel" });
    }
    saveAnswerMode(mode);
    dispatch({ type: "set_mode", mode });
  };
  const skip = () => {
    if (answerTurn === null) return;
    audio.stop();
    send({ type: "skip", turn_index: answerTurn });
    dispatch({ type: "sent", text: "" });
  };
  const end = () => {
    setEnding(false);
    audio.stop();
    reportPlayback("idle");
    send({ type: "end" });
  };
  const toggleVoice = () => {
    if (voiceOn) {
      audio.stop();
      reportPlayback("idle");
    }
    setVoiceOn(!voiceOn);
  };

  if (state.connection === "refused") {
    return (
      <main className="mx-auto max-w-xl px-5 py-20">
        <h1 className="text-2xl">This interview can&apos;t be opened</h1>
        <p className="mt-3 text-muted">
          It may have been deleted, or it was started in a different browser. Interviews can only be opened in the
          browser that created them.
        </p>
        <Link href="/history" className={`${buttonClass()} mt-6`}>
          See your interviews
        </Link>
      </main>
    );
  }
  if (!interview || finished || notStarted) return <Loading>Connecting to your interview</Loading>;

  const question = questionOf(state);
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b border-line">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-x-4 gap-y-1 px-5 py-3 sm:gap-x-6">
          <Wordmark />
          <p className="order-last w-full truncate text-muted sm:order-none sm:w-auto sm:flex-1">
            {interview.target_role}
            {interview.demo && " (demo)"}
          </p>
          <Clock
            key={`${interview.turns.length}-${interview.remaining_seconds}`}
            seconds={interview.remaining_seconds}
            running={connected}
          />
          <Button tone="secondary" onClick={() => setEnding(true)} disabled={!connected}>
            <span>
              End<span className="max-sm:sr-only"> interview</span>
            </span>
          </Button>
        </div>
        <TimeBar interview={interview} />
      </header>

      <div className="mx-auto grid w-full max-w-6xl flex-1 gap-x-12 gap-y-10 px-5 py-8 lg:grid-cols-[minmax(0,1fr)_17rem]">
        <main id="main" className="min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <StatusLabel state={state} status={status} />
            <button
              type="button"
              aria-pressed={!voiceOn}
              onClick={toggleVoice}
              className="min-h-11 text-muted underline decoration-field underline-offset-4 hover:text-ink"
            >
              {voiceOn ? "Mute interviewer" : "Unmute interviewer"}
            </button>
          </div>

          {question && (
            <section aria-labelledby="question" className="mt-5">
              <p className="text-muted">
                Question {question.turn + 1}
                {question.stage && `, ${question.stage}`}
              </p>
              <h1
                id="question"
                aria-live={state.mode === "text" ? "polite" : "off"}
                className="mt-1 max-w-[34ch] text-[1.7rem] leading-snug font-medium text-pretty sm:text-[2rem]"
              >
                {question.text}
              </h1>
            </section>
          )}

          <div className="mt-6 flex items-center gap-4">
            <PlaybackButton state={state} audio={audio} disabled={recording} />
            <VoiceLine status={status} peaks={audio.peaks} progress={audio.progress} levels={levels} />
          </div>

          <div className="mt-6 grid gap-4">
            {state.connection === "lost" && (
              <Notice kind="warning">Connection lost. Reconnecting now; your answers so far are saved.</Notice>
            )}
            {state.notice && (
              <Notice
                kind="warning"
                action={
                  <Button tone="quiet" onClick={() => dispatch({ type: "dismiss_notice" })}>
                    Dismiss
                  </Button>
                }
              >
                <span role="status">{state.notice}</span>
              </Notice>
            )}
            {hasStalled(state) ? (
              <Notice kind="error" action={<Button onClick={() => send({ type: "retry" })}>Try again</Button>}>
                The interviewer couldn&apos;t continue. Your answer is saved.
              </Notice>
            ) : (
              <AnswerPanel
                state={state}
                onListen={listen}
                onStop={() => {
                  send({ type: "listen_stop" });
                  dispatch({ type: "stop_listening" });
                }}
                onEdit={(text) => dispatch({ type: "edit", text })}
                onHold={() => dispatch({ type: "hold" })}
                onSubmit={submit}
                onSkip={skip}
                onMode={setMode}
              />
            )}
          </div>

          {state.mode === "voice" && (
            <label className="mt-8 flex max-w-prose items-start gap-3 text-muted">
              <input
                type="checkbox"
                checked={handsFree}
                onChange={(event) => setHandsFree(event.target.checked)}
                className="mt-1 size-5 shrink-0 accent-interviewer"
              />
              Hands-free: open the microphone after each question, and finish my answer after a long pause
            </label>
          )}
        </main>

        <aside className="grid content-start gap-10">
          <Stages interview={interview} />
          <Conversation interview={interview} />
        </aside>
      </div>

      <ConfirmDialog
        open={ending}
        title="End this interview?"
        confirm="End interview"
        cancel="Keep going"
        onConfirm={end}
        onCancel={() => setEnding(false)}
      >
        Your report will cover the questions answered so far. You can&apos;t continue this interview afterwards.
      </ConfirmDialog>
    </div>
  );
}

const STATUS_STYLE: Record<Status, string> = {
  connecting: "bg-line text-ink",
  waiting: "bg-line text-ink",
  speaking: "bg-interviewer-soft text-ink",
  listening: "bg-candidate-soft text-ink",
  processing: "bg-thinking-soft text-ink",
  failed: "bg-danger-soft text-ink",
};
const STATUS_DOT: Record<Status, string> = {
  connecting: "bg-field",
  waiting: "bg-field",
  speaking: "bg-interviewer",
  listening: "bg-candidate",
  processing: "bg-thinking",
  failed: "bg-danger",
};

function StatusLabel({ state, status }: { state: LiveState; status: Status }) {
  const text: Record<Status, string> = {
    connecting: state.connection === "lost" ? "Reconnecting" : "Connecting",
    speaking: "Interviewer is speaking",
    listening: "Recording: listening to you",
    waiting: state.playback === "blocked" ? "Question ready to play" : "Your turn to answer",
    failed: "The interviewer stopped",
    processing:
      state.answer === "opening"
        ? "Opening the microphone"
        : state.answer === "transcribing"
          ? "Writing down your answer"
          : state.playback === "loading" && state.answer !== "sent"
            ? "Interviewer is about to speak"
            : "Interviewer is thinking",
  };
  return (
    <p role="status" className={`flex items-center gap-2.5 rounded-full px-4 py-1.5 font-medium ${STATUS_STYLE[status]}`}>
      <span aria-hidden className={`size-2.5 rounded-full ${STATUS_DOT[status]}`} />
      {text[status]}
    </p>
  );
}

function PlaybackButton({
  state,
  audio,
  disabled,
}: {
  state: LiveState;
  audio: ReturnType<typeof useQuestionAudio>;
  disabled: boolean;
}) {
  const playing = state.playback === "playing";
  const [label, action] = playing
    ? ["Pause", audio.pause]
    : state.playback === "paused" || state.playback === "blocked"
      ? ["Play", audio.play]
      : ["Replay", audio.replay];
  // Nothing to play yet: the voice is off, unavailable or still loading.
  const empty = state.playback === "loading" || (state.playback === "idle" && !audio.peaks);
  return (
    <Button
      tone={state.playback === "blocked" ? "primary" : "secondary"}
      onClick={action}
      disabled={disabled || empty}
      aria-label={`${label} question`}
      className="w-24 shrink-0"
    >
      {label}
    </Button>
  );
}

function Clock({ seconds, running }: { seconds: number; running: boolean }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (!running) return;
    const start = performance.now();
    const timer = setInterval(() => setElapsed((performance.now() - start) / 1000), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return (
    <p className="tabular-nums">
      <span className="text-lg font-semibold">{formatClock(seconds - elapsed)}</span>{" "}
      <span className="text-muted">{running ? "left" : "left, paused"}</span>
    </p>
  );
}

function TimeBar({ interview }: { interview: Interview }) {
  const total = interview.duration_minutes * 60;
  const used = Math.min(100, Math.max(0, ((total - interview.remaining_seconds) / total) * 100));
  return (
    <div
      role="progressbar"
      aria-label="Interview time used"
      aria-valuenow={Math.round(used)}
      aria-valuemin={0}
      aria-valuemax={100}
      className="h-1 bg-line"
    >
      <div className="h-full bg-ink" style={{ width: `${used}%` }} />
    </div>
  );
}

function Stages({ interview }: { interview: Interview }) {
  const visited = new Set(interview.turns.map((turn) => turn.stage));
  return (
    <section aria-labelledby="stages">
      <h2 id="stages" className="text-base">
        Stages
      </h2>
      <ol className="mt-3 grid gap-1">
        {interview.stages.map((stage) => {
          const current = stage.name === interview.current_stage;
          const done = visited.has(stage.name) && !current;
          return (
            <li
              key={stage.name}
              aria-current={current ? "step" : undefined}
              className={`flex justify-between gap-3 border-l-4 py-1 pl-3 ${
                current ? "border-interviewer font-medium" : done ? "border-field" : "border-line text-muted"
              }`}
            >
              <span>{stage.name}</span>
              {done && <span className="text-muted">Done</span>}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function Conversation({ interview }: { interview: Interview }) {
  const past = interview.turns.filter((turn) => turn.answer !== null || turn.skipped);
  if (past.length === 0) return null;
  return (
    <details>
      <summary className="py-2 font-semibold">Earlier answers ({past.length})</summary>
      <ol className="mt-2 grid gap-5">
        {past.toReversed().map((turn) => (
          <li key={turn.turn_index}>
            <p className="font-medium">{turn.text}</p>
            <p className="mt-1 border-l-4 border-candidate pl-3 text-muted">{turn.skipped ? "Skipped" : turn.answer}</p>
          </li>
        ))}
      </ol>
    </details>
  );
}
