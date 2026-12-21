"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { Button, fieldClass, Notice } from "@/components/ui";
import { api, messageOf } from "@/lib/api";
import { plural } from "@/lib/format";
import { type AnswerMode, saveAnswerMode } from "@/lib/preferences";
import type { Difficulty, ExperienceLevel, InterviewType, Resume } from "@/lib/types";
import { useResource } from "@/lib/use-resource";
import { DIFFICULTIES, DURATIONS, EXPERIENCE_LEVELS, INTERVIEW_TYPES, MAX_SUBJECTS } from "./options";

interface Values {
  name: string;
  role: string;
  experience: ExperienceLevel;
  type: InterviewType;
  subjects: string[];
  focus: string;
  job: string;
  minutes: number;
  difficulty: Difficulty;
  mode: AnswerMode;
}

const DEFAULTS: Values = {
  name: "",
  role: "",
  experience: "entry",
  type: "technical",
  subjects: [],
  focus: "",
  job: "",
  minutes: 15,
  difficulty: "adaptive",
  mode: "voice",
};

type Errors = Partial<Record<"name" | "role" | "resume" | "subjects" | "job", string>>;

function validate(values: Values, resume: Resume | null): Errors {
  const errors: Errors = {};
  if (!values.name.trim()) errors.name = "Enter your name.";
  if (!values.role.trim()) errors.role = "Enter the role you're preparing for.";
  if (values.type === "resume" && !resume) errors.resume = "A resume-based interview needs your resume.";
  if (values.type === "custom" && values.subjects.length === 0 && !values.focus.trim()) {
    errors.subjects = "Add at least one subject, or describe the focus below.";
  }
  const job = values.job.trim();
  if (job && job.length < 20) errors.job = "Paste more of the job description, or leave it empty.";
  return errors;
}

export function SetupForm() {
  const router = useRouter();
  const { data: config, error: configError } = useResource(api.config);
  const [values, setValues] = useState(DEFAULTS);
  const [resume, setResume] = useState<Resume | null>(null);
  const [errors, setErrors] = useState<Errors>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const form = useRef<HTMLFormElement>(null);

  const set = <K extends keyof Values>(key: K, value: Values[K]) =>
    setValues((current) => ({ ...current, [key]: value }));
  const type = INTERVIEW_TYPES.find((item) => item.value === values.type);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const found = validate(values, resume);
    setErrors(found);
    setFailure(null);
    const first = Object.keys(found)[0];
    if (first) {
      form.current?.querySelector<HTMLElement>(`#${first}`)?.focus();
      return;
    }
    setSaving(true);
    try {
      const job = values.job.trim() ? await api.saveJobDescription(values.job.trim()) : null;
      const interview = await api.createInterview({
        candidate_name: values.name,
        target_role: values.role,
        experience_level: values.experience,
        interview_type: values.type,
        subjects: values.subjects,
        custom_focus: values.focus,
        duration_minutes: values.minutes,
        difficulty: values.difficulty,
        language: "en",
        resume_id: resume?.id ?? null,
        job_description_id: job?.id ?? null,
      });
      saveAnswerMode(values.mode);
      router.push(`/interview/${interview.id}/prepare`);
    } catch (error) {
      setFailure(messageOf(error));
      setSaving(false);
    }
  };

  return (
    <form ref={form} onSubmit={submit} noValidate className="mt-8 grid gap-12">
      {configError && <Notice kind="error">{configError}</Notice>}
      {config && config.missing_keys.length > 0 && (
        <Notice kind="error">
          The server is missing {config.missing_keys.join(" and ")}. Add {config.missing_keys.length > 1 ? "them" : "it"}{" "}
          to the server&apos;s .env file and restart it before starting an interview.
        </Notice>
      )}
      {config?.demo && (
        <Notice>Demo mode: questions, transcripts and scores are scripted. No AI service is used.</Notice>
      )}

      <Section title="About you">
        <div className="grid gap-5 sm:grid-cols-2">
          <Field id="name" label="Your name" error={errors.name}>
            <input
              id="name"
              className={fieldClass}
              autoComplete="name"
              maxLength={120}
              value={values.name}
              onChange={(event) => set("name", event.target.value)}
              {...describe("name", errors.name)}
            />
          </Field>
          <Field id="role" label="Target role" error={errors.role}>
            <input
              id="role"
              className={fieldClass}
              placeholder="Data analyst"
              maxLength={120}
              value={values.role}
              onChange={(event) => set("role", event.target.value)}
              {...describe("role", errors.role)}
            />
          </Field>
          <Field id="experience" label="Experience">
            <select
              id="experience"
              className={fieldClass}
              value={values.experience}
              onChange={(event) => set("experience", event.target.value as ExperienceLevel)}
            >
              {EXPERIENCE_LEVELS.map((level) => (
                <option key={level.value} value={level.value}>
                  {level.label}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <ResumeField
          resume={resume}
          onChange={setResume}
          error={errors.resume}
          maxBytes={config?.resume_max_bytes ?? 5 * 1024 * 1024}
          maxPages={config?.resume_max_pages ?? 12}
        />
        <Field id="job" label="Job description (optional)" error={errors.job}>
          <textarea
            id="job"
            rows={4}
            className={fieldClass}
            maxLength={20_000}
            placeholder="Paste the job posting to be asked about its requirements"
            value={values.job}
            onChange={(event) => set("job", event.target.value)}
            {...describe("job", errors.job)}
          />
        </Field>
      </Section>

      <Section title="The interview">
        <Choices
          legend="Type"
          name="type"
          options={INTERVIEW_TYPES}
          value={values.type}
          onChange={(value) => setValues((current) => ({ ...current, type: value, subjects: [] }))}
          columns="sm:grid-cols-2"
        />
        <SubjectField
          key={values.type}
          suggestions={type?.subjects ?? []}
          subjects={values.subjects}
          onChange={(subjects) => set("subjects", subjects)}
          error={errors.subjects}
        />
        <Field id="focus" label="Anything else to focus on? (optional)">
          <textarea
            id="focus"
            rows={2}
            maxLength={1000}
            className={fieldClass}
            placeholder="I struggle to explain trade-offs"
            value={values.focus}
            onChange={(event) => set("focus", event.target.value)}
          />
        </Field>
        <Choices
          legend="Difficulty"
          name="difficulty"
          options={DIFFICULTIES}
          value={values.difficulty}
          onChange={(value) => set("difficulty", value)}
          columns="sm:grid-cols-2"
        />
        <Field id="minutes" label="Length">
          <select
            id="minutes"
            className={`${fieldClass} sm:w-60`}
            value={values.minutes}
            onChange={(event) => set("minutes", Number(event.target.value))}
          >
            {DURATIONS.map((minutes) => (
              <option key={minutes} value={minutes}>
                {minutes} minutes
              </option>
            ))}
          </select>
        </Field>
        <Choices
          legend="How will you answer?"
          name="mode"
          options={[
            { value: "voice", label: "By voice", hint: "You can switch to typing at any time" },
            { value: "text", label: "By typing", hint: "The interviewer still speaks" },
          ]}
          value={values.mode}
          onChange={(value) => set("mode", value)}
          columns="sm:grid-cols-2"
        />
        <p className="text-muted">Interviews are in English.</p>
      </Section>

      <div className="grid gap-4">
        <QuotaNotice minutes={values.minutes} />
        {failure && <Notice kind="error">{failure}</Notice>}
        <Button type="submit" disabled={saving || !config} className="justify-self-start">
          {saving ? "Saving" : "Continue"}
        </Button>
      </div>
    </form>
  );
}

const describe = (id: string, error?: string) =>
  error ? { "aria-invalid": true, "aria-describedby": `${id}-error` } : {};

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-6">
      <h2 className="border-b border-line pb-2 text-xl">{title}</h2>
      {children}
    </section>
  );
}

function Field({ id, label, error, children }: { id: string; label: string; error?: string; children: ReactNode }) {
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      {children}
      <FieldError id={id}>{error}</FieldError>
    </div>
  );
}

function FieldError({ id, children }: { id: string; children?: string }) {
  return children ? (
    <p id={`${id}-error`} className="text-danger">
      {children}
    </p>
  ) : null;
}

interface ChoicesProps<T extends string> {
  legend: string;
  name: string;
  options: { value: T; label: string; hint?: string }[];
  value: T;
  onChange: (value: T) => void;
  columns: string;
}

function Choices<T extends string>({ legend, name, options, value, onChange, columns }: ChoicesProps<T>) {
  return (
    <fieldset>
      <legend className="mb-2 font-medium">{legend}</legend>
      <div className={`grid gap-2 ${columns}`}>
        {options.map((option) => (
          <label
            key={option.value}
            className="flex items-start gap-3 rounded-lg border border-field bg-surface px-3 py-2.5 has-checked:border-interviewer has-checked:bg-interviewer-soft has-focus-visible:outline-3 has-focus-visible:outline-offset-2 has-focus-visible:outline-interviewer"
          >
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={option.value === value}
              onChange={() => onChange(option.value)}
              className="mt-1 size-4 shrink-0 accent-interviewer outline-none"
            />
            <span>
              {option.label}
              {option.hint && <span className="block text-sm text-muted">{option.hint}</span>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

interface SubjectFieldProps {
  suggestions: string[];
  subjects: string[];
  onChange: (subjects: string[]) => void;
  error?: string;
}

function SubjectField({ suggestions, subjects, onChange, error }: SubjectFieldProps) {
  const [draft, setDraft] = useState("");
  const full = subjects.length >= MAX_SUBJECTS;
  const has = (subject: string) => subjects.some((item) => item.toLowerCase() === subject.toLowerCase());

  const add = (subject: string) => {
    const clean = subject.trim();
    if (clean && !full && !has(clean)) onChange([...subjects, clean]);
    setDraft("");
  };
  const toggle = (subject: string) =>
    has(subject) ? onChange(subjects.filter((item) => item !== subject)) : add(subject);
  const shown = [...suggestions, ...subjects.filter((subject) => !suggestions.includes(subject))];

  return (
    <div className="grid gap-2">
      <label htmlFor="subjects" className="font-medium">
        Subjects
      </label>
      <p className="text-muted">
        Choose up to {MAX_SUBJECTS}
        {suggestions.length > 0 && ", or none to let the interviewer decide"}.
      </p>
      {shown.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {shown.map((subject) => (
            <button
              key={subject}
              type="button"
              aria-pressed={has(subject)}
              disabled={full && !has(subject)}
              onClick={() => toggle(subject)}
              className="min-h-11 rounded-full border border-field bg-surface px-4 disabled:opacity-50 aria-pressed:border-interviewer aria-pressed:bg-interviewer aria-pressed:text-on-strong"
            >
              {subject}
            </button>
          ))}
        </div>
      )}
      <div className="flex gap-2">
        <input
          id="subjects"
          className={`${fieldClass} sm:max-w-80`}
          placeholder="Add your own"
          maxLength={60}
          disabled={full}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={() => add(draft)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add(draft);
            }
          }}
          {...describe("subjects", error)}
        />
        <Button tone="secondary" onClick={() => add(draft)} disabled={full || !draft.trim()}>
          Add
        </Button>
      </div>
      <FieldError id="subjects">{error}</FieldError>
    </div>
  );
}

interface ResumeFieldProps {
  resume: Resume | null;
  onChange: (resume: Resume | null) => void;
  error?: string;
  maxBytes: number;
  maxPages: number;
}

function ResumeField({ resume, onChange, error, maxBytes, maxPages }: ResumeFieldProps) {
  const [uploading, setUploading] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const megabytes = Math.round(maxBytes / 1024 / 1024);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    onChange(null);
    setFailure(null);
    if (file.size > maxBytes) {
      setFailure(`This file is larger than ${megabytes} MB.`);
      return;
    }
    setUploading(true);
    try {
      onChange(await api.uploadResume(file));
    } catch (problem) {
      setFailure(messageOf(problem));
    } finally {
      setUploading(false);
    }
  };

  const problem = failure ?? (resume ? undefined : error);
  return (
    <div className="grid gap-1.5">
      <label htmlFor="resume" className="font-medium">
        Resume (optional)
      </label>
      <input
        id="resume"
        type="file"
        accept="application/pdf,.pdf"
        disabled={uploading}
        onChange={(event) => void upload(event.target.files?.[0])}
        className="w-full rounded-lg border border-field bg-surface p-2 file:mr-3 file:min-h-9 file:rounded file:border-0 file:bg-interviewer-soft file:px-3 file:font-medium file:text-ink"
        {...describe("resume", problem)}
      />
      <p role="status" className="text-muted">
        {uploading
          ? "Reading your resume"
          : resume
            ? `Read ${plural(resume.page_count, "page")} from ${resume.filename}.${resume.truncated ? " It's long, so only the first part is used for planning." : ""}`
            : `PDF, up to ${megabytes} MB and ${maxPages} pages. Only its text is kept.`}
      </p>
      <FieldError id="resume">{problem}</FieldError>
    </div>
  );
}

function QuotaNotice({ minutes }: { minutes: number }) {
  const [enough, setEnough] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    api.quota(minutes, controller.signal).then(
      (quota) => setEnough(quota.enough),
      () => undefined, // Only a warning. The server handles a real shortage during the interview.
    );
    return () => controller.abort();
  }, [minutes]);
  return enough ? null : (
    <Notice kind="warning">
      Today&apos;s free AI quota may not cover {minutes} minutes. If it runs out, the interview continues with planned
      questions, but some answers may not be scored. A shorter interview is safer.
    </Notice>
  );
}
