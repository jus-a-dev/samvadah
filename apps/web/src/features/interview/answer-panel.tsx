"use client";

import type { KeyboardEvent } from "react";
import { Button, fieldClass } from "@/components/ui";
import type { AnswerMode } from "@/lib/preferences";
import type { LiveState } from "./live-state";

interface Props {
  state: LiveState;
  onListen: () => void;
  onStop: () => void;
  onEdit: (text: string) => void;
  onHold: () => void;
  onSubmit: () => void;
  onSkip: () => void;
  onMode: (mode: AnswerMode) => void;
}

/** Everything the candidate does with the open question: record, check, type, send or skip. */
export function AnswerPanel(props: Props) {
  const { state } = props;
  const open = state.connection === "open" && state.interview?.open_turn === state.answerTurn;

  if (state.answer === "sent") {
    return state.draft ? <Spoken label="Your answer">{state.draft}</Spoken> : <p className="text-muted">Skipped.</p>;
  }
  if (state.answer === "opening" || state.answer === "listening") {
    return (
      <div className="grid gap-4">
        <Spoken label="What the interviewer hears">
          {state.partial || (
            <span className="text-muted">
              {state.answer === "opening" ? "One moment." : "Start when you're ready. Your words appear here."}
            </span>
          )}
        </Spoken>
        <div className="flex flex-wrap items-center gap-3">
          <Button tone="answer" onClick={props.onStop} disabled={state.answer === "opening"}>
            Finish answer
          </Button>
          <Button tone="secondary" onClick={() => props.onMode("text")}>
            Type instead
          </Button>
          <p role="status" className="min-h-6 font-medium">
            {state.countdown !== null && `Finishing in ${state.countdown}. Keep talking to continue.`}
          </p>
        </div>
      </div>
    );
  }
  if (state.answer === "transcribing") {
    return <Spoken label="Your answer">{state.partial || <span className="text-muted">One moment.</span>}</Spoken>;
  }
  if (!open) return null;

  if (state.mode === "voice" && state.answer === "idle") {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <Button tone="answer" onClick={props.onListen}>
          {state.playback === "playing" ? "Answer now" : "Start answering"}
        </Button>
        <Button tone="secondary" onClick={() => props.onMode("text")}>
          Type instead
        </Button>
        <Button tone="quiet" onClick={props.onSkip}>
          Skip question
        </Button>
      </div>
    );
  }
  return <Editor {...props} />;
}

function Editor({ state, onListen, onEdit, onHold, onSubmit, onSkip, onMode }: Props) {
  const reviewing = state.answer === "review";
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) onSubmit();
  };
  return (
    <form
      className="grid gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <label htmlFor="answer" className="font-medium">
        {reviewing ? "Check your answer, and correct anything misheard" : "Type your answer"}
      </label>
      {state.lowConfidence && (
        <p className="rounded-lg border-l-4 border-thinking bg-thinking-soft px-4 py-2">
          Some words were hard to hear. Correct them before sending, so your answer is assessed fairly.
        </p>
      )}
      <textarea
        id="answer"
        rows={6}
        maxLength={12_000}
        value={state.draft}
        onChange={(event) => onEdit(event.target.value)}
        onFocus={onHold}
        onKeyDown={onKeyDown}
        className={`${fieldClass} leading-relaxed`}
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" tone="answer" disabled={!state.draft.trim()}>
          Send answer
        </Button>
        {state.mode === "voice" ? (
          <Button tone="secondary" onClick={onListen}>
            Record again
          </Button>
        ) : (
          <Button tone="secondary" onClick={() => onMode("voice")}>
            Use the microphone
          </Button>
        )}
        <Button tone="quiet" onClick={onSkip}>
          Skip question
        </Button>
        {state.autoSubmit !== null && (
          <p className="flex items-center gap-1 tabular-nums">
            Sending in {state.autoSubmit}.
            <Button tone="quiet" onClick={onHold}>
              Wait
            </Button>
          </p>
        )}
      </div>
    </form>
  );
}

function Spoken({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="border-l-4 border-candidate pl-4">
      <p className="text-sm text-muted">{label}</p>
      <p className="mt-1 max-w-prose text-lg leading-relaxed">{children}</p>
    </div>
  );
}
