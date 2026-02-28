import cors from "cors";
import express from "express";
import { z } from "zod";
import { env } from "./config/env.js";
import { agentService } from "./services/agent-service.js";
import { databaseService } from "./services/database-service.js";

const app = express();

app.use(cors());
app.use(express.json({ limit: "5mb" }));

const userSchema = z.object({
  email: z.string().email(),
  full_name: z.string().min(1),
  phone: z.string().min(1).optional().nullable()
});

const profileSchema = z.object({
  cv_text: z.string().min(1),
  skills: z.array(z.string()).default([]),
  work_history: z.array(z.unknown()).default([]),
  personal_details: z.record(z.unknown()).default({})
});

const preferencesSchema = z.object({
  job_titles: z.array(z.string()).min(1),
  salary_min: z.number().int().min(0),
  salary_max: z.number().int().min(0),
  location: z.string().min(1),
  job_type: z.string().min(1),
  industries_to_avoid: z.array(z.string()).default([])
});

const reviewSchema = z.object({
  action: z.enum(["approve", "reject"])
});

const requireUserId = (value: unknown): string => {
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new Error("userId query param is required.");
  }
  return value;
};

const requireEmail = (value: unknown): string => {
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new Error("email query param is required.");
  }
  return z.string().email().parse(value);
};

app.get("/health", (_req, res) => {
  res.json({ status: "ok" });
});

app.post("/api/users", async (req, res) => {
  try {
    const payload = userSchema.parse(req.body);
    const user = await databaseService.createUser(payload);
    res.status(201).json(user);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.get("/api/users/by-email", async (req, res) => {
  try {
    const email = requireEmail(req.query.email);
    const user = await databaseService.getUserByEmail(email);
    if (!user) {
      res.status(404).json({ error: "User not found." });
      return;
    }
    res.json(user);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.get("/api/user-context/:userId", async (req, res) => {
  try {
    const userId = req.params.userId;
    const context = await databaseService.getUserContextOptional(userId);
    res.json(context);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.put("/api/user-profile/:userId", async (req, res) => {
  try {
    const userId = req.params.userId;
    const payload = profileSchema.parse(req.body);
    const profile = await databaseService.upsertUserProfile({
      user_id: userId,
      ...payload
    });
    res.json(profile);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.put("/api/job-preferences/:userId", async (req, res) => {
  try {
    const userId = req.params.userId;
    const payload = preferencesSchema.parse(req.body);
    const preferences = await databaseService.upsertJobPreferences({
      user_id: userId,
      ...payload
    });
    res.json(preferences);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.post("/api/agent/run/:userId", async (req, res) => {
  try {
    const userId = req.params.userId;
    const result = await agentService.runForUser(userId);
    res.json(result);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.get("/api/applications", async (req, res) => {
  try {
    const userId = requireUserId(req.query.userId);
    const applications = await databaseService.listApplications(userId);
    res.json(applications);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.get("/api/applications/flagged", async (req, res) => {
  try {
    const userId = requireUserId(req.query.userId);
    const applications = await databaseService.listFlaggedApplications(userId);
    res.json(applications);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.post("/api/applications/:applicationId/review", async (req, res) => {
  try {
    const applicationId = req.params.applicationId;
    const { action } = reviewSchema.parse(req.body);
    const status = action === "approve" ? "applied" : "skipped";
    const updated = await databaseService.updateApplicationStatus(applicationId, status);
    res.json(updated);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.get("/api/stats", async (req, res) => {
  try {
    const userId = requireUserId(req.query.userId);
    const stats = await databaseService.getStats(userId);
    res.json(stats);
  } catch (error) {
    res.status(400).json({ error: toErrorMessage(error) });
  }
});

app.listen(env.PORT, () => {
  console.log(`Server listening on http://localhost:${env.PORT}`);
});

const toErrorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : "Unexpected error";
