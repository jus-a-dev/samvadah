import { describe, expect, it } from "vitest";
import type { Interview } from "@/lib/types";
import {
  hasStalled,
  initialState,
  type LiveState,
  type LocalAction,
  questionOf,
  reduce,
  type ServerEvent,
  shouldAutoListen,
  statusOf,
} from "./live-state";

function interview(overrides: Partial<Interview> = {}): Interview {
  const open = overrides.open_turn === undefined ? 0 : overrides.open_turn;
  return {
    id: "1",
    status: "in_progress",
    candidate_name: "Asha",
    target_role: "Engineer",
    interview_type: "technical",
    interview_type_label: "Technical interview",
    difficulty: "adaptive",
    duration_minutes: 10,
    created_at: "",
    started_at: null,
    completed_at: null,
    end_reason: null,
    demo: true,
    error: null,
    stages: [],
    current_stage: "Introduction",
    remaining_seconds: 600,
    thinking: open === null,
    open_turn: open,
    turns: Array.from({ length: (open ?? 0) + 1 }, (_, i) => ({
      turn_index: i,
      text: `Question ${i}`,
      stage: "Introduction",
      answer: i < (open ?? 0) ? "Done" : null,
      skipped: false,
    })),
    pending_transcript: null,
    has_audio: false,
    ...overrides,
  };
}

const run = (state: LiveState, ...actions: (ServerEvent | LocalAction)[]) => actions.reduce(reduce, state);
const server = (overrides?: Partial<Interview>): ServerEvent => ({ type: "state", interview: interview(overrides) });
const heard = (text: string, extra = {}): ServerEvent => ({
  type: "transcription_completed",
  turn_index: 0,
  text,
  confidence: 0.9,
  low_confidence: false,
  auto_submit_seconds: 6,
  ...extra,
});
const spoken: LocalAction = { type: "playback", value: "idle" };
const opened = () => run(initialState("voice"), server(), spoken);
const listening = () => run(opened(), { type: "listen" }, { type: "listening_started", turn_index: 0 });

describe("the microphone opening by itself", () => {
  it("waits until the question has been heard", () => {
    const loaded = run(initialState("voice"), server());
    expect(loaded.speakTurn).toBe(0);
    expect(shouldAutoListen(loaded, true)).toBe(false);
    expect(shouldAutoListen(run(loaded, { type: "playback", value: "playing" }), true)).toBe(false);
    expect(shouldAutoListen(run(loaded, { type: "playback", value: "blocked" }), true)).toBe(false);
    expect(shouldAutoListen(run(loaded, spoken), true)).toBe(true);
  });

  it("waits until the server accepts answers, even if the question ends first", () => {
    const ended = run(
      opened(),
      { type: "sent", text: "a" },
      server({ open_turn: null }),
      { type: "interviewer_speaking", turn_index: 1, audio_available: true },
      spoken,
    );
    expect(shouldAutoListen(ended, true)).toBe(false);
    expect(shouldAutoListen(run(ended, server({ open_turn: 1 })), true)).toBe(true);
  });

  it("happens once per question, and only when wanted", () => {
    expect(shouldAutoListen(run(listening(), heard("")), true)).toBe(false);
    expect(shouldAutoListen(opened(), false)).toBe(false);
    expect(shouldAutoListen(run(opened(), { type: "set_mode", mode: "text" }), true)).toBe(false);
  });

  it("goes straight ahead when the question has no audio", () => {
    const silent = run(
      opened(),
      { type: "sent", text: "a" },
      { type: "interviewer_speaking", turn_index: 1, audio_available: false },
      server({ open_turn: 1 }),
    );
    expect(silent.speakTurn).toBeNull();
    expect(shouldAutoListen(silent, true)).toBe(true);
  });
});

describe("a spoken answer", () => {
  it("moves from listening to review, then counts down to sending", () => {
    let state = run(listening(), { type: "transcript_partial", text: "I would" });
    expect(statusOf(state)).toBe("listening");
    expect(state.partial).toBe("I would");
    state = run(state, { type: "stop_listening" }, heard("I would test it."));
    expect(state).toMatchObject({ answer: "review", draft: "I would test it.", draftSource: "voice", autoSubmit: 6 });
    state = run(state, ...Array<LocalAction>(8).fill({ type: "tick" }));
    expect(state.autoSubmit).toBe(0);
  });

  it("is never sent by itself after an edit, a focus, a doubtful transcript or a lost connection", () => {
    const review = run(listening(), heard("Text"));
    expect(run(review, { type: "edit", text: "Better text" })).toMatchObject({ autoSubmit: null, draft: "Better text" });
    expect(run(review, { type: "hold" }).autoSubmit).toBeNull();
    expect(run(review, { type: "disconnected", refused: false })).toMatchObject({ autoSubmit: null, draft: "Text" });
    const doubtful = run(listening(), heard("Text", { low_confidence: true, auto_submit_seconds: 0 }));
    expect(doubtful).toMatchObject({ lowConfidence: true, autoSubmit: null });
  });

  it("explains silence and lets the candidate try again", () => {
    const state = run(listening(), heard("  ".trim()));
    expect(state.answer).toBe("idle");
    expect(state.notice).toContain("No speech");
  });

  it("shows and clears the silence countdown", () => {
    const counting = run(listening(), { type: "silence_countdown", seconds: 3 });
    expect(counting.countdown).toBe(3);
    expect(run(counting, { type: "silence_cancelled" }).countdown).toBeNull();
  });

  it("ignores a transcript for a question that has closed", () => {
    const next = run(opened(), server({ open_turn: 1 }));
    expect(run(next, heard("Late")).draft).toBe("");
  });

  it("asks for a new recording when the connection drops", () => {
    const state = run(listening(), { type: "disconnected", refused: false });
    expect(state.answer).toBe("idle");
    expect(state.notice).toContain("record your answer again");
    expect(statusOf(state)).toBe("connecting");
  });
});

describe("switching to typing", () => {
  it("keeps what was heard so far", () => {
    const state = run(listening(), { type: "transcript_partial", text: "So far" }, { type: "set_mode", mode: "text" });
    expect(state).toMatchObject({ mode: "text", answer: "idle", draft: "So far" });
  });

  it("happens automatically when voice input is unavailable", () => {
    const refused = run(opened(), { type: "listen" }, { type: "error", code: "voice_unavailable", message: "Type" });
    expect(refused).toMatchObject({ mode: "text", answer: "idle", notice: "Type" });
    const blocked = run(opened(), { type: "listen" }, { type: "microphone_failed", message: "Blocked" });
    expect(blocked).toMatchObject({ mode: "text", answer: "idle", notice: "Blocked" });
  });
});

describe("server state", () => {
  it("starts each question with an empty answer", () => {
    const state = run(listening(), heard("Old"), { type: "sent", text: "Old" }, server({ open_turn: 1 }));
    expect(state).toMatchObject({ answer: "idle", draft: "", answerTurn: 1 });
    expect(questionOf(state)?.text).toBe("Question 1");
  });

  it("returns an answer that never reached the server", () => {
    const lost = run(listening(), heard("Mine"), { type: "sent", text: "Mine" }, { type: "disconnected", refused: false });
    expect(run(lost, server())).toMatchObject({ answer: "review", draft: "Mine" });
  });

  it("restores an unsent transcript after a reload", () => {
    const pending = { text: "Saved", confidence: 0.3, low_confidence: true };
    const state = run(initialState("voice"), server({ pending_transcript: pending }), spoken);
    expect(state).toMatchObject({ answer: "review", draft: "Saved", lowConfidence: true, autoSubmit: null });
    expect(shouldAutoListen(state, true)).toBe(false);
  });

  it("does not replay the question after reconnecting", () => {
    const state = run(opened(), { type: "disconnected", refused: false }, server());
    expect(state.playback).toBe("idle");
  });

  it("offers a retry only after a failed step", () => {
    const thinking = run(opened(), { type: "sent", text: "a" }, server({ open_turn: null }));
    expect(hasStalled(thinking)).toBe(false);
    expect(statusOf(thinking)).toBe("processing");
    expect(statusOf(run(thinking, server({ open_turn: null, error: "Failed" })))).toBe("failed");
  });

  it("shows the next question while it is being worded", () => {
    const state = run(opened(), { type: "sent", text: "a" }, { type: "question_delta", turn_index: 1, text: "And wh" });
    expect(questionOf(state)).toMatchObject({ turn: 1, text: "And wh" });
  });

  it("finishes when the interview is over", () => {
    expect(run(opened(), { type: "interview_completed" }).finished).toBe(true);
    expect(run(initialState("voice"), server({ status: "completed", open_turn: null })).finished).toBe(true);
  });
});
