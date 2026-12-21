"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Loading, Notice } from "@/components/ui";
import { openMicrophone, type Recording } from "@/features/interview/microphone";
import { api, messageOf } from "@/lib/api";
import { plural } from "@/lib/format";
import type { AppConfig, Interview } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export function Prepare({ id }: { id: string }) {
  const router = useRouter();
  const load = useCallback(async () => {
    const interview = await api.interview(id);
    // Planning again returns the existing plan, so reloading this page is safe.
    return interview.status === "created" || interview.status === "planning" ? api.plan(id) : interview;
  }, [id]);
  const { data: interview, error, reload } = useResource(load);
  const { data: config } = useResource(api.config);

  const elsewhere =
    interview?.status === "in_progress"
      ? `/interview/${id}`
      : interview?.status === "finalizing" || interview?.status === "completed"
        ? `/interview/${id}/complete`
        : null;
  useEffect(() => {
    if (elsewhere) router.replace(elsewhere);
  }, [elsewhere, router]);

  if (error) {
    return (
      <>
        <h1 className="mb-6 text-3xl">Your interview isn&apos;t planned yet</h1>
        <Notice kind="error" action={<Button onClick={reload}>Try again</Button>}>
          {error}
        </Notice>
      </>
    );
  }
  if (!interview || !config || elsewhere) {
    return <Loading>Planning your interview. This usually takes under a minute.</Loading>;
  }
  return <Ready interview={interview} config={config} />;
}

function Ready({ interview, config }: { interview: Interview; config: AppConfig }) {
  const router = useRouter();
  const [consent, setConsent] = useState(false);
  const [starting, setStarting] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const start = async () => {
    setStarting(true);
    setFailure(null);
    try {
      await api.start(interview.id);
      router.push(`/interview/${interview.id}`);
    } catch (error) {
      setFailure(messageOf(error));
      setStarting(false);
    }
  };

  return (
    <div className="grid gap-12">
      <div>
        <h1 className="text-3xl">Your interview is ready</h1>
        <p className="mt-2 text-lg text-muted">
          {interview.interview_type_label} for {interview.target_role}, about{" "}
          {plural(interview.duration_minutes, "minute")}
        </p>
      </div>

      <section>
        <h2 className="text-xl">What it will cover</h2>
        <ol className="mt-4 grid gap-4">
          {interview.stages.map((stage) => (
            <li key={stage.name} className="grid grid-cols-[1fr_auto] gap-x-6 border-l-4 border-interviewer pl-4">
              <span className="font-medium">{stage.name}</span>
              <span className="text-muted tabular-nums">{Math.max(1, Math.round(stage.duration_minutes))} min</span>
              <span className="text-pretty text-muted">{stage.objective}</span>
            </li>
          ))}
        </ol>
        <p className="mt-4 text-muted">The order and depth change with your answers.</p>
      </section>

      <MicrophoneCheck />

      <section>
        <h2 className="text-xl">Where your answers go</h2>
        <Privacy config={config} />
        <label className="mt-5 flex items-start gap-3">
          <input
            type="checkbox"
            checked={consent}
            onChange={(event) => setConsent(event.target.checked)}
            className="mt-0.5 size-5 shrink-0 accent-interviewer"
          />
          <span>I understand, and I agree to my answers being processed this way for this interview.</span>
        </label>
      </section>

      <div className="grid gap-4">
        {failure && <Notice kind="error">{failure}</Notice>}
        <Button onClick={start} disabled={!consent || starting} className="justify-self-start">
          {starting ? "Starting" : "Start interview"}
        </Button>
        {!consent && <p className="text-muted">Tick the box above to start.</p>}
      </div>
    </div>
  );
}

function Privacy({ config }: { config: AppConfig }) {
  const services = config.services.join(" and ");
  return (
    <ul className="mt-3 grid list-disc gap-1.5 pl-5 text-pretty">
      {config.demo ? (
        <li>Demo mode: nothing leaves this server, and the scores are scripted.</li>
      ) : (
        <li>
          Your voice, answers, and any resume or job description text are sent to {services} to run the interview.
        </li>
      )}
      <li>
        {config.audio_retention_hours > 0
          ? `Recordings are kept for ${plural(config.audio_retention_hours, "hour")}, then deleted.`
          : "Recordings are not saved. Transcripts and your report are."}
      </li>
      <li>
        {config.interview_retention_days > 0
          ? `Interviews are deleted after ${plural(config.interview_retention_days, "day")}, or sooner if you delete them from History.`
          : "You can delete the interview and everything in it from History."}
      </li>
    </ul>
  );
}

const SEGMENTS = 20;

function MicrophoneCheck() {
  const [level, setLevel] = useState(0);
  const [state, setState] = useState<"idle" | "opening" | "open">("idle");
  const [heard, setHeard] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const recording = useRef<Recording | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      recording.current?.stop();
    };
  }, []);

  const start = async () => {
    setState("opening");
    setFailure(null);
    try {
      const opened = await openMicrophone((_, loudness) => {
        setLevel(loudness);
        if (loudness > 0.45) setHeard(true);
      });
      if (!mounted.current) return opened.stop();
      recording.current = opened;
      setState("open");
    } catch (error) {
      setFailure(messageOf(error));
      setState("idle");
    }
  };
  const stop = () => {
    recording.current?.stop();
    recording.current = null;
    setLevel(0);
    setState("idle");
  };

  return (
    <section>
      <h2 className="text-xl">Check your microphone</h2>
      <p className="mt-2 text-muted">Nothing is recorded or sent during this check. Headphones prevent echo.</p>
      <div className="mt-4 flex flex-wrap items-center gap-4">
        <Button tone="secondary" onClick={state === "open" ? stop : start} disabled={state === "opening"}>
          {state === "open" ? "Stop check" : "Check microphone"}
        </Button>
        <div aria-hidden className="flex gap-1">
          {Array.from({ length: SEGMENTS }, (_, index) => (
            <span
              key={index}
              className={`h-6 w-1.5 rounded-full ${level * SEGMENTS > index ? "bg-candidate" : "bg-line"}`}
            />
          ))}
        </div>
        <p role="status">{heard ? "Your microphone works." : state === "open" ? "Say something." : ""}</p>
      </div>
      {failure && (
        <div className="mt-4">
          <Notice kind="warning">{failure}</Notice>
        </div>
      )}
    </section>
  );
}
