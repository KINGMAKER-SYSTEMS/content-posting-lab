/**
 * TypeScript API contracts for all three servers
 * - Server 1 (port 8000): Video generation
 * - Server 2 (port 8001): Caption scraping
 * - Server 3 (port 8002): Caption burning
 */

// ============================================================================
// VIDEO GENERATION SERVER (port 8000)
// ============================================================================

export interface Provider {
  id: string;
  name: string;
  group: string;
  key_id: string;
  pricing: string;
  models: string[];
}

// Provider schema types (from /api/video/provider-schemas)
export interface SchemaField {
  type: 'select' | 'range' | 'toggle' | 'text';
  label: string;
  default: string | number | boolean;
  options?: (string | number)[];
  min?: number;
  max?: number;
  step?: number;
  note?: string;
  placeholder?: string;
}

export type ProviderSchema = {
  [key: string]: SchemaField | Record<string, SchemaField> | boolean | undefined;
  _advanced?: Record<string, SchemaField>;
  image_required?: boolean;
};

export type ProviderSchemas = Record<string, ProviderSchema>;

export interface GenerateRequest {
  prompt: string;
  provider: string;
  count: number;
  duration: number;
  aspect_ratio: string;
  resolution: string;
  media?: File;
}

export interface GenerateResponse {
  job_id: string;
  count: number;
}

export interface CropEntry {
  file: string;
  url: string;
}

export interface VideoEntry {
  index: number;
  status: "queued" | "generating" | "polling" | "downloading" | "processing" | "done" | "failed" | "error";
  file?: string;
  url?: string;
  error?: string;
  crops?: CropEntry[];
}

export type CropMode = "dual" | "triptych" | "both";

export interface Job {
  id: string;
  prompt: string;
  provider: string;
  count: number;
  crop_mode?: CropMode | null;
  project?: string;
  label?: string;
  created_at?: string;
  videos: VideoEntry[];
}

export interface ErrorResponse {
  error: string;
  detail?: string;
}

export interface ProvidersResponse {
  providers: Provider[];
}

export interface JobsListResponse {
  jobs: Job[];
}

// ============================================================================
// CAPTION SCRAPING SERVER (port 8001) - WebSocket Events
// ============================================================================

export type MoodTag =
  | "sad"
  | "hype"
  | "love"
  | "funny"
  | "chill";

export const MOOD_TAGS: MoodTag[] = [
  "sad",
  "hype",
  "love",
  "funny",
  "chill",
];

export const MOOD_COLORS: Record<MoodTag, string> = {
  sad: "bg-blue-500/15 text-blue-300 border-blue-500/30",
  hype: "bg-destructive/15 text-destructive border-destructive/30",
  love: "bg-pink-500/15 text-pink-300 border-pink-500/30",
  funny: "bg-yellow-500/15 text-yellow-300 border-yellow-500/30",
  chill: "bg-teal-500/15 text-teal-300 border-teal-500/30",
};

export interface CaptionResult {
  index: number;
  video_id: string;
  video_url: string;
  caption: string;
  mood?: MoodTag | null;
  error?: string;
}

export interface AllCompleteData {
  results: CaptionResult[];
  csv: string | null;
  username: string;
}

// WebSocket event discriminated union
export type CaptionWSMessage =
  | { event: "status"; text: string }
  | { event: "urls_collected"; count: number; urls: string[] }
  | { event: "downloading"; index: number; total: number; video_id: string }
  | { event: "frame_ready"; index: number; total: number; video_id: string; b64: string; video_url: string }
  | { event: "frame_error"; index: number; total: number; video_id: string; error: string }
  | { event: "ocr_starting"; total: number }
  | { event: "ocr_started"; index: number; total: number; video_id: string }
  | { event: "ocr_done"; index: number; total: number; video_id: string; caption: string; mood?: MoodTag | null; error?: string }
  | { event: "all_complete"; results: CaptionResult[]; csv: string | null; username: string }
  | { event: "error"; error: string };

export interface CaptionWSStartMessage {
  action: "start";
  profile_url: string;
  max_videos: number;
  sort: "latest" | "popular";
  project?: string;
}

export interface ExportResponse {
  csv: string;
}

// ============================================================================
// CAPTION BURNING SERVER (port 8002)
// ============================================================================

export interface VideoFile {
  path: string;
  name: string;
  folder: string;
  created?: number;
}

export interface CaptionRow {
  text: string;
  video_id: string;
  video_url: string;
  creator?: string;
  sound_id?: string;
  song?: string;
  mood?: string;
  views?: number;
}

export interface CaptionSource {
  username: string;
  csv_path: string;
  count: number;
  captions: CaptionRow[];
}

export interface CaptionFacets {
  creators: string[];
  sounds: { sound_id: string; song: string }[];
  moods: string[];
}

export interface FontInfo {
  file: string;
  name: string;
}

export interface ColorCorrection {
  brightness: number;
  contrast: number;
  saturation: number;
  sharpness: number;
  shadow: number;
  temperature: number;
  tint: number;
  fade: number;
}

export interface BurnPair {
  videoPath: string;
  overlayPng?: string;
  colorCorrection?: ColorCorrection | null;
}

export interface BurnRequest {
  pairs: BurnPair[];
  position?: "top" | "center" | "bottom";
  fontSize?: number;
}

export interface BurnResult {
  index: number;
  ok: boolean;
  file?: string;
  error?: string;
}

export interface BurnResponse {
  index: number;
  ok: boolean;
  file?: string;
  error?: string;
}

export interface BurnBatch {
  id: string;
  label?: string;
  count: number;
  created: number;
}

export interface VideosResponse {
  videos: VideoFile[];
}

export interface CaptionsResponse {
  sources: CaptionSource[];
  facets?: CaptionFacets;
}


export interface FontsResponse {
  fonts: FontInfo[];
}

export interface BatchesResponse {
  batches: BurnBatch[];
}

export interface BurnOverlayRequest {
  batchId: string;
  index: number;
  videoPath: string;
  overlayPng?: string;
  colorCorrection?: ColorCorrection | null;
}

// ============================================================================
// HEALTH CHECK (all servers)
// ============================================================================

export interface HealthResponse {
  status: "ok" | "degraded";
  ffmpeg: boolean;
  ytdlp: boolean;
  capabilities?: {
    profile_listing?: boolean;
    [key: string]: boolean | undefined;
  };
  providers: Record<string, boolean>;
  postiz?: boolean;
}

// ============================================================================
// POSTIZ PUBLISHING
// ============================================================================

export interface PostizIntegration {
  id: string;
  name: string;
  picture?: string;
  provider: string;  // e.g. "tiktok", "instagram", etc.
  disabled?: boolean;
}

export interface PostizStatusResponse {
  configured: boolean;
  reachable: boolean;
}

export interface PublishableVideo {
  name: string;
  path: string;  // relative path for static serving
  size: number;
}

export interface PublishableBatch {
  batch_id: string;
  created: number;
  videos: PublishableVideo[];
}

export interface PublishableVideosResponse {
  batches: PublishableBatch[];
}

export interface PostizUploadResponse {
  path: string;
}

// ============================================================================
// ============================================================================

export interface Project {
  name: string;
  path: string;
  video_count: number;
  caption_count: number;
  burned_count: number;
  last_activity?: string | null;
}

export interface CreateProjectRequest {
  name: string;
}

export interface ProjectListResponse {
  projects: Project[];
}

export interface RecentProjectVideo {
  project: string;
  name: string;
  kind: "videos" | "clips" | "burned";
  path: string;
  url: string;
  size_bytes: number;
  modified: string;
}

export interface RecentProjectVideosResponse {
  count: number;
  videos: RecentProjectVideo[];
}

export interface CreateProjectResponse {
  project: Project;
}

export interface DeleteProjectResponse {
  deleted: boolean;
  name: string;
}

// ============================================================================
// SLIDESHOW
// ============================================================================

export interface SlideshowImage {
  name: string;
  path: string;
}

export interface SlideshowImagesResponse {
  images: SlideshowImage[];
}

export interface SlideConfig {
  image: string;
  duration: number;
}

export interface SlideshowRenderRequest {
  project: string;
  slides: SlideConfig[];
  fps?: number;
}

export interface SlideshowRenderJob {
  status: 'pending' | 'running' | 'complete' | 'error' | 'not_found';
  progress: number;
  message: string;
  output?: string;
  path?: string;
}

export interface SlideshowRender {
  name: string;
  path: string;
}

export interface SlideshowRendersResponse {
  renders: SlideshowRender[];
}

// V2: Two-Block Slideshow

export interface SlideshowAudioFile {
  name: string;
  path: string;
}

export interface BlockOneConfig {
  images: string[];
  duration: number;
  shuffle_speed: number;
  overlay_png?: string;
}

export interface BlockTwoConfig {
  source: string;
  source_type: 'image' | 'video';
  duration: number;
}

export interface SlideshowRenderV2Request {
  project: string;
  block1: BlockOneConfig;
  block2: BlockTwoConfig;
  audio?: string;
  fps?: number;
}

export interface SlideshowProjectVideo {
  name: string;
  path: string;
  full_path: string;
}

// Campaign sounds (from telegram sync) + beat-synced prepare

export interface CampaignSound {
  id: string;
  url: string;
  label: string;
  active: boolean;
  added_at: string;
}

export interface PreparedSound {
  sound_id: string;           // TikTok numeric ID (cache key)
  telegram_sound_id: string;  // Original telegram config hex ID
  cached: boolean;
  bpm: number;
  duration: number;
  beats: number[];
  source_video_url: string;
  label: string;
  slug: string;
}

// Meme batch rendering

export interface MemeRenderRequest {
  project: string;
  images: string[];
  batch_size: number;
  duration: number;
  shuffle_speed: number;
  audio?: string;
  sound_id?: string;   // NEW: TikTok sound_id for beat sync
  beats?: number[];    // NEW: beat timestamps
  fps?: number;
}

export interface BatchJobItem {
  index: number;
  status: 'pending' | 'running' | 'complete' | 'error';
  output?: string;
  error?: string;
}

export interface BatchJobStatus {
  status: 'pending' | 'running' | 'complete' | 'error' | 'not_found';
  progress: number;
  message: string;
  batch_size: number;
  completed: number;
  items: BatchJobItem[];
}

// Slideshow formats (saved presets)

export interface SlideshowFormat {
  name: string;
  mode: 'meme' | 'fan-page';
  created_at: string;
  updated_at?: string;
  config: Record<string, unknown>;
}

// ── Roster ────────────────────────────────────────────────────────────────

export interface RosterPage {
  integration_id: string;
  name: string;
  provider: string;
  picture?: string;
  project: string | null;
  drive_folder_url: string | null;
  drive_folder_id: string | null;
  email_alias: string | null;
  email_rule_id: string | null;
  fwd_destination: string | null;
  // Notion-sourced fields (canonical when source === "notion")
  source?: 'notion' | 'postiz' | null;
  tiktok_url?: string | null;
  signup_email?: string | null;
  fwd_address?: string | null;
  password?: string | null;
  poster_name?: string | null;
  group?: string | null;
  group_label?: string | null;
  account_type?: string | null;
  notes?: string | null;
  notion_page_id?: string | null;
  // Pipeline-canonical (Notion):
  status?: PageStatus | string | null;
  pipeline?: 'Flow Stage' | 'King Maker Tech' | string | null;
  page_type?: 'Lyric' | 'UGC' | 'Artist Burner' | string | null;
  sounds_reference?: string | null;
  go_live_date?: string | null;
  // R2 storage (replaces Drive for new pipeline accounts):
  r2_prefix?: string | null;
  r2_bucket?: string | null;
  added_at: string;
  updated_at: string;
}

export type PageStatus =
  | 'New — Pending Setup'
  | 'In Production'
  | 'Delivered to Poster'
  | 'Live'
  | 'Complete';

export interface PipelineStage {
  status: PageStatus;
  count: number;
  pages: RosterPage[];
}

export interface PipelineStagesResponse {
  stages: PipelineStage[];
  unassigned: RosterPage[];
  total_pages: number;
}

export interface PipelineSetupStep {
  ok: boolean;
  reason?: string;
  skipped?: boolean;
  [k: string]: unknown;
}

export interface PipelineSetupResult {
  integration_id: string;
  steps: Record<string, PipelineSetupStep>;
  completed: boolean;
  page?: RosterPage;
}

export interface PipelineHealth {
  integration_id: string;
  drive_count: number;
  drive_target: number;
  telegram_topic_present: boolean;
  telegram_topic_name: string | null;
  cookie_status: string;
  has_email_alias: boolean;
  has_drive_folder: boolean;
}

export interface WorkspaceR2Object {
  key: string;
  size: number;
  last_modified: string | null;
  filename: string;
}

export interface PipelineWorkspace {
  page: RosterPage;
  r2: {
    configured: boolean;
    prefix: string | null;
    bucket: string | null;
    objects: WorkspaceR2Object[];
    object_count: number;
    target: number;
    error?: string;
  };
  telegram: {
    topic_present: boolean;
    topic_id: number | null;
    topic_name: string | null;
    poster_id: string | null;
    poster_name: string | null;
    chat_id: number | null;
  };
  cookie_status: string;
}

export interface NotionPagesSyncResponse {
  added: number;
  updated: number;
  total_in_notion: number;
  errors: string[];
  pages: RosterPage[];
}

export interface RosterResponse {
  pages: RosterPage[];
}

export interface RosterSyncResponse {
  added: number;
  removed: number;
  pages: RosterPage[];
}

// ── Assign to Pages ──────────────────────────────────────────────────────

export interface RosterPageWithStaging extends RosterPage {
  has_staging_topic: boolean;
  staging_topic_name: string | null;
}

export interface AssignBatchPageResult {
  integration_id: string;
  page_name: string;
  files: string[];
  sent: number;
  errors: string[];
}

export interface AssignBatchResponse {
  total: number;
  pages_used: number;
  assignments: AssignBatchPageResult[];
  batch_id: string;
}

// ── Telegram ─────────────────────────────────────────────────────────────

export interface TelegramStatus {
  bot_configured: boolean;
  bot_running: boolean;
  bot_username: string | null;
  staging_group: TelegramStagingGroup | null;
  poster_count: number;
  total_inventory: number;
  schedule: TelegramSchedule;
  notion_configured: boolean;
  campaign_hub_configured: boolean;
}

export interface NotionSyncResult {
  added: number;
  skipped: number;
  total_in_notion: number;
  errors: string[];
}

export interface TelegramStagingGroup {
  chat_id: number | null;
  name: string | null;
  topic_count: number;
  topics: Record<string, TelegramTopicInfo>;
}

export interface TelegramTopicInfo {
  topic_id: number;
  topic_name: string;
  inventory_total?: number;
  inventory_pending?: number;
  inventory_forwarded?: number;
}

export interface TelegramPoster {
  poster_id: string;
  name: string;
  chat_id: number;
  page_ids: string[];
  topics: Record<string, { topic_id: number; topic_name: string }>;
  sounds_topic_id: number | null;
  added_at: string;
  updated_at: string;
}

export interface TelegramInventoryItem {
  id: string;
  message_id: number;
  media_type: string;
  file_name: string;
  file_id: string;
  caption: string | null;
  source: 'api' | 'manual';
  added_at: string;
  forwarded: Record<string, { poster_id: string; message_id: number; forwarded_at: string }>;
}

export interface TelegramInventorySummary {
  integration_id: string;
  page_name: string;
  total: number;
  pending: number;
  forwarded: number;
}

export interface TelegramSound {
  id: string;
  url: string;
  label: string;
  added_at: string;
  active: boolean;
}

export interface TelegramSchedule {
  enabled: boolean;
  forward_time: string;
  timezone: string;
  last_run: string | null;
}

export interface TelegramBatchResult {
  posters_notified: number;
  videos_forwarded: number;
  sounds_sent: number;
}

// ── Email Routing ──────────────────────────────────────────────────────────

export interface EmailStatusResponse {
  configured: boolean;
  domain: string | null;
}

export interface EmailRule {
  id: string;
  name: string;
  enabled: boolean;
  matchers: { type: string; field: string; value: string }[];
  actions: { type: string; value: string[] }[];
}

export interface EmailDestination {
  id: string;
  email: string;
  verified: string | null;
  created: string;
}

export interface AutoCreateEmailResponse {
  rule: EmailRule;
  alias: string;
  page: RosterPage;
}

// ── Upload Engine ─────────────────────────────────────────────────────────

export interface UploadJob {
  job_id: string;
  status: 'queued' | 'uploading' | 'completed' | 'failed' | 'cancelled' | 'held';
  video_path: string;
  account_name: string;
  description: string;
  hashtags: string[];
  sound_name: string | null;
  sound_aud_vol: string;
  schedule_time: string | null;
  schedule_day: number | null;
  copyrightcheck: boolean;
  headless: boolean;
  stealth: boolean;
  proxy: Record<string, string> | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
}

export interface UploadQueueStats {
  queued: number;
  uploading: number;
  held: number;
  completed: number;
  failed: number;
  cancelled: number;
  active_job_id: string | null;
  queue_running: boolean;
}

export interface CookieStatus {
  account: string;
  path: string;
  status: 'valid' | 'expired' | 'corrupt' | 'missing';
  cookie_count: number;
  modified: string | null;
}

export interface DriveStatusResponse {
  configured: boolean;
}

export interface DriveInventoryResponse {
  inventory: Record<string, number>;
  configured: boolean;
}

export interface DriveFile {
  id: string;
  name: string;
  mimeType: string;
  size?: string;
  createdTime?: string;
  modifiedTime?: string;
}

export interface UploadSubmitRequest {
  video_path: string;
  account_name: string;
  description?: string;
  hashtags?: string[];
  sound_name?: string | null;
  sound_aud_vol?: string;
  schedule_time?: string | null;
  schedule_day?: number | null;
  copyrightcheck?: boolean;
  headless?: boolean;
  stealth?: boolean;
}
