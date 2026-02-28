export type ApplicationStatus = "applied" | "flagged" | "skipped";

export interface User {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
}

export interface ApplicationRecord {
  id: string;
  user_id: string;
  job_title: string;
  company: string;
  platform: "linkedin" | "jobstreet" | "fastjobs";
  status: ApplicationStatus;
  cover_letter: string | null;
  applied_at: string;
  job_url: string;
}

export interface AgentRunResult {
  applied: number;
  flagged: number;
  skipped: number;
  errors: number;
  alerts: string[];
  items: ApplicationRecord[];
}

export interface Stats {
  totalApplied: number;
  totalFlagged: number;
  totalSkipped: number;
  successRate: number;
  platformBreakdown: Record<string, number>;
}

export interface ProfileInput {
  cv_text: string;
  skills: string[];
  work_history: unknown[];
  personal_details: Record<string, unknown>;
}

export interface PreferencesInput {
  job_titles: string[];
  salary_min: number;
  salary_max: number;
  location: string;
  job_type: string;
  industries_to_avoid: string[];
}

export interface UserProfileRecord extends ProfileInput {
  user_id: string;
}

export interface JobPreferencesRecord extends PreferencesInput {
  user_id: string;
}

export interface UserContextResponse {
  user: User;
  profile: UserProfileRecord | null;
  preferences: JobPreferencesRecord | null;
}
