import { env } from "../config/env.js";

const DEFAULT_ACONTEXT_BASE_URL = "https://api.acontext.app";
const DEFAULT_ACONTEXT_EVENT_PATH = "/v1/events";
const ACONTEXT_TIMEOUT_MS = 5_000;

const toErrorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : "Unknown AContext error";

export class AContextClient {
  async capture(event: string, payload: Record<string, unknown>): Promise<void> {
    if (!env.ACONTEXT_ENABLED) {
      return;
    }

    const endpoint = this.resolveEndpoint();
    if (!endpoint) {
      console.warn(
        "[AContext] ACONTEXT_BASE_URL is invalid. Skipping telemetry emission."
      );
      return;
    }

    const controller = new AbortController();
    const timer = setTimeout(() => {
      controller.abort();
    }, ACONTEXT_TIMEOUT_MS);

    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: this.buildHeaders(),
        body: JSON.stringify({
          source: "job-application-ai-agent",
          event,
          timestamp: new Date().toISOString(),
          payload
        }),
        signal: controller.signal
      });

      if (!response.ok) {
        const details = await response.text().catch(() => "");
        const suffix = details ? ` - ${details.slice(0, 200)}` : "";
        throw new Error(`HTTP ${response.status} ${response.statusText}${suffix}`);
      }
    } catch (error) {
      console.warn(`[AContext] Capture failed for "${event}": ${toErrorMessage(error)}`);
    } finally {
      clearTimeout(timer);
    }
  }

  private resolveEndpoint(): string | null {
    const baseOrEndpoint = env.ACONTEXT_BASE_URL?.trim();
    if (!baseOrEndpoint) {
      return `${DEFAULT_ACONTEXT_BASE_URL}${DEFAULT_ACONTEXT_EVENT_PATH}`;
    }

    try {
      const url = new URL(baseOrEndpoint);
      if (url.pathname === "/" || url.pathname.trim().length === 0) {
        url.pathname = DEFAULT_ACONTEXT_EVENT_PATH;
      }
      return url.toString();
    } catch {
      return null;
    }
  }

  private buildHeaders(): Record<string, string> {
    const headers: Record<string, string> = {
      "Content-Type": "application/json"
    };

    if (env.ACONTEXT_API_KEY) {
      headers.Authorization = `Bearer ${env.ACONTEXT_API_KEY}`;
      headers["x-api-key"] = env.ACONTEXT_API_KEY;
    }

    return headers;
  }
}

export const aContextClient = new AContextClient();
