/**
 * AI token-usage tracking + monthly budget control (self-contained, DB-backed).
 * Uses raw SQL via the Prisma client so it works even if the generated client's
 * typed delegates lag the schema. recordUsage() logs each Azure OpenAI call; the
 * budget cap soft-disables AI when the month's tokens exceed the limit.
 */
import { randomUUID } from 'crypto';
import { prisma } from '@/lib/db';

export interface Usage {
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
}

const BUDGET_KEY = 'monthlyTokenBudget';

/** Rough per-1K-token blended cost estimate (USD) for display only. */
export const COST_PER_1K: Record<string, number> = {
  'gpt-4.1': 0.004,
  'gpt-5-mini': 0.0015,
  'text-embedding-3-large': 0.00013,
  default: 0.003,
};

function monthStartISO(): string {
  const now = new Date();
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)).toISOString();
}

/** Best-effort usage log — never throws (must not break the AI call). */
export async function recordUsage(
  feature: string,
  model: string,
  usage: Usage | null | undefined,
  userEmail?: string | null
): Promise<void> {
  try {
    if (!usage) return;
    const prompt = usage.prompt_tokens ?? 0;
    const completion = usage.completion_tokens ?? 0;
    const total = usage.total_tokens ?? prompt + completion;
    if (!total) return;
    await prisma.$executeRawUnsafe(
      `INSERT INTO "TokenUsage" ("id","feature","model","promptTokens","completionTokens","totalTokens","userEmail","createdAt")
       VALUES ($1,$2,$3,$4,$5,$6,$7, now())`,
      randomUUID(),
      feature,
      model,
      prompt,
      completion,
      total,
      userEmail ?? null
    );
  } catch {
    /* swallow: telemetry must never break the feature */
  }
}

export async function getMonthlyBudget(): Promise<number> {
  try {
    const rows = (await prisma.$queryRawUnsafe(`SELECT "value" FROM "AppConfig" WHERE "key" = $1`, BUDGET_KEY)) as { value: string }[];
    return rows.length ? Number(rows[0].value) || 0 : 0;
  } catch {
    return 0;
  }
}

export async function setMonthlyBudget(tokens: number): Promise<void> {
  const value = String(Math.max(0, Math.floor(tokens)));
  await prisma.$executeRawUnsafe(
    `INSERT INTO "AppConfig" ("key","value","updatedAt") VALUES ($1,$2, now())
     ON CONFLICT ("key") DO UPDATE SET "value" = EXCLUDED."value", "updatedAt" = now()`,
    BUDGET_KEY,
    value
  );
}

/** Delete this month's usage rows (demo reset -> falls back to sample data). Returns rows deleted. */
export async function resetMonthlyUsage(): Promise<number> {
  try {
    const res = await prisma.$executeRawUnsafe(`DELETE FROM "TokenUsage" WHERE "createdAt" >= $1::timestamp`, monthStartISO());
    return Number(res);
  } catch {
    return 0;
  }
}

export async function getMonthlyTotal(): Promise<number> {
  try {
    const rows = (await prisma.$queryRawUnsafe(
      `SELECT COALESCE(SUM("totalTokens"),0)::float8 AS total FROM "TokenUsage" WHERE "createdAt" >= $1::timestamp`,
      monthStartISO()
    )) as { total: number }[];
    return Number(rows[0]?.total ?? 0);
  } catch {
    return 0;
  }
}

/** True when a positive budget is set and this month's usage has reached it. */
export async function isOverBudget(): Promise<boolean> {
  const budget = await getMonthlyBudget();
  if (budget <= 0) return false;
  return (await getMonthlyTotal()) >= budget;
}

export interface UsageSummary {
  budget: number;
  monthTotal: number;
  monthCost: number;
  byFeature: { feature: string; tokens: number }[];
  byModel: { model: string; tokens: number; cost: number }[];
  daily: { date: string; tokens: number }[];
  overBudget: boolean;
}

function costFor(model: string, tokens: number): number {
  const rate = COST_PER_1K[model] ?? COST_PER_1K.default;
  return (tokens / 1000) * rate;
}

export async function getUsageSummary(): Promise<UsageSummary> {
  const since = monthStartISO();
  const budget = await getMonthlyBudget();

  const byFeatureRaw = (await prisma.$queryRawUnsafe(
    `SELECT "feature", COALESCE(SUM("totalTokens"),0)::float8 AS tokens FROM "TokenUsage" WHERE "createdAt" >= $1::timestamp GROUP BY "feature"`,
    since
  )) as { feature: string; tokens: number }[];

  const byModelRaw = (await prisma.$queryRawUnsafe(
    `SELECT "model", COALESCE(SUM("totalTokens"),0)::float8 AS tokens FROM "TokenUsage" WHERE "createdAt" >= $1::timestamp GROUP BY "model"`,
    since
  )) as { model: string; tokens: number }[];

  const dailyRaw = (await prisma.$queryRawUnsafe(
    `SELECT to_char("createdAt"::date, 'YYYY-MM-DD') AS date, COALESCE(SUM("totalTokens"),0)::float8 AS tokens
     FROM "TokenUsage" WHERE "createdAt" >= $1::timestamp GROUP BY 1 ORDER BY 1`,
    since
  )) as { date: string; tokens: number }[];

  const monthTotal = byFeatureRaw.reduce((s, f) => s + Number(f.tokens), 0);
  const monthCost = byModelRaw.reduce((s, m) => s + costFor(m.model, Number(m.tokens)), 0);

  return {
    budget,
    monthTotal,
    monthCost,
    byFeature: byFeatureRaw.map((f) => ({ feature: f.feature, tokens: Number(f.tokens) })).sort((a, b) => b.tokens - a.tokens),
    byModel: byModelRaw
      .map((m) => ({ model: m.model, tokens: Number(m.tokens), cost: costFor(m.model, Number(m.tokens)) }))
      .sort((a, b) => b.tokens - a.tokens),
    daily: dailyRaw.map((d) => ({ date: d.date, tokens: Number(d.tokens) })),
    overBudget: budget > 0 && monthTotal >= budget,
  };
}
