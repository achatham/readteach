export type SegmentKind =
  | "consonant"
  | "short_vowel"
  | "digraph"
  | "long_vowel_target"
  | "silent_e"
  | "sight"
  | "punctuation";

export interface WordSegment {
  text: string;
  grapheme_id: string;
  kind: SegmentKind;
  macron?: string | null;
  link_group?: number | null;
  audio_url: string | null;
}

export interface PhonicsWordData {
  word: string;
  scaffold_level: number;
  audio_url: string | null;
  is_sight_word?: boolean;
  segments: WordSegment[];
}

export interface Profile {
  id: string;
  name: string;
  avatar_id: string;
  equipped_props: string[];
  stars?: number;
}

export interface CompanionInfo {
  id: string;
  name: string;
  title: string;
  image_url: string;
}

export interface MapNode {
  node_id: string;
  unit: number;
  title: string;
  skill_id: string;
  node_type: "solo" | "showtime";
  status: "locked" | "unlocked" | "completed";
  stars: number;
  intro_video_url: string | null;
  book_id: string | null;
}

export interface VideoItem {
  skill_id: string;
  title: string;
  video_url: string;
  unlocked: boolean;
}

export interface SkillState {
  skill_id: string;
  mastery_score: number;
  scaffold_level: number;
  streak: number;
  total_trials: number;
  correct_trials: number;
  median_rt_ms: number | null;
  extra_rep_weight?: number;
}

export interface BookSummary {
  book_id: string;
  title: string;
  unit: number;
  unlocked: boolean;
  cover_url: string;
}

export interface PlacedSticker {
  id: string;
  item_id: string;
  name: string;
  image_url: string;
  placed_x: number | null;
  placed_y: number | null;
}

export interface PropItem {
  item_id: string;
  name: string;
  image_url: string;
}

export interface MapResponse {
  profile: Profile;
  companions: CompanionInfo[];
  nodes: MapNode[];
  videos: VideoItem[];
  skills: SkillState[];
  books: BookSummary[];
  stickers: PlacedSticker[];
  props: PropItem[];
  total_stars: number;
}

export interface TileBankItem {
  grapheme_id: string;
  text: string;
  audio_url: string | null;
}

export interface SwitchItItem {
  item_id: string;
  activity_type: "switch_it";
  skill_id: string;
  chain_id: string;
  step_index: number;
  target_word: string;
  scaffold_level: number;
  word_token: PhonicsWordData;
  prompt_audio_url: string | null;
  target_audio_url: string | null;
  target_graphemes: string[];
  tile_bank: TileBankItem[];
  changed_index: number | null;
}

export interface WordDoorChoice {
  word: string;
  is_target: boolean;
  confusion_tag: string | null;
  word_token: PhonicsWordData;
}

export interface WordDoorsItem {
  item_id: string;
  activity_type: "word_doors";
  skill_id: string;
  target_word: string;
  scaffold_level: number;
  prompt_audio_url: string | null;
  target_audio_url: string | null;
  choices: WordDoorChoice[];
}

export interface SentenceToken {
  word: string;
  clean_word?: string;
  leading?: string;
  trailing?: string;
  word_token: PhonicsWordData;
}

export interface SillyChoice {
  scene_id: string;
  is_target: boolean;
  image_url: string;
  caption: string;
}

export interface SillyMatchItem {
  item_id: string;
  activity_type: "silly_match";
  skill_id: string;
  sentence_id: string;
  sentence_text: string;
  sentence_tokens: SentenceToken[];
  scaffold_level: number;
  prompt_audio_url: string | null;
  sentence_audio_url: string | null;
  choices: SillyChoice[];
}

export type LessonItem = SwitchItItem | WordDoorsItem | SillyMatchItem;

export interface BookPageToken {
  word: string;
  clean_word?: string;
  leading?: string;
  trailing?: string;
  word_token: PhonicsWordData;
}

export interface BookPage {
  page_num: number;
  text: string;
  image_url: string;
  audio_url: string | null;
  tokens: BookPageToken[];
}

export interface BookDetail {
  book_id: string;
  title: string;
  unit: number;
  word_count: number;
  pages: BookPage[];
}

export interface LessonStartResponse {
  session_id: string;
  node_id: string;
  node_type: "solo" | "showtime";
  skill_id: string;
  show_intro_video: boolean;
  intro_video_url: string | null;
  scaffold_level: number;
  items: LessonItem[];
  book: BookDetail | null;
}

export interface TrialRequest {
  session_id: string;
  node_id: string;
  skill_id: string;
  activity_type: "switch_it" | "word_doors" | "silly_match";
  target_word: string;
  prompt_text: string;
  scaffold_level: number;
  response_json: Record<string, unknown>;
  correct: boolean;
  rt_ms: number;
  first_tap_ms: number | null;
  distractor_chosen: string | null;
  audio_clip_id: string | null;
}

export interface TrialResponse {
  trial_id: number;
  skill_state: SkillState;
  scaffold_changed: string | null;
  queue_retry: boolean;
  hasty_tap: boolean;
  hasty_audio_url: string | null;
}

export type DanceStyle = "rainbow_twirl" | "muppet_wiggle" | "fairy_spin";

export interface LessonReward {
  reward_type: "sticker" | "prop" | "dance" | "book_trophy" | string;
  item_id: string;
  name: string;
  image_url: string | null;
  dance_style: DanceStyle | string | null;
}

export interface LessonCompleteResponse {
  node_id: string;
  stars_earned: number;
  total_stars: number;
  next_node_id: string | null;
  reward: LessonReward;
  judge_queued: boolean;
}

export interface ShowtimePageRequest {
  session_id: string;
  page_num: number;
  page_text: string;
  adult_rating: "got_it" | "helped" | "tricky";
  missed_words: string[];
  audio_clip_id: string | null;
  human_transcript: string;
}

export interface AudioClipUploadResponse {
  clip_id: string;
  file_path: string;
  playback_url: string;
}

export interface ConfusionPair {
  pair: string;
  count: number;
}

export interface SkillAdjustment {
  extra_rep_weight: number;
  recommended_scaffold: number;
  note: string;
}

export interface JudgmentRecord {
  id: number;
  created_at: string;
  model_id: string;
  summary_text: string;
  skill_adjustments: Record<string, SkillAdjustment>;
  recommended_words: string[];
}

export interface ReadingCheckItem {
  expected: string;
  status: "matched" | "partial" | "mismatch" | "not_heard";
  child_actually_said: string;
  adult_helped: boolean;
  timestamp: string;
  note: string;
}

export interface ReadingCheckResult {
  overall_summary: string;
  items: ReadingCheckItem[];
}

export interface AudioClipRecord {
  id: string;
  node_id: string;
  context_type: "qa_trial" | "showtime_page" | "reading_session" | "showtime_session" | string;
  expected_text: string;
  playback_url: string;
  duration_ms: number;
  human_label_text: string;
  adult_verdict: string | null;
  auto_transcript?: string;
  reading_check?: ReadingCheckResult | null;
  transcript_status?: string;
  transcript_model?: string;
  created_at: string;
}

export interface LabOverviewResponse {
  profile: Profile;
  skills: SkillState[];
  confusions: ConfusionPair[];
  recent_trials_count: number;
  hasty_taps_count: number;
  judgments: JudgmentRecord[];
  clips: AudioClipRecord[];
}

export type SrsRating = "got_it" | "helped" | "tricky";

export interface SrsPatternCluster {
  cluster_id: string;
  category: string;
  label: string;
  evidence_words: string[];
  remediation_strategy: string;
}

export interface SrsDeckCard {
  card_id: string;
  word: string;
  card_type: "phonics" | "sight" | string;
  skill_id: string;
  role: "warmup" | "target" | "minimal_pair" | "sight_drill" | "cooldown" | string;
  target_scaffold: number;
  cluster_id: string;
  rationale: string;
  days_ago: string;
  due_str: string;
  streak: number;
  lapse_count: number;
  total_reviews: number;
  last_rating: string;
  retrievability: number;
  word_token: PhonicsWordData;
}

export interface SrsDeckResponse {
  plan_id: number;
  session_id: string;
  model_id: string;
  created_at: string;
  diagnosis_summary: string;
  parent_tip: string;
  pattern_clusters: SrsPatternCluster[];
  due_count: number;
  total_active_cards: number;
  cards: SrsDeckCard[];
}

export interface SrsReviewRequest {
  card_id: string;
  rating: SrsRating;
  plan_id?: number;
  session_id?: string;
  rt_ms?: number;
  used_slider?: boolean;
  used_audio_hint?: boolean;
  source?: "card_adult";
}

export interface SrsCompleteRequest {
  plan_id?: number;
  session_id?: string;
}

export interface SrsCompleteResponse {
  ok: boolean;
  stars_earned: number;
  total_stars: number;
  next_plan_queued: boolean;
}

export interface SrsPlanDeckItem {
  card_id: string;
  word?: string;
  role: string;
  target_scaffold: number;
  cluster_id?: string;
  rationale: string;
}

export interface SrsPlanSummary {
  id: number;
  created_at: string;
  model_id: string;
  status: string;
  diagnosis_summary: string;
  parent_tip: string;
  pattern_clusters: SrsPatternCluster[];
  deck: SrsPlanDeckItem[];
}

export interface SrsCardOverview {
  card_id: string;
  word: string;
  card_type: string;
  skill_id: string;
  stability_days: number;
  streak: number;
  lapse_count: number;
  total_reviews: number;
  last_rating: string;
  days_ago: string;
  due_str: string;
  retrievability: number;
  active: boolean;
}

export interface SrsLabStats {
  total_cards: number;
  active_cards: number;
  due_count: number;
  leech_count: number;
  total_reviews: number;
}

export interface SrsLabResponse {
  latest_plan: SrsPlanSummary | null;
  recent_plans: SrsPlanSummary[];
  cards: SrsCardOverview[];
  stats: SrsLabStats;
}

export interface SrsUpsertCardRequest {
  word: string;
  card_type?: "phonics" | "sight";
  active?: boolean;
}

export interface SrsRewardRecord {
  reward_id: string;
  status: "pending" | "ready" | "failed" | string;
  caption: string;
  image_url: string;
  words: string[];
  created_at: string;
}
