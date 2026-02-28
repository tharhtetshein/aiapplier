import { FormEvent, useEffect, useState } from "react";
import { GlobalWorkerOptions, getDocument } from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import {
  PreferencesInput,
  ProfileInput,
  UserContextResponse
} from "../types/models";

GlobalWorkerOptions.workerSrc = pdfWorker;

interface SavePayload {
  user: {
    email: string;
    full_name: string;
    phone?: string | null;
  };
  profile: ProfileInput;
  preferences: PreferencesInput;
}

interface Props {
  userId: string | null;
  onSave: (payload: SavePayload) => Promise<void>;
  onLoadExisting: (email: string) => Promise<void>;
  initialData: UserContextResponse | null;
  loadingExisting: boolean;
  busy: boolean;
}

export const ProfilePreferencesForm = ({
  userId,
  onSave,
  onLoadExisting,
  initialData,
  loadingExisting,
  busy
}: Props) => {
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [cvText, setCvText] = useState("");
  const [skillsCsv, setSkillsCsv] = useState("");
  const [workHistoryText, setWorkHistoryText] = useState("");
  const [personalDetailsText, setPersonalDetailsText] = useState("");
  const [jobTitlesCsv, setJobTitlesCsv] = useState("");
  const [salaryMin, setSalaryMin] = useState(3000);
  const [salaryMax, setSalaryMax] = useState(9000);
  const [location, setLocation] = useState("Singapore");
  const [jobType, setJobType] = useState("Full-time");
  const [avoidIndustriesCsv, setAvoidIndustriesCsv] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isParsingCv, setIsParsingCv] = useState(false);

  const parseList = (value: string): string[] =>
    value
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);

  const parseLines = (value: string): string[] =>
    value
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);

  const toDisplayWorkHistory = (items: unknown[] | undefined): string => {
    if (!items || items.length === 0) {
      return "";
    }

    return items
      .map((entry) => {
        if (typeof entry === "string") {
          return entry;
        }

        if (entry && typeof entry === "object") {
          const summary = (entry as { summary?: unknown }).summary;
          if (typeof summary === "string" && summary.trim()) {
            return summary;
          }
          return JSON.stringify(entry);
        }

        return String(entry ?? "");
      })
      .filter(Boolean)
      .join("\n");
  };

  const toDisplayPersonalDetails = (
    details: Record<string, unknown> | undefined
  ): string => {
    if (!details) {
      return "";
    }

    const rawText = details.raw_text;
    if (typeof rawText === "string" && rawText.trim()) {
      return rawText;
    }

    return Object.entries(details)
      .filter(([key]) => !["full_name", "email", "phone", "raw_text"].includes(key))
      .map(([key, value]) => `${key.replace(/_/g, " ")}: ${formatValue(value)}`)
      .join("\n");
  };

  const formatValue = (value: unknown): string => {
    if (typeof value === "string") {
      return value;
    }
    if (typeof value === "number" || typeof value === "boolean") {
      return String(value);
    }
    return JSON.stringify(value);
  };

  const normalizeKey = (value: string): string =>
    value
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");

  const parsePersonalDetails = (
    text: string,
    base: { full_name: string; email: string; phone: string | null }
  ): Record<string, unknown> => {
    const details: Record<string, unknown> = {
      raw_text: text.trim(),
      full_name: base.full_name,
      email: base.email,
      phone: base.phone
    };

    for (const line of parseLines(text)) {
      const separator = line.indexOf(":");
      if (separator <= 0) {
        continue;
      }
      const rawKey = line.slice(0, separator);
      const rawValue = line.slice(separator + 1).trim();
      const key = normalizeKey(rawKey);
      if (!key || !rawValue) {
        continue;
      }
      details[key] = rawValue;
    }

    return details;
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);

    const workHistory = parseLines(workHistoryText).map((summary, index) => ({
      order: index + 1,
      summary
    }));
    const personalDetails = parsePersonalDetails(personalDetailsText, {
      full_name: fullName,
      email,
      phone: phone || null
    });

    await onSave({
      user: {
        email,
        full_name: fullName,
        phone: phone || null
      },
      profile: {
        cv_text: cvText,
        skills: parseList(skillsCsv),
        work_history: workHistory,
        personal_details: personalDetails
      },
      preferences: {
        job_titles: parseList(jobTitlesCsv),
        salary_min: salaryMin,
        salary_max: salaryMax,
        location,
        job_type: jobType,
        industries_to_avoid: parseList(avoidIndustriesCsv)
      }
    });
  };

  const handleLoadExisting = async () => {
    setError(null);
    if (!email.trim()) {
      setError("Enter an email first to load an existing profile.");
      return;
    }
    try {
      await onLoadExisting(email.trim());
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Failed to load profile.");
    }
  };

  const parsePdfText = async (file: File): Promise<string> => {
    const buffer = await file.arrayBuffer();
    const loadingTask = getDocument({ data: new Uint8Array(buffer) });
    const pdf = await loadingTask.promise;
    const pages: string[] = [];

    for (let pageNum = 1; pageNum <= pdf.numPages; pageNum += 1) {
      const page = await pdf.getPage(pageNum);
      const textContent = await page.getTextContent();
      const items = textContent.items as Array<{ str?: string }>;
      const pageText = items
        .map((item) => item.str ?? "")
        .join(" ")
        .replace(/\s+/g, " ")
        .trim();

      if (pageText) {
        pages.push(pageText);
      }
    }

    return pages.join("\n\n");
  };

  const handleCvUpload = async (file: File | null) => {
    if (!file) {
      return;
    }

    setError(null);
    setIsParsingCv(true);
    try {
      const lower = file.name.toLowerCase();
      const isPdf = lower.endsWith(".pdf") || file.type === "application/pdf";

      if (isPdf) {
        const text = await parsePdfText(file);
        if (!text.trim()) {
          setError("PDF parsed but no readable text was found.");
          return;
        }
        setCvText(text);
        return;
      }

      const text = await file.text();
      setCvText(text);
    } catch {
      setError("Failed to parse CV file. Use text-based PDF or .txt/.md.");
    } finally {
      setIsParsingCv(false);
    }
  };

  useEffect(() => {
    if (!initialData) {
      return;
    }

    const { user, profile, preferences } = initialData;

    setEmail(user.email ?? "");
    setFullName(user.full_name ?? "");
    setPhone(user.phone ?? "");

    setCvText(profile?.cv_text ?? "");
    setSkillsCsv((profile?.skills ?? []).join(", "));
    setWorkHistoryText(toDisplayWorkHistory(profile?.work_history));
    setPersonalDetailsText(toDisplayPersonalDetails(profile?.personal_details));

    setJobTitlesCsv((preferences?.job_titles ?? []).join(", "));
    setSalaryMin(preferences?.salary_min ?? 3000);
    setSalaryMax(preferences?.salary_max ?? 9000);
    setLocation(preferences?.location ?? "Singapore");
    setJobType(preferences?.job_type ?? "Full-time");
    setAvoidIndustriesCsv((preferences?.industries_to_avoid ?? []).join(", "));
  }, [initialData]);

  return (
    <section className="panel panel-form">
      <header className="panel-head">
        <p className="eyebrow">Setup</p>
        <h2>CV + Preferences</h2>
        <p className="hint">
          {userId ? `Active User ID: ${userId}` : "Create user profile to activate agent."}
        </p>
      </header>

      <form className="grid-form" onSubmit={onSubmit}>
        <label>
          Email
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </label>

        <div className="button-wrap">
          <button
            type="button"
            className="action-btn"
            disabled={busy || isParsingCv || loadingExisting}
            onClick={handleLoadExisting}
          >
            {loadingExisting ? "Loading..." : "Load Existing By Email"}
          </button>
        </div>

        <label>
          Full name
          <input
            type="text"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            required
          />
        </label>

        <label>
          Phone
          <input type="text" value={phone} onChange={(e) => setPhone(e.target.value)} />
        </label>

        <label className="full-width">
          CV text
          <textarea
            value={cvText}
            onChange={(e) => setCvText(e.target.value)}
            rows={8}
            required
          />
        </label>

        <label className="full-width upload-label">
          Upload CV (.txt/.md/.pdf)
          <input
            type="file"
            accept=".txt,.md,.pdf,application/pdf"
            onChange={(e) => handleCvUpload(e.target.files?.[0] ?? null)}
          />
        </label>

        <label>
          Skills (comma separated)
          <input
            type="text"
            value={skillsCsv}
            onChange={(e) => setSkillsCsv(e.target.value)}
            placeholder="TypeScript, Node.js, SQL"
          />
        </label>

        <label>
          Job titles (comma separated)
          <input
            type="text"
            value={jobTitlesCsv}
            onChange={(e) => setJobTitlesCsv(e.target.value)}
            placeholder="Backend Engineer, Full Stack Developer"
            required
          />
        </label>

        <label>
          Salary min
          <input
            type="number"
            value={salaryMin}
            onChange={(e) => setSalaryMin(Number(e.target.value))}
            min={0}
            required
          />
        </label>

        <label>
          Salary max
          <input
            type="number"
            value={salaryMax}
            onChange={(e) => setSalaryMax(Number(e.target.value))}
            min={0}
            required
          />
        </label>

        <label>
          Preferred location
          <input
            type="text"
            value={location}
            onChange={(e) => setLocation(e.target.value)}
            required
          />
        </label>

        <label>
          Job type
          <input
            type="text"
            value={jobType}
            onChange={(e) => setJobType(e.target.value)}
            required
          />
        </label>

        <label className="full-width">
          Industries to avoid (comma separated)
          <input
            type="text"
            value={avoidIndustriesCsv}
            onChange={(e) => setAvoidIndustriesCsv(e.target.value)}
            placeholder="Gambling, Tobacco"
          />
        </label>

        <label className="full-width">
          Work history (plain text, one line per item)
          <textarea
            value={workHistoryText}
            onChange={(e) => setWorkHistoryText(e.target.value)}
            rows={4}
            placeholder="Backend Engineer at Acme (2023-2025)&#10;Software Engineer at Contoso (2021-2023)"
          />
        </label>

        <label className="full-width">
          Personal details (plain text, optional key: value format)
          <textarea
            value={personalDetailsText}
            onChange={(e) => setPersonalDetailsText(e.target.value)}
            rows={4}
            placeholder="linkedin_email: your@email.com&#10;linkedin_password: your_password&#10;LinkedIn: https://linkedin.com/in/yourname&#10;Portfolio: https://your-site.com"
          />
        </label>

        {error && <p className="error-text">{error}</p>}

        <button disabled={busy || isParsingCv} type="submit" className="action-btn full-width">
          {isParsingCv
            ? "Parsing CV..."
            : busy
              ? "Saving..."
              : userId
                ? "Update profile"
                : "Create profile"}
        </button>
      </form>
    </section>
  );
};
