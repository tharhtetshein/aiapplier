import { env } from "../config/env.js";
import { JobListing, JobPreferences } from "../types/domain.js";

type JsonObject = Record<string, unknown>;

const JOB_ARRAY_KEYS = new Set([
  "jobs",
  "results",
  "items",
  "data",
  "records",
  "listings"
]);
const DEFAULT_MAX_JOBS = 25;

const normalizeErrorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : "Unknown Bright Data error";

export class BrightDataClient {
  async scrapeLinkedInJobs(preferences: JobPreferences): Promise<JobListing[]> {
    const endpoint = this.resolveEndpoint();
    if (!endpoint || !env.BRIGHTDATA_API_KEY) {
      return [];
    }

    const abortController = new AbortController();
    const timeout = setTimeout(() => {
      abortController.abort();
    }, env.BRIGHTDATA_TIMEOUT_MS);

    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: this.buildHeaders(),
        body: JSON.stringify(this.buildPayload(preferences)),
        signal: abortController.signal
      });

      if (!response.ok) {
        const responseText = await response.text().catch(() => "");
        throw new Error(
          `HTTP ${response.status} ${response.statusText}${responseText ? ` - ${responseText.slice(0, 240)}` : ""}`
        );
      }

      const payload = await this.readResponseBody(response);
      return this.normalizeJobs(payload, preferences);
    } catch (error) {
      console.warn(`[BrightData] Scrape failed: ${normalizeErrorMessage(error)}`);
      return [];
    } finally {
      clearTimeout(timeout);
    }
  }

  private resolveEndpoint(): string | null {
    const endpoint = env.BRIGHTDATA_SCRAPER_ENDPOINT?.trim();
    if (!endpoint) {
      return null;
    }

    if (endpoint.startsWith("http://") || endpoint.startsWith("https://")) {
      return endpoint;
    }

    const baseUrl = env.BRIGHTDATA_BASE_URL?.trim() || "https://api.brightdata.com";
    return new URL(endpoint, baseUrl).toString();
  }

  private buildHeaders(): Record<string, string> {
    const apiKey = env.BRIGHTDATA_API_KEY ?? "";
    return {
      Authorization: `Bearer ${apiKey}`,
      "x-api-key": apiKey,
      "Content-Type": "application/json"
    };
  }

  private buildPayload(preferences: JobPreferences): Record<string, unknown> {
    return {
      source: "linkedin",
      query: {
        keywords: preferences.job_titles,
        location: preferences.location,
        jobType: preferences.job_type,
        limit: DEFAULT_MAX_JOBS
      }
    };
  }

  private async readResponseBody(response: Response): Promise<unknown> {
    const contentType = response.headers.get("content-type") ?? "";
    if (contentType.toLowerCase().includes("application/json")) {
      return response.json().catch(() => ({}));
    }

    const raw = await response.text();
    if (!raw.trim()) {
      return {};
    }
    try {
      return JSON.parse(raw);
    } catch {
      return { text: raw };
    }
  }

  private normalizeJobs(payload: unknown, preferences: JobPreferences): JobListing[] {
    const fallbackUrl = this.buildLinkedInSearchUrl(preferences);
    const fallbackLocation = preferences.location;
    const candidates = this.collectCandidateObjects(payload);

    const deduped = new Map<string, JobListing>();
    for (const candidate of candidates) {
      const normalized = this.toJobListing(candidate, fallbackUrl, fallbackLocation);
      if (!normalized) {
        continue;
      }
      const key = `${normalized.company.toLowerCase()}::${normalized.jobTitle.toLowerCase()}`;
      if (!deduped.has(key)) {
        deduped.set(key, normalized);
      }
    }

    return Array.from(deduped.values()).slice(0, DEFAULT_MAX_JOBS);
  }

  private collectCandidateObjects(payload: unknown): JsonObject[] {
    const queue: unknown[] = [payload];
    const visited = new Set<object>();
    const candidates: JsonObject[] = [];

    while (queue.length > 0) {
      const current = queue.shift();
      if (!current) {
        continue;
      }

      if (Array.isArray(current)) {
        queue.push(...current);
        continue;
      }

      if (typeof current !== "object") {
        continue;
      }

      if (visited.has(current)) {
        continue;
      }
      visited.add(current);

      const objectValue = current as JsonObject;
      if (this.looksLikeJobObject(objectValue)) {
        candidates.push(objectValue);
      }

      for (const [key, value] of Object.entries(objectValue)) {
        if (!value || typeof value !== "object") {
          continue;
        }
        if (Array.isArray(value) || JOB_ARRAY_KEYS.has(key.toLowerCase())) {
          queue.push(value);
          continue;
        }
        queue.push(value);
      }
    }

    return candidates;
  }

  private looksLikeJobObject(input: JsonObject): boolean {
    const title = this.pickString(input, [
      "jobTitle",
      "job_title",
      "title",
      "position",
      "role"
    ]);
    const company = this.pickString(input, [
      "company",
      "companyName",
      "company_name",
      "employer",
      "organization"
    ]);

    return Boolean(title && company);
  }

  private toJobListing(
    input: JsonObject,
    fallbackUrl: string,
    fallbackLocation: string
  ): JobListing | null {
    const jobTitle = this.pickString(input, [
      "jobTitle",
      "job_title",
      "title",
      "position",
      "role"
    ]);
    const company = this.pickString(input, [
      "company",
      "companyName",
      "company_name",
      "employer",
      "organization"
    ]);

    if (!jobTitle || !company) {
      return null;
    }

    return {
      jobTitle,
      company,
      description:
        this.pickString(input, ["description", "job_description", "snippet", "summary"]) ?? "",
      requirements:
        this.pickString(input, ["requirements", "qualifications", "requirements_text"]) ?? "",
      url:
        this.pickString(input, [
          "url",
          "job_url",
          "jobUrl",
          "link",
          "job_link",
          "apply_url",
          "applyUrl"
        ]) ?? fallbackUrl,
      platform: "linkedin",
      location:
        this.pickString(input, ["location", "job_location", "locationName"]) ??
        fallbackLocation
    };
  }

  private pickString(input: JsonObject, keys: string[]): string | undefined {
    for (const key of keys) {
      const value = input[key];
      if (typeof value === "string" && value.trim().length > 0) {
        return value.trim();
      }
    }
    return undefined;
  }

  private buildLinkedInSearchUrl(preferences: JobPreferences): string {
    const keyword = preferences.job_titles[0] ?? "software engineer";
    const encodedKeyword = encodeURIComponent(keyword);
    const encodedLocation = encodeURIComponent(preferences.location);
    return `https://www.linkedin.com/jobs/search/?keywords=${encodedKeyword}&location=${encodedLocation}`;
  }
}

export const brightDataClient = new BrightDataClient();
