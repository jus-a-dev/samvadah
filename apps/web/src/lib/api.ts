import type {
  AppConfig,
  Interview,
  InterviewCreate,
  InterviewReport,
  InterviewSummary,
  Quota,
  Resume,
} from "./types";

/**
 * Where the API lives. "same-origin" is for deployments behind one address.
 * Otherwise it is port 8000 on whatever host the page was opened from, because the session
 * cookie is only sent when both hosts match (localhost and 127.0.0.1 do not).
 */
function apiOrigin(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL;
  if (configured === "same-origin") return window.location.origin;
  if (configured) return configured.replace(/\/$/, "");
  return `${window.location.protocol}//${window.location.hostname}:8000`;
}

export const apiUrl = (path: string) => `${apiOrigin()}/api${path}`;
export const socketUrl = (id: string) => `${apiOrigin().replace(/^http/, "ws")}/api/ws/interviews/${id}`;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(apiUrl(path), { credentials: "include", ...init });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("The interview server can't be reached. Check that it is running, then try again.", 0);
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = typeof body?.detail === "string" ? body.detail : "Something went wrong. Please try again.";
    throw new ApiError(detail, response.status);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const api = {
  config: () => request<AppConfig>("/config"),
  quota: (minutes: number, signal?: AbortSignal) =>
    request<Quota>(`/quota?duration_minutes=${minutes}`, { signal }),
  uploadResume(file: File) {
    const body = new FormData();
    body.append("file", file);
    return request<Resume>("/resumes", { method: "POST", body });
  },
  saveJobDescription: (text: string) => post<{ id: string; truncated: boolean }>("/job-descriptions", { text }),
  createInterview: (body: InterviewCreate) => post<Interview>("/interviews", body),
  interviews: () => request<InterviewSummary[]>("/interviews"),
  interview: (id: string) => request<Interview>(`/interviews/${id}`),
  plan: (id: string) => post<Interview>(`/interviews/${id}/plan`),
  start: (id: string) => post<Interview>(`/interviews/${id}/start`, { consent: true }),
  deleteInterview: (id: string) => request<void>(`/interviews/${id}`, { method: "DELETE" }),
  deleteAudio: (id: string) => request<void>(`/interviews/${id}/audio`, { method: "DELETE" }),
  report: (id: string) => request<InterviewReport>(`/interviews/${id}/report`),
  retryReport: (id: string) => post<InterviewReport>(`/interviews/${id}/report`),
  async questionAudio(id: string, turn: number, signal: AbortSignal): Promise<Blob> {
    const response = await fetch(apiUrl(`/interviews/${id}/questions/${turn}/audio`), {
      credentials: "include",
      signal,
    });
    if (!response.ok) throw new ApiError("The interviewer's voice is unavailable", response.status);
    return response.blob();
  },
};

export const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong. Please try again.";
