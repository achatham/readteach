import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, Star } from "lucide-react";
import { completeLesson } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import type {
  LessonCompleteResponse,
  LessonItem,
  LessonStartResponse,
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

function applyScaffoldToItem(item: LessonItem, scaffoldLevel: number): LessonItem {
  if (item.activity_type === "switch_it") {
    return {
      ...item,
      scaffold_level: scaffoldLevel,
      word_token: { ...item.word_token, scaffold_level: scaffoldLevel },
    };
  }
  if (item.activity_type === "word_doors") {
    return {
      ...item,
      scaffold_level: scaffoldLevel,
      choices: item.choices.map((c) => ({
        ...c,
        word_token: { ...c.word_token, scaffold_level: scaffoldLevel },
      })),
    };
  }
  return {
    ...item,
    scaffold_level: scaffoldLevel,
    sentence_tokens: item.sentence_tokens.map((tok) => ({
      ...tok,
      word_token: { ...tok.word_token, scaffold_level: scaffoldLevel },
    })),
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
  const [showIntro, setShowIntro] = useState<boolean>(
    Boolean(lesson.show_intro_video && lesson.intro_video_url)
  );
  const [queue, setQueue] = useState<LessonItem[]>(lesson.items);
  const [index, setIndex] = useState(0);
  const [completion, setCompletion] = useState<LessonCompleteResponse | null>(null);
  const [finishing, setFinishing] = useState(false);

  const retriedIdsRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    void recorder.openSession();
    return () => {
      recorder.closeSession();
    };
  }, []);

  const currentItem = queue[index] ?? null;
  const prevItem =
    index > 0 && queue[index - 1]?.activity_type === "switch_it"
      ? (queue[index - 1] as SwitchItItem)
      : null;

  const handleItemComplete = async (result: TrialResponse | null): Promise<void> => {
    const item = queue[index];
    let updatedQueue = queue;

    if (item && result?.queue_retry && !retriedIdsRef.current.has(item.item_id)) {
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

    if (finishing) return;
    setFinishing(true);
    try {
      const done = await completeLesson(childId, lesson.node_id, lesson.session_id);
      recorder.closeSession();
      setCompletion(done);
      onLessonCompleted();
    } catch (err) {
      setFinishing(false);
      throw err;
    }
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
    <div className="safe-area-shell relative flex h-full w-full flex-col overflow-hidden bg-gradient-to-br from-[#fff5e4] via-[#fef2f8] to-[#e0f2fe]">
      <header className="flex items-center justify-between gap-4 px-4 pt-3 sm:px-6">
        <button
          type="button"
          onClick={() => {
            player.stop();
            recorder.closeSession();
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

        <div className="w-20 text-right text-sm font-bold text-slate-500">
          {Math.min(index + 1, Math.max(1, queue.length))} / {Math.max(1, queue.length)}
        </div>
      </header>

      <div className="flex-1 overflow-hidden">
        {finishing ? (
          <div className="flex h-full items-center justify-center text-2xl font-bold text-purple-700">
            Getting your present ready...
          </div>
        ) : !showIntro && currentItem?.activity_type === "switch_it" ? (
          <SwitchItActivity
            key={`${currentItem.item_id}-${index}`}
            item={currentItem}
            previousItem={prevItem}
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
            childId={childId}
            sessionId={lesson.session_id}
            nodeId={lesson.node_id}
            profile={profile}
            onComplete={handleItemComplete}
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
