import type { AnswerMode } from "@/lib/preferences";
import type { Interview } from "@/lib/types";

/** Events sent by the server. See services/api/app/api/ws.py. */
export type ServerEvent =
  | { type: "state"; interview: Interview }
  | { type: "interview_started" }
  | { type: "question_delta"; turn_index: number; text: string }
  | { type: "next_question_generated"; turn_index: number; text: string; stage: string }
  | { type: "interviewer_speaking"; turn_index: number; audio_available: boolean }
  | { type: "listening_started"; turn_index: number }
  | { type: "transcript_partial"; text: string }
  | { type: "silence_countdown"; seconds: number }
  | { type: "silence_cancelled" }
  | { type: "audio_received"; seconds: number }
  | {
      type: "transcription_completed";
      turn_index: number;
      text: string;
      confidence: number | null;
      low_confidence: boolean;
      auto_submit_seconds: number;
    }
  | { type: "answer_evaluated"; turn_index: number }
  | { type: "interview_completed" }
  | { type: "report_ready" }
  | { type: "error"; code: string; message: string };

export type ClientMessage =
  | { type: "listen_start"; turn_index: number }
  | { type: "listen_stop" | "listen_cancel" | "end" | "retry" }
  | { type: "auto_finish"; enabled: boolean }
  | { type: "submit"; turn_index: number; text: string; source: AnswerMode }
  | { type: "skip"; turn_index: number };

export type LocalAction =
  | { type: "connected" }
  | { type: "disconnected"; refused: boolean }
  | { type: "playback"; value: Playback }
  | { type: "set_mode"; mode: AnswerMode }
  | { type: "listen" }
  | { type: "stop_listening" }
  | { type: "microphone_failed"; message: string }
  | { type: "edit"; text: string }
  | { type: "hold" }
  | { type: "tick" }
  | { type: "sent"; text: string }
  | { type: "dismiss_notice" };

export type Playback = "idle" | "loading" | "playing" | "paused" | "blocked";

/** Where the candidate is with the open question. */
export type AnswerStep = "idle" | "opening" | "listening" | "transcribing" | "review" | "sent";

export interface LiveState {
  connection: "connecting" | "open" | "lost" | "refused";
  interview: Interview | null;
  /** The next question while it is being worded, before the server confirms it is open. */
  upcoming: { turn: number; text: string } | null;
  /** The turn whose question should be heard, and the last turn this was decided for. */
  speakTurn: number | null;
  announcedTurn: number | null;
  playback: Playback;
  mode: AnswerMode;
  answer: AnswerStep;
  /** The turn the fields below belong to. */
  answerTurn: number | null;
  /** The last turn the microphone was opened for, so it opens by itself only once per question. */
  listenedTurn: number | null;
  partial: string;
  countdown: number | null;
  draft: string;
  draftSource: AnswerMode;
  lowConfidence: boolean;
  /** Seconds until the transcript is sent by itself, or null when the candidate decides. */
  autoSubmit: number | null;
  finished: boolean;
  notice: string | null;
}

const EMPTY_ANSWER = {
  answer: "idle",
  partial: "",
  countdown: null,
  draft: "",
  draftSource: "text",
  lowConfidence: false,
  autoSubmit: null,
} as const satisfies Partial<LiveState>;

export function initialState(mode: AnswerMode): LiveState {
  return {
    connection: "connecting",
    interview: null,
    upcoming: null,
    speakTurn: null,
    announcedTurn: null,
    playback: "idle",
    mode,
    answerTurn: null,
    listenedTurn: null,
    finished: false,
    notice: null,
    ...EMPTY_ANSWER,
  };
}

const isRecording = (state: LiveState) => state.answer === "opening" || state.answer === "listening";

export function reduce(state: LiveState, action: ServerEvent | LocalAction): LiveState {
  switch (action.type) {
    case "state":
      return applyServerState(state, action.interview);

    case "question_delta":
      return { ...state, upcoming: { turn: action.turn_index, text: action.text } };
    case "next_question_generated":
      return { ...state, upcoming: { turn: action.turn_index, text: action.text } };
    case "interviewer_speaking":
      return announce(state, action.turn_index, action.audio_available);

    case "listening_started":
      return state.answer === "opening" ? { ...state, answer: "listening" } : state;
    case "transcript_partial":
      return isRecording(state) ? { ...state, partial: action.text } : state;
    case "silence_countdown":
      return isRecording(state) ? { ...state, countdown: action.seconds } : state;
    case "silence_cancelled":
      return { ...state, countdown: null };
    case "audio_received":
      return isRecording(state) ? { ...state, answer: "transcribing", countdown: null } : state;
    case "transcription_completed":
      return applyTranscript(state, action);

    case "interview_completed":
    case "report_ready":
      return { ...state, finished: true };

    case "error":
      return applyError(state, action.code, action.message);

    case "connected":
      return state;
    case "disconnected":
      return {
        ...state,
        connection: action.refused ? "refused" : "lost",
        // The server drops an unfinished recording with the connection.
        ...(isRecording(state) || state.answer === "transcribing"
          ? { answer: "idle", countdown: null, partial: "", notice: "The connection dropped while you were answering. Please record your answer again." }
          : {}),
        autoSubmit: null,
      };

    case "playback":
      return { ...state, playback: action.value };

    case "set_mode": {
      if (action.mode === "voice") return { ...state, mode: "voice", autoSubmit: null, notice: null };
      const recording = isRecording(state);
      return {
        ...state,
        mode: "text",
        autoSubmit: null,
        notice: null,
        ...(recording ? { answer: "idle", draft: state.partial, partial: "", countdown: null } : {}),
      };
    }

    case "listen":
      return {
        ...state,
        ...EMPTY_ANSWER,
        answer: "opening",
        listenedTurn: state.answerTurn,
        playback: "idle",
        notice: null,
      };
    case "stop_listening":
      return isRecording(state) ? { ...state, answer: "transcribing", countdown: null } : state;
    case "microphone_failed":
      return { ...state, answer: "idle", mode: "text", notice: action.message };

    case "edit":
      return { ...state, draft: action.text, autoSubmit: null };
    case "hold":
      return state.autoSubmit === null ? state : { ...state, autoSubmit: null };
    case "tick":
      return state.autoSubmit === null
        ? state
        : { ...state, autoSubmit: Math.max(0, state.autoSubmit - 1) };
    case "sent":
      return { ...state, answer: "sent", draft: action.text, autoSubmit: null, countdown: null, notice: null };

    case "dismiss_notice":
      return { ...state, notice: null };

    default:
      // Unknown events come from a newer server and are safe to ignore.
      return state;
  }
}

function applyServerState(state: LiveState, interview: Interview): LiveState {
  const next: LiveState = {
    ...state,
    connection: "open",
    interview,
    finished: interview.status === "finalizing" || interview.status === "completed",
  };
  const turn = interview.open_turn;
  if (turn === null) return next;

  next.upcoming = null;
  if (turn !== state.answerTurn) {
    Object.assign(next, EMPTY_ANSWER, { answerTurn: turn });
  } else if (state.answer === "sent") {
    // The same question is still open, so the answer never arrived. Give it back.
    next.answer = state.draft && state.mode === "voice" ? "review" : "idle";
  }
  const pending = interview.pending_transcript;
  if (pending && next.answer === "idle" && !next.draft) {
    Object.assign(next, {
      answer: "review",
      draft: pending.text,
      draftSource: "voice",
      lowConfidence: pending.low_confidence,
      listenedTurn: turn,
    });
  }
  // After a page load there was no speaking event, so the open question still has to be heard.
  return state.announcedTurn === turn ? next : announce(next, turn, true);
}

function announce(state: LiveState, turn: number, audible: boolean): LiveState {
  return {
    ...state,
    announcedTurn: turn,
    speakTurn: audible ? turn : null,
    // "loading" straight away, so the microphone does not open before the question is heard.
    playback: audible ? "loading" : "idle",
  };
}

function applyTranscript(
  state: LiveState,
  result: Extract<ServerEvent, { type: "transcription_completed" }>,
): LiveState {
  if (state.answer === "sent" || result.turn_index !== state.answerTurn) return state;
  if (!result.text) {
    return {
      ...state,
      ...EMPTY_ANSWER,
      notice: "No speech was heard. Check your microphone and record again, or type your answer.",
    };
  }
  return {
    ...state,
    answer: "review",
    partial: "",
    countdown: null,
    draft: result.text,
    draftSource: "voice",
    lowConfidence: result.low_confidence,
    autoSubmit: result.auto_submit_seconds > 0 && state.mode === "voice" ? result.auto_submit_seconds : null,
  };
}

function applyError(state: LiveState, code: string, message: string): LiveState {
  const next = { ...state, notice: message };
  if (code === "voice_unavailable") return { ...next, ...EMPTY_ANSWER, mode: "text" };
  if (code === "transcription_failed") return { ...next, ...EMPTY_ANSWER };
  if (code === "invalid_state" && isRecording(state)) return { ...next, ...EMPTY_ANSWER };
  return next;
}

// --- Derived values ------------------------------------------------------------------------

export type Status = "connecting" | "speaking" | "listening" | "processing" | "waiting" | "failed";

/** The one thing the candidate should know right now. */
export function statusOf(state: LiveState): Status {
  if (state.connection !== "open" || !state.interview) return "connecting";
  if (state.playback === "playing") return "speaking";
  if (state.answer === "listening") return "listening";
  if (hasStalled(state)) return "failed";
  if (state.answer === "opening" || state.answer === "transcribing" || state.answer === "sent") return "processing";
  if (state.playback === "loading" || state.interview.open_turn === null) return "processing";
  return "waiting";
}

/** The server gave up on a step after an error. The candidate can ask it to try again. */
export const hasStalled = (state: LiveState) =>
  state.interview?.open_turn === null && state.interview.error !== null && !state.finished;

export function questionOf(state: LiveState): { turn: number; text: string; stage: string } | null {
  if (state.upcoming) {
    return { ...state.upcoming, stage: state.interview?.current_stage ?? "" };
  }
  const turns = state.interview?.turns ?? [];
  const turn = turns.find((item) => item.turn_index === state.interview?.open_turn) ?? turns.at(-1);
  return turn ? { turn: turn.turn_index, text: turn.text, stage: turn.stage } : null;
}

/** Whether the microphone should open by itself now that the question has been heard. */
export const shouldAutoListen = (state: LiveState, handsFree: boolean) =>
  handsFree &&
  state.mode === "voice" &&
  state.connection === "open" &&
  state.answer === "idle" &&
  state.playback === "idle" &&
  !state.finished &&
  state.interview?.open_turn != null &&
  state.interview.open_turn === state.answerTurn &&
  state.listenedTurn !== state.answerTurn;
