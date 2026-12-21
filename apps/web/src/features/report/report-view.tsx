"use client";

import { useCallback, useState } from "react";
import { Button, buttonClass, Loading, Notice, ScoreMeter } from "@/components/ui";
import { api, apiUrl, messageOf } from "@/lib/api";
import { formatDate, formatScore, plural } from "@/lib/format";
import type { AnswerReport, InterviewReport, TopicReport } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

/** In the order they are shown. */
const DIMENSIONS = {
  correctness: "Correctness",
  conceptual_depth: "Conceptual depth",
  practical_application: "Practical application",
  problem_solving: "Problem solving",
  communication: "Communication",
};

const ANSWER_STATUS: Record<string, string> = {
  partial: "Partly answered",
  unclear: "Unclear answer",
  off_topic: "Off topic",
  no_answer: "No answer given",
};

export function ReportView({ id }: { id: string }) {
  const load = useCallback(() => api.report(id), [id]);
  const { data: report, error, reload, replace } = useResource(load);

  if (error) {
    return (
      <Notice kind="error" action={<Button onClick={reload}>Try again</Button>}>
        {error}
      </Notice>
    );
  }
  if (!report) return <Loading>Loading your report</Loading>;

  return (
    <article className="grid gap-14">
      <header>
        <div className="flex flex-wrap items-start justify-between gap-5">
          <div>
            <h1 className="text-3xl sm:text-4xl">{report.candidate_name}</h1>
            <p className="mt-1 text-lg">
              {report.interview_type}, {report.target_role}
            </p>
          </div>
          <a href={apiUrl(`/interviews/${id}/report.pdf`)} className={buttonClass()}>
            Download PDF
          </a>
        </div>
        <p className="mt-3 text-muted">
          {formatDate(report.interview_date)}. {report.actual_minutes < 1 ? "Under 1" : Math.round(report.actual_minutes)} of{" "}
          {report.configured_minutes} minutes used. {report.completion_status}. {plural(report.questions_answered, "answer")} to{" "}
          {plural(report.questions_asked, "question")}
          {report.questions_skipped > 0 && `, ${report.questions_skipped} skipped`}.
        </p>
      </header>

      {report.demo && <Notice>Demo mode: these scores are scripted and mean nothing about your answers.</Notice>}

      <div className="grid gap-x-16 gap-y-12 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <section aria-labelledby="overall">
          <h2 id="overall" className="text-xl">
            Overall
          </h2>
          <p className="mt-2 flex items-baseline gap-3">
            <span className="text-6xl font-semibold">{formatScore(report.overall_score)}</span>
            {report.overall_score !== null && <span className="text-xl text-muted">out of 5</span>}
          </p>
          {report.narrative_available ? (
            <p className="mt-5 max-w-prose text-lg leading-relaxed text-pretty">{report.performance_summary}</p>
          ) : (
            <RetrySummary id={id} onDone={replace} />
          )}
          <p className="mt-5 max-w-prose text-muted">{report.disclaimer}</p>
          <Caveats report={report} />
        </section>
        <section aria-labelledby="competencies">
          <h2 id="competencies" className="text-xl">
            Competencies
          </h2>
          <div className="mt-5 grid gap-6">
            {report.competencies.map((item) => (
              <ScoreMeter
                key={item.key}
                label={item.label}
                score={item.score}
                detail={item.score === null ? undefined : `From ${plural(item.answers_counted, "answer")}`}
              />
            ))}
          </div>
        </section>
      </div>

      <section aria-labelledby="topics">
        <h2 id="topics" className="text-2xl">
          Topic by topic
        </h2>
        {report.topics.length === 0 && (
          <p className="mt-3 text-muted">No topics were covered before the interview ended.</p>
        )}
        <div className="mt-6 grid gap-12">
          {report.topics.map((topic) => (
            <Topic key={topic.topic} topic={topic} />
          ))}
        </div>
      </section>

      <Recommendations report={report} />

      {report.unscored.length > 0 && (
        <section aria-labelledby="unscored">
          <h2 id="unscored" className="text-2xl">
            Not scored
          </h2>
          <p className="mt-2 text-muted">Your introduction and closing remarks are kept for reference only.</p>
          <div className="mt-4 grid gap-2">
            {report.unscored.map((answer) => (
              <Answer key={answer.turn_index} answer={answer} />
            ))}
          </div>
        </section>
      )}
    </article>
  );
}

function RetrySummary({ id, onDone }: { id: string; onDone: (report: InterviewReport) => void }) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const retry = async () => {
    setBusy(true);
    setFailure(null);
    try {
      const report = await api.retryReport(id);
      onDone(report);
      if (!report.narrative_available) setFailure("The AI service is still unavailable. Try again later.");
    } catch (error) {
      setFailure(messageOf(error));
    }
    setBusy(false);
  };
  return (
    <div className="mt-5">
      <Notice
        kind="warning"
        action={
          <Button onClick={retry} disabled={busy}>
            {busy ? "Writing" : "Write it now"}
          </Button>
        }
      >
        {failure ?? "The written summary and recommendations couldn't be generated. The scores below are unaffected."}
      </Notice>
    </div>
  );
}

function Caveats({ report }: { report: InterviewReport }) {
  if (report.answers_flagged === 0 && report.answers_unevaluated === 0) return null;
  return (
    <ul className="mt-4 grid max-w-prose list-disc gap-1 pl-5 text-muted">
      {report.answers_flagged > 0 && (
        <li>
          {plural(report.answers_flagged, "answer")} had an unreliable transcript, shown below but not counted in any
          score.
        </li>
      )}
      {report.answers_unevaluated > 0 && (
        <li>{plural(report.answers_unevaluated, "answer")} could not be assessed because the AI service was unavailable.</li>
      )}
    </ul>
  );
}

function Topic({ topic }: { topic: TopicReport }) {
  return (
    <div>
      <h3 className="sr-only">{topic.topic}</h3>
      <div className="text-xl">
        <ScoreMeter label={topic.topic} score={topic.score} />
      </div>
      <div className="mt-5 grid gap-x-12 gap-y-5 sm:grid-cols-2">
        <Points title="Strengths" items={topic.strengths} />
        <Points title="To improve" items={topic.improvements} />
      </div>
      <div className="mt-5 grid gap-2">
        {topic.answers.map((answer) => (
          <Answer key={answer.turn_index} answer={answer} />
        ))}
      </div>
    </div>
  );
}

function Points({ title, items, level: Heading = "h4" }: { title: string; items: string[]; level?: "h3" | "h4" }) {
  if (items.length === 0) return null;
  return (
    <div>
      <Heading className="font-semibold">{title}</Heading>
      <ul className="mt-1.5 grid list-disc gap-1 pl-5 text-pretty">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

function Answer({ answer }: { answer: AnswerReport }) {
  const flags = [
    answer.skipped && "Skipped",
    answer.status && ANSWER_STATUS[answer.status],
    answer.needs_review && "Unreliable transcript, not counted",
    answer.corrected && "Transcript corrected by you",
  ].filter(Boolean);
  const scored = Object.entries(DIMENSIONS).flatMap(([key, label]) => {
    const dimension = answer.dimensions[key];
    return dimension && dimension.score !== null ? [{ key, label, ...dimension }] : [];
  });

  return (
    <details className="rounded-lg border border-line bg-surface">
      <summary className="px-4 py-3">
        <span className="font-medium">{answer.question}</span>
        <span className="ml-2 text-muted">
          {answer.score !== null && `${answer.score.toFixed(1)} out of 5`}
          {answer.score === null && answer.skipped && "Skipped"}
        </span>
      </summary>
      <div className="grid gap-5 border-t border-line px-4 py-4">
        {!answer.skipped && (
          <blockquote className="max-w-prose border-l-4 border-candidate pl-4 break-words">{answer.answer}</blockquote>
        )}
        {flags.length > 0 && <p className="text-muted">{flags.join(". ")}.</p>}
        {answer.summary && <p className="max-w-prose text-pretty">{answer.summary}</p>}
        {scored.length > 0 && (
          <dl className="grid gap-5 sm:grid-cols-2">
            {scored.map((dimension) => (
              <div key={dimension.key}>
                <dt className="font-semibold">
                  {dimension.label}: {dimension.score} out of 5
                </dt>
                <dd className="mt-1 grid gap-1.5 text-pretty">
                  <p>{dimension.explanation}</p>
                  {dimension.evidence && <p className="text-muted">You said: “{dimension.evidence}”</p>}
                  {dimension.gaps.length > 0 && <p className="text-muted">Missing: {dimension.gaps.join("; ")}</p>}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </div>
    </details>
  );
}

function Recommendations({ report }: { report: InterviewReport }) {
  const advice = report.recommendations;
  const learning = advice.learning_topics.map((item) => `${item.topic}: ${item.reason}`);
  const groups = [advice.concepts_to_revise, learning, advice.practice_questions, advice.strengths_to_build_on];
  if (groups.every((group) => group.length === 0)) return null;
  return (
    <section aria-labelledby="next">
      <h2 id="next" className="text-2xl">
        What to do next
      </h2>
      <div className="mt-5 grid gap-x-12 gap-y-8 sm:grid-cols-2">
        <Points level="h3" title="Revise" items={advice.concepts_to_revise} />
        <Points level="h3" title="Learn" items={learning} />
        <Points level="h3" title="Practise answering" items={advice.practice_questions} />
        <Points level="h3" title="Build on" items={advice.strengths_to_build_on} />
      </div>
    </section>
  );
}
