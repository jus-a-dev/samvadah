import type { ComponentProps, ReactNode } from "react";

type Tone = "primary" | "answer" | "secondary" | "quiet" | "danger";

const TONES: Record<Tone, string> = {
  primary: "bg-interviewer text-on-strong hover:opacity-90",
  answer: "bg-candidate text-on-strong hover:opacity-90",
  secondary: "border border-field bg-surface text-ink hover:border-ink",
  quiet: "text-ink underline decoration-field underline-offset-4 hover:decoration-ink",
  danger: "bg-danger text-on-strong hover:opacity-90",
};

export const buttonClass = (tone: Tone = "primary") =>
  `inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-4 py-2 text-center font-medium leading-tight transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${TONES[tone]}`;

export function Button({ tone, className = "", ...props }: ComponentProps<"button"> & { tone?: Tone }) {
  return <button type="button" className={`${buttonClass(tone)} ${className}`} {...props} />;
}

export const fieldClass =
  "w-full rounded-lg border border-field bg-surface px-3 py-2.5 text-ink aria-invalid:border-danger";

const NOTICES = {
  info: "border-interviewer bg-interviewer-soft",
  warning: "border-thinking bg-thinking-soft",
  error: "border-danger bg-danger-soft",
};

export function Notice({
  kind = "info",
  children,
  action,
}: {
  kind?: keyof typeof NOTICES;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div
      role={kind === "error" ? "alert" : undefined}
      className={`flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-lg border-l-4 px-4 py-3 ${NOTICES[kind]}`}
    >
      <div className="min-w-0 flex-1 basis-64">{children}</div>
      {action}
    </div>
  );
}

export function Loading({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="py-16 text-center text-muted">
      {children}
    </p>
  );
}

/** One score from 1 to 5. The number is always printed, so the bar never carries meaning alone. */
export function ScoreMeter({ label, score, detail }: { label: string; score: number | null; detail?: string }) {
  return (
    <div className="grid grid-cols-[1fr_auto] items-baseline gap-x-4 gap-y-1.5">
      <span className="font-medium">{label}</span>
      <span className="tabular-nums">
        {score === null ? <span className="text-muted">Not scored</span> : <strong>{score.toFixed(1)}</strong>}
      </span>
      <div aria-hidden className="col-span-2 h-2 overflow-hidden rounded-r bg-interviewer-soft">
        {score !== null && (
          <div className="h-full rounded-r bg-interviewer" style={{ width: `${((score - 1) / 4) * 100}%` }} />
        )}
      </div>
      {detail && <span className="col-span-2 text-sm text-muted">{detail}</span>}
    </div>
  );
}
