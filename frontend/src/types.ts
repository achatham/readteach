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
  scaffold_level?: number | null;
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
  solo_stars?: number;
  age_years?: number | null;
  accent?: string;
  pronouns?: string;
  interests?: string;
  placement_status?: "not_started" | "in_progress" | "completed" | string;
  placement_level?: string;
  placement_summary?: string;
}

export interface CreateProfileRequest {
  id?: string;
  name: string;
  avatar_id?: string;
  age_years?: number | null;
  accent?: string;
  pronouns?: string;
  interests?: string;
}

export interface UpdateProfileRequest {
  name?: string;
  avatar_id?: string;
  age_years?: number | null;
  accent?: string;
  pronouns?: string;
  interests?: string;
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
  resume_index?: number;
}

export interface VideoItem {
  skill_id: string;
  title: string;
  video_url: string;
  unlocked: boolean;
}

export interface RewardVideoItem {
  video_id: string;
  title: string;
  subtitle: string;
  video_url: string | null;
  poster_url: string | null;
  unlocked: boolean;
  unlocked_at: string | null;
  node_id?: string | null;
  remaining_count?: number;
  is_replay?: boolean;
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
  reward_videos?: RewardVideoItem[];
  skills: SkillState[];
  books: BookSummary[];
  stickers: PlacedSticker[];
  props: PropItem[];
  total_stars: number;
  solo_stars?: number;
}

export interface TileBankItem {
  grapheme_id: string;
  text: string;
  audio_url: string | null;
  scaffold_level?: number | null;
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
  resume_index?: number;
  has_bookmark?: boolean;
  items_total?: number;
  ready_to_claim_reward?: boolean;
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
  mode?: "together" | "solo";
  solo_game_type?: string;
  signal_key?: string;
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

export type LessonCompletionMode = "auto" | "effort_reward" | "mastered";

export interface LessonCompleteRequest {
  session_id?: string;
  completion_mode?: LessonCompletionMode;
  resume_index?: number;
  items_completed?: number;
  items_total?: number;
  parent_note?: string;
}

export interface LessonReward {
  reward_type: "sticker" | "prop" | "dance" | "book_trophy" | "effort_celebration" | string;
  item_id: string;
  name: string;
  image_url: string | null;
  dance_style: DanceStyle | string | null;
  scratch_reward?: SrsRewardRecord | null;
}

export interface LessonCompleteResponse {
  node_id: string;
  stars_earned: number;
  total_stars: number;
  next_node_id: string | null;
  reward: LessonReward;
  reward_video?: RewardVideoItem | null;
  judge_queued: boolean;
  solo_stars_earned?: number;
  total_solo_stars?: number;
  advanced?: boolean;
  mastered?: boolean;
  effort_reward?: boolean;
  resume_index?: number;
  mastery_message?: string;
}

export interface ShowtimePageRequest {
  session_id: string;
  page_num: number;
  page_text: string;
  adult_rating: "got_it" | "helped" | "tricky" | "auto";
  missed_words: string[];
  audio_clip_id: string | null;
  human_transcript: string;
  turn_role?: "child" | "parent_turn" | "shared";
  skipped?: boolean;
}

export interface AudioClipUploadResponse {
  clip_id: string;
  file_path: string;
  playback_url: string;
}

export interface SessionSnapshotUploadResponse {
  snapshot_id: string;
  file_path: string;
  image_url: string;
  mime_type: string;
  width: number;
  height: number;
  byte_size: number;
  deduplicated?: boolean;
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
  ready_to_advance?: boolean;
  mastery_rationale?: string;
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
  created_at: string;
  chunk_index?: number;
  is_final?: boolean;
  segment_start_ms?: number;
  segment_end_ms?: number;
  mode?: string;
}

export interface LearnerSignalSummary {
  signal_key: string;
  category?: string;
  severity: number;
  attempts?: number;
  correct_count?: number;
  hasty_count?: number;
  readiness_state?: string;
  evidence_words?: string[];
  contrast_pairs?: string[];
  updated_at?: string;
}

export interface LogicalSessionSummary {
  session_key: string;
  window_label: string;
  time_of_day?: string;
  started_at: string;
  ended_at: string;
  duration_minutes: number;
  lessons_count: number;
  showtime_pages_count: number;
  word_cards_count: number;
  solo_games_count: number;
  audio_clips_count: number;
  total_events: number;
  lesson_correct?: number;
  lesson_total?: number;
  word_cards_correct?: number;
  word_cards_total?: number;
  word_cards_tricky?: string[];
  shared_focus_words?: string[];
  skills_practiced?: string[];
  activities_timeline?: string[];
}

export interface LabOverviewResponse {
  profile: Profile;
  skills: SkillState[];
  confusions: ConfusionPair[];
  recent_trials_count: number;
  hasty_taps_count: number;
  judgments: JudgmentRecord[];
  clips: AudioClipRecord[];
  learner_signals?: LearnerSignalSummary[];
  solo_stars?: number;
  ui_events_count?: number;
  latest_session?: LogicalSessionSummary | null;
  recent_sessions?: LogicalSessionSummary[];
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
  completion_mode?: "full" | "effort_reward";
  cards_completed?: number;
}

export interface SrsCompleteResponse {
  ok: boolean;
  stars_earned: number;
  total_stars: number;
  next_plan_queued: boolean;
  solo_stars_earned?: number;
  total_solo_stars?: number;
  effort_reward?: boolean;
  scratch_reward?: SrsRewardRecord | null;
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

export interface UiEventPayload {
  session_id: string;
  mode: string;
  node_id?: string;
  screen?: string;
  event_type: string;
  target_id?: string;
  client_seq: number;
  client_ts_ms: number;
  duration_ms?: number;
  payload?: Record<string, unknown>;
}

export type SoloGameType = "vowel_pop" | "sight_pop" | "sound_builders";

export interface SoloGameMeta {
  game_type: SoloGameType;
  title: string;
  subtitle: string;
  item_count: number;
  prompt_audio_url: string | null;
}

export interface SoloHubResponse {
  child_id: string;
  solo_stars: number;
  buffered_rewards_count: number;
  focus_signals: LearnerSignalSummary[];
  games: SoloGameMeta[];
}

export interface SoloVowelSlotOption {
  vowel: string;
  formed_word: string;
  formed_audio_url: string | null;
  phoneme_audio_url: string | null;
  is_target: boolean;
}

export interface SoloVowelSlotItem {
  kind: "vowel_slot";
  item_id: string;
  role: string;
  signal_key: string;
  prefix: string;
  suffix: string;
  target_vowel: string;
  target_word: string;
  target_audio_url: string | null;
  scaffold_level?: number;
  word_token?: PhonicsWordData;
  options: SoloVowelSlotOption[];
}

export interface SoloWordChoiceOption {
  word: string;
  is_target: boolean;
  audio_url: string | null;
  word_token: PhonicsWordData;
}

export interface SoloWordChoiceItem {
  kind: "word_choice";
  item_id: string;
  role: string;
  signal_key: string;
  variant: "vowel_doors" | "sight_treasure" | "bdg_doors";
  target_word: string;
  target_audio_url: string | null;
  choices: SoloWordChoiceOption[];
}

export type SoloSwitchItItem = SwitchItItem & {
  kind: "switch_it";
  role: string;
  signal_key: string;
};

export type SoloSessionItem = SoloVowelSlotItem | SoloWordChoiceItem | SoloSwitchItItem;

export interface SoloSessionStartResponse {
  session_id: string;
  playlist_id: string;
  game_type: SoloGameType;
  focus_signal: string;
  prompt_audio_url: string | null;
  audio_lock_ms: number;
  anti_mash_threshold_ms: number;
  items: SoloSessionItem[];
}

export interface SoloSessionCompleteRequest {
  items_completed: number;
  correct_count: number;
  hasty_count: number;
  abandoned?: boolean;
}

export interface SoloSessionCompleteResponse {
  ok: boolean;
  solo_stars_earned: number;
  total_solo_stars: number;
  scratch_reward: SrsRewardRecord | null;
  dance_style: DanceStyle | string | null;
  focus_updated: boolean;
}

export interface PlacementWordEvaluation {
  word: string;
  outcome: "correct" | "self_corrected" | "hesitated" | "substituted" | "omitted" | string;
  child_said: string;
  note: string;
}

export interface PlacementSkillEstimate {
  mastery_score: number;
  scaffold_level: number;
  note: string;
}

export interface PlacementTurn {
  id: number;
  turn_index: number;
  sentence_text: string;
  level: number;
  skill_focus: string;
  target_words: string[];
  generation_rationale: string;
  audio_clip_id: string | null;
  duration_ms: number;
  parent_rating: string;
  parent_note: string;
  transcript: string;
  accuracy: number | null;
  fluency: string;
  word_evaluations: PlacementWordEvaluation[];
  accent_notes: string;
  evaluation_summary: string;
  difficulty_decision: string;
  next_level: number | null;
  next_skill_focus: string;
  model_id: string;
  used_fallback: boolean;
  created_at: string;
}

export interface PlacementSession {
  session_id: string;
  child_id: string;
  status: "active" | "completed" | "abandoned" | string;
  current_level: number;
  current_level_label: string;
  target_turns: number;
  completed_turns: number;
  current_sentence: string;
  current_sentence_tokens: SentenceToken[];
  current_skill_focus: string;
  current_rationale: string;
  current_target_words: string[];
  estimated_level: number | null;
  estimated_level_label: string;
  recommended_start_node: string;
  summary_text: string;
  skill_estimates: Record<string, PlacementSkillEstimate>;
  phonetic_notes: string[];
  model_id: string;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  turns: PlacementTurn[];
}

export interface PlacementLevelMeta {
  level: number;
  skill_focus: string;
  label: string;
}

export interface PlacementOverviewResponse {
  child_id: string;
  placement_status: string;
  placement_level: string;
  placement_summary: string;
  active_session: PlacementSession | null;
  latest_completed_session: PlacementSession | null;
  levels: PlacementLevelMeta[];
}

export interface PlacementTurnResponse {
  session: PlacementSession;
  turn: PlacementTurn;
  ready_to_finish: boolean;
  used_fallback: boolean;
}

export interface PlacementCompleteResponse {
  ok: boolean;
  session: PlacementSession;
  profile: Profile;
  applied_start_node: string;
}
