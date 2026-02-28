import dotenv from "dotenv";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";

const fileDir = dirname(fileURLToPath(import.meta.url));
const envCandidates = [
  resolve(process.cwd(), ".env"),
  resolve(process.cwd(), "..", ".env"),
  resolve(fileDir, "../../../.env")
];

for (const envPath of envCandidates) {
  dotenv.config({ path: envPath, override: false });
}

const optionalNonEmptyString = z.preprocess(
  (value) => {
    if (typeof value === "string" && value.trim().length === 0) {
      return undefined;
    }
    return value;
  },
  z.string().min(1).optional()
);

const booleanFromString = z.preprocess((value) => {
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    if (["true", "1", "yes", "on"].includes(normalized)) {
      return true;
    }
    if (["false", "0", "no", "off"].includes(normalized)) {
      return false;
    }
  }
  return value;
}, z.boolean());

const envSchema = z.object({
  PORT: z.coerce.number().int().positive().default(4000),
  GROQ_API_KEY: z.string().min(1),
  SUPABASE_URL: z.string().url(),
  SUPABASE_ANON_KEY: z.string().min(1),
  ACTIONBOOK_API_KEY: optionalNonEmptyString,
  JOB_SCRAPE_PROVIDER: z
    .enum(["python", "actionbook", "brightdata", "hybrid"])
    .default("python"),
  JOB_APPLY_PROVIDER: z.enum(["python", "actionbook", "hybrid"]).default("python"),
  LINKEDIN_APPLY_ENGINE: z.enum(["python", "actionbook"]).default("python"),
  PYTHON_EXECUTABLE: z.string().default("python"),
  LINKEDIN_APPLY_HEADLESS: booleanFromString.default(true),
  LINKEDIN_APPLY_SCRIPT_PATH: optionalNonEmptyString,
  BRIGHTDATA_API_KEY: optionalNonEmptyString,
  BRIGHTDATA_BASE_URL: optionalNonEmptyString,
  BRIGHTDATA_SCRAPER_ENDPOINT: optionalNonEmptyString,
  BRIGHTDATA_TIMEOUT_MS: z.coerce.number().int().positive().default(60_000),
  ACONTEXT_ENABLED: booleanFromString.default(false),
  ACONTEXT_API_KEY: optionalNonEmptyString,
  ACONTEXT_BASE_URL: optionalNonEmptyString
});

export const env = envSchema.parse(process.env);
