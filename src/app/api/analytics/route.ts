import { metric } from "@vercel/functions";
import { getDashboardData } from "@/lib/analytics-service";
import type { PlatformKey } from "@/lib/analytics-types";

export const dynamic = "force-dynamic";

const VALID_PLATFORMS = new Set<PlatformKey>(["all", "instagram", "youtube", "tiktok"]);

export async function GET(request: Request) {
  const startedAt = performance.now();
  const url = new URL(request.url);
  const rawPlatform = (url.searchParams.get("platform") ?? "all") as PlatformKey;
  const platform: PlatformKey = VALID_PLATFORMS.has(rawPlatform) ? rawPlatform : "all";

  try {
    const data = await getDashboardData(platform);
    metric("dashboard.analytics.fetch", 1, { outcome: "success", platform });
    return Response.json(data, {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (err) {
    metric("dashboard.analytics.fetch", 1, { outcome: "error", platform });
    const message = err instanceof Error ? err.message : "Failed to load dashboard analytics";
    return Response.json({ error: message }, { status: 500 });
  } finally {
    metric("dashboard.analytics.fetch_duration_ms", Math.round(performance.now() - startedAt), {
      platform,
    });
  }
}
