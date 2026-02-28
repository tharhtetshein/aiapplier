import {
  AgentRunResult,
  ApplicationRecord,
  UserContextResponse,
  PreferencesInput,
  ProfileInput,
  Stats,
  User
} from "../types/models";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.toString() ?? "http://localhost:4000";

const request = async <T>(path: string, init?: RequestInit): Promise<T> => {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    }
  });

  if (!response.ok) {
    const text = await response.text();
    try {
      const parsed = JSON.parse(text) as { error?: string };
      throw new Error(parsed.error ?? `Request failed (${response.status})`);
    } catch {
      throw new Error(text || `Request failed (${response.status})`);
    }
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
};

export const apiClient = {
  createUser: (payload: {
    email: string;
    full_name: string;
    phone?: string | null;
  }): Promise<User> =>
    request<User>("/api/users", {
      method: "POST",
      body: JSON.stringify(payload)
    }),

  getUserByEmail: (email: string): Promise<User> =>
    request<User>(`/api/users/by-email?email=${encodeURIComponent(email)}`),

  getUserContext: (userId: string): Promise<UserContextResponse> =>
    request<UserContextResponse>(`/api/user-context/${userId}`),

  saveProfile: (userId: string, payload: ProfileInput): Promise<void> =>
    request<void>(`/api/user-profile/${userId}`, {
      method: "PUT",
      body: JSON.stringify(payload)
    }),

  savePreferences: (userId: string, payload: PreferencesInput): Promise<void> =>
    request<void>(`/api/job-preferences/${userId}`, {
      method: "PUT",
      body: JSON.stringify(payload)
    }),

  runAgent: (userId: string): Promise<AgentRunResult> =>
    request<AgentRunResult>(`/api/agent/run/${userId}`, {
      method: "POST"
    }),

  getApplications: (userId: string): Promise<ApplicationRecord[]> =>
    request<ApplicationRecord[]>(`/api/applications?userId=${userId}`),

  getFlagged: (userId: string): Promise<ApplicationRecord[]> =>
    request<ApplicationRecord[]>(`/api/applications/flagged?userId=${userId}`),

  reviewFlagged: (
    applicationId: string,
    action: "approve" | "reject"
  ): Promise<ApplicationRecord> =>
    request<ApplicationRecord>(`/api/applications/${applicationId}/review`, {
      method: "POST",
      body: JSON.stringify({ action })
    }),

  getStats: (userId: string): Promise<Stats> =>
    request<Stats>(`/api/stats?userId=${userId}`)
};
