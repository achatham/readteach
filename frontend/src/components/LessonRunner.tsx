import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, Mic, Star } from "lucide-react";
import { completeLesson } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { telemetry } from "../telemetry/events";
import { skillIdForGrapheme } from "../phonics/graphemeConfig";
import type {
  LessonCompleteResponse,
  LessonItem,
  LessonStartResponse,
  PhonicsWordData,
  Profile,
  SwitchItItem,
  TrialResponse,
} from "../types";
import { PresentUnwrap } from "./PresentUnwrap";
import { SillyMatchActivity } from "./SillyMatchActivity";
import { SoundVideoModal } from "./SoundVideoModal";
import { SwitchItActivity } from "./SwitchItActivity";
import { WordDoorsActivity } from "./WordDoorsActivity";

interface LessonRunnerProps {
  childId: string;
  lesson: LessonStartResponse;
  profile: Profile;
  onExitMap: () => void;
  onLessonCompleted: () => void;
  onOpenStickerCastle: () => void;
}

function applyScaffoldToWordToken(
  token: PhonicsWordData,
  skillId: string,
  scaffoldLevel: number,
  updateWordLevel: boolean
): PhonicsWordData {
  return {
    ...token,
    scaffold_level: updateWordLevel ? scaffoldLevel : token.scaffold_level,
    segments: token.segments.map((seg) => {
      const segSkill = skillIdForGrapheme(seg.grapheme_id);
      if (segSkill === skillId) {
        return { ...seg, scaffold_level: scaffoldLevel };
      }
      return seg;
    }),
  };
}

function applyScaffoldToItem(item: LessonItem, scaffoldLevel: number): LessonItem {
  if (item.activity_type === "switch_it") {
    return {
      ...item,
      scaffold_level: scaffoldLevel,
      word_token: applyScaffoldToWordToken(item.word_token, item.skill_id, scaffoldLevel, true),
    };
  }
  if (item.activity_type === "word_doors") {
    return {
      ...item,
      scaffold_level: scaffoldLevel,
      choices: item.choices.map((c) => ({
        ...c,
        word_token: applyScaffoldToWordToken(c.word_token, item.skill_id, scaffoldLevel, true),
      })),
    };
  }
  return {
    ...item,
    scaffold_level: scaffoldLevel,
    sentence_tokens: item.sentence_tokens.map((tok) => {
      const hasMatchingSkill = tok.word_token.segments.some(
        (seg) => skillIdForGrapheme(seg.grapheme_id) === item.skill_id
      );
      return {
        ...tok,
        word_token: applyScaffoldToWordToken(
          tok.word_token,
          item.skill_id,
          scaffoldLevel,
          hasMatchingSkill || item.skill_id === "cvc_bd"
        ),
      };
    }),
  };
}

export const LessonRunner: React.FC<LessonRunnerProps> = ({
  childId,
  lesson,
  profile,
  onExitMap,
  onLessonCompleted,
  onOpenStickerCastle,
}) => {
  const initialResumeIdx =
    lesson.resume_index && lesson.resume_index > 0 && lesson.items.length > 0
      ? Math.min(lesson.resume_index, lesson.items.length - 1)
      : 0;

  const [showIntro, setShowIntro] = useState<boolean>(
    Boolean(
      lesson.show_intro_video && lesson.intro_video_url && initialResumeIdx === 0
    )
  );
  const [queue, setQueue] = useState<LessonItem[]>(lesson.items);
  const [index, setIndex] = useState(initialResumeIdx);
  const [completion, setCompletion] = useState<LessonCompleteResponse | null>(null);
  const [finishing, setFinishing] = useState(false);
  const [finishError, setFinishError] = useState<string | null>(null);
  const [isRecording, setIsRecording] = useState(false);

  const lastFinishArgsRef = useRef<{
    mode: "auto" | "effort_reward";
    resumeIdx: number;
    itemsCompleted: number;
    itemsTotal: number;
  } | null>(null);

  const retriedIdsRef = useRef<Set<string>>(new Set());
  const sessionRecStartedRef = useRef<boolean>(false);
  const stageRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const unsub = recorder.subscribeRecording(setIsRecording);
    return () => {
      unsub();
      if (sessionRecStartedRef.current) {
        sessionRecStartedRef.current = false;
        void recorder.finishSessionRecording();
      }
    };
  }, []);

  const currentItem = queue[index] ?? null;

  useEffect(() => {
    if (showIntro || finishing || completion || !currentItem) return;
    const label =
      currentItem.activity_type === "switch_it"
        ? `Switch-It: ${currentItem.target_word}`
        : currentItem.activity_type === "word_doors"
          ? `Word Door: ${currentItem.target_word} [${currentItem.choices.map((c) => c.word).join(", ")}]`
          : `Silly Match: ${currentItem.sentence_text}`;

    if (!sessionRecStartedRef.current) {
      sessionRecStartedRef.current = true;
      void recorder.startSessionRecording({
        childId,
        sessionId: lesson.session_id,
        nodeId: lesson.node_id,
        contextType: "reading_session",
        mode: "together",
        initialLabel: label,
      });
    } else {
      recorder.markEvent(label);
    }

    const snapTimer = window.setTimeout(() => {
      recorder.captureScreenSnapshot(stageRef.current, {
        childId,
        sessionId: lesson.session_id,
        nodeId: lesson.node_id,
        contextType: "reading_session",
        label,
        snapshotKey: `${lesson.session_id}:${index}:${currentItem.item_id}`,
      });
    }, 450);

    return () => {
      window.clearTimeout(snapTimer);
    };
  }, [showIntro, finishing, completion, currentItem, index, childId, lesson.session_id, lesson.node_id]);

  const prevItem =
    index > 0 && queue[index - 1]?.activity_type === "switch_it"
      ? (queue[index - 1] as SwitchItItem)
      : null;
  const playPromptAudio =
    Boolean(currentItem?.prompt_audio_url) &&
    queue.findIndex((q) => q.prompt_audio_url === currentItem?.prompt_audio_url) ===
      index;

  const finishLessonWithMode = async (
    mode: "auto" | "effort_reward",
    resumeIdx: number,
    itemsCompleted: number,
    itemsTotal: number
  ) => {
    if (finishing) return;
    player.stop();
    lastFinishArgsRef.current = { mode, resumeIdx, itemsCompleted, itemsTotal };
    setFinishError(null);
    setFinishing(true);
    try {
      if (sessionRecStartedRef.current) {
        sessionRecStartedRef.current = false;
        await recorder.finishSessionRecording();
      }
      if (mode === "effort_reward") {
        telemetry.track(childId, {
          session_id: lesson.session_id,
          mode: "together",
          node_id: lesson.node_id,
          screen: "lesson",
          event_type: "effort_reward_exit",
          payload: { resume_index: resumeIdx, items_completed: itemsCompleted, items_total: itemsTotal },
        });
      }
      const done = await completeLesson(childId, lesson.node_id, {
        session_id: lesson.session_id,
        completion_mode: mode,
        resume_index: resumeIdx,
        items_completed: itemsCompleted,
        items_total: itemsTotal,
      });
      setCompletion(done);
      onLessonCompleted();
    } catch (err) {
      setFinishing(false);
      setFinishError(
        err instanceof Error && err.message
          ? err.message
          : "Could not open your surprise right now. Please try again."
      );
    }
  };

  const handleItemComplete = async (result: TrialResponse | null): Promise<void> => {
    const item = queue[index];
    let updatedQueue = queue;

    // Cap _retry additions to max 1 per session to avoid fatiguing young learners
    if (
      item &&
      result?.queue_retry &&
      retriedIdsRef.current.size < 1 &&
      !retriedIdsRef.current.has(item.item_id)
    ) {
      retriedIdsRef.current.add(item.item_id);
      const nextScaffold =
        result.skill_state?.scaffold_level ?? item.scaffold_level;
      const clonedRetry = applyScaffoldToItem(
        { ...item, item_id: `${item.item_id}_retry` },
        nextScaffold
      );
      updatedQueue = [...queue, clonedRetry];
      setQueue(updatedQueue);
    }

    const nextIdx = index + 1;
    if (nextIdx < updatedQueue.length) {
      setIndex(nextIdx);
      return;
    }

    await finishLessonWithMode("auto", 0, updatedQueue.length, updatedQueue.length);
  };

  if (completion) {
    return (
      <PresentUnwrap
        completion={completion}
        profile={profile}
        onDoneToMap={onExitMap}
        onOpenStickerCastle={onOpenStickerCastle}
      />
    );
  }

  return (
    <div
      ref={stageRef}
      className="safe-area-shell relative flex h-full w-full flex-col overflow-hidden bg-gradient-to-br from-[#fff5e4] via-[#fef2f8] to-[#e0f2fe]"
    >
      <header className="flex items-center justify-between gap-3 px-4 pt-3 sm:px-6">
        <button
          type="button"
          onClick={() => {
            player.stop();
            if (sessionRecStartedRef.current) {
              sessionRecStartedRef.current = false;
              void recorder.finishSessionRecording();
            }
            onExitMap();
          }}
          aria-label="Back to Map"
          className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-4 text-base font-bold text-[#2a2138] shadow"
        >
          <ArrowLeft className="h-5 w-5" />
          <span>Map</span>
        </button>

        <div className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-4 py-2 shadow">
          {queue.map((it, idx) => (
            <span
              key={`${it.item_id}-${idx}`}
              className={`flex h-4 w-4 items-center justify-center rounded-full transition-all ${
                idx < index
                  ? "bg-emerald-400 text-white"
                  : idx === index
                    ? "scale-125 bg-pink-500 ring-4 ring-pink-200"
                    : "bg-slate-200"
              }`}
            >
              {idx < index && <Star className="h-2.5 w-2.5 fill-white" />}
            </span>
          ))}
        </div>

        <div className="flex items-center justify-end gap-2 text-sm font-bold text-slate-500">
          {isRecording && (
            <span
              title="Listening & recording session for Parent Lab"
              className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-bold text-rose-700"
            >
              <Mic className="h-3.5 w-3.5 animate-pulse" />
              REC
            </span>
          )}
          <span>
            {Math.min(index + 1, Math.max(1, queue.length))} / {Math.max(1, queue.length)}
          </span>
          {!showIntro && (
            <button
              type="button"
              data-testid="finish-celebrate-btn"
              disabled={finishing}
              onClick={() =>
                void finishLessonWithMode("effort_reward", index, index, queue.length)
              }
              title="Parent: Celebrate effort & save spot without advancing"
              className="tactile-btn flex h-11 items-center gap-1.5 rounded-xl border border-slate-300 bg-white/85 px-3 text-xs font-bold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-60"
            >
              <Star className="h-3.5 w-3.5 text-amber-500" />
              <span>{finishing ? "Saving..." : "Finish & Celebrate"}</span>
            </button>
          )}
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-hidden">
        {finishing ? (
          <div className="flex h-full items-center justify-center text-2xl font-bold text-purple-700">
            Getting your surprise ready...
          </div>
        ) : finishError ? (
          <div className="flex h-full flex-col items-center justify-center gap-5 px-6 text-center">
            <div className="max-w-md rounded-3xl border-4 border-white bg-white/95 p-6 shadow-xl">
              <p className="text-2xl font-extrabold text-purple-800">
                Oops! Your surprise got stuck.
              </p>
              <p className="mt-2 text-base font-medium text-slate-600">
                Don&apos;t worry — your great reading is safe. Let&apos;s try again!
              </p>
              <button
                type="button"
                onClick={() => {
                  const args = lastFinishArgsRef.current ?? {
                    mode: "auto" as const,
                    resumeIdx: 0,
                    itemsCompleted: queue.length,
                    itemsTotal: queue.length,
                  };
                  void finishLessonWithMode(
                    args.mode,
                    args.resumeIdx,
                    args.itemsCompleted,
                    args.itemsTotal
                  );
                }}
                className="tactile-btn kid-target mt-5 inline-flex h-14 items-center justify-center rounded-2xl border-2 border-white bg-gradient-to-r from-pink-500 to-amber-400 px-8 text-lg font-extrabold text-white shadow-lg"
              >
                Try Again
              </button>
            </div>
          </div>
        ) : !showIntro && currentItem?.activity_type === "switch_it" ? (
          <SwitchItActivity
            key={`${currentItem.item_id}-${index}`}
            item={currentItem}
            previousItem={prevItem}
            playPromptAudio={playPromptAudio}
            childId={childId}
            sessionId={lesson.session_id}
            nodeId={lesson.node_id}
            profile={profile}
            onComplete={handleItemComplete}
          />
        ) : !showIntro && currentItem?.activity_type === "word_doors" ? (
          <WordDoorsActivity
            key={`${currentItem.item_id}-${index}`}
            item={currentItem}
            playPromptAudio={playPromptAudio}
            childId={childId}
            sessionId={lesson.session_id}
            nodeId={lesson.node_id}
            profile={profile}
            onComplete={handleItemComplete}
          />
        ) : !showIntro && currentItem?.activity_type === "silly_match" ? (
          <SillyMatchActivity
            key={`${currentItem.item_id}-${index}`}
            item={currentItem}
            playPromptAudio={playPromptAudio}
            childId={childId}
            sessionId={lesson.session_id}
            nodeId={lesson.node_id}
            profile={profile}
            onComplete={handleItemComplete}
            onSkip={() => void handleItemComplete(null)}
          />
        ) : null}
      </div>

      {showIntro && lesson.intro_video_url && (
        <SoundVideoModal
          videoUrl={lesson.intro_video_url}
          title={`Meet Sound: ${lesson.skill_id === "a_e" ? "Magic e" : lesson.skill_id}`}
          doneLabel="Start Quest!"
          onDone={() => setShowIntro(false)}
          onClose={() => setShowIntro(false)}
        />
      )}
    </div>
  );
};
