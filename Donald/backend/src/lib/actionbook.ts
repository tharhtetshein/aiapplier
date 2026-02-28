import { ApiClient } from "@actionbookdev/sdk";
import { spawn } from "node:child_process";
import { existsSync, promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createRequire } from "node:module";
import { z } from "zod";
import { env } from "../config/env.js";
import {
  ActionBookApplyResult,
  JobListing,
  JobPreferences,
  Platform,
  UserProfile
} from "../types/domain.js";
import { extractJsonObject } from "../utils/json.js";
import { groqClient } from "./groq.js";

const require = createRequire(import.meta.url);
const ACTIONBOOK_CLI_PATH = require.resolve("@actionbookdev/cli/bin/actionbook.js");
const ACTIONBOOK_BROWSER_MODE = process.env.ACTIONBOOK_BROWSER_MODE ?? "isolated";
const ACTIONBOOK_PROFILE = process.env.ACTIONBOOK_PROFILE?.trim() || null;
const ACTIONBOOK_BROWSER_PATH = process.env.ACTIONBOOK_BROWSER_PATH?.trim() || null;
const ACTIONBOOK_COMMAND_TIMEOUT_MS = Math.max(
  10_000,
  Number(process.env.ACTIONBOOK_COMMAND_TIMEOUT_MS ?? "45000")
);

const detectPreferredBrowserPath = (): string | null => {
  if (ACTIONBOOK_BROWSER_PATH) {
    return ACTIONBOOK_BROWSER_PATH;
  }

  const candidates =
    process.platform === "win32"
      ? [
          "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
          "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
          "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
          "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
          "C:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe",
          "C:\\Program Files (x86)\\BraveSoftware\\Brave-Browser\\Application\\brave.exe"
        ]
      : process.platform === "darwin"
        ? [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
          ]
        : [
            "/usr/bin/google-chrome",
            "/usr/bin/chromium-browser",
            "/usr/bin/microsoft-edge",
            "/usr/bin/brave-browser"
          ];

  for (const candidate of candidates) {
    if (existsSync(candidate)) {
      return candidate;
    }
  }

  return null;
};

const RESOLVED_ACTIONBOOK_BROWSER_PATH = detectPreferredBrowserPath();

const scrapeOutputSchema = z.object({
  jobs: z.array(
    z.object({
      jobTitle: z.string().min(1),
      company: z.string().min(1),
      description: z.string().optional().default(""),
      requirements: z.string().optional().default(""),
      url: z.string().optional(),
      platform: z.string().optional()
    })
  )
});

interface ApplySelectorProfile {
  applyButtons: string[];
  nextButtons: string[];
  submitButtons: string[];
  fullNameFields: string[];
  emailFields: string[];
  phoneFields: string[];
  coverLetterFields: string[];
  resumeUploadFields: string[];
}

const SELECTOR_PROFILES: Record<Platform, ApplySelectorProfile> = {
  linkedin: {
    applyButtons: [
      "button.jobs-apply-button",
      "button[aria-label*='Easy Apply']",
      "button[data-control-name='jobdetails_topcard_inapply']"
    ],
    nextButtons: [
      "button[aria-label*='Continue to next step']",
      "button[aria-label*='Next']",
      "button[data-easy-apply-next-button]"
    ],
    submitButtons: [
      "button[aria-label*='Submit application']",
      "button[data-easy-apply-submit-button]",
      "button[aria-label*='Submit']"
    ],
    fullNameFields: ["input[name='fullName']", "input[name*='name']"],
    emailFields: ["input[type='email']", "input[name*='email']"],
    phoneFields: ["input[type='tel']", "input[name*='phone']"],
    coverLetterFields: ["textarea[name*='cover']", "textarea[id*='cover']"],
    resumeUploadFields: ["input[type='file']"]
  },
  jobstreet: {
    applyButtons: [
      "button[data-automation='job-detail-apply']",
      "button[data-automation='job-apply-button']",
      "a[data-automation='job-apply-button']",
      "button[aria-label*='Apply']"
    ],
    nextButtons: [
      "button[data-automation*='next']",
      "button[aria-label*='Next']",
      "button[type='submit']"
    ],
    submitButtons: [
      "button[data-automation*='submit']",
      "button[aria-label*='Submit']",
      "button[type='submit']"
    ],
    fullNameFields: ["input[name*='name']"],
    emailFields: ["input[type='email']", "input[name*='email']"],
    phoneFields: ["input[type='tel']", "input[name*='phone']"],
    coverLetterFields: ["textarea[name*='cover']", "textarea[id*='cover']"],
    resumeUploadFields: ["input[type='file']"]
  },
  fastjobs: {
    applyButtons: [
      "button[aria-label*='Apply']",
      "a[aria-label*='Apply']",
      "button[data-testid*='apply']",
      "button[type='submit']"
    ],
    nextButtons: ["button[aria-label*='Next']", "button[type='submit']"],
    submitButtons: [
      "button[aria-label*='Submit']",
      "button[type='submit']",
      "button[data-testid*='submit']"
    ],
    fullNameFields: ["input[name*='name']"],
    emailFields: ["input[type='email']", "input[name*='email']"],
    phoneFields: ["input[type='tel']", "input[name*='phone']"],
    coverLetterFields: ["textarea[name*='cover']", "textarea[id*='cover']"],
    resumeUploadFields: ["input[type='file']"]
  }
};

const PLATFORM_DOMAINS: Record<Platform, string> = {
  linkedin: "linkedin.com",
  jobstreet: "jobstreet.com",
  fastjobs: "fastjobs.sg"
};

const AREA_ID_REGEX = /[a-z0-9.-]+:\/[^\s]+:[a-z0-9_-]+/gi;

const CAPTCHA_PATTERN =
  /captcha|human verification|verify you are human|i am not a robot/i;
const OTP_PATTERN = /otp|one[-\s]?time password|verification code|enter code/i;
const PAYMENT_PATTERN = /payment|credit card|card number|billing|checkout|pay now/i;

const dedupeJobs = (items: JobListing[]): JobListing[] => {
  const seen = new Set<string>();
  const result: JobListing[] = [];
  for (const item of items) {
    const key = `${item.company.trim().toLowerCase()}::${item.jobTitle
      .trim()
      .toLowerCase()}::${item.url.trim().toLowerCase()}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    result.push(item);
  }
  return result;
};

const toArray = <T>(input: T[]): T[] => [...new Set(input)];

export class ActionBookClient {
  private readonly apiClient = new ApiClient({
    apiKey: env.ACTIONBOOK_API_KEY
  });

  private manualSelectorCache = new Map<string, string[]>();
  private cliQueue: Promise<void> = Promise.resolve();
  private hasLoggedBrowserSelection = false;

  async scrapeJobs(
    platform: Platform,
    preferences: JobPreferences
  ): Promise<JobListing[]> {
    const pages = this.buildSearchUrls(platform, preferences);
    const scraped: JobListing[] = [];

    for (const pageUrl of pages) {
      try {
        const pageText = await this.fetchPageText(pageUrl);
        if (!pageText) {
          continue;
        }
        const extracted = await this.extractJobsFromPageText(
          platform,
          pageUrl,
          pageText,
          preferences
        );
        scraped.push(...extracted);
      } catch (error) {
        const reason = error instanceof Error ? error.message : "Unknown scrape failure";
        console.error(`ActionBook scrape failed for ${pageUrl}: ${reason}`);
      }
    }

    return dedupeJobs(scraped).slice(0, 30);
  }

  async fillApplicationForm(
    platform: Platform,
    job: JobListing,
    profile: UserProfile,
    coverLetter: string
  ): Promise<ActionBookApplyResult> {
    const selectors = SELECTOR_PROFILES[platform];
    const manualSelectors = await this.getManualSelectors(platform);
    const mergedSelectors: ApplySelectorProfile = {
      ...selectors,
      applyButtons: toArray([...manualSelectors, ...selectors.applyButtons]),
      nextButtons: toArray([...manualSelectors, ...selectors.nextButtons]),
      submitButtons: toArray([...manualSelectors, ...selectors.submitButtons]),
      fullNameFields: toArray([...manualSelectors, ...selectors.fullNameFields]),
      emailFields: toArray([...manualSelectors, ...selectors.emailFields]),
      phoneFields: toArray([...manualSelectors, ...selectors.phoneFields]),
      coverLetterFields: toArray([...manualSelectors, ...selectors.coverLetterFields]),
      resumeUploadFields: toArray([...manualSelectors, ...selectors.resumeUploadFields])
    };

    let cvFilePath: string | null = null;

    try {
      await this.runBrowserCommand(["open", job.url]);
      await this.waitForBody();

      let safety = await this.detectSafetySignals(job.url);
      if (safety.requiresCaptcha || safety.requiresOtp || safety.paymentStepDetected) {
        return safety;
      }

      cvFilePath = await this.createTemporaryCv(profile.cv_text);
      const applicantName = this.readPersonalString(profile, [
        "full_name",
        "name",
        "first_name"
      ]);
      const applicantEmail = this.readPersonalString(profile, ["email"]);
      const applicantPhone = this.readPersonalString(profile, ["phone", "mobile", "contact"]);

      const applyClicked = await this.tryClickAny(mergedSelectors.applyButtons);
      if (!applyClicked) {
        return {
          success: false,
          pageUrl: job.url,
          message: "Apply button was not found on this listing."
        };
      }

      await this.runBrowserCommand(["wait-nav", "--timeout", "10000"]).catch(() => undefined);

      if (applicantName) {
        await this.tryFillAny(mergedSelectors.fullNameFields, applicantName);
      }
      if (applicantEmail) {
        await this.tryFillAny(mergedSelectors.emailFields, applicantEmail);
      }
      if (applicantPhone) {
        await this.tryFillAny(mergedSelectors.phoneFields, applicantPhone);
      }

      await this.tryFillAny(mergedSelectors.coverLetterFields, coverLetter);

      if (cvFilePath) {
        await this.tryUploadAny(mergedSelectors.resumeUploadFields, cvFilePath);
      }

      if (platform === "jobstreet") {
        await this.tryClickAny(mergedSelectors.nextButtons);
        await this.runBrowserCommand(["wait-nav", "--timeout", "10000"]).catch(() => undefined);
        await this.tryClickAny(mergedSelectors.nextButtons);
        await this.runBrowserCommand(["wait-nav", "--timeout", "10000"]).catch(() => undefined);
      }

      if (platform === "linkedin") {
        await this.tryClickAny(mergedSelectors.nextButtons);
        await this.runBrowserCommand(["wait-nav", "--timeout", "10000"]).catch(() => undefined);
      }

      const submitted = await this.tryClickAny(mergedSelectors.submitButtons);
      safety = await this.detectSafetySignals(job.url);
      if (safety.requiresCaptcha || safety.requiresOtp || safety.paymentStepDetected) {
        return safety;
      }

      return {
        success: submitted,
        pageUrl: job.url,
        message: submitted
          ? "Application form steps executed via ActionBook."
          : "Submit button was not found. Application left for manual review."
      };
    } catch (error) {
      const message = error instanceof Error ? error.message : "ActionBook apply flow failed";
      return {
        success: false,
        pageUrl: job.url,
        message
      };
    } finally {
      await this.safeCloseBrowser();
      if (cvFilePath) {
        await fs.unlink(cvFilePath).catch(() => undefined);
      }
    }
  }

  private async fetchPageText(url: string): Promise<string> {
    let lastError: unknown;
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      try {
        await this.runBrowserCommand(["open", url]);
        await this.waitForBody();
        const response = await this.runBrowserCommand(["text", "--mode", "raw"]);
        return this.extractTextPayload(response);
      } catch (error) {
        lastError = error;
        if (!this.isBrowserNotRunningError(error) || attempt === 3) {
          throw error;
        }
      } finally {
        await this.safeCloseBrowser();
      }
    }

    throw lastError instanceof Error
      ? lastError
      : new Error("ActionBook failed to fetch page text.");
  }

  private async extractJobsFromPageText(
    platform: Platform,
    pageUrl: string,
    pageText: string,
    preferences: JobPreferences
  ): Promise<JobListing[]> {
    const instructions = [
      "Extract up to 12 job listings from this scraped job-search page text.",
      "Return only JSON with shape: { jobs: Job[] }.",
      "Each Job must contain: jobTitle, company, description, requirements, url, platform.",
      "Keep description and requirements concise.",
      "If a value is unknown, use an empty string.",
      "If no jobs are identifiable, return {\"jobs\":[]}."
    ].join(" ");

    const raw = await groqClient.complete(
      [
        {
          role: "system",
          content: instructions
        },
        {
          role: "user",
          content: JSON.stringify({
            platform,
            pageUrl,
            userPreferences: {
              job_titles: preferences.job_titles,
              location: preferences.location
            },
            pageText
          })
        }
      ],
      0.1
    );

    const parsed = extractJsonObject<{ jobs: unknown[] }>(raw);
    const validated = scrapeOutputSchema.parse(parsed);

    return validated.jobs
      .map((item) => ({
        jobTitle: item.jobTitle.trim(),
        company: item.company.trim(),
        description: (item.description ?? "").trim(),
        requirements: (item.requirements ?? "").trim(),
        url: this.normalizeUrl(item.url, pageUrl),
        platform
      }))
      .filter((job) => Boolean(job.jobTitle) && Boolean(job.company));
  }

  private buildSearchUrls(platform: Platform, preferences: JobPreferences): string[] {
    const keyword = preferences.job_titles[0] ?? "software engineer";
    const encodedKeyword = encodeURIComponent(keyword);
    const encodedLocation = encodeURIComponent(preferences.location);

    if (platform === "linkedin") {
      return [
        `https://www.linkedin.com/jobs/search/?keywords=${encodedKeyword}&location=${encodedLocation}`
      ];
    }

    if (platform === "jobstreet") {
      return [
        `https://www.jobstreet.com.sg/jobs?keywords=${encodedKeyword}&location=${encodedLocation}`
      ];
    }

    return [
      `https://www.fastjobs.sg/search?keyword=${encodedKeyword}&location=${encodedLocation}`
    ];
  }

  private async getManualSelectors(platform: Platform): Promise<string[]> {
    const cached = this.manualSelectorCache.get(platform);
    if (cached) {
      return cached;
    }

    try {
      const domain = PLATFORM_DOMAINS[platform];
      const searchText = await this.apiClient.searchActions({
        query: `${platform} apply`,
        domain,
        page: 1,
        page_size: 5
      });
      const areaId = this.extractAreaId(searchText);
      if (!areaId) {
        this.manualSelectorCache.set(platform, []);
        return [];
      }

      const manualText = await this.apiClient.getActionByAreaId(areaId);
      const selectors = this.extractCssSelectors(manualText);
      this.manualSelectorCache.set(platform, selectors);
      return selectors;
    } catch (error) {
      const reason = error instanceof Error ? error.message : "Unknown manual lookup error";
      console.warn(`ActionBook manual lookup failed for ${platform}: ${reason}`);
      this.manualSelectorCache.set(platform, []);
      return [];
    }
  }

  private extractAreaId(input: string): string | null {
    const matches = input.match(AREA_ID_REGEX);
    return matches?.[0] ?? null;
  }

  private extractCssSelectors(manualText: string): string[] {
    const selectors = new Set<string>();
    const cssMatches = manualText.matchAll(/- css:\s+(.+?)\s+\(confidence:/g);
    for (const match of cssMatches) {
      const selector = match[1]?.trim();
      if (selector) {
        selectors.add(selector);
      }
    }

    const idMatches = manualText.matchAll(/- id:\s+(.+?)\s+\(confidence:/g);
    for (const match of idMatches) {
      const selector = match[1]?.trim();
      if (selector) {
        selectors.add(selector);
      }
    }

    return Array.from(selectors);
  }

  private normalizeUrl(candidate: string | undefined, fallback: string): string {
    if (!candidate) {
      return fallback;
    }

    try {
      return new URL(candidate).toString();
    } catch {
      try {
        return new URL(candidate, fallback).toString();
      } catch {
        return fallback;
      }
    }
  }

  private async waitForBody(): Promise<void> {
    await this.runBrowserCommand(["wait", "body", "--timeout", "15000"]).catch(
      () => undefined
    );
  }

  private async detectSafetySignals(fallbackUrl: string): Promise<ActionBookApplyResult> {
    const pageText = await this.safeReadPageText();
    const lower = pageText.toLowerCase();

    const requiresCaptcha = CAPTCHA_PATTERN.test(lower);
    const requiresOtp = OTP_PATTERN.test(lower);
    const paymentStepDetected = PAYMENT_PATTERN.test(lower);

    if (requiresCaptcha || requiresOtp || paymentStepDetected) {
      return {
        success: false,
        pageUrl: fallbackUrl,
        requiresCaptcha,
        requiresOtp,
        paymentStepDetected,
        message: paymentStepDetected
          ? "Payment step detected. Agent stopped."
          : "CAPTCHA or OTP detected. Manual action required."
      };
    }

    return {
      success: true,
      pageUrl: fallbackUrl
    };
  }

  private readPersonalString(profile: UserProfile, keys: string[]): string | null {
    for (const key of keys) {
      const value = profile.personal_details[key];
      if (typeof value === "string" && value.trim().length > 0) {
        return value.trim();
      }
    }
    return null;
  }

  private async createTemporaryCv(cvText: string): Promise<string> {
    const filePath = join(tmpdir(), `job-agent-cv-${Date.now()}.txt`);
    await fs.writeFile(filePath, cvText, "utf8");
    return filePath;
  }

  private async safeReadPageText(): Promise<string> {
    try {
      const response = await this.runBrowserCommand(["text", "--mode", "raw"]);
      return this.extractTextPayload(response).slice(0, 12000);
    } catch {
      return "";
    }
  }

  private extractTextPayload(payload: unknown): string {
    if (typeof payload === "string") {
      return payload;
    }
    if (!payload || typeof payload !== "object") {
      return "";
    }

    const result = payload as Record<string, unknown>;
    const text =
      (typeof result.text === "string" && result.text) ||
      (typeof result.result === "string" && result.result) ||
      (typeof result.content === "string" && result.content) ||
      "";

    return text;
  }

  private async tryClickAny(selectors: string[]): Promise<boolean> {
    for (const selector of selectors) {
      try {
        await this.runBrowserCommand(["click", "--wait", "3000", selector]);
        return true;
      } catch {
        continue;
      }
    }
    return false;
  }

  private async tryFillAny(selectors: string[], value: string): Promise<boolean> {
    if (!value.trim()) {
      return false;
    }
    for (const selector of selectors) {
      try {
        await this.runBrowserCommand(["fill", "--wait", "3000", selector, value]);
        return true;
      } catch {
        continue;
      }
    }
    return false;
  }

  private async tryUploadAny(selectors: string[], filePath: string): Promise<boolean> {
    for (const selector of selectors) {
      try {
        await this.runBrowserCommand([
          "upload",
          "--wait",
          "3000",
          "--selector",
          selector,
          filePath
        ]);
        return true;
      } catch {
        continue;
      }
    }
    return false;
  }

  private async safeCloseBrowser(): Promise<void> {
    await this.runBrowserCommand(["close"]).catch(() => undefined);
  }

  private async runBrowserCommand(args: string[]): Promise<unknown> {
    return this.runCliCommand(["browser", ...args]);
  }

  private async runCliCommand(args: string[]): Promise<unknown> {
    return this.enqueueCliCommand(
      () =>
        new Promise((resolve, reject) => {
          if (!this.hasLoggedBrowserSelection) {
            this.hasLoggedBrowserSelection = true;
            const browserInfo = RESOLVED_ACTIONBOOK_BROWSER_PATH ?? "auto-discovery";
            console.info(`[ActionBook] Browser target: ${browserInfo}`);
          }

          const commandArgs = [
            ACTIONBOOK_CLI_PATH,
            "--json",
            "--headless",
            "--browser-mode",
            ACTIONBOOK_BROWSER_MODE
          ];

          if (ACTIONBOOK_PROFILE) {
            commandArgs.push("--profile", ACTIONBOOK_PROFILE);
          }

          if (RESOLVED_ACTIONBOOK_BROWSER_PATH) {
            commandArgs.push("--browser-path", RESOLVED_ACTIONBOOK_BROWSER_PATH);
          }

          if (env.ACTIONBOOK_API_KEY) {
            commandArgs.push("--api-key", env.ACTIONBOOK_API_KEY);
          }

          commandArgs.push(...args);

          const child = spawn(process.execPath, commandArgs, {
            env: {
              ...process.env,
              ACTIONBOOK_API_KEY: env.ACTIONBOOK_API_KEY
            },
            windowsHide: true
          });

          let settled = false;
          let stdout = "";
          let stderr = "";
          const timer = setTimeout(() => {
            if (settled) {
              return;
            }
            settled = true;
            child.kill();
            reject(
              new Error(
                `ActionBook command timed out after ${ACTIONBOOK_COMMAND_TIMEOUT_MS}ms.`
              )
            );
          }, ACTIONBOOK_COMMAND_TIMEOUT_MS);

          child.stdout.on("data", (chunk) => {
            stdout += chunk.toString();
          });

          child.stderr.on("data", (chunk) => {
            stderr += chunk.toString();
          });

          child.on("error", (error) => {
            if (settled) {
              return;
            }
            settled = true;
            clearTimeout(timer);
            reject(error);
          });

          child.on("close", (code) => {
            if (settled) {
              return;
            }
            settled = true;
            clearTimeout(timer);
            const combined = `${stdout}\n${stderr}`;
            const parsed = this.extractLastJsonObject(combined);

            if (code === 0) {
              if (parsed !== null) {
                const asObj = parsed as Record<string, unknown>;
                if (asObj.success === false) {
                  const message = this.extractCliErrorMessage(asObj);
                  reject(new Error(message));
                  return;
                }
                resolve(parsed);
                return;
              }
              resolve(combined.trim());
              return;
            }

            const parsedMessage =
              parsed && this.extractCliErrorMessage(parsed as Record<string, unknown>);
            const message =
              typeof parsedMessage === "string" && parsedMessage.trim().length > 0
                ? parsedMessage
                : combined.trim() || `ActionBook CLI failed with exit code ${code}.`;
            reject(new Error(message));
          });
        })
    );
  }

  private enqueueCliCommand<T>(task: () => Promise<T>): Promise<T> {
    const run = this.cliQueue.then(task, task);
    this.cliQueue = run.then(
      () => undefined,
      () => undefined
    );
    return run;
  }

  private extractCliErrorMessage(payload: Record<string, unknown>): string {
    const error = payload.error;
    if (error && typeof error === "object" && "message" in error) {
      const message = (error as { message?: unknown }).message;
      if (typeof message === "string" && message.trim()) {
        return message;
      }
    }

    const directMessage = payload.message;
    if (typeof directMessage === "string" && directMessage.trim()) {
      return directMessage;
    }

    return "ActionBook command failed.";
  }

  private extractLastJsonObject(raw: string): unknown | null {
    const cleaned = raw
      .replace(/\u001b\[[0-9;]*m/g, "")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);

    for (let index = cleaned.length - 1; index >= 0; index -= 1) {
      const line = cleaned[index];
      if (!line.startsWith("{") || !line.endsWith("}")) {
        continue;
      }
      try {
        return JSON.parse(line);
      } catch {
        continue;
      }
    }
    return null;
  }

  private isBrowserNotRunningError(error: unknown): boolean {
    if (!(error instanceof Error)) {
      return false;
    }
    return /browser not running/i.test(error.message);
  }
}

export const actionBookClient = new ActionBookClient();
