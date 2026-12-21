"use client";

import Link from "next/link";
import { useState } from "react";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Button, buttonClass, Loading, Notice } from "@/components/ui";
import { api, messageOf } from "@/lib/api";
import { formatDate, plural } from "@/lib/format";
import type { InterviewSummary, SessionStatus } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const NEXT: Record<SessionStatus, { label: string; path: string; status: string }> = {
  created: { label: "Continue setup", path: "/prepare", status: "Not started" },
  planning: { label: "Continue setup", path: "/prepare", status: "Not started" },
  ready: { label: "Start", path: "/prepare", status: "Ready to start" },
  in_progress: { label: "Resume", path: "", status: "In progress" },
  finalizing: { label: "Check report", path: "/complete", status: "Writing report" },
  completed: { label: "See report", path: "/report", status: "Complete" },
};

export function History() {
  const { data: interviews, error, reload, replace } = useResource(api.interviews);
  const [target, setTarget] = useState<InterviewSummary | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  const remove = async (interview: InterviewSummary) => {
    setTarget(null);
    setFailure(null);
    try {
      await api.deleteInterview(interview.id);
      replace((interviews ?? []).filter((item) => item.id !== interview.id));
    } catch (problem) {
      setFailure(messageOf(problem));
    }
  };

  if (error) {
    return (
      <div className="mt-6">
        <Notice kind="error" action={<Button onClick={reload}>Try again</Button>}>
          {error}
        </Notice>
      </div>
    );
  }
  if (!interviews) return <Loading>Loading your interviews</Loading>;
  if (interviews.length === 0) {
    return (
      <div className="mt-6 grid justify-items-start gap-5">
        <p className="text-lg text-muted">Interviews you create in this browser appear here, with their reports.</p>
        <Link href="/new" className={buttonClass()}>
          Set up an interview
        </Link>
      </div>
    );
  }

  return (
    <>
      {failure && (
        <div className="mt-6">
          <Notice kind="error">{failure}</Notice>
        </div>
      )}
      <ul className="mt-8 border-t border-line">
        {interviews.map((interview) => {
          const next = NEXT[interview.status];
          return (
            <li
              key={interview.id}
              className="grid items-center gap-x-6 gap-y-3 border-b border-line py-5 sm:grid-cols-[minmax(0,1fr)_7rem_auto]"
            >
              <div className="min-w-0">
                <h2 className="text-lg break-words">{interview.target_role}</h2>
                <p className="text-muted">
                  {interview.interview_type_label}, {plural(interview.duration_minutes, "minute")}
                  {interview.demo && ", demo"}
                </p>
                <p className="text-muted">
                  {formatDate(interview.created_at)}. {next.status}.
                </p>
              </div>
              <p className="tabular-nums">
                {interview.overall_score !== null ? (
                  <>
                    <strong className="text-2xl">{interview.overall_score.toFixed(1)}</strong>{" "}
                    <span className="text-muted">of 5</span>
                  </>
                ) : (
                  interview.status === "completed" && <span className="text-muted">Not scored</span>
                )}
              </p>
              <div className="flex gap-2">
                <Link href={`/interview/${interview.id}${next.path}`} className={buttonClass("secondary")}>
                  {next.label}
                </Link>
                <Button
                  tone="quiet"
                  onClick={() => setTarget(interview)}
                  aria-label={`Delete the ${interview.target_role} interview from ${formatDate(interview.created_at)}`}
                >
                  Delete
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
      <ConfirmDialog
        open={target !== null}
        title="Delete this interview?"
        confirm="Delete interview"
        cancel="Keep it"
        onConfirm={() => target && void remove(target)}
        onCancel={() => setTarget(null)}
      >
        Its answers, scores, report and any saved recordings are deleted for good. This can&apos;t be undone.
      </ConfirmDialog>
    </>
  );
}
