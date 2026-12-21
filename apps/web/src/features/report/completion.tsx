"use client";

import Link from "next/link";
import { useCallback, useEffect } from "react";
import { Button, buttonClass, Loading, Notice } from "@/components/ui";
import { useInterviewSocket } from "@/features/interview/use-interview-socket";
import { api } from "@/lib/api";
import { plural } from "@/lib/format";
import { useResource } from "@/lib/use-resource";

const END_REASONS: Record<string, string> = {
  time: "The time you set has been used.",
  completed: "The interviewer covered every planned topic.",
  ended_by_candidate: "You ended the interview early.",
};

export function Completion({ id }: { id: string }) {
  const load = useCallback(() => api.interview(id), [id]);
  const { data: interview, error, reload, replace } = useResource(load);
  // Staying connected also restarts a report that was interrupted by a server restart.
  const { state, send } = useInterviewSocket(id, "text");
  const live = state.interview;

  useEffect(() => {
    if (live) replace(live);
  }, [live, replace]);

  if (error) {
    return (
      <Notice kind="error" action={<Button onClick={reload}>Try again</Button>}>
        {error}
      </Notice>
    );
  }
  if (!interview) return <Loading>Loading your interview</Loading>;
  if (interview.status !== "completed" && interview.status !== "finalizing") {
    return (
      <Notice
        action={
          <Link href={`/interview/${id}`} className={buttonClass()}>
            Continue
          </Link>
        }
      >
        This interview isn&apos;t finished yet.
      </Notice>
    );
  }

  const answered = interview.turns.filter((turn) => turn.answer !== null && !turn.skipped).length;
  const ready = interview.status === "completed";
  return (
    <div className="grid gap-8">
      <div>
        <h1 className="text-4xl">Interview complete</h1>
        <p className="mt-3 text-lg text-pretty">
          You answered {plural(answered, "question")} for {interview.target_role}.{" "}
          {END_REASONS[interview.end_reason ?? ""]}
        </p>
      </div>
      {ready ? (
        <div className="flex flex-wrap gap-3">
          <Link href={`/interview/${id}/report`} className={buttonClass()}>
            See your report
          </Link>
          <Link href="/new" className={buttonClass("secondary")}>
            Set up another interview
          </Link>
        </div>
      ) : interview.error ? (
        <Notice kind="error" action={<Button onClick={() => send({ type: "retry" })}>Try again</Button>}>
          The report couldn&apos;t be finished. Your answers are saved.
        </Notice>
      ) : (
        <p role="status" className="rounded-lg border-l-4 border-thinking bg-thinking-soft px-4 py-3">
          Writing your report. This can take a minute, and you can leave this page: it will be in History.
        </p>
      )}
    </div>
  );
}
