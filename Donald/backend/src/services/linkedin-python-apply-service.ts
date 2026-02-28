import { spawn } from "node:child_process";
import { existsSync, promises as fs } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { env } from "../config/env.js";
import {
  ActionBookApplyResult,
  JobListing,
  UserProfile
} from "../types/domain.js";

const serviceDir = dirname(fileURLToPath(import.meta.url));
const defaultScriptPath = resolve(
  serviceDir,
  "../../../linkedin-easyapply-using-AI/adapter_apply.py"
);

const pythonResponseSchema = z.object({
  success: z.boolean(),
  pageUrl: z.string().optional(),
  requiresCaptcha: z.boolean().optional(),
  requiresOtp: z.boolean().optional(),
  paymentStepDetected: z.boolean().optional(),
  message: z.string().optional()
});

export class LinkedInPythonApplyService {
  async applyEasyApply(
    job: JobListing,
    profile: UserProfile,
    coverLetter: string
  ): Promise<ActionBookApplyResult> {
    const scriptPath = env.LINKEDIN_APPLY_SCRIPT_PATH ?? defaultScriptPath;

    if (!existsSync(scriptPath)) {
      return {
        success: false,
        pageUrl: job.url,
        message: `LinkedIn python adapter not found at: ${scriptPath}`
      };
    }

    const resumeFilePath = await this.createTempResumeFile(profile.cv_text);

    try {
      const payload = {
        job,
        profile,
        coverLetter,
        resumeFilePath,
        headless: env.LINKEDIN_APPLY_HEADLESS
      };

      const raw = await this.runPythonScript(scriptPath, payload);
      const parsed = this.extractLastJsonObject(raw);
      if (!parsed) {
        return {
          success: false,
          pageUrl: job.url,
          message: "LinkedIn python adapter returned no JSON response."
        };
      }

      return pythonResponseSchema.parse(parsed);
    } catch (error) {
      return {
        success: false,
        pageUrl: job.url,
        message:
          error instanceof Error
            ? `LinkedIn python apply failed: ${error.message}`
            : "LinkedIn python apply failed."
      };
    } finally {
      await fs.unlink(resumeFilePath).catch(() => undefined);
    }
  }

  private async createTempResumeFile(cvText: string): Promise<string> {
    const fileName = `linkedin-cv-${Date.now()}-${Math.random()
      .toString(16)
      .slice(2)}.txt`;
    const filePath = resolve(process.cwd(), "backend", ".tmp", fileName);
    await fs.mkdir(resolve(process.cwd(), "backend", ".tmp"), { recursive: true });
    await fs.writeFile(filePath, cvText, "utf8");
    return filePath;
  }

  private async runPythonScript(
    scriptPath: string,
    payload: Record<string, unknown>
  ): Promise<string> {
    return new Promise((resolvePromise, rejectPromise) => {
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
      });

      child.on("error", (error) => {
        rejectPromise(error);
      });

      child.on("close", (code) => {
        if (code === 0) {
          resolvePromise(stdout);
          return;
        }

        const message = stderr.trim() || stdout.trim() || "Python script failed.";
        rejectPromise(new Error(message));
      });

      child.stdin.write(JSON.stringify(payload));
      child.stdin.end();
    });
  }

  private extractLastJsonObject(raw: string): unknown | null {
    const lines = raw
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);

    for (let i = lines.length - 1; i >= 0; i -= 1) {
      const line = lines[i];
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
}

export const linkedInPythonApplyService = new LinkedInPythonApplyService();
