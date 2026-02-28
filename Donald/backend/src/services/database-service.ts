import { supabase } from "../lib/supabase.js";
import {
  ApplicationRecord,
  ApplicationStatus,
  JobPreferences,
  User,
  UserProfile
} from "../types/domain.js";

interface CreateUserInput {
  email: string;
  full_name: string;
  phone?: string | null;
}

interface UpsertUserProfileInput {
  user_id: string;
  cv_text: string;
  skills: string[];
  work_history: unknown[];
  personal_details: Record<string, unknown>;
}

interface UpsertPreferencesInput {
  user_id: string;
  job_titles: string[];
  salary_min: number;
  salary_max: number;
  location: string;
  job_type: string;
  industries_to_avoid: string[];
}

interface CreateApplicationInput {
  user_id: string;
  job_title: string;
  company: string;
  platform: string;
  status: ApplicationStatus;
  cover_letter: string | null;
  job_url: string;
}

export class DatabaseService {
  async createUser(payload: CreateUserInput): Promise<User> {
    const { data, error } = await supabase
      .from("users")
      .insert(payload)
      .select("*")
      .single();

    if (error) {
      throw new Error(`Failed to create user: ${error.message}`);
    }

    return data as User;
  }

  async getUserByEmail(email: string): Promise<User | null> {
    const { data, error } = await supabase
      .from("users")
      .select("*")
      .eq("email", email)
      .maybeSingle();

    if (error) {
      throw new Error(`Failed to lookup user by email: ${error.message}`);
    }

    return data ? (data as User) : null;
  }

  async upsertUserProfile(payload: UpsertUserProfileInput): Promise<UserProfile> {
    const { data, error } = await supabase
      .from("user_profiles")
      .upsert(payload)
      .select("*")
      .single();

    if (error) {
      throw new Error(`Failed to upsert user profile: ${error.message}`);
    }

    return data as UserProfile;
  }

  async upsertJobPreferences(payload: UpsertPreferencesInput): Promise<JobPreferences> {
    const { data, error } = await supabase
      .from("job_preferences")
      .upsert(payload)
      .select("*")
      .single();

    if (error) {
      throw new Error(`Failed to upsert job preferences: ${error.message}`);
    }

    return data as JobPreferences;
  }

  async getUserContext(userId: string): Promise<{
    user: User;
    profile: UserProfile;
    preferences: JobPreferences;
  }> {
    const context = await this.getUserContextOptional(userId);
    if (!context.profile) {
      throw new Error("User profile is required before running agent.");
    }
    if (!context.preferences) {
      throw new Error("Job preferences are required before running agent.");
    }

    return {
      user: context.user,
      profile: context.profile,
      preferences: context.preferences
    };
  }

  async getUserContextOptional(userId: string): Promise<{
    user: User;
    profile: UserProfile | null;
    preferences: JobPreferences | null;
  }> {
    const [userRes, profileRes, prefRes] = await Promise.all([
      supabase.from("users").select("*").eq("id", userId).single(),
      supabase.from("user_profiles").select("*").eq("user_id", userId).maybeSingle(),
      supabase.from("job_preferences").select("*").eq("user_id", userId).maybeSingle()
    ]);

    if (userRes.error || !userRes.data) {
      throw new Error(userRes.error?.message ?? "User not found.");
    }

    if (profileRes.error) {
      throw new Error(profileRes.error.message);
    }

    if (prefRes.error) {
      throw new Error(prefRes.error.message);
    }

    return {
      user: userRes.data as User,
      profile: profileRes.data ? (profileRes.data as UserProfile) : null,
      preferences: prefRes.data ? (prefRes.data as JobPreferences) : null
    };
  }

  async hasExistingApplication(
    userId: string,
    company: string,
    jobTitle: string
  ): Promise<boolean> {
    const { data, error } = await supabase
      .from("applications")
      .select("id")
      .eq("user_id", userId)
      .ilike("company", company)
      .ilike("job_title", jobTitle)
      .limit(1);

    if (error) {
      throw new Error(`Failed dedupe check: ${error.message}`);
    }

    return Boolean(data && data.length > 0);
  }

  async createApplication(payload: CreateApplicationInput): Promise<ApplicationRecord> {
    const { data, error } = await supabase
      .from("applications")
      .insert(payload)
      .select("*")
      .single();

    if (error) {
      throw new Error(`Failed creating application: ${error.message}`);
    }

    return data as ApplicationRecord;
  }

  async createApplicationError(payload: {
    application_id: string;
    error_message: string;
    page_url?: string;
  }): Promise<void> {
    const { error } = await supabase.from("application_errors").insert({
      application_id: payload.application_id,
      error_message: payload.error_message,
      page_url: payload.page_url ?? null
    });

    if (error) {
      throw new Error(`Failed creating application error: ${error.message}`);
    }
  }

  async listApplications(userId: string): Promise<ApplicationRecord[]> {
    const { data, error } = await supabase
      .from("applications")
      .select("*")
      .eq("user_id", userId)
      .order("applied_at", { ascending: false });

    if (error) {
      throw new Error(`Failed listing applications: ${error.message}`);
    }

    return (data ?? []) as ApplicationRecord[];
  }

  async listFlaggedApplications(userId: string): Promise<ApplicationRecord[]> {
    const { data, error } = await supabase
      .from("applications")
      .select("*")
      .eq("user_id", userId)
      .eq("status", "flagged")
      .order("applied_at", { ascending: false });

    if (error) {
      throw new Error(`Failed listing flagged applications: ${error.message}`);
    }

    return (data ?? []) as ApplicationRecord[];
  }

  async updateApplicationStatus(
    applicationId: string,
    status: ApplicationStatus
  ): Promise<ApplicationRecord> {
    const { data, error } = await supabase
      .from("applications")
      .update({ status })
      .eq("id", applicationId)
      .select("*")
      .single();

    if (error) {
      throw new Error(`Failed updating application status: ${error.message}`);
    }

    return data as ApplicationRecord;
  }

  async getApplicationById(applicationId: string): Promise<ApplicationRecord> {
    const { data, error } = await supabase
      .from("applications")
      .select("*")
      .eq("id", applicationId)
      .single();

    if (error || !data) {
      throw new Error(error?.message ?? "Application not found.");
    }

    return data as ApplicationRecord;
  }

  async getStats(userId: string): Promise<{
    totalApplied: number;
    totalFlagged: number;
    totalSkipped: number;
    successRate: number;
    platformBreakdown: Record<string, number>;
  }> {
    const applications = await this.listApplications(userId);
    const totalApplied = applications.filter((a) => a.status === "applied").length;
    const totalFlagged = applications.filter((a) => a.status === "flagged").length;
    const totalSkipped = applications.filter((a) => a.status === "skipped").length;
    const total = applications.length;
    const successRate = total === 0 ? 0 : Math.round((totalApplied / total) * 100);

    const platformBreakdown: Record<string, number> = {};
    for (const item of applications) {
      platformBreakdown[item.platform] = (platformBreakdown[item.platform] ?? 0) + 1;
    }

    return {
      totalApplied,
      totalFlagged,
      totalSkipped,
      successRate,
      platformBreakdown
    };
  }
}

export const databaseService = new DatabaseService();
