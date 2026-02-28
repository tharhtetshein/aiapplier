import { z } from "zod";
import { env } from "../config/env.js";
import { aContextClient } from "../lib/acontext.js";
import { actionBookClient } from "../lib/actionbook.js";
import { brightDataClient } from "../lib/brightdata.js";
import { groqClient } from "../lib/groq.js";
import {
  ActionBookApplyResult,
  AgentRunResult,
  ApplicationRecord,
  ApplicationStatus,
  JobListing,
  JobPreferences,
  Platform,
  ScoreResult,
  ScoreDecision,
  UserProfile
} from "../types/domain.js";
import { extractJsonObject } from "../utils/json.js";
import { randomBetween, wait } from "../utils/wait.js";
import { databaseService } from "./database-service.js";
import { linkedInPythonApplyService } from "./linkedin-python-apply-service.js";
import { linkedInPythonScraperService } from "./linkedin-python-scraper-service.js";

type ScrapeProvider = "python" | "actionbook" | "brightdata" | "hybrid";
type ApplyProvider = "python" | "actionbook" | "hybrid";

const scoreSchema = z.object({
  score: z.number().min(0).max(100),
  reason: z.string().min(1),
  decision: z.enum(["apply", "flag", "skip"])
});

class HumanVerificationError extends Error {
  constructor(message: string, public readonly pageUrl?: string) {
    super(message);
    this.name = "HumanVerificationError";
  }
}

class PaymentStepError extends Error {
  constructor(message: string, public readonly pageUrl?: string) {
    super(message);
    this.name = "PaymentStepError";
  }
}

const normalizeDecisionByScore = (score: number): ScoreDecision => {
  if (score > 70) {
    return "apply";
  }
  if (score >= 40) {
    return "flag";
  }
  return "skip";
};

const mapDecisionToStatus = (decision: ScoreDecision): ApplicationStatus => {
  if (decision === "apply") {
    return "applied";
  }
  if (decision === "flag") {
    return "flagged";
  }
  return "skipped";
};

const toErrorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : "Unexpected error";

export class AgentService {
  private platformDelayTracker: Partial<Record<Platform, number>> = {};

  async runForUser(userId: string): Promise<AgentRunResult> {
    const runId = `${userId}-${Date.now()}`;
    console.info(`[Agent] Run started for user ${userId}`);
    await this.captureTelemetry("agent.run.started", {
      userId,
      runId,
      scrapeProvider: this.resolveScrapeProvider(),
      applyProvider: this.resolveApplyProvider()
    });

    try {
      const context = await databaseService.getUserContext(userId);
      const personalDetails = (context.profile?.personal_details ?? {}) as Record<
        string,
        unknown
      >;
      const jobs = await this.scrapeJobs(context.preferences, personalDetails);
      const createdItems: ApplicationRecord[] = [];
      const alerts: string[] = [];

      await this.captureTelemetry("agent.jobs.scraped", {
        userId,
        runId,
        jobCount: jobs.length,
        scrapeProvider: this.resolveScrapeProvider()
      });

      if (jobs.length === 0) {
        alerts.push(
          "No jobs were scraped. Make sure linkedin_email and linkedin_password are set in your Personal Details, and that your job preferences (job titles, location) are saved."
        );
      }

      let applied = 0;
      let flagged = 0;
      let skipped = 0;
      let errors = 0;

      for (const job of jobs) {
        console.info(`[Agent] Evaluating ${job.platform} | ${job.company} | ${job.jobTitle}`);
        const alreadyExists = await databaseService.hasExistingApplication(
          userId,
          job.company,
          job.jobTitle
        );
        if (alreadyExists) {
          skipped += 1;
          continue;
        }

        const scoreResult = await this.scoreJob(job, context.preferences);
        const decision = normalizeDecisionByScore(scoreResult.score);
        const statusFromScore = mapDecisionToStatus(decision);

        await this.captureTelemetry("agent.job.scored", {
          userId,
          runId,
          company: job.company,
          jobTitle: job.jobTitle,
          platform: job.platform,
          score: scoreResult.score,
          decision: statusFromScore
        });

        if (statusFromScore !== "applied") {
          const stored = await databaseService.createApplication({
            user_id: userId,
            job_title: job.jobTitle,
            company: job.company,
            platform: job.platform,
            status: statusFromScore,
            cover_letter: null,
            job_url: job.url
          });

          createdItems.push(stored);
          if (statusFromScore === "flagged") {
            flagged += 1;
          } else {
            skipped += 1;
          }
          continue;
        }

        const coverLetter = await this.generateCoverLetter(context.profile.cv_text, job);
        const pendingRecord = await databaseService.createApplication({
          user_id: userId,
          job_title: job.jobTitle,
          company: job.company,
          platform: job.platform,
          status: "flagged",
          cover_letter: coverLetter,
          job_url: job.url
        });

        try {
          await this.delayForPlatform(job.platform);
          const applyResult = await this.applyToJob(job, context.profile, coverLetter);
          this.validateSafetyRules(applyResult);

          if (!applyResult.success) {
            throw new Error(applyResult.message ?? "Unknown apply error.");
          }

          const updated = await databaseService.updateApplicationStatus(
            pendingRecord.id,
            "applied"
          );
          createdItems.push(updated);
          applied += 1;

          await this.captureTelemetry("agent.job.applied", {
            userId,
            runId,
            company: job.company,
            jobTitle: job.jobTitle,
            platform: job.platform,
            applyProvider: this.resolveApplyProvider(),
            pageUrl: applyResult.pageUrl ?? job.url
          });
        } catch (error) {
          const message =
            error instanceof Error ? error.message : "Unhandled application error.";
          await databaseService.createApplicationError({
            application_id: pendingRecord.id,
            error_message: message,
            page_url:
              error instanceof HumanVerificationError || error instanceof PaymentStepError
                ? error.pageUrl
                : applyUrlFallback(job)
          });

          // Keep as flagged so user can review and decide the next step manually.
          const flaggedRecord = await databaseService.updateApplicationStatus(
            pendingRecord.id,
            "flagged"
          );

          createdItems.push(flaggedRecord);
          flagged += 1;
          errors += 1;
          alerts.push(`[${job.platform}] ${job.company} - ${job.jobTitle}: ${message}`);

          await this.captureTelemetry("agent.job.apply_failed", {
            userId,
            runId,
            company: job.company,
            jobTitle: job.jobTitle,
            platform: job.platform,
            applyProvider: this.resolveApplyProvider(),
            message
          });
        }
      }

      const result: AgentRunResult = {
        applied,
        flagged,
        skipped,
        errors,
        alerts,
        items: createdItems
      };

      await this.captureTelemetry("agent.run.completed", {
        userId,
        runId,
        ...result
      });
      return result;
    } catch (error) {
      await this.captureTelemetry("agent.run.failed", {
        userId,
        runId,
        message: toErrorMessage(error)
      });
      throw error;
    }
  }

  private async scrapeJobs(
    preferences: JobPreferences,
    personalDetails: Record<string, unknown>
  ): Promise<JobListing[]> {
    const provider = this.resolveScrapeProvider();
    const aggregated: JobListing[] = [];
    const credentials = this.extractLinkedInCredentials(personalDetails);

    if (provider === "python" || provider === "hybrid") {
      if (!credentials) {
        if (provider === "python") {
          throw new Error(
            "LinkedIn credentials missing. Add linkedin_email and linkedin_password to your Personal Details."
          );
        }
        console.warn(
          "[Agent] LinkedIn credentials missing. Skipping Python scraper in hybrid mode."
        );
      } else {
        console.info("[Agent] Scraping LinkedIn via Python scraper...");
        try {
          const jobs = await linkedInPythonScraperService.scrapeJobs(preferences, credentials);
          aggregated.push(...jobs);
          console.info(`[Agent] Scraped ${jobs.length} jobs from LinkedIn (python)`);
        } catch (error) {
          if (provider === "python") {
            throw error;
          }
          console.warn(
            `[Agent] Python scraper failed in hybrid mode: ${toErrorMessage(error)}`
          );
        }
      }
    }

    if (provider === "actionbook" || provider === "hybrid") {
      console.info("[Agent] Scraping LinkedIn via ActionBook...");
      try {
        const jobs = await actionBookClient.scrapeJobs("linkedin", preferences);
        aggregated.push(...jobs);
        console.info(`[Agent] Scraped ${jobs.length} jobs from LinkedIn (actionbook)`);
      } catch (error) {
        if (provider === "actionbook") {
          throw error;
        }
        console.warn(
          `[Agent] ActionBook scraper failed in hybrid mode: ${toErrorMessage(error)}`
        );
      }
    }

    if (provider === "brightdata" || provider === "hybrid") {
      console.info("[Agent] Scraping LinkedIn via Bright Data...");
      try {
        const jobs = await brightDataClient.scrapeLinkedInJobs(preferences);
        aggregated.push(...jobs);
        console.info(`[Agent] Scraped ${jobs.length} jobs from LinkedIn (brightdata)`);
      } catch (error) {
        if (provider === "brightdata") {
          throw error;
        }
        console.warn(
          `[Agent] Bright Data scraper failed in hybrid mode: ${toErrorMessage(error)}`
        );
      }
    }

    const deduped = this.dedupeJobs(aggregated);
    console.info(`[Agent] Total deduped jobs: ${deduped.length}`);
    return deduped;
  }

  private async scoreJob(
    job: JobListing,
    preferences: {
      job_titles: string[];
      salary_min: number;
      salary_max: number;
      location: string;
      job_type: string;
      industries_to_avoid: string[];
    }
  ): Promise<ScoreResult> {
    const prompt = [
      "You are a strict job-matching engine.",
      "Evaluate the job listing against the user preferences.",
      "Return only JSON with keys: score, reason, decision.",
      'decision must be one of: "apply", "flag", "skip".',
      "No markdown."
    ].join(" ");

    const raw = await groqClient.complete(
      [
        { role: "system", content: prompt },
        {
          role: "user",
          content: JSON.stringify({
            userPreferences: preferences,
            listing: job
          })
        }
      ],
      0.1
    );

    const parsed = extractJsonObject<ScoreResult>(raw);
    const validated = scoreSchema.parse(parsed);
    const forcedDecision = normalizeDecisionByScore(validated.score);

    return {
      score: validated.score,
      reason: validated.reason,
      decision: forcedDecision
    };
  }

  private async generateCoverLetter(cvText: string, job: JobListing): Promise<string> {
    const prompt = [
      "You write concise, professional cover letters.",
      "Generate exactly 3 short paragraphs.",
      "Tailor to the job title, company, and requirements.",
      "Do not use placeholders.",
      "Do not include a subject line."
    ].join(" ");

    return groqClient.complete(
      [
        { role: "system", content: prompt },
        {
          role: "user",
          content: JSON.stringify({
            cvText,
            job
          })
        }
      ],
      0.4
    );
  }

  private async applyToJob(
    job: JobListing,
    profile: UserProfile,
    coverLetter: string
  ): Promise<ActionBookApplyResult> {
    const provider = this.resolveApplyProvider();

    if (provider === "python") {
      return linkedInPythonApplyService.applyEasyApply(job, profile, coverLetter);
    }

    if (provider === "actionbook") {
      return actionBookClient.fillApplicationForm(
        job.platform,
        job,
        profile,
        coverLetter
      );
    }

    return this.applyViaHybridProviders(job, profile, coverLetter);
  }

  private validateSafetyRules(result: ActionBookApplyResult): void {
    if (result.paymentStepDetected) {
      throw new PaymentStepError(
        "Payment step detected. Agent stopped before payment.",
        result.pageUrl
      );
    }

    if (result.requiresCaptcha || result.requiresOtp) {
      throw new HumanVerificationError(
        "CAPTCHA or OTP detected. Manual user action is required.",
        result.pageUrl
      );
    }
  }

  private async delayForPlatform(platform: Platform): Promise<void> {
    const now = Date.now();
    const previous = this.platformDelayTracker[platform];
    const delay = randomBetween(3000, 5000);

    if (previous) {
      const elapsed = now - previous;
      if (elapsed < delay) {
        await wait(delay - elapsed);
      }
    }

    this.platformDelayTracker[platform] = Date.now();
  }

  private extractLinkedInCredentials(
    personalDetails: Record<string, unknown>
  ): { email: string; password: string } | null {
    const email =
      typeof personalDetails.linkedin_email === "string"
        ? personalDetails.linkedin_email.trim()
        : typeof personalDetails.email === "string"
          ? personalDetails.email.trim()
          : "";
    const password =
      typeof personalDetails.linkedin_password === "string"
        ? personalDetails.linkedin_password.trim()
        : typeof personalDetails.password === "string"
          ? personalDetails.password.trim()
          : "";

    if (!email || !password) {
      return null;
    }

    return { email, password };
  }

  private dedupeJobs(items: JobListing[]): JobListing[] {
    const seen = new Set<string>();
    const deduped: JobListing[] = [];
    for (const item of items) {
      const key = `${item.company.trim().toLowerCase()}::${item.jobTitle
        .trim()
        .toLowerCase()}`;
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
      deduped.push(item);
    }
    return deduped;
  }

  private resolveScrapeProvider(): ScrapeProvider {
    return env.JOB_SCRAPE_PROVIDER;
  }

  private resolveApplyProvider(): ApplyProvider {
    if (env.JOB_APPLY_PROVIDER !== "python") {
      return env.JOB_APPLY_PROVIDER;
    }
    if (env.LINKEDIN_APPLY_ENGINE === "actionbook") {
      return "actionbook";
    }
    return "python";
  }

  private async applyViaHybridProviders(
    job: JobListing,
    profile: UserProfile,
    coverLetter: string
  ): Promise<ActionBookApplyResult> {
    const pythonResult = await linkedInPythonApplyService.applyEasyApply(
      job,
      profile,
      coverLetter
    );

    if (
      pythonResult.success ||
      pythonResult.requiresCaptcha ||
      pythonResult.requiresOtp ||
      pythonResult.paymentStepDetected
    ) {
      return pythonResult;
    }

    const actionBookResult = await actionBookClient.fillApplicationForm(
      job.platform,
      job,
      profile,
      coverLetter
    );

    if (actionBookResult.success) {
      return actionBookResult;
    }

    const parts: string[] = [];
    if (pythonResult.message) {
      parts.push(`[python] ${pythonResult.message}`);
    }
    if (actionBookResult.message) {
      parts.push(`[actionbook] ${actionBookResult.message}`);
    }

    return {
      success: false,
      pageUrl: actionBookResult.pageUrl ?? pythonResult.pageUrl ?? job.url,
      requiresCaptcha: Boolean(
        actionBookResult.requiresCaptcha || pythonResult.requiresCaptcha
      ),
      requiresOtp: Boolean(actionBookResult.requiresOtp || pythonResult.requiresOtp),
      paymentStepDetected: Boolean(
        actionBookResult.paymentStepDetected || pythonResult.paymentStepDetected
      ),
      message:
        parts.join(" ") ||
        "Hybrid apply failed: both python and actionbook providers were unsuccessful."
    };
  }

  private async captureTelemetry(
    event: string,
    payload: Record<string, unknown>
  ): Promise<void> {
    await aContextClient.capture(event, payload);
  }
}

const applyUrlFallback = (job: JobListing): string => job.url;

export const agentService = new AgentService();
