/** Choices remembered in this browser. Storage can be blocked, so failures are ignored. */

export type AnswerMode = "voice" | "text";

const KEY = "samvadah.answer-mode";

export function loadAnswerMode(): AnswerMode {
  try {
    return localStorage.getItem(KEY) === "text" ? "text" : "voice";
  } catch {
    return "voice";
  }
}

export function saveAnswerMode(mode: AnswerMode): void {
  try {
    localStorage.setItem(KEY, mode);
  } catch {
    // The choice then lasts only until the page is reloaded.
  }
}
