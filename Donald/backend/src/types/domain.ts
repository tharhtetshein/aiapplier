export type Platform = "linkedin" | "jobstreet" | "fastjobs";

export type ApplicationStatus = "applied" | "flagged" | "skipped";

export type ScoreDecision = "apply" | "flag" | "skip";

export interface User {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
}

export interface UserProfile {
  user_id: string;
  cv_text: string;
  skills: string[];
  work_history: unknown[];
  personal_details: Record<string, unknown>;
}

export interface JobPreferences {
  user_id: string;
  job_titles: string[];
  salary_min: number;
  salary_max: number;
  location: string;
  job_type: string;
  industries_to_avoid: string[];
}

export interface JobListing {
  jobTitle: string;
  company: string;
  description: string;
  requirements: string;
  url: string;
  platform: Platform;
  salary?: string;
  location?: string;
}

export interface ScoreResult {
  score: number;
  reason: string;
  decision: ScoreDecision;
}

export interface ApplicationRecord {
  id: string;
  user_id: string;
  job_title: string;
  company: string;
  platform: Platform;
  status: ApplicationStatus;
  cover_letter: string | null;
  applied_at: string;
  job_url: string;
}

export interface ApplicationErrorRecord {
  id: string;
  application_id: string;
  error_message: string;
  page_url: string | null;
  created_at: string;
}

export interface AgentRunResult {
  applied: number;
  flagged: number;
  skipped: number;
  errors: number;
  alerts: string[];
  items: ApplicationRecord[];
}

export interface ActionBookApplyResult {
  success: boolean;
  pageUrl?: string;
  requiresCaptcha?: boolean;
  requiresOtp?: boolean;
  paymentStepDetected?: boolean;
  message?: string;
}
