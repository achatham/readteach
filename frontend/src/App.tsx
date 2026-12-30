import React, { useCallback, useEffect, useState } from "react";
import {
  getMap,
  getProfiles,
  startLesson,
  subscribeAuthBounce,
  type AuthBounceEvent,
} from "./api";
import {
  getAuthState,
  signInWithGoogle,
  signOutUser,
  subscribeAuthState,
  type AuthState,
} from "./auth";
import { player } from "./audio/player";
import { recorder } from "./audio/recorder";
import { AuthOverlay } from "./components/AuthOverlay";
import { BookshelfModal } from "./components/BookshelfModal";
import { LessonRunner } from "./components/LessonRunner";
import { PlacementTestRunner } from "./components/PlacementTestRunner";
import { PresentUnwrap } from "./components/PresentUnwrap";
import { ShowtimeReader } from "./components/ShowtimeReader";
import { SmartReviewRunner } from "./components/SmartReviewRunner";
import { SoloGameRunner } from "./components/SoloGameRunner";
import { SoloHubModal } from "./components/SoloHubModal";
import { SoundVideoModal } from "./components/SoundVideoModal";
import { StickerCastle } from "./components/StickerCastle";
import { WorldMap } from "./components/WorldMap";
import { ParentLab } from "./pages/ParentLab";
import type {
  LessonCompleteResponse,
  LessonStartResponse,
  MapNode,
  MapResponse,
  Profile,
  SoloGameType,
  VideoItem,
} from "./types";
import { installWakeLock } from "./utils/wakeLock";
import { pwaUpdater } from "./utils/pwaUpdate";

type ActiveView =
  | { kind: "map" }
  | { kind: "lesson"; lesson: LessonStartResponse }
  | { kind: "showtime"; lesson: LessonStartResponse }
  | { kind: "present"; completion: LessonCompleteResponse }
  | { kind: "castle" }
  | { kind: "srs" }
  | { kind: "solo_game"; gameType: SoloGameType }
  | { kind: "placement" }
  | { kind: "lab" };

const PROFILE_STORAGE_KEY = "readquest_active_child";

export const App: React.FC = () => {
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [activeChildId, setActiveChildId] = useState<string>(() => {
    try {
      return window.localStorage?.getItem(PROFILE_STORAGE_KEY) || "";
    } catch {
      return "";
    }
  });
  const [mapData, setMapData] = useState<MapResponse | null>(null);
  const [view, setView] = useState<ActiveView>({ kind: "map" });
  const [bookshelfOpen, setBookshelfOpen] = useState(false);
  const [soloHubOpen, setSoloHubOpen] = useState(false);
  const [soloLocked, setSoloLocked] = useState(false);
  const [theaterVideo, setTheaterVideo] = useState<VideoItem | null>(null);
  const [authState, setAuthState] = useState<AuthState>(() => getAuthState());
  const [authEvent, setAuthEvent] = useState<AuthBounceEvent | null>(null);
  const [loading, setLoading] = useState(true);
  const [updateAvailable, setUpdateAvailable] = useState<boolean>(() =>
    pwaUpdater.isUpdateAvailable()
  );

  useEffect(() => {
    const unsubscribeAuthState = subscribeAuthState((next) => {
      setAuthState(next);
      if (next.status === "signed_in") {
        setAuthEvent((prev) => (prev?.kind === "offline" ? prev : null));
      } else if (next.status === "signed_out" || next.status === "unauthorized") {
        setProfiles([]);
        setMapData(null);
        setLoading(true);
        setView({ kind: "map" });
        setBookshelfOpen(false);
        setSoloHubOpen(false);
        setTheaterVideo(null);
      }
    });
    const unsubscribeAuth = subscribeAuthBounce((evt) => {
      setAuthEvent(evt);
    });
    pwaUpdater.setBeforeReloadHook(() => recorder.waitForPendingUpload());
    const unsubscribePwa = pwaUpdater.subscribe(setUpdateAvailable);
    const releaseWakeLock = installWakeLock();
    return () => {
      unsubscribeAuthState();
      unsubscribeAuth();
      unsubscribePwa();
      pwaUpdater.setBeforeReloadHook(null);
      releaseWakeLock();
    };
  }, []);

  const authReady = !authState.enabled || authState.status === "signed_in";

  const safeToReload =
    authReady &&
    !loading &&
    Boolean(mapData) &&
    view.kind === "map" &&
    !bookshelfOpen &&
    !soloHubOpen &&
    !theaterVideo &&
    !authEvent;

  useEffect(() => {
    pwaUpdater.setSafeToReload(safeToReload);
  }, [safeToReload]);

  const refreshAll = useCallback(
    async (targetChildId = activeChildId) => {
      try {
        const profList = await getProfiles();
        setProfiles(profList);
        if (profList.length === 0) {
          setMapData(null);
          return;
        }
        const resolvedId =
          targetChildId && profList.some((p) => p.id === targetChildId)
            ? targetChildId
            : profList[0].id;
        if (resolvedId !== activeChildId) {
          setActiveChildId(resolvedId);
          try {
            window.localStorage?.setItem(PROFILE_STORAGE_KEY, resolvedId);
          } catch {
            // ignore storage errors
          }
        }
        const map = await getMap(resolvedId);
        setMapData(map);
      } finally {
        setLoading(false);
      }
    },
    [activeChildId]
  );

  useEffect(() => {
    if (!authReady) return;
    setLoading(true);
    void refreshAll(activeChildId);
  }, [activeChildId, authReady, refreshAll]);

  const handleSelectProfile = (childId: string) => {
    setActiveChildId(childId);
    try {
      window.localStorage?.setItem(PROFILE_STORAGE_KEY, childId);
    } catch {
      // ignore storage errors
    }
    setView((prev) => (prev.kind === "lab" ? prev : { kind: "map" }));
  };

  const handleStartNode = async (node: MapNode) => {
    player.stop();
    const lesson = await startLesson(activeChildId, node.node_id, { resume: true });
    if (lesson.node_type === "showtime" && lesson.book) {
      setView({ kind: "showtime", lesson });
    } else {
      setView({ kind: "lesson", lesson });
    }
  };

  const handleExitToMap = () => {
    player.stop();
    setView({ kind: "map" });
    void refreshAll(activeChildId);
  };

  const handleSignIn = () => {
    void signInWithGoogle();
  };

  const handleSignOut = () => {
    player.stop();
    setAuthEvent(null);
    void signOutUser();
  };

  if (authState.enabled && authState.status === "loading") {
    return (
      <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center overflow-hidden bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-6 text-center">
        <div className="mb-4 h-20 w-20 animate-bounce rounded-full border-4 border-white bg-gradient-to-br from-pink-400 to-amber-400 shadow-xl" />
        <p className="text-2xl font-bold text-[#2a2138]">Loading ReadQuest...</p>
      </div>
    );
  }

  if (
    authState.enabled &&
    (authState.status === "signed_out" || authState.status === "unauthorized")
  ) {
    return (
      <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center overflow-hidden bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-6 text-center">
        <AuthOverlay
          authState={authState}
          event={null}
          onSignIn={handleSignIn}
          onSignOut={handleSignOut}
        />
      </div>
    );
  }

  if (loading || !mapData) {
    return (
      <>
        <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center overflow-hidden bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-6 text-center">
          <div className="mb-4 h-20 w-20 animate-bounce rounded-full border-4 border-white bg-gradient-to-br from-pink-400 to-amber-400 shadow-xl" />
          <p className="text-2xl font-bold text-[#2a2138]">Loading ReadQuest...</p>
        </div>
        {updateAvailable && view.kind === "lab" && (
        <button
          type="button"
          data-testid="pwa-update-banner"
          onClick={() => void pwaUpdater.applyUpdateNow(true)}
          className="tactile-btn fixed bottom-4 right-4 z-40 flex items-center gap-2 rounded-full border-2 border-white bg-indigo-600 px-4 py-2.5 text-sm font-bold text-white shadow-xl hover:bg-indigo-700"
        >
          <span>Update ready — Reload</span>
        </button>
      )}

      <AuthOverlay
        authState={authState}
        event={authEvent}
        onSignIn={handleSignIn}
        onSignOut={handleSignOut}
        onDismissOffline={() => setAuthEvent(null)}
      />
      </>
    );
  }

  return (
    <div className="relative h-full w-full overflow-hidden">
      {view.kind === "map" && (
        <WorldMap
          mapData={mapData}
          activeChildId={activeChildId}
          soloLocked={soloLocked}
          onToggleSoloLock={setSoloLocked}
          onStartNode={(node) => void handleStartNode(node)}
          onOpenVideo={(vid) => setTheaterVideo(vid)}
          onOpenSoloHub={() => {
            player.stop();
            setSoloHubOpen(true);
          }}
          onOpenStickerCastle={() => setView({ kind: "castle" })}
          onOpenBookshelf={() => setBookshelfOpen(true)}
          onOpenSmartReview={() => {
            player.stop();
            setView({ kind: "srs" });
          }}
          onOpenParentLab={() => setView({ kind: "lab" })}
          onOpenPlacement={() => {
            player.stop();
            setView({ kind: "placement" });
          }}
          onRefreshMap={() => void refreshAll(activeChildId)}
          musicActive={!bookshelfOpen && !theaterVideo && !soloHubOpen}
        />
      )}

      {view.kind === "lesson" && (
        <LessonRunner
          childId={activeChildId}
          lesson={view.lesson}
          profile={mapData.profile}
          onExitMap={handleExitToMap}
          onLessonCompleted={() => void refreshAll(activeChildId)}
          onOpenStickerCastle={() => {
            void refreshAll(activeChildId);
            setView({ kind: "castle" });
          }}
        />
      )}

      {view.kind === "showtime" && view.lesson.book && (
        <ShowtimeReader
          childId={activeChildId}
          sessionId={view.lesson.session_id}
          nodeId={view.lesson.node_id}
          book={view.lesson.book}
          scaffoldLevel={view.lesson.scaffold_level}
          profile={mapData.profile}
          initialPageIndex={view.lesson.resume_index ?? 0}
          readyToClaimReward={Boolean(view.lesson.ready_to_claim_reward)}
          onExitMap={handleExitToMap}
          onCompleted={(completion) => {
            void refreshAll(activeChildId);
            setView({ kind: "present", completion });
          }}
        />
      )}

      {view.kind === "present" && (
        <PresentUnwrap
          completion={view.completion}
          profile={mapData.profile}
          onDoneToMap={handleExitToMap}
          onOpenStickerCastle={() => setView({ kind: "castle" })}
        />
      )}

      {view.kind === "castle" && (
        <StickerCastle
          childId={activeChildId}
          stickers={mapData.stickers}
          onClose={handleExitToMap}
          onUpdated={() => void refreshAll(activeChildId)}
        />
      )}

      {view.kind === "srs" && (
        <SmartReviewRunner
          childId={activeChildId}
          profile={mapData.profile}
          onExitMap={handleExitToMap}
          onRoundCompleted={() => void refreshAll(activeChildId)}
        />
      )}

      {view.kind === "solo_game" && (
        <SoloGameRunner
          childId={activeChildId}
          gameType={view.gameType}
          profile={{
            ...mapData.profile,
            solo_stars: mapData.solo_stars ?? mapData.profile.solo_stars,
          }}
          onExitToHub={() => {
            player.stop();
            setView({ kind: "map" });
            setSoloHubOpen(true);
            void refreshAll(activeChildId);
          }}
          onExitToMap={handleExitToMap}
          onSessionCompleted={() => void refreshAll(activeChildId)}
        />
      )}

      {view.kind === "placement" && (
        <PlacementTestRunner
          childId={activeChildId}
          profile={mapData.profile}
          onExitMap={handleExitToMap}
          onPlacementApplied={() => {
            setView({ kind: "map" });
            void refreshAll(activeChildId);
          }}
        />
      )}

      {view.kind === "lab" && (
        <ParentLab
          childId={activeChildId}
          profiles={profiles}
          nodes={mapData.nodes}
          authEmail={authState.email}
          onSignOut={authState.enabled ? handleSignOut : undefined}
          onSelectProfile={handleSelectProfile}
          onStartPlacement={() => {
            player.stop();
            setView({ kind: "placement" });
          }}
          onProfileCreated={(created, startPlacementNow) => {
            setActiveChildId(created.id);
            try {
              window.localStorage?.setItem(PROFILE_STORAGE_KEY, created.id);
            } catch {
              // ignore storage errors
            }
            setView(startPlacementNow ? { kind: "placement" } : { kind: "map" });
            void refreshAll(created.id);
          }}
          onBackToMap={handleExitToMap}
          onDataMutated={() => void refreshAll(activeChildId)}
        />
      )}

      {soloHubOpen && view.kind === "map" && (
        <SoloHubModal
          childId={activeChildId}
          profile={mapData.profile}
          initialSoloStars={mapData.solo_stars ?? mapData.profile.solo_stars ?? 0}
          onStartGame={(gameType) => {
            setSoloHubOpen(false);
            setView({ kind: "solo_game", gameType });
          }}
          onOpenBookshelf={() => {
            setSoloHubOpen(false);
            setBookshelfOpen(true);
          }}
          onClose={() => setSoloHubOpen(false)}
        />
      )}

      {bookshelfOpen && (
        <BookshelfModal
          childId={activeChildId}
          initialBooks={mapData.books}
          onClose={() => setBookshelfOpen(false)}
        />
      )}

      {theaterVideo && (
        <SoundVideoModal
          videoUrl={theaterVideo.video_url}
          title={theaterVideo.title}
          doneLabel="Back to Map"
          onDone={() => setTheaterVideo(null)}
          onClose={() => setTheaterVideo(null)}
        />
      )}

      {updateAvailable && view.kind === "lab" && (
        <button
          type="button"
          data-testid="pwa-update-banner"
          onClick={() => void pwaUpdater.applyUpdateNow(true)}
          className="tactile-btn fixed bottom-4 right-4 z-40 flex items-center gap-2 rounded-full border-2 border-white bg-indigo-600 px-4 py-2.5 text-sm font-bold text-white shadow-xl hover:bg-indigo-700"
        >
          <span>Update ready — Reload</span>
        </button>
      )}

      <AuthOverlay
        authState={authState}
        event={authEvent}
        onSignIn={handleSignIn}
        onSignOut={handleSignOut}
        onDismissOffline={() => setAuthEvent(null)}
      />
    </div>
  );
};

export default App;
