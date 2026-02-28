import { useEffect, useMemo, useState } from "react";
import { apiClient } from "./api/client";
import { ApplicationsFeed } from "./components/ApplicationsFeed";
import { FlaggedQueue } from "./components/FlaggedQueue";
import { ProfilePreferencesForm } from "./components/ProfilePreferencesForm";
import { StatsPanel } from "./components/StatsPanel";
import {
  AgentRunResult,
  ApplicationRecord,
  Stats,
  UserContextResponse
} from "./types/models";

export const App = () => {
  const [userId, setUserId] = useState<string | null>(null);
  const [saveBusy, setSaveBusy] = useState(false);
  const [loadBusy, setLoadBusy] = useState(false);
  const [runBusy, setRunBusy] = useState(false);
  const [reviewBusyId, setReviewBusyId] = useState<string | null>(null);
  const [formData, setFormData] = useState<UserContextResponse | null>(null);
  const [applications, setApplications] = useState<ApplicationRecord[]>([]);
  const [flagged, setFlagged] = useState<ApplicationRecord[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [runResult, setRunResult] = useState<AgentRunResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refreshAll = async (activeUserId: string) => {
    const [apps, flaggedItems, statsData] = await Promise.all([
      apiClient.getApplications(activeUserId),
      apiClient.getFlagged(activeUserId),
      apiClient.getStats(activeUserId)
    ]);

    setApplications(apps);
    setFlagged(flaggedItems);
    setStats(statsData);
  };

  const loadExistingByEmail = async (email: string): Promise<void> => {
    setLoadBusy(true);
    setError(null);
    try {
      const user = await apiClient.getUserByEmail(email);
      const context = await apiClient.getUserContext(user.id);
      setUserId(user.id);
      setFormData(context);
      await refreshAll(user.id);
    } catch (loadError) {
      setError(toErrorText(loadError));
      throw loadError;
    } finally {
      setLoadBusy(false);
    }
  };

  const resolveUserIdForSave = async (payloadUser: {
    email: string;
    full_name: string;
    phone?: string | null;
  }): Promise<string> => {
    if (userId) {
      return userId;
    }

    try {
      const created = await apiClient.createUser(payloadUser);
      return created.id;
    } catch (createError) {
      const message = toErrorText(createError).toLowerCase();
      const isDuplicate =
        message.includes("duplicate key value") || message.includes("users_email_key");
      if (!isDuplicate) {
        throw createError;
      }

      const existing = await apiClient.getUserByEmail(payloadUser.email);
      return existing.id;
    }
  };

  const handleSave = async (payload: {
    user: {
      email: string;
      full_name: string;
      phone?: string | null;
    };
    profile: {
      cv_text: string;
      skills: string[];
      work_history: unknown[];
      personal_details: Record<string, unknown>;
    };
    preferences: {
      job_titles: string[];
      salary_min: number;
      salary_max: number;
      location: string;
      job_type: string;
      industries_to_avoid: string[];
    };
  }) => {
    setSaveBusy(true);
    setError(null);
    try {
      const activeUserId = await resolveUserIdForSave({
        email: payload.user.email,
        full_name: payload.user.full_name,
        phone: payload.user.phone
      });

      await Promise.all([
        apiClient.saveProfile(activeUserId, payload.profile),
        apiClient.savePreferences(activeUserId, payload.preferences)
      ]);

      setUserId(activeUserId);
      const context = await apiClient.getUserContext(activeUserId);
      setFormData(context);
      await refreshAll(activeUserId);
    } catch (saveError) {
      setError(toErrorText(saveError));
    } finally {
      setSaveBusy(false);
    }
  };

  const runAgent = async () => {
    if (!userId) {
      setError("Create and save a profile before running the agent.");
      return;
    }

    setRunBusy(true);
    setError(null);
    try {
      const result = await apiClient.runAgent(userId);
      setRunResult(result);
      await refreshAll(userId);
    } catch (runError) {
      setError(toErrorText(runError));
    } finally {
      setRunBusy(false);
    }
  };

  const handleReview = async (applicationId: string, action: "approve" | "reject") => {
    setReviewBusyId(applicationId);
    setError(null);
    try {
      await apiClient.reviewFlagged(applicationId, action);
      if (userId) {
        await refreshAll(userId);
      }
    } catch (reviewError) {
      setError(toErrorText(reviewError));
    } finally {
      setReviewBusyId(null);
    }
  };

  useEffect(() => {
    if (!userId) {
      return;
    }

    const timer = setInterval(() => {
      refreshAll(userId).catch((pollError) => setError(toErrorText(pollError)));
    }, 10000);

    return () => clearInterval(timer);
  }, [userId]);

  const runSummary = useMemo(() => {
    if (!runResult) {
      return "No agent run yet.";
    }
    return `Applied ${runResult.applied}, flagged ${runResult.flagged}, skipped ${runResult.skipped}, errors ${runResult.errors}.`;
  }, [runResult]);

  return (
    <main className="dashboard">
      <div className="ambient-shape ambient-one" />
      <div className="ambient-shape ambient-two" />

      <section className="hero">
        <p className="eyebrow">Autonomous Job Ops</p>
        <h1>Job Application AI Agent</h1>
        <p>
          Scrape jobs, score fit, generate tailored cover letters, and submit applications with
          safety controls.
        </p>
        <div className="hero-actions">
          <button className="action-btn" disabled={!userId || runBusy} onClick={runAgent}>
            {runBusy ? "Running..." : "Run Agent"}
          </button>
          <span className="hint">{runSummary}</span>
        </div>
        {runResult && runResult.alerts.length > 0 && (
          <ul className="alert-list">
            {runResult.alerts.slice(0, 4).map((alert) => (
              <li key={alert}>{alert}</li>
            ))}
          </ul>
        )}
        {error && <p className="error-text">{error}</p>}
      </section>

      <section className="layout-grid">
        <ProfilePreferencesForm
          userId={userId}
          busy={saveBusy}
          loadingExisting={loadBusy}
          initialData={formData}
          onSave={handleSave}
          onLoadExisting={loadExistingByEmail}
        />
        <StatsPanel stats={stats} />
        <ApplicationsFeed items={applications} />
        <FlaggedQueue items={flagged} busyId={reviewBusyId} onReview={handleReview} />
      </section>
    </main>
  );
};

const toErrorText = (error: unknown): string => {
  if (error instanceof Error) {
    return error.message;
  }
  return "Unexpected error";
};
