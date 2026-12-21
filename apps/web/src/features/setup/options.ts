import type { Difficulty, ExperienceLevel, InterviewType } from "@/lib/types";

export const INTERVIEW_TYPES: { value: InterviewType; label: string; subjects: string[] }[] = [
  {
    value: "technical",
    label: "Technical",
    subjects: ["Programming fundamentals", "Databases and SQL", "Operating systems", "Networking", "Testing"],
  },
  { value: "hr", label: "HR", subjects: ["Motivation", "Teamwork", "Handling conflict", "Career goals"] },
  { value: "resume", label: "Resume-based", subjects: ["Projects", "Work experience", "Technical decisions"] },
  {
    value: "dsa",
    label: "Data structures and algorithms",
    subjects: ["Arrays and strings", "Hashing", "Trees", "Graphs", "Dynamic programming", "Complexity analysis"],
  },
  {
    value: "machine_learning",
    label: "Machine learning",
    subjects: ["Model evaluation", "Feature engineering", "Overfitting", "Tree-based models", "Neural networks"],
  },
  {
    value: "generative_ai",
    label: "Generative AI and LLMs",
    subjects: ["Prompt design", "Retrieval (RAG)", "Fine-tuning", "LLM evaluation", "Agents and tools"],
  },
  {
    value: "system_design",
    label: "System design",
    subjects: ["API design", "Data modelling", "Caching", "Scalability", "Reliability"],
  },
  { value: "custom", label: "Custom", subjects: [] },
];

export const EXPERIENCE_LEVELS: { value: ExperienceLevel; label: string }[] = [
  { value: "student", label: "Student or intern" },
  { value: "entry", label: "Entry level (0 to 2 years)" },
  { value: "mid", label: "Mid level (3 to 5 years)" },
  { value: "senior", label: "Senior (6 or more years)" },
];

export const DIFFICULTIES: { value: Difficulty; label: string; hint: string }[] = [
  { value: "adaptive", label: "Adaptive", hint: "Gets harder or easier with your answers" },
  { value: "beginner", label: "Beginner", hint: "Definitions and basics" },
  { value: "intermediate", label: "Intermediate", hint: "Applying ideas to problems" },
  { value: "advanced", label: "Advanced", hint: "Trade-offs and edge cases" },
];

export const DURATIONS = [5, 10, 15, 20, 30, 45, 60];
export const MAX_SUBJECTS = 8;
