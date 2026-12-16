import { metric } from "@vercel/functions";
import { applyIngestPayload, type IngestPayload } from "@/lib/analytics-service";
import crypto from "node:crypto";

export const dynamic = "force-dynamic";

function isAuthorized(request: Request): boolean {
  const expected = process.env.INGEST_SECRET;
  if (!expected) return false;
  const authHeader = request.headers.get("authorization") ?? "";
  const token = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
  if (token.length !== expected.length) return false;
  return crypto.timingSafeEqual(Buffer.from(token), Buffer.from(expected));
}

export async function POST(request: Request) {
  const startedAt = performance.now();
  if (!isAuthorized(request)) {
    metric("dashboard.ingest", 1, { outcome: "unauthorized" });
    return Response.json({ error: "Unauthorized" }, { status: 401 });
  }

  try {
    const body = (await request.json()) as IngestPayload;
    const result = await applyIngestPayload(body);
    metric("dashboard.ingest", 1, { outcome: "success" });
    return Response.json({ ok: true, ...result });
  } catch (err) {
    metric("dashboard.ingest", 1, { outcome: "error" });
    const message = err instanceof Error ? err.message : "Ingest failed";
    return Response.json({ error: message }, { status: 500 });
  } finally {
    metric("dashboard.ingest_duration_ms", Math.round(performance.now() - startedAt));
  }
}
