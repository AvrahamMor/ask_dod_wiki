"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  ExternalLink,
  Eye,
  Film,
  Flame,
  Heart,
  MessageCircle,
  RefreshCw,
  Sparkles,
  Users,
} from "lucide-react";
import { HourlyPerformanceChart, SnapshotsTrendChart, StyleComparisonChart } from "@/components/Charts";
import type { DashboardPayload, EpisodeRecord, PlatformKey } from "@/lib/analytics-types";

type SortKey = "episode_number" | "views" | "likes" | "comments" | "duration";

function formatIlTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("he-IL", {
    timeZone: "Asia/Jerusalem",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(d);
}

function getEpisodeViews(ep: EpisodeRecord, platform: PlatformKey): number | null {
  if (platform === "instagram") return ep.metrics.instagram?.views ?? null;
  if (platform === "youtube") return ep.metrics.youtube?.views ?? null;
  if (platform === "tiktok") return ep.metrics.tiktok?.views ?? null;
  const vals = [ep.metrics.instagram?.views, ep.metrics.youtube?.views, ep.metrics.tiktok?.views].filter(
    (v): v is number => typeof v === "number",
  );
  return vals.length > 0 ? vals.reduce((a, b) => a + b, 0) : null;
}

function getEpisodeLikes(ep: EpisodeRecord, platform: PlatformKey): number {
  if (platform === "instagram") return ep.metrics.instagram?.likes ?? 0;
  if (platform === "youtube") return ep.metrics.youtube?.likes ?? 0;
  if (platform === "tiktok") return ep.metrics.tiktok?.likes ?? 0;
  return (ep.metrics.instagram?.likes ?? 0) + (ep.metrics.youtube?.likes ?? 0) + (ep.metrics.tiktok?.likes ?? 0);
}

function getEpisodeComments(ep: EpisodeRecord, platform: PlatformKey): number {
  if (platform === "instagram") return ep.metrics.instagram?.comments_count ?? 0;
  if (platform === "youtube") return ep.metrics.youtube?.comments_count ?? 0;
  if (platform === "tiktok") return ep.metrics.tiktok?.comments_count ?? 0;
  return (
    (ep.metrics.instagram?.comments_count ?? 0) +
    (ep.metrics.youtube?.comments_count ?? 0) +
    (ep.metrics.tiktok?.comments_count ?? 0)
  );
}

export default function DashboardClient({ initialData }: { initialData: DashboardPayload }) {
  const [data, setData] = useState<DashboardPayload>(initialData);
  const [platform, setPlatform] = useState<PlatformKey>("all");
  const [sortBy, setSortBy] = useState<SortKey>("episode_number");
  const [refreshing, setRefreshing] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  const fetchLatest = useCallback(async (targetPlatform: PlatformKey) => {
    const res = await fetch(`/api/analytics?platform=${targetPlatform}`, { cache: "no-store" });
    if (res.ok) {
      const json = (await res.json()) as DashboardPayload;
      setData(json);
    }
  }, []);

  useEffect(() => {
    fetchLatest(platform);
  }, [platform, fetchLatest]);

  useEffect(() => {
    const timer = setInterval(() => {
      fetchLatest(platform);
    }, 60_000);
    return () => clearInterval(timer);
  }, [platform, fetchLatest]);

  const handleRefresh = async () => {
    setRefreshing(true);
    setStatusBanner(null);
    try {
      const res = await fetch("/api/refresh", { method: "POST" });
      const body = (await res.json()) as { message?: string; error?: string; source?: string };
      if (!res.ok) {
        setStatusBanner(body.error ?? "שגיאה בסנכרון");
      } else if (body.message) {
        setStatusBanner(body.message);
      }
      await fetchLatest(platform);
    } catch {
      setStatusBanner("תקלה זמנית בחיבור לשרת");
    } finally {
      setRefreshing(false);
    }
  };

  const sortedEpisodes = useMemo(() => {
    const list = [...data.episodes];
    list.sort((a, b) => {
      if (sortBy === "views") {
        return (getEpisodeViews(b, platform) ?? -1) - (getEpisodeViews(a, platform) ?? -1);
      }
      if (sortBy === "likes") {
        return getEpisodeLikes(b, platform) - getEpisodeLikes(a, platform);
      }
      if (sortBy === "comments") {
        return getEpisodeComments(b, platform) - getEpisodeComments(a, platform);
      }
      if (sortBy === "duration") {
        return (b.duration_seconds ?? 0) - (a.duration_seconds ?? 0);
      }
      return (b.episode_number ?? 0) - (a.episode_number ?? 0);
    });
    return list;
  }, [data.episodes, sortBy, platform]);

  const platformTabs: Array<{ key: PlatformKey; label: string; badge?: string }> = [
    { key: "all", label: "הכול (מאוחד)" },
    { key: "instagram", label: "Instagram Reels", badge: "חי" },
    { key: "youtube", label: "YouTube Shorts", badge: data.integrations.youtube_api_configured ? "חי" : "בקרוב" },
    { key: "tiktok", label: "TikTok", badge: data.channel.tiktok_connected ? "פעיל" : "בקרוב" },
  ];

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      {/* Header */}
      <header className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 rounded-2xl border border-slate-800/90 bg-gradient-to-l from-[#0f172a] via-[#0c1322] to-[#0b101c] p-5 shadow-xl">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-300">
              <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
              מחובר ל-Firebase Firestore
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-400/30 bg-amber-400/10 px-2.5 py-0.5 text-xs font-medium text-amber-300">
              <Clock className="h-3.5 w-3.5" />
              אוטופיילוט יומי: {data.channel.autopilot_schedule}
            </span>
            {data.integrations.youtube_api_configured ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-red-500/30 bg-red-500/10 px-2.5 py-0.5 text-xs font-medium text-red-300">
                YouTube Shorts חי · @askdodwiki
              </span>
            ) : null}
          </div>
          <h1 className="text-2xl sm:text-3xl font-extrabold tracking-tight text-white">
            דוד ויקי Studio · <span className="text-amber-400">@{data.channel.instagram_handle}</span>
          </h1>
          <p className="text-sm text-slate-400">
            דשבורד מעקב ביצועים, שעות פרסום אפקטיביות וסגנונות תוכן — אינסטגרם, יוטיוב שורטס וטיקטוק
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="text-left text-xs text-slate-400">
            <div>סנכרון אחרון:</div>
            <div className="font-semibold text-slate-200 tabular-nums">{formatIlTime(data.channel.last_synced_at)}</div>
          </div>
          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing}
            className="inline-flex items-center gap-2 rounded-xl bg-amber-400 px-4 py-2.5 text-sm font-bold text-slate-950 hover:bg-amber-300 active:scale-[0.99] transition disabled:opacity-60 cursor-pointer"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "מסנכרן..." : "רענן מדדים בלייב"}
          </button>
        </div>
      </header>

      {/* Platform Switcher */}
      <nav className="flex flex-wrap items-center gap-2">
        {platformTabs.map((tab) => {
          const active = platform === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => setPlatform(tab.key)}
              className={`inline-flex items-center gap-2 rounded-xl px-3.5 py-2 text-sm font-semibold border transition cursor-pointer ${
                active
                  ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-200 shadow-sm"
                  : "border-slate-800 bg-[#0d1424] text-slate-400 hover:text-slate-200 hover:border-slate-700"
              }`}
            >
              <span>{tab.label}</span>
              {tab.badge ? (
                <span
                  className={`rounded-md px-1.5 py-0.5 text-[10px] font-bold ${
                    tab.badge === "חי" ? "bg-emerald-500/20 text-emerald-300" : "bg-slate-800 text-slate-400"
                  }`}
                >
                  {tab.badge}
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      {/* Diagnostic / Transparency Alert */}
      {!data.integrations.meta_insights_token_configured && (platform === "all" || platform === "instagram") ? (
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="h-5 w-5 text-amber-400 shrink-0 mt-0.5" />
            <div>
              <span className="font-bold">אינסטגרם Views / Reach:</span>{" "}
              {data.integrations.youtube_api_configured
                ? "צפיות YouTube Shorts כבר חיות בדשבורד. באינסטגרם: עוקבים, לייקים ותגובות מתעדכנים בלייב, ונתוני צפיות אינסטגרם דורשים "
                : "עוקבים, לייקים, תגובות, שעות פרסום וסגנונות כבר מסתנכרנים בלייב. נתוני צפיות ו-Reach באינסטגרם דורשים "}
              <code className="rounded bg-black/30 px-1.5 py-0.5 text-amber-300">META_ACCESS_TOKEN</code> (הרשאת{" "}
              <code className="rounded bg-black/30 px-1.5 py-0.5 text-amber-300">instagram_manage_insights</code>) ב-Vercel.
            </div>
          </div>
        </div>
      ) : null}

      {statusBanner ? (
        <div className="rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-4 py-2.5 text-sm text-cyan-200">
          {statusBanner}
        </div>
      ) : null}

      {/* KPI Grid */}
      <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5">
          <div className="flex items-center justify-between text-slate-400 text-sm">
            <span>סה״כ צפיות</span>
            <Eye className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="mt-2 text-3xl font-extrabold text-white tabular-nums">
            {data.kpis.views_available && data.kpis.total_views !== null
              ? data.kpis.total_views.toLocaleString("he-IL")
              : "ממתין ל-Token"}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {data.kpis.views_available
              ? "צפיות אמיתיות מצטברות בכל הפלטפורמות"
              : "הוסף META_ACCESS_TOKEN או YouTube API לצפיות חיות"}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5">
          <div className="flex items-center justify-between text-slate-400 text-sm">
            <span>
              {platform === "youtube"
                ? "מנויים (@askdodwiki)"
                : platform === "instagram"
                  ? `עוקבים (@${data.channel.instagram_handle})`
                  : data.channel.youtube_connected
                    ? "קהל מצטבר (IG + YT)"
                    : `עוקבים (@${data.channel.instagram_handle})`}
            </span>
            <Users className="h-4 w-4 text-cyan-400" />
          </div>
          <div className="mt-2 text-3xl font-extrabold text-white tabular-nums">
            {platform === "youtube"
              ? data.channel.youtube_subscribers.toLocaleString("he-IL")
              : platform === "all" && data.channel.youtube_connected
                ? (data.channel.followers_count + data.channel.youtube_subscribers).toLocaleString("he-IL")
                : data.channel.followers_count.toLocaleString("he-IL")}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {data.channel.youtube_connected
              ? `IG: ${data.channel.followers_count} עוקבים · YT: ${data.channel.youtube_subscribers} מנויים · ${data.kpis.total_episodes_published} פרקים`
              : `${data.channel.media_count} פוסטים חיים בחשבון · ${data.kpis.total_episodes_published} פרקים שפורסמו`}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5">
          <div className="flex items-center justify-between text-slate-400 text-sm">
            <span>מעורבות כוללת</span>
            <Heart className="h-4 w-4 text-rose-400" />
          </div>
          <div className="mt-2 text-3xl font-extrabold text-white tabular-nums">
            {data.kpis.total_interactions.toLocaleString("he-IL")}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {data.kpis.total_likes} לייקים · {data.kpis.total_comments} תגובות
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5">
          <div className="flex items-center justify-between text-slate-400 text-sm">
            <span>תובנות שעה וסגנון</span>
            <Flame className="h-4 w-4 text-amber-400" />
          </div>
          <div className="mt-2 text-2xl font-extrabold text-amber-300 tabular-nums">
            {data.kpis.best_hour_il !== null ? `${String(data.kpis.best_hour_il).padStart(2, "0")}:00` : "—"}
          </div>
          <div className="mt-1 text-xs text-slate-400 truncate">
            סגנון מוביל: {data.kpis.best_style_label ?? "אין מספיק דאטה"} · ממוצע {data.kpis.avg_duration_seconds} שנ׳
          </div>
        </div>
      </section>

      {/* Charts Grid */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-lg font-bold text-white flex items-center gap-2">
                <Clock className="h-4 w-4 text-amber-400" />
                מתי השעות שמביאות הכי הרבה ביצועים?
              </h2>
              <p className="text-xs text-slate-400">
                השוואת פרקים לפי שעת פרסום בישראל (נסיון של שעות שונות יחדד את שעת השיא)
              </p>
            </div>
          </div>
          <HourlyPerformanceChart
            hourly={data.hourly}
            viewsAvailable={data.kpis.views_available}
            bestHour={data.kpis.best_hour_il}
          />
        </div>

        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5 space-y-3">
          <div>
            <h2 className="text-lg font-bold text-white flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-cyan-400" />
              איזה סגנון סרטון עובד הכי טוב?
            </h2>
            <p className="text-xs text-slate-400">
              פילוח לפי קצב חיתוכים, אורך וידאו וקטגוריית נושא
            </p>
          </div>
          <StyleComparisonChart styles={data.styles} viewsAvailable={data.kpis.views_available} />
        </div>
      </section>

      {/* Growth Trend */}
      <section className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5 space-y-3">
        <div>
          <h2 className="text-lg font-bold text-white flex items-center gap-2">
            <Activity className="h-4 w-4 text-emerald-400" />
            גרף צמיחה לאורך זמן (Snapshots)
          </h2>
          <p className="text-xs text-slate-400">
            כל סנכרון יומי או ידני שומר נקודת מדידה ב-Firestore כדי לעקוב אחרי גדילת הערוץ
          </p>
        </div>
        <SnapshotsTrendChart snapshots={data.snapshots} />
      </section>

      {/* Episodes Table & Comments */}
      <section className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <div className="xl:col-span-2 rounded-2xl border border-slate-800 bg-[#0d1424] p-5 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <h2 className="text-lg font-bold text-white flex items-center gap-2">
              <Film className="h-4 w-4 text-amber-400" />
              כל הפרקים והביצועים ({sortedEpisodes.length})
            </h2>
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-400">מיון לפי:</span>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as SortKey)}
                className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-cyan-400"
              >
                <option value="episode_number">החדש ביותר</option>
                <option value="views">הכי הרבה צפיות</option>
                <option value="likes">הכי הרבה לייקים</option>
                <option value="comments">הכי הרבה תגובות</option>
                <option value="duration">אורך וידאו</option>
              </select>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-right text-sm border-collapse">
              <thead>
                <tr className="border-b border-slate-800 text-xs text-slate-400">
                  <th className="py-2.5 px-2">פרק</th>
                  <th className="py-2.5 px-2">נושא / הוק</th>
                  <th className="py-2.5 px-2">סגנון</th>
                  <th className="py-2.5 px-2">שעה</th>
                  <th className="py-2.5 px-2">אורך</th>
                  <th className="py-2.5 px-2">צפיות</th>
                  <th className="py-2.5 px-2">לייקים</th>
                  <th className="py-2.5 px-2">תגובות</th>
                  <th className="py-2.5 px-2">קישורים</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {sortedEpisodes.map((ep) => {
                  const views = getEpisodeViews(ep, platform);
                  const likes = getEpisodeLikes(ep, platform);
                  const comments = getEpisodeComments(ep, platform);

                  return (
                    <tr key={ep.slug} className="hover:bg-slate-800/30 transition">
                      <td className="py-3 px-2 whitespace-nowrap font-bold text-cyan-300">
                        {ep.slug}
                        {!ep.published ? (
                          <span className="mr-1.5 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400 font-normal">
                            טיוטה
                          </span>
                        ) : null}
                      </td>
                      <td className="py-3 px-2 min-w-[200px]">
                        <div className="font-semibold text-slate-100">{ep.hook_title}</div>
                        <div className="text-xs text-slate-400 line-clamp-1">{ep.topic}</div>
                      </td>
                      <td className="py-3 px-2 whitespace-nowrap text-xs">
                        <span className="inline-block rounded-md bg-slate-800 px-2 py-0.5 text-slate-200">
                          {ep.style_label || ep.mode}
                        </span>
                        <div className="text-[11px] text-slate-500 mt-0.5">{ep.cuts_count} חיתוכים</div>
                      </td>
                      <td className="py-3 px-2 whitespace-nowrap text-xs tabular-nums text-slate-300">
                        {ep.publish_hour_il !== null ? `${String(ep.publish_hour_il).padStart(2, "0")}:00` : "—"}
                        <div className="text-[11px] text-slate-500">{ep.day_of_week_il ?? ""}</div>
                      </td>
                      <td className="py-3 px-2 whitespace-nowrap tabular-nums text-slate-300">
                        {ep.duration_seconds ? `${ep.duration_seconds}s` : "—"}
                      </td>
                      <td className="py-3 px-2 whitespace-nowrap tabular-nums font-semibold text-emerald-300">
                        {views !== null ? views.toLocaleString("he-IL") : "—"}
                      </td>
                      <td className="py-3 px-2 whitespace-nowrap tabular-nums text-rose-300">{likes}</td>
                      <td className="py-3 px-2 whitespace-nowrap tabular-nums text-amber-300">{comments}</td>
                      <td className="py-3 px-2 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          {ep.permalink ? (
                            <a
                              href={ep.permalink}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg bg-pink-500/15 border border-pink-500/30 px-2 py-1 text-xs text-pink-300 hover:bg-pink-500/25"
                            >
                              IG <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : null}
                          {ep.youtube_url ? (
                            <a
                              href={ep.youtube_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg bg-red-500/15 border border-red-500/30 px-2 py-1 text-xs text-red-300 hover:bg-red-500/25"
                            >
                              YT <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : null}
                          {ep.tiktok_url ? (
                            <a
                              href={ep.tiktok_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg bg-cyan-500/15 border border-cyan-500/30 px-2 py-1 text-xs text-cyan-300 hover:bg-cyan-500/25"
                            >
                              TT <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : null}
                          {ep.cloudinary_url ? (
                            <a
                              href={ep.cloudinary_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg bg-slate-800 px-2 py-1 text-xs text-slate-300 hover:bg-slate-700"
                            >
                              MP4 <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Viewer Comments / Questions Inbox */}
        <div className="rounded-2xl border border-slate-800 bg-[#0d1424] p-5 space-y-4">
          <div>
            <h2 className="text-lg font-bold text-white flex items-center gap-2">
              <MessageCircle className="h-4 w-4 text-cyan-400" />
              שאלות ותגובות מצופים
            </h2>
            <p className="text-xs text-slate-400">רעיונות לפרקים הבאים ישירות מהקהל</p>
          </div>

          {data.recent_comments.length === 0 ? (
            <div className="rounded-xl border border-slate-800/80 bg-[#0b1220] p-4 text-sm text-slate-400">
              עדיין אין תגובות שנמשכו מהסרטונים. ברגע שצופים יכתבו שאלות באינסטגרם (או ביוטיוב), הן יופיעו כאן אוטומטית.
            </div>
          ) : (
            <div className="space-y-2.5 max-h-96 overflow-y-auto pl-1">
              {data.recent_comments.map((c) => (
                <div key={c.id} className="rounded-xl border border-slate-800/80 bg-[#0b1220] p-3 space-y-1">
                  <div className="flex items-center justify-between text-xs text-slate-400">
                    <span className="font-semibold text-cyan-300">@{c.username ?? "צופה"}</span>
                    <span className="tabular-nums">{formatIlTime(c.timestamp)}</span>
                  </div>
                  <p className="text-sm text-slate-200">{c.text}</p>
                  {c.episode_slug ? (
                    <div className="text-[11px] text-slate-500">מתוך {c.episode_slug}</div>
                  ) : null}
                </div>
              ))}
            </div>
          )}

          {/* Integration Status Card */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0b1220] p-3.5 space-y-2 text-xs">
            <div className="font-bold text-slate-200">חיבורי מערכת</div>
            <div className="flex items-center justify-between">
              <span className="text-slate-400">Firebase Firestore (askdodwiki)</span>
              <span className="text-emerald-400 font-semibold">מחובר לתמיד</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-400">Meta Insights Token (לצפיות IG)</span>
              <span className={data.integrations.meta_insights_token_configured ? "text-emerald-400 font-semibold" : "text-amber-300"}>
                {data.integrations.meta_insights_token_configured ? "מוגדר" : "ממתין ל-Token"}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-400">YouTube Shorts (Buffer + Analytics)</span>
              <span className={data.integrations.youtube_api_configured ? "text-emerald-400 font-semibold" : "text-slate-500"}>
                {data.integrations.youtube_api_configured ? "מחובר" : "יוגדר בפתיחת הערוץ"}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-400">TikTok (Buffer Auto-Publish)</span>
              <span className={data.channel.tiktok_connected ? "text-emerald-400 font-semibold" : "text-slate-500"}>
                {data.channel.tiktok_connected ? "מחובר" : "ממתין לחיבור"}
              </span>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
