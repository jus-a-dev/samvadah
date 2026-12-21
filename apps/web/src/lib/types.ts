/** Shapes returned by the API. They mirror services/api/app/schemas. */

export type InterviewType =
  | "technical"
  | "hr"
  | "resume"
  | "dsa"
  | "machine_learning"
  | "generative_ai"
  | "system_design"
  | "custom";
export type ExperienceLevel = "student" | "entry" | "mid" | "senior";
export type Difficulty = "beginner" | "intermediate" | "advanced" | "adaptive";
export type SessionStatus = "created" | "planning" | "ready" | "in_progress" | "finalizing" | "completed";

export interface AppConfig {
  demo: boolean;
  missing_keys: string[];
  voice_input: boolean;
  voice_output: boolean;
  resume_max_bytes: number;
  resume_max_pages: number;
  audio_retention_hours: number;
  interview_retention_days: number;
  services: string[];
}

export interface Quota {
  requests_left_today: number | null;
  tokens_left_today: number | null;
  enough: boolean;
  estimated_requests: number;
}

export interface Resume {
  id: string;
  filename: string;
  page_count: number;
  characters: number;
  truncated: boolean;
}

export interface InterviewCreate {
  candidate_name: string;
  target_role: string;
  experience_level: ExperienceLevel;
  interview_type: InterviewType;
  subjects: string[];
  custom_focus: string;
  duration_minutes: number;
  difficulty: Difficulty;
  language: "en";
  resume_id: string | null;
  job_description_id: string | null;
}

export interface Stage {
  name: string;
  kind: "introduction" | "assessment" | "conclusion";
  duration_minutes: number;
  objective: string;
}

export interface Turn {
  turn_index: number;
  text: string;
  stage: string;
  answer: string | null;
  skipped: boolean;
}

export interface Interview {
  id: string;
  status: SessionStatus;
  candidate_name: string;
  target_role: string;
  interview_type: InterviewType;
  interview_type_label: string;
  difficulty: Difficulty;
  duration_minutes: number;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  end_reason: string | null;
  demo: boolean;
  error: string | null;
  stages: Stage[];
  current_stage: string;
  remaining_seconds: number;
  thinking: boolean;
  open_turn: number | null;
  turns: Turn[];
  pending_transcript: { text: string; confidence: number | null; low_confidence: boolean } | null;
  has_audio: boolean;
}

export interface InterviewSummary {
  id: string;
  status: SessionStatus;
  target_role: string;
  interview_type_label: string;
  duration_minutes: number;
  created_at: string;
  questions: number;
  overall_score: number | null;
  demo: boolean;
}

export interface DimensionReport {
  score: number | null;
  explanation: string;
  evidence: string;
  gaps: string[];
}

export interface AnswerReport {
  turn_index: number;
  question: string;
  difficulty: number;
  answer: string;
  source: string;
  skipped: boolean;
  corrected: boolean;
  needs_review: boolean;
  status: string | null;
  summary: string;
  score: number | null;
  dimensions: Record<string, DimensionReport>;
}

export interface TopicReport {
  topic: string;
  score: number | null;
  strengths: string[];
  improvements: string[];
  answers: AnswerReport[];
}

export interface InterviewReport {
  candidate_name: string;
  target_role: string;
  interview_type: string;
  interview_date: string;
  configured_minutes: number;
  actual_minutes: number;
  completion_status: string;
  demo: boolean;
  disclaimer: string;
  overall_score: number | null;
  performance_summary: string;
  narrative_available: boolean;
  questions_asked: number;
  questions_answered: number;
  questions_skipped: number;
  answers_flagged: number;
  answers_unevaluated: number;
  topics: TopicReport[];
  competencies: { key: string; label: string; score: number | null; answers_counted: number }[];
  recommendations: {
    concepts_to_revise: string[];
    learning_topics: { topic: string; reason: string }[];
    practice_questions: string[];
    strengths_to_build_on: string[];
  };
  unscored: AnswerReport[];
}
