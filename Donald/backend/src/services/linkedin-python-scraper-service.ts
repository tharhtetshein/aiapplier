import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { env } from "../config/env.js";
import { JobListing, JobPreferences } from "../types/domain.js";

const serviceDir = dirname(fileURLToPath(import.meta.url));
const defaultScriptPath = resolve(
  serviceDir,
  "../../../linkedin-easyapply-using-AI/linkedin_scraper.py"
);

const scraperOutputSchema = z.object({
  jobs: z
    .array(
      z.object({
        jobTitle: z.string().min(1),
        company: z.string().min(1),
        description: z.string().optional().default(""),
        requirements: z.string().optional().default(""),
        url: z.string().min(1),
        platform: z.string().optional().default("linkedin"),
        location: z.string().optional().default("")
      })
    )
    .optional()
    .default([]),
  error: z.string().optional()
});

export class LinkedInPythonScraperService {
  async scrapeJobs(
    preferences: JobPreferences,
    credentials: { email: string; password: string }
  ): Promise<JobListing[]> {
    const scriptPath = env.LINKEDIN_APPLY_SCRIPT_PATH
      ? resolve(dirname(env.LINKEDIN_APPLY_SCRIPT_PATH), "linkedin_scraper.py")
      : defaultScriptPath;

    if (!existsSync(scriptPath)) {
      throw new Error(`LinkedIn scraper script not found at: ${scriptPath}`);
    }

    const payload = {
      email: credentials.email,
      password: credentials.password,
      jobTitles: preferences.job_titles,
      location: preferences.location,
      maxJobs: 25,
      headless: env.LINKEDIN_APPLY_HEADLESS,
      fetchDescriptions: true
    };

    const raw = await this.runScript(scriptPath, payload);
    const lastJson = this.extractLastJson(raw);

    if (!lastJson) {
      throw new Error("Scraper returned no JSON output.");
    }

    const parsed = scraperOutputSchema.parse(lastJson);

    if (parsed.error) {
      throw new Error(`LinkedIn scraper error: ${parsed.error}`);
    }

    return parsed.jobs.map((item) => ({
      jobTitle: item.jobTitle.trim(),
      company: item.company.trim(),
      description: item.description ?? "",
      requirements: item.requirements ?? "",
      url: item.url.trim(),
      platform: "linkedin" as const,
      location: item.location ?? preferences.location
    }));
  }

  private runScript(
    scriptPath: string,
    payload: Record<string, unknown>
  ): Promise<string> {
    return new Promise((resolve, reject) => {
      const child = spawn(env.PYTHON_EXECUTABLE, [scriptPath], {
        windowsHide: true
      });

      let stdout = "";
      let stderr = "";

      child.stdout.on("data", (chunk) => {
        stdout += chunk.toString();
      });
      child.stderr.on("data", (chunk) => {
        stderr += chunk.toString();
        // Forward scraper logs to the server console
        process.stderr.write(chunk);
      });
      child.on("error", reject);
      child.on("close", (code) => {
        if (code === 0) {
          resolve(stdout);
          return;
        }
        const message = stderr.trim() || stdout.trim() || `Scraper exited with code ${code}.`;
        reject(new Error(message));
      });

      child.stdin.write(JSON.stringify(payload));
      child.stdin.end();
    });
  }

  private extractLastJson(raw: string): unknown | null {
    const lines = raw
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);

    for (let i = lines.length - 1; i >= 0; i -= 1) {
      const line = lines[i];
      if (!line.startsWith("{") || !line.endsWith("}")) continue;
      try {
        return JSON.parse(line);
      } catch {
        continue;
      }
    }
    return null;
  }
}

export const linkedInPythonScraperService = new LinkedInPythonScraperService();
