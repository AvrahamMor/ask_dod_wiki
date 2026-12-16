export type PlatformKey = "all" | "instagram" | "youtube" | "tiktok";

export interface PlatformMetrics {
  views: number | null;
  reach: number | null;
  likes: number;
  comments_count: number;
  shares: number | null;
  saved: number | null;
  avg_watch_time_s: number | null;
  updated_at?: string | null;
}

export interface ViewerComment {
  id: string;
  username?: string;
  text: string;
  timestamp: string;
  episode_slug?: string;
  episode_hook?: string;
}

export interface EpisodeRecord {
  slug: string;
  episode_number: number;
  topic: string;
  hook_title: string;
  mode: string;
  style_label: string;
  topic_category: string;
  duration_seconds: number;
  cuts_count: number;
  motions: string[];
  speed_factor: number;
  published: boolean;
  status: string;
  published_at: string | null;
  publish_hour_il: number | null;
  day_of_week_il: string | null;
  cloudinary_url?: string | null;
  instagram_media_id?: string | null;
  permalink?: string | null;
  youtube_video_id?: string | null;
  youtube_url?: string | null;
  tiktok_video_id?: string | null;
  tiktok_url?: string | null;
  metrics: {
    instagram?: PlatformMetrics;
    youtube?: PlatformMetrics;
    tiktok?: PlatformMetrics;
  };
  comments?: ViewerComment[];
}

export interface SnapshotRecord {
  id: string;
  captured_at: string;
  instagram_followers: number;
  instagram_media_count: number;
  total_views: number;
  total_likes: number;
  total_comments: number;
  youtube_subscribers?: number;
  tiktok_followers?: number;
}

export interface HourBucket {
  hour: number;
  label: string;
  episodes_count: number;
  total_views: number;
  total_engagement: number;
  avg_views: number;
  avg_engagement: number;
}

export interface StyleBreakdown {
  key: string;
  label: string;
  group: "format" | "pace" | "duration" | "category";
  episodes_count: number;
  total_views: number;
  total_engagement: number;
  avg_views: number;
  avg_engagement: number;
  avg_duration_s: number;
}

export interface ChannelMeta {
  brand_name: string;
  instagram_handle: string;
  instagram_page_id: string;
  followers_count: number;
  follows_count: number;
  media_count: number;
  youtube_connected: boolean;
  youtube_subscribers: number;
  tiktok_connected: boolean;
  tiktok_followers: number;
  autopilot_schedule: string;
  last_synced_at: string | null;
  insights_permission_status: "blocked_by_zapier_scope" | "active_meta_token";
}

export interface DashboardPayload {
  channel: ChannelMeta;
  kpis: {
    total_episodes_published: number;
    total_views: number | null;
    views_available: boolean;
    total_likes: number;
    total_comments: number;
    total_interactions: number;
    avg_duration_seconds: number;
    best_hour_il: number | null;
    best_style_label: string | null;
  };
  hourly: HourBucket[];
  styles: StyleBreakdown[];
  episodes: EpisodeRecord[];
  snapshots: SnapshotRecord[];
  recent_comments: ViewerComment[];
  integrations: {
    firebase_connected: boolean;
    meta_insights_token_configured: boolean;
    zapier_stats_webhook_configured: boolean;
    youtube_api_configured: boolean;
  };
}
