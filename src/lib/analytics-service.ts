import { getDb } from "@/lib/firebase-admin";
import type {
  ChannelMeta,
  DashboardPayload,
  EpisodeRecord,
  HourBucket,
  PlatformKey,
  PlatformMetrics,
  SnapshotRecord,
  StyleBreakdown,
  ViewerComment,
} from "@/lib/analytics-types";

const DEFAULT_CHANNEL: ChannelMeta = {
  brand_name: "תשאלו את דוד ויקי",
  instagram_handle: "ask.dod.wiki",
  instagram_page_id: "17841450981020700",
  followers_count: 0,
  follows_count: 0,
  media_count: 0,
  youtube_connected: false,
  youtube_subscribers: 0,
  tiktok_connected: false,
  tiktok_followers: 0,
  autopilot_schedule: "10:00 Asia/Jerusalem",
  last_synced_at: null,
  insights_permission_status: "blocked_by_zapier_scope",
};

function selectPlatformMetrics(ep: EpisodeRecord, platform: PlatformKey): PlatformMetrics | null {
  if (platform === "instagram") return ep.metrics?.instagram ?? null;
  if (platform === "youtube") return ep.metrics?.youtube ?? null;
  if (platform === "tiktok") return ep.metrics?.tiktok ?? null;

  const list = [ep.metrics?.instagram, ep.metrics?.youtube, ep.metrics?.tiktok].filter(
    (m): m is PlatformMetrics => Boolean(m),
  );
  if (list.length === 0) return null;

  const hasViews = list.some((m) => m.views !== null && m.views !== undefined);
  const hasReach = list.some((m) => m.reach !== null && m.reach !== undefined);
  return {
    views: hasViews ? list.reduce((sum, m) => sum + (m.views ?? 0), 0) : null,
    reach: hasReach ? list.reduce((sum, m) => sum + (m.reach ?? 0), 0) : null,
    likes: list.reduce((sum, m) => sum + (m.likes ?? 0), 0),
    comments_count: list.reduce((sum, m) => sum + (m.comments_count ?? 0), 0),
    shares: list.some((m) => m.shares !== null) ? list.reduce((s, m) => s + (m.shares ?? 0), 0) : null,
    saved: list.some((m) => m.saved !== null) ? list.reduce((s, m) => s + (m.saved ?? 0), 0) : null,
    avg_watch_time_s: list.find((m) => m.avg_watch_time_s !== null)?.avg_watch_time_s ?? null,
    updated_at: list[0]?.updated_at ?? null,
  };
}

export function getIsraelHour(isoTimestamp: string | null | undefined): number | null {
  if (!isoTimestamp) return null;
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) return null;
  const formatted = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Jerusalem",
    hour: "2-digit",
    hour12: false,
  }).format(date);
  const parsed = Number.parseInt(formatted, 10);
  return Number.isNaN(parsed) ? null : parsed % 24;
}

export function getIsraelWeekday(isoTimestamp: string | null | undefined): string | null {
  if (!isoTimestamp) return null;
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat("he-IL", {
    timeZone: "Asia/Jerusalem",
    weekday: "long",
  }).format(date);
}

function classifyDurationBucket(seconds: number): { key: string; label: string } {
  if (seconds < 40) return { key: "dur_short", label: "קצר (<40 שנ׳)" };
  if (seconds <= 52) return { key: "dur_medium", label: "בינוני (40–52 שנ׳)" };
  return { key: "dur_long", label: "מלא (52+ שנ׳)" };
}

function classifyPaceBucket(cutsCount: number, mode: string): { key: string; label: string } {
  if (mode === "video") return { key: "pace_ai_video", label: "וידאו AI מלא" };
  if (cutsCount >= 10) return { key: "pace_fast", label: "קצב מהיר (10+ חיתוכים)" };
  return { key: "pace_balanced", label: "קצב מאוזן (עד 9 חיתוכים)" };
}

export async function getDashboardData(platform: PlatformKey = "all"): Promise<DashboardPayload> {
  const db = getDb();
  const [channelSnap, episodesSnap, snapshotsSnap] = await Promise.all([
    db.collection("meta").doc("channel").get(),
    db.collection("episodes").orderBy("episode_number", "desc").get(),
    db.collection("snapshots").orderBy("captured_at", "asc").limit(90).get(),
  ]);

  const channel: ChannelMeta = {
    ...DEFAULT_CHANNEL,
    ...(channelSnap.exists ? (channelSnap.data() as Partial<ChannelMeta>) : {}),
  };

  const episodes: EpisodeRecord[] = episodesSnap.docs.map((doc) => {
    const data = doc.data() as EpisodeRecord;
    const hour = data.publish_hour_il ?? getIsraelHour(data.published_at);
    return {
      ...data,
      slug: data.slug || doc.id,
      publish_hour_il: hour,
      day_of_week_il: data.day_of_week_il ?? getIsraelWeekday(data.published_at),
      metrics: data.metrics ?? {},
      comments: data.comments ?? [],
    };
  });

  const publishedEpisodes = episodes.filter((ep) => ep.published);
  const snapshots: SnapshotRecord[] = snapshotsSnap.docs.map((doc) => ({
    id: doc.id,
    ...(doc.data() as Omit<SnapshotRecord, "id">),
  }));

  let totalLikes = 0;
  let totalComments = 0;
  let totalViews = 0;
  let viewsAvailable = false;
  let durationSum = 0;

  const hourlyMap = new Map<number, { count: number; views: number; engagement: number }>();
  for (let h = 0; h < 24; h++) {
    hourlyMap.set(h, { count: 0, views: 0, engagement: 0 });
  }

  const styleMap = new Map<
    string,
    {
      key: string;
      label: string;
      group: StyleBreakdown["group"];
      count: number;
      views: number;
      engagement: number;
      durationSum: number;
    }
  >();

  const addStyleSample = (
    key: string,
    label: string,
    group: StyleBreakdown["group"],
    views: number,
    engagement: number,
    durationS: number,
  ) => {
    const cur = styleMap.get(key) ?? {
      key,
      label,
      group,
      count: 0,
      views: 0,
      engagement: 0,
      durationSum: 0,
    };
    cur.count += 1;
    cur.views += views;
    cur.engagement += engagement;
    cur.durationSum += durationS;
    styleMap.set(key, cur);
  };

  const recentComments: ViewerComment[] = [];

  for (const ep of publishedEpisodes) {
    const m = selectPlatformMetrics(ep, platform);
    const likes = m?.likes ?? 0;
    const commentsCount = m?.comments_count ?? 0;
    const engagement = likes + commentsCount + (m?.shares ?? 0) + (m?.saved ?? 0);
    const views = m?.views ?? 0;
    if (m?.views !== null && m?.views !== undefined) {
      viewsAvailable = true;
      totalViews += views;
    }

    totalLikes += likes;
    totalComments += commentsCount;
    durationSum += ep.duration_seconds || 0;

    if (ep.publish_hour_il !== null && ep.publish_hour_il >= 0 && ep.publish_hour_il < 24) {
      const bucket = hourlyMap.get(ep.publish_hour_il)!;
      bucket.count += 1;
      bucket.views += views;
      bucket.engagement += engagement;
    }

    const pace = classifyPaceBucket(ep.cuts_count || 0, ep.mode || "image_animated");
    addStyleSample(pace.key, pace.label, "pace", views, engagement, ep.duration_seconds || 0);

    const dur = classifyDurationBucket(ep.duration_seconds || 0);
    addStyleSample(dur.key, dur.label, "duration", views, engagement, ep.duration_seconds || 0);

    if (ep.topic_category) {
      addStyleSample(
        `cat_${ep.topic_category}`,
        ep.topic_category,
        "category",
        views,
        engagement,
        ep.duration_seconds || 0,
      );
    }

    for (const c of ep.comments ?? []) {
      recentComments.push({
        ...c,
        episode_slug: ep.slug,
        episode_hook: ep.hook_title,
      });
    }
  }

  const hourly: HourBucket[] = Array.from(hourlyMap.entries()).map(([hour, v]) => ({
    hour,
    label: `${String(hour).padStart(2, "0")}:00`,
    episodes_count: v.count,
    total_views: v.views,
    total_engagement: v.engagement,
    avg_views: v.count > 0 ? Math.round(v.views / v.count) : 0,
    avg_engagement: v.count > 0 ? Math.round((v.engagement / v.count) * 10) / 10 : 0,
  }));

  const styles: StyleBreakdown[] = Array.from(styleMap.values())
    .map((s) => ({
      key: s.key,
      label: s.label,
      group: s.group,
      episodes_count: s.count,
      total_views: s.views,
      total_engagement: s.engagement,
      avg_views: s.count > 0 ? Math.round(s.views / s.count) : 0,
      avg_engagement: s.count > 0 ? Math.round((s.engagement / s.count) * 10) / 10 : 0,
      avg_duration_s: s.count > 0 ? Math.round((s.durationSum / s.count) * 10) / 10 : 0,
    }))
    .sort((a, b) => b.avg_views - a.avg_views || b.avg_engagement - a.avg_engagement || b.episodes_count - a.episodes_count);

  const activeHours = hourly.filter((h) => h.episodes_count > 0);
  const bestHourBucket =
    activeHours.sort((a, b) => b.avg_views - a.avg_views || b.avg_engagement - a.avg_engagement || b.hour - a.hour)[0] ??
    null;

  const paceStyles = styles.filter((s) => s.group === "pace");
  const bestStyle = paceStyles[0] ?? styles[0] ?? null;

  recentComments.sort((a, b) => (b.timestamp || "").localeCompare(a.timestamp || ""));

  return {
    channel,
    kpis: {
      total_episodes_published: publishedEpisodes.length,
      total_views: viewsAvailable ? totalViews : null,
      views_available: viewsAvailable,
      total_likes: totalLikes,
      total_comments: totalComments,
      total_interactions: totalLikes + totalComments,
      avg_duration_seconds:
        publishedEpisodes.length > 0 ? Math.round((durationSum / publishedEpisodes.length) * 10) / 10 : 0,
      best_hour_il: bestHourBucket ? bestHourBucket.hour : null,
      best_style_label: bestStyle ? bestStyle.label : null,
    },
    hourly,
    styles,
    episodes,
    snapshots,
    recent_comments: recentComments.slice(0, 30),
    integrations: {
      firebase_connected: true,
      meta_insights_token_configured: Boolean(process.env.META_ACCESS_TOKEN),
      zapier_stats_webhook_configured: Boolean(process.env.ZAPIER_STATS_WEBHOOK_URL),
      youtube_api_configured: Boolean(
        channel.youtube_connected || (process.env.YOUTUBE_API_KEY && process.env.YOUTUBE_CHANNEL_ID),
      ),
    },
  };
}

export interface IngestPayload {
  channel?: Partial<ChannelMeta>;
  episodes?: Array<Partial<EpisodeRecord> & { slug: string }>;
  snapshot?: Omit<SnapshotRecord, "id">;
}

export async function applyIngestPayload(payload: IngestPayload): Promise<{
  episodesUpdated: number;
  snapshotCreated: boolean;
}> {
  const db = getDb();
  const batch = db.batch();
  const nowIso = new Date().toISOString();
  let episodesUpdated = 0;

  if (payload.channel) {
    batch.set(
      db.collection("meta").doc("channel"),
      {
        ...payload.channel,
        last_synced_at: payload.channel.last_synced_at ?? nowIso,
      },
      { merge: true },
    );
  }

  for (const ep of payload.episodes ?? []) {
    if (!ep.slug) continue;
    const publishedAt = ep.published_at ?? null;
    const hourIl = ep.publish_hour_il ?? getIsraelHour(publishedAt);
    const weekdayIl = ep.day_of_week_il ?? getIsraelWeekday(publishedAt);

    batch.set(
      db.collection("episodes").doc(ep.slug),
      {
        ...ep,
        ...(hourIl !== null ? { publish_hour_il: hourIl } : {}),
        ...(weekdayIl ? { day_of_week_il: weekdayIl } : {}),
      },
      { merge: true },
    );
    episodesUpdated += 1;
  }

  let snapshotCreated = false;
  if (payload.snapshot) {
    const snapId = (payload.snapshot.captured_at || nowIso).replace(/[:.]/g, "-");
    batch.set(db.collection("snapshots").doc(snapId), {
      ...payload.snapshot,
      captured_at: payload.snapshot.captured_at || nowIso,
    });
    snapshotCreated = true;
  }

  await batch.commit();
  return { episodesUpdated, snapshotCreated };
}
