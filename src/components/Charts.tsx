"use client";

import React from "react";
import type { HourBucket, SnapshotRecord, StyleBreakdown } from "@/lib/analytics-types";

export function HourlyPerformanceChart({
  hourly,
  viewsAvailable,
  bestHour,
}: {
  hourly: HourBucket[];
  viewsAvailable: boolean;
  bestHour: number | null;
}) {
  const maxVal = Math.max(
    1,
    ...hourly.map((h) => (viewsAvailable ? h.avg_views : h.episodes_count + h.avg_engagement)),
  );

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-xs text-slate-400">
        <span>ציר זמן 24 שעות (שעון ישראל · `Asia/Jerusalem`)</span>
        <div className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-amber-400" />
            שעת אוטופיילוט (10:00)
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-cyan-400" />
            שעה פעילה
          </span>
        </div>
      </div>

      <div className="grid grid-cols-12 sm:grid-cols-24 gap-1.5 items-end h-44 pt-4 px-1 bg-[#0b1220] rounded-xl border border-slate-800/80 p-3">
        {hourly.map((bucket) => {
          const metricVal = viewsAvailable
            ? bucket.avg_views
            : bucket.episodes_count > 0
              ? bucket.episodes_count + bucket.avg_engagement
              : 0;
          const heightPct = bucket.episodes_count > 0 ? Math.max(16, Math.round((metricVal / maxVal) * 100)) : 6;
          const isAutopilotHour = bucket.hour === 10;
          const isBest = bestHour === bucket.hour && bucket.episodes_count > 0;

          let barColor = "bg-slate-800/70";
          if (bucket.episodes_count > 0) {
            barColor = isAutopilotHour
              ? "bg-gradient-to-t from-amber-500 to-amber-300 shadow-[0_0_12px_rgba(251,191,36,0.35)]"
              : isBest
                ? "bg-gradient-to-t from-emerald-500 to-teal-300 shadow-[0_0_12px_rgba(52,211,153,0.3)]"
                : "bg-gradient-to-t from-cyan-600 to-cyan-400";
          } else if (isAutopilotHour) {
            barColor = "bg-amber-400/25 border border-amber-400/40";
          }

          return (
            <div key={bucket.hour} className="group relative flex flex-col items-center h-full justify-end">
              <div className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute -top-14 z-20 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-100 shadow-xl">
                <div className="font-bold text-amber-300">{bucket.label}</div>
                <div>פרקים: {bucket.episodes_count}</div>
                {viewsAvailable ? (
                  <div>ממוצע צפיות: {bucket.avg_views.toLocaleString("he-IL")}</div>
                ) : (
                  <div>ממוצע מעורבות: {bucket.avg_engagement}</div>
                )}
              </div>
              <div
                style={{ height: `${heightPct}%` }}
                className={`w-full rounded-t-md transition-all duration-300 ${barColor}`}
              />
              <span
                className={`mt-1.5 text-[10px] tabular-nums ${
                  isAutopilotHour
                    ? "text-amber-300 font-bold"
                    : bucket.episodes_count > 0
                      ? "text-cyan-300 font-semibold"
                      : "text-slate-600"
                }`}
              >
                {bucket.hour % 3 === 0 || bucket.episodes_count > 0 || isAutopilotHour ? bucket.hour : ""}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function StyleComparisonChart({
  styles,
  viewsAvailable,
}: {
  styles: StyleBreakdown[];
  viewsAvailable: boolean;
}) {
  if (styles.length === 0) {
    return (
      <div className="h-44 flex items-center justify-center rounded-xl border border-slate-800 bg-[#0b1220] text-sm text-slate-500">
        עדיין אין מספיק נתוני סגנונות להשוואה.
      </div>
    );
  }

  const maxScore = Math.max(
    1,
    ...styles.map((s) => (viewsAvailable ? s.avg_views : s.episodes_count * 10 + s.avg_engagement)),
  );

  const groupLabels: Record<StyleBreakdown["group"], string> = {
    pace: "קצב חיתוכים",
    duration: "אורך פרק",
    category: "קטגוריה",
    format: "פורמט",
  };

  return (
    <div className="space-y-2.5">
      {styles.slice(0, 6).map((item) => {
        const val = viewsAvailable ? item.avg_views : item.episodes_count * 10 + item.avg_engagement;
        const pct = Math.max(8, Math.round((val / maxScore) * 100));
        return (
          <div key={item.key} className="rounded-xl border border-slate-800/80 bg-[#0b1220] p-3">
            <div className="flex items-center justify-between gap-2 text-sm mb-1.5">
              <div className="flex items-center gap-2 min-w-0">
                <span className="shrink-0 rounded-md bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                  {groupLabels[item.group]}
                </span>
                <span className="font-semibold text-slate-100 truncate">{item.label}</span>
              </div>
              <div className="shrink-0 text-xs text-slate-400 tabular-nums">
                {item.episodes_count} פרקים · {item.avg_duration_s} שנ׳ ממוצע
                {viewsAvailable ? ` · ${item.avg_views.toLocaleString("he-IL")} צפיות` : ` · ${item.avg_engagement} מעורבות`}
              </div>
            </div>
            <div className="h-2 w-full rounded-full bg-slate-800/90 overflow-hidden">
              <div
                style={{ width: `${pct}%` }}
                className="h-full rounded-full bg-gradient-to-l from-amber-400 via-cyan-400 to-teal-400 transition-all duration-500"
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function SnapshotsTrendChart({ snapshots }: { snapshots: SnapshotRecord[] }) {
  if (snapshots.length === 0) {
    return (
      <div className="h-44 flex items-center justify-center rounded-xl border border-slate-800 bg-[#0b1220] text-sm text-slate-500">
        ממתין לצילום המצב הראשון מ-Firestore.
      </div>
    );
  }

  const width = 640;
  const height = 160;
  const padX = 24;
  const padY = 18;

  const series = snapshots.map((s) => ({
    label: new Intl.DateTimeFormat("he-IL", {
      timeZone: "Asia/Jerusalem",
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(s.captured_at)),
    followers: s.instagram_followers,
    engagement: s.total_likes + s.total_comments,
    views: s.total_views,
  }));

  const maxY = Math.max(1, ...series.map((p) => Math.max(p.followers, p.engagement, p.views)));
  const getX = (idx: number) =>
    series.length === 1 ? width / 2 : padX + (idx / (series.length - 1)) * (width - padX * 2);
  const getY = (v: number) => height - padY - (v / maxY) * (height - padY * 2);

  const buildPath = (pick: (p: (typeof series)[number]) => number) =>
    series.map((p, i) => `${i === 0 ? "M" : "L"} ${getX(i).toFixed(1)} ${getY(pick(p)).toFixed(1)}`).join(" ");

  return (
    <div className="rounded-xl border border-slate-800/80 bg-[#0b1220] p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400 mb-2">
        <span>היסטוריית מדידות ({snapshots.length} נקודות זמן)</span>
        <div className="flex items-center gap-4">
          <span className="inline-flex items-center gap-1.5 text-cyan-300">
            <span className="h-2 w-2 rounded-full bg-cyan-400" />
            עוקבים
          </span>
          <span className="inline-flex items-center gap-1.5 text-amber-300">
            <span className="h-2 w-2 rounded-full bg-amber-400" />
            לייקים + תגובות
          </span>
          <span className="inline-flex items-center gap-1.5 text-emerald-300">
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
            צפיות
          </span>
        </div>
      </div>

      <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-40 overflow-visible">
        {[0.25, 0.5, 0.75, 1].map((frac) => {
          const y = height - padY - frac * (height - padY * 2);
          return <line key={frac} x1={padX} y1={y} x2={width - padX} y2={y} stroke="#1e293b" strokeDasharray="4 4" />;
        })}

        {series.length > 1 ? (
          <>
            <path d={buildPath((p) => p.views)} fill="none" stroke="#34d399" strokeWidth="2.5" />
            <path d={buildPath((p) => p.engagement)} fill="none" stroke="#fbbf24" strokeWidth="2.5" />
            <path d={buildPath((p) => p.followers)} fill="none" stroke="#22d3ee" strokeWidth="2.5" />
          </>
        ) : null}

        {series.map((p, idx) => {
          const cx = getX(idx);
          return (
            <g key={p.label + idx}>
              <circle cx={cx} cy={getY(p.views)} r="4" fill="#34d399" />
              <circle cx={cx} cy={getY(p.engagement)} r="4" fill="#fbbf24" />
              <circle cx={cx} cy={getY(p.followers)} r="4" fill="#22d3ee" />
            </g>
          );
        })}
      </svg>

      <div className="flex justify-between text-[11px] text-slate-500 mt-1 px-2">
        <span>{series[0]?.label}</span>
        <span>{series[series.length - 1]?.label}</span>
      </div>
    </div>
  );
}
