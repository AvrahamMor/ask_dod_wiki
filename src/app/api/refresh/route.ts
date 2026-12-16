import { metric } from "@vercel/functions";
import { applyIngestPayload, getDashboardData, getIsraelHour } from "@/lib/analytics-service";
import type { ViewerComment } from "@/lib/analytics-types";

export const dynamic = "force-dynamic";

interface GraphMediaItem {
  id: string;
  caption?: string;
  permalink?: string;
  timestamp?: string;
  like_count?: number;
  comments_count?: number;
}

interface GraphInsightMetric {
  name: string;
  values?: Array<{ value?: number }>;
}

async function fetchMetaLiveSync(): Promise<{
  synced: boolean;
  insightsIncluded: boolean;
  detail?: string;
}> {
  const token = process.env.META_ACCESS_TOKEN;
  if (!token) {
    return { synced: false, insightsIncluded: false };
  }

  const pageId = process.env.INSTAGRAM_PAGE_ID || "17841450981020700";
  const base = "https://graph.facebook.com/v21.0";

  const [acctRes, mediaRes, currentDashboard] = await Promise.all([
    fetch(`${base}/${pageId}?fields=id,username,followers_count,follows_count,media_count&access_token=${encodeURIComponent(token)}`),
    fetch(`${base}/${pageId}/media?fields=id,caption,permalink,timestamp,like_count,comments_count&limit=50&access_token=${encodeURIComponent(token)}`),
    getDashboardData("all"),
  ]);

  if (!acctRes.ok || !mediaRes.ok) {
    const errText = await (!acctRes.ok ? acctRes.text() : mediaRes.text());
    throw new Error(`Meta Graph API error: ${errText.slice(0, 300)}`);
  }

  const acct = (await acctRes.json()) as {
    followers_count?: number;
    follows_count?: number;
    media_count?: number;
  };
  const mediaJson = (await mediaRes.json()) as { data?: GraphMediaItem[] };
  const mediaList = mediaJson.data ?? [];

  const byMediaId = new Map(
    currentDashboard.episodes
      .filter((e) => e.instagram_media_id)
      .map((e) => [e.instagram_media_id!, e]),
  );

  let insightsIncluded = false;
  let totalViews = 0;
  let totalLikes = 0;
  let totalComments = 0;
  const episodeUpdates = [];
  const nowIso = new Date().toISOString();

  for (const item of mediaList) {
    const existing = byMediaId.get(item.id);
    const slug = existing?.slug || `ig_${item.id}`;

    let views: number | null = existing?.metrics?.instagram?.views ?? null;
    let reach: number | null = existing?.metrics?.instagram?.reach ?? null;
    let shares: number | null = existing?.metrics?.instagram?.shares ?? null;
    let saved: number | null = existing?.metrics?.instagram?.saved ?? null;
    let avgWatch: number | null = existing?.metrics?.instagram?.avg_watch_time_s ?? null;
    let comments: ViewerComment[] = existing?.comments ?? [];

    const [insRes, comRes] = await Promise.all([
      fetch(
        `${base}/${item.id}/insights?metric=views,reach,shares,saved,ig_reels_avg_watch_time&access_token=${encodeURIComponent(token)}`,
      ),
      fetch(`${base}/${item.id}/comments?fields=id,text,timestamp,username&limit=25&access_token=${encodeURIComponent(token)}`),
    ]);

    if (insRes.ok) {
      insightsIncluded = true;
      const insJson = (await insRes.json()) as { data?: GraphInsightMetric[] };
      for (const m of insJson.data ?? []) {
        const val = m.values?.[0]?.value;
        if (typeof val !== "number") continue;
        if (m.name === "views") views = val;
        if (m.name === "reach") reach = val;
        if (m.name === "shares") shares = val;
        if (m.name === "saved") saved = val;
        if (m.name === "ig_reels_avg_watch_time") avgWatch = Math.round((val / 1000) * 10) / 10;
      }
    }

    if (comRes.ok) {
      const comJson = (await comRes.json()) as { data?: ViewerComment[] };
      comments = comJson.data ?? comments;
    }

    const likes = item.like_count ?? 0;
    const commentsCount = item.comments_count ?? 0;
    totalViews += views ?? 0;
    totalLikes += likes;
    totalComments += commentsCount;

    episodeUpdates.push({
      slug,
      ...(existing
        ? {}
        : {
            episode_number: 0,
            topic: (item.caption ?? "").split("\n")[0] || "Instagram Reel",
            hook_title: (item.caption ?? "").split("\n")[0]?.slice(0, 60) || "Instagram Reel",
            mode: "instagram_sync",
            style_label: "סונכרן מאינסטגרם",
            topic_category: "כללי",
            duration_seconds: 0,
            cuts_count: 0,
            motions: [],
            speed_factor: 1.0,
            published: true,
            status: "published",
          }),
      instagram_media_id: item.id,
      permalink: item.permalink ?? existing?.permalink ?? null,
      published_at: item.timestamp ?? existing?.published_at ?? null,
      publish_hour_il: getIsraelHour(item.timestamp ?? existing?.published_at),
      comments,
      metrics: {
        ...(existing?.metrics ?? {}),
        instagram: {
          views,
          reach,
          likes,
          comments_count: commentsCount,
          shares,
          saved,
          avg_watch_time_s: avgWatch,
          updated_at: nowIso,
        },
      },
    });
  }

  await applyIngestPayload({
    channel: {
      followers_count: acct.followers_count ?? 0,
      follows_count: acct.follows_count ?? 0,
      media_count: acct.media_count ?? mediaList.length,
      last_synced_at: nowIso,
      insights_permission_status: insightsIncluded ? "active_meta_token" : "blocked_by_zapier_scope",
    },
    episodes: episodeUpdates,
    snapshot: {
      captured_at: nowIso,
      instagram_followers: acct.followers_count ?? 0,
      instagram_media_count: acct.media_count ?? mediaList.length,
      total_views: totalViews,
      total_likes: totalLikes,
      total_comments: totalComments,
    },
  });

  return { synced: true, insightsIncluded };
}

export async function POST() {
  const startedAt = performance.now();
  try {
    const metaResult = await fetchMetaLiveSync();
    if (metaResult.synced) {
      metric("dashboard.refresh", 1, { outcome: "meta_direct" });
      return Response.json({
        ok: true,
        source: "meta_graph_api",
        insightsIncluded: metaResult.insightsIncluded,
      });
    }

    const zapierStatsWebhook = process.env.ZAPIER_STATS_WEBHOOK_URL;
    if (zapierStatsWebhook) {
      const res = await fetch(zapierStatsWebhook, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ trigger: "manual_dashboard_refresh" }),
      });
      if (!res.ok) {
        throw new Error(`Zapier refresh webhook failed (${res.status})`);
      }
      metric("dashboard.refresh", 1, { outcome: "zapier_triggered" });
      return Response.json({
        ok: true,
        source: "zapier_sync_triggered",
        message: "סנכרון חי מול אינסטגרם נשלח דרך Zapier — הנתונים יתעדכנו תוך שניות.",
      });
    }

    metric("dashboard.refresh", 1, { outcome: "firestore_read" });
    return Response.json({
      ok: true,
      source: "firestore_only",
      message: "הנתונים נטענו מ-Firebase Firestore. לסנכרון צפיות חי מ-Meta הוסף META_ACCESS_TOKEN או חבר Zapier Sync.",
    });
  } catch (err) {
    metric("dashboard.refresh", 1, { outcome: "error" });
    const message = err instanceof Error ? err.message : "Refresh failed";
    return Response.json({ error: message }, { status: 500 });
  } finally {
    metric("dashboard.refresh_duration_ms", Math.round(performance.now() - startedAt));
  }
}
