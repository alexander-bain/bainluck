"use client";

import { useEffect, useState } from "react";
import ErrorBoundary from "@/components/ErrorBoundary";
import Link from "next/link";
import useSWR from "swr";
import { useAuthContext } from "@/components/AuthProvider";
import { useRouter } from "next/navigation";
import {
  accessLevelMeets,
  hasStoredAccountSession,
  probeAccessSession,
  type AdminAccessLevel,
} from "@/lib/adminAccountSession";
import { adminFetchJSON } from "@/lib/adminFetch";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import {
  fetchEventsByIdsSettled,
  fetchFuturesByIdsSettled,
  fetchUserPreferences,
  removeFavorite,
} from "@/lib/api";
import { PinnedReadFailureNotice } from "@/components/FailedReadNotice";
import { InterestSaveNotice } from "@/components/AccountSaveNotice";
import { usePinnedEvents, usePinnedFutures, usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { trackFollowTeam } from "@/lib/analytics/followPin";
import { useCategoryInterests, getInterestLabel, isChosenLevel } from "@/hooks/useCategoryInterests";
import { getTeamRowSportLabel } from "@/lib/sportCategories";
import {
  resolvePrincipal,
  resolveScope,
  scopeOwner,
  principalKey,
  bindToPrincipal,
  dataForPrincipal,
} from "@/lib/clientPrincipal";
// Imported from its own module, not the barrel: `/preferences` is the only page
// that renders it, and the barrel is on every route's blocking entry path
// (LAT-P204 / #2673, see components/Analytics/index.ts).
import { TelemetryPreferences } from "@/components/Analytics/TelemetryPreferences";
import EventCard from "@/components/EventCard";
import { hostCuesForEvents } from "@/lib/sameFixtureHostCue";
import FuturesCard from "@/components/FuturesCard";
import SignInToPersonalizeInvite from "@/components/discover/SignInToPersonalizeInvite";
import { Button } from "@/components/ui/button";
import type { UserFavoriteItem } from "@/lib/types";

// Sports vs non-sports separated (#14726) while keeping all 24 categories.
const SPORT_CATEGORIES_LIST: { key: string; label: string; emoji: string }[] = [
  { key: "nfl", label: "NFL", emoji: "🏈" },
  { key: "college_football", label: "College Football", emoji: "🏈" },
  { key: "nba", label: "NBA", emoji: "🏀" },
  { key: "college_basketball", label: "College Basketball", emoji: "🏀" },
  { key: "baseball", label: "Baseball", emoji: "⚾" },
  { key: "hockey", label: "Hockey", emoji: "🏒" },
  { key: "soccer", label: "Soccer", emoji: "⚽" },
  { key: "golf", label: "Golf", emoji: "⛳" },
  { key: "tennis", label: "Tennis", emoji: "🎾" },
  { key: "mma", label: "MMA", emoji: "🥊" },
  { key: "boxing", label: "Boxing", emoji: "🥊" },
  { key: "motorsports", label: "Motorsports", emoji: "🏎️" },
  { key: "cricket", label: "Cricket", emoji: "🏏" },
  { key: "rugby", label: "Rugby", emoji: "🏉" },
  { key: "esports", label: "Esports", emoji: "🎮" },
  { key: "lacrosse", label: "Lacrosse", emoji: "🥍" },
];

const OTHER_CATEGORIES_LIST: { key: string; label: string; emoji: string }[] = [
  { key: "politics", label: "Politics", emoji: "🏛️" },
  { key: "entertainment", label: "Entertainment", emoji: "🎬" },
  { key: "economics", label: "Economics", emoji: "📈" },
  { key: "tech", label: "Tech", emoji: "💻" },
  { key: "weather", label: "Weather", emoji: "🌤️" },
  { key: "geopolitics", label: "Geopolitics", emoji: "🌍" },
  { key: "culture", label: "Culture", emoji: "🎭" },
  { key: "chess", label: "Chess", emoji: "♟️" },
];

const ALL_CATEGORIES = [...SPORT_CATEGORIES_LIST, ...OTHER_CATEGORIES_LIST];

const LEVEL_OPTIONS = [
  { label: "More", value: 1.0 },
  { label: "Normal", value: 0.3 },
  { label: "Less", value: 0.1 },
  { label: "Hide", value: -1.0 },
];

type TeamRelation = UserFavoriteItem["relation_type"];

/**
 * The saved lists drawn as the one "Your Teams" list (#15323), in the app's
 * order: `mergedTeamRelationTypes` in PreferencesViewModel.swift. Rivals are not
 * teams a reader likes, so they stay a list of their own.
 */
const TEAMS_LIST: TeamRelation[] = ["follow", "local", "alma_mater"];

/** Each team once, with every one of `lists` it is on: removing a chip has to clear them all. */
function oneChipPerTeam(favorites: UserFavoriteItem[], lists: TeamRelation[]) {
  const chips = new Map<number, { team: UserFavoriteItem; relationTypes: TeamRelation[] }>();
  for (const list of lists) {
    for (const team of favorites) {
      if (team.relation_type !== list) continue;
      const chip = chips.get(team.team_id);
      if (!chip) chips.set(team.team_id, { team, relationTypes: [list] });
      else if (!chip.relationTypes.includes(list)) chip.relationTypes.push(list);
    }
  }
  return Array.from(chips.values());
}

export default function PreferencesPage() {
  usePageTracking({ pageType: 'preferences', pageTitle: 'Preferences' });
  useScrollDepth({ pageType: 'preferences' });
  useEngagementTime({ pageType: 'preferences' });

  const { user, isAuthenticated, isLoading: authLoading, signInWithGoogle, signInWithApple, signOut } = useAuthContext();
  const router = useRouter();
  const {
    interests,
    setInterest,
    loadError: interestsLoadError,
    retryLoad: retryInterests,
  } = useCategoryInterests();
  const [showFineTune, setShowFineTune] = useState(false);
  const [showSignInModal, setShowSignInModal] = useState(false);
  const [accessLevel, setAccessLevel] = useState<AdminAccessLevel | null>(null);

  useEffect(() => {
    if (!isAuthenticated) {
      setAccessLevel(null);
      return;
    }
    let cancelled = false;
    void (async () => {
      const session = await probeAccessSession({
        hasStoredSession: () =>
          Boolean(user?.uid) ||
          hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY),
        getToken: async () =>
          (await import("@/lib/firebase")).getIdTokenAfterAuthReady(),
        whoami: (token) => adminFetchJSON("/api/admin/access-levels/me", token),
      });
      if (!cancelled) {
        setAccessLevel(session?.accessLevel ?? null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, user?.uid]);

  // Pinned events
  const { pinnedIds, isPinned, togglePin, isMaxReached } = usePinnedEvents();
  const {
    pinnedIds: pinnedFuturesIds,
    isPinned: isFuturesPinned,
    togglePin: toggleFuturesPin,
    isMaxReached: isFuturesMaxReached,
  } = usePinnedFutures();

  // The stable resolved principal for this viewer (UX-P017 / #1496). Null while
  // auth is restoring, when signed out, and during the supersession window where
  // a user object exists without a usable uid — the account's own record (Your
  // Teams) is suppressed until it resolves.
  //
  // The defect this closes: these keys used to be constants ("user-preferences")
  // or id-only tuples. An authenticated A→B switch keeps `isAuthenticated` true,
  // so the key never changed and B read A's teams for the whole revalidation
  // window. Same-principal renders reuse a byte-identical key, so SWR dedup is
  // untouched.
  const principal = resolvePrincipal({
    isLoading: authLoading,
    isAuthenticated,
    uid: user?.uid,
  });

  // Pins work signed out, so their cards are keyed on the pin hooks' own
  // three-state scope, not the principal (#5593): the device bucket is the
  // signed-out reader's real state, and keying it on the principal left the
  // PINNED heading over a fetch that never dispatched. The owner is in the key
  // and the binding, so the device bucket and each account never share a body,
  // even when they pin the same id; `pending` still fetches nothing.
  const pinOwner = scopeOwner(
    resolveScope({ isLoading: authLoading, isAuthenticated, uid: user?.uid }),
  );
  const {
    data: pinnedEventsRecord,
    error: pinnedEventsError,
    mutate: mutatePinnedEvents,
  } = useSWR(
    pinnedIds.length > 0 ? principalKey("prefs", pinOwner, "pinned-events", pinnedIds) : null,
    async () => bindToPrincipal(pinOwner!, await fetchEventsByIdsSettled(pinnedIds)),
  );
  const pinnedEventsBatch = dataForPrincipal(pinnedEventsRecord, pinOwner);
  const pinnedEvents = pinnedEventsBatch?.items;
  const failedPinnedEventIds =
    pinnedEventsBatch?.failedIds ?? (pinnedEventsError ? pinnedIds : []);

  const {
    data: pinnedFuturesRecord,
    error: pinnedFuturesError,
    mutate: mutatePinnedFutures,
  } = useSWR(
    pinnedFuturesIds.length > 0
      ? principalKey("prefs", pinOwner, "pinned-futures", pinnedFuturesIds)
      : null,
    async () => bindToPrincipal(pinOwner!, await fetchFuturesByIdsSettled(pinnedFuturesIds)),
  );
  const pinnedFuturesBatch = dataForPrincipal(pinnedFuturesRecord, pinOwner);
  const pinnedFutures = pinnedFuturesBatch?.items;
  const failedPinnedFuturesIds =
    pinnedFuturesBatch?.failedIds ?? (pinnedFuturesError ? pinnedFuturesIds : []);

  // #7529 — two cards of one fixture pair at one minute (a split-squad
  // home-and-home) are told apart by who is hosting. Empty map otherwise.
  const pinnedHostCues = hostCuesForEvents(pinnedEvents ?? []);

  // Auth'd user preferences
  const {
    data: prefsRecord,
    mutate: mutatePrefs,
  } = useSWR(
    principalKey("prefs", principal, "user-preferences"),
    async () => bindToPrincipal(principal!, await fetchUserPreferences()),
  );
  // Second, independent guard behind the key: a fetch dispatched under account A
  // that resolves after the switch to B renders nothing rather than A's teams.
  const prefs = dataForPrincipal(prefsRecord, principal);

  const handleRefresh = () => mutatePrefs();

  const teamChips = oneChipPerTeam(prefs?.favorites ?? [], TEAMS_LIST);
  const rivalChips = oneChipPerTeam(prefs?.favorites ?? [], ["rival"]);

  const renderCategoryRows = (
    categories: { key: string; label: string; emoji: string }[],
    variant: "mobile" | "desktop",
  ) => (
    <div className="space-y-1 md:grid md:grid-cols-2 md:gap-x-6 md:gap-y-1.5 md:space-y-0">
      {categories.map((cat) => (
        <InterestRow
          key={cat.key}
          category={cat.key}
          label={cat.label}
          emoji={cat.emoji}
          value={interests[cat.key]}
          onUpdate={setInterest}
          variant={variant}
        />
      ))}
    </div>
  );

  return (
    <ErrorBoundary fallback={<div className="p-8 text-center"><h2>Something went wrong</h2><button onClick={() => window.location.reload()} className="mt-2 text-sm text-accent-brand hover:underline">Reload page</button></div>}>
    <div className="max-w-lg lg:max-w-none mx-auto space-y-6" data-testid="preferences-shell">
      <h1 className="text-xl font-bold text-text-primary">Preferences</h1>

      <div
        data-testid="preferences-layout"
        className={`space-y-6 lg:space-y-0 lg:grid lg:grid-cols-12 lg:gap-6 lg:items-start ${
          isAuthenticated ? "lg:grid-rows-[auto_auto_1fr]" : "lg:grid-rows-[auto_1fr]"
        }`}
      >
      {/* ================================================================
          Your Teams (auth'd only)
          ================================================================ */}
      {isAuthenticated && prefs && (
        <section className="bg-surface-card rounded-xl border border-surface-border p-4 lg:col-start-1 lg:col-span-5 lg:row-start-1" data-testid="preferences-teams-section">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-text-secondary uppercase tracking-wide">
              Your Teams
            </h2>
            <Link
              href="/onboarding"
              className="text-xs text-accent-brand hover:text-accent-brand font-medium transition-colors"
            >
              Edit
            </Link>
          </div>

          {[
            // The section's own heading already says "Your Teams", so the one list needs no second one.
            { label: null, chips: teamChips, variant: "follow" as const, type: "teams" },
            { label: "Rivals", chips: rivalChips, variant: "rival" as const, type: "rival" },
          ].map(section => {
            if (section.chips.length === 0) return null;
            const nameCounts = new Map<string, number>();
            for (const { team } of section.chips) {
              nameCounts.set(team.team_name, (nameCounts.get(team.team_name) ?? 0) + 1);
            }
            return (
              <div key={section.type} className="mb-3 last:mb-0" data-testid={`teams-group-${section.type}`}>
                {section.label && <p className="text-xs text-text-secondary font-medium mb-1.5">{section.label}</p>}
                <div className="flex flex-wrap gap-1.5">
                  {section.chips.map(({ team, relationTypes }) => (
                    <TeamChip
                      key={team.team_id}
                      team={team}
                      relationTypes={relationTypes}
                      sportLabel={(nameCounts.get(team.team_name) ?? 0) > 1 ? getTeamRowSportLabel(team.sport_key) : null}
                      variant={section.variant}
                      onRemove={handleRefresh}
                    />
                  ))}
                </div>
              </div>
            );
          })}

          {teamChips.length === 0 && rivalChips.length === 0 && (
            <div className="text-center py-3">
              <p className="text-xs text-text-secondary mb-2">No teams yet</p>
              <Link
                href="/onboarding"
                className="text-xs text-accent-brand font-medium"
              >
                Set up your teams
              </Link>
            </div>
          )}
        </section>
      )}

      {/* ================================================================
          Your Interests (#14346: More · Normal · Less · Hide; #14726 desktop 4 buttons & split)
          ================================================================ */}
      <section
        className={`bg-surface-card rounded-xl border border-surface-border p-4 lg:col-start-6 lg:col-span-7 lg:row-start-1 ${
          isAuthenticated ? "lg:row-span-3" : ""
        }`}
        data-testid="preferences-interests-section"
      >
        <div className="flex flex-wrap items-center justify-between gap-x-3 mb-1">
          <h2 className="text-sm font-semibold text-text-secondary uppercase tracking-wide">
            Your Interests
          </h2>
          <InterestSaveNotice />
        </div>

        {isAuthenticated && user ? (
          <>
            <p className="text-xs text-text-secondary mb-3">
              How much of each you see on Discover.
            </p>

            {interestsLoadError ? (
              <div className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs text-text-secondary">
                <span>Couldn&apos;t load your saved interests.</span>
                <button
                  type="button"
                  onClick={() => retryInterests?.()}
                  className="font-medium text-accent-brand hover:underline"
                >
                  Try again
                </button>
              </div>
            ) : (
              <>
                <div className="md:hidden">
                  {!showFineTune && (
                    <div className="space-y-1 mb-2">
                      {ALL_CATEGORIES.some((cat) => interests[cat.key] !== undefined) ? (
                        ALL_CATEGORIES.filter((cat) => interests[cat.key] !== undefined).map((cat) => (
                          <InterestRow
                            key={cat.key}
                            category={cat.key}
                            label={cat.label}
                            emoji={cat.emoji}
                            value={interests[cat.key]}
                            onUpdate={setInterest}
                            variant="mobile"
                          />
                        ))
                      ) : (
                        <p className="text-xs text-text-secondary py-1">
                          Every sport is set to Normal right now.
                        </p>
                      )}
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={() => setShowFineTune((prev) => !prev)}
                    aria-expanded={showFineTune}
                    className="w-full flex items-center justify-between text-xs font-medium text-accent-brand hover:underline py-1.5 border-t border-surface-border/60"
                  >
                    <span>Fine-tune each sport</span>
                    <span>{showFineTune ? "Close" : `All ${ALL_CATEGORIES.length} ›`}</span>
                  </button>

                  {showFineTune && (
                    <div className="space-y-3 mt-2 pt-2 border-t border-surface-border/40">
                      <div data-testid="interests-group-sports-mobile">
                        {renderCategoryRows(SPORT_CATEGORIES_LIST, "mobile")}
                      </div>
                      <div className="pt-2 border-t border-surface-border/60" data-testid="interests-group-other-mobile">
                        {renderCategoryRows(OTHER_CATEGORIES_LIST, "mobile")}
                      </div>
                    </div>
                  )}
                </div>

                <div className="hidden md:block space-y-3" data-testid="interests-desktop-groups">
                  <div data-testid="interests-group-sports">
                    <p className="text-xs font-semibold text-text-secondary uppercase tracking-wide mb-2">Sports</p>
                    {renderCategoryRows(SPORT_CATEGORIES_LIST, "desktop")}
                  </div>
                  <div className="pt-3 border-t border-surface-border" data-testid="interests-group-other">
                    {renderCategoryRows(OTHER_CATEGORIES_LIST, "desktop")}
                  </div>
                </div>
              </>
            )}
          </>
        ) : authLoading ? (
          <div
            aria-hidden="true"
            data-testid="interests-auth-skeleton"
            className="py-2 animate-pulse"
          >
            <p className="text-xs text-transparent select-none">&nbsp;</p>
          </div>
        ) : (
          <div data-testid="interests-signed-out-prompt">
            <p className="text-sm text-text-primary mb-3">
              Sign in to choose More, Less, or Hide for each sport, and to keep your teams and pins on every device.
            </p>
            <Button
              type="button"
              size="sm"
              onClick={() => setShowSignInModal(true)}
            >
              Sign in
            </Button>
          </div>
        )}
      </section>

      {/* ================================================================
          Pinned Items
          ================================================================ */}
      {(pinnedIds.length > 0 || pinnedFuturesIds.length > 0) && (
        <section
          className={`bg-surface-card rounded-xl border border-surface-border p-4 lg:col-start-6 lg:col-span-7 ${
            isAuthenticated ? "lg:row-start-4" : "lg:row-start-2"
          }`}
          data-testid="preferences-pinned-section"
        >
          <h2 className="text-sm font-semibold text-text-secondary uppercase tracking-wide mb-3">
            Pinned
          </h2>
          <div className="grid gap-3" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 280px), 1fr))" }}>
            {(pinnedEvents ?? []).map((event, idx) => (
              <EventCard
                key={`pinned-${event.id}`}
                event={event}
                showSport
                sourceSection="pinned"
                positionIndex={idx}
                isPinned
                onPinToggle={togglePin}
                pinDisabled={isMaxReached}
                hostCue={pinnedHostCues.get(event.id) ?? null}
              />
            ))}
            {(pinnedFutures ?? []).map((market) => (
              <FuturesCard
                key={`pinned-f-${market.id}`}
                market={market}
                showSport
                isPinned
                onPinToggle={toggleFuturesPin}
                pinDisabled={isFuturesMaxReached}
              />
            ))}
            <PinnedReadFailureNotice
              failedCount={failedPinnedEventIds.length + failedPinnedFuturesIds.length}
              onRetry={() => {
                if (failedPinnedEventIds.length > 0) void mutatePinnedEvents();
                if (failedPinnedFuturesIds.length > 0) void mutatePinnedFutures();
              }}
            />
          </div>
        </section>
      )}

      {/* ================================================================
          Account (auth'd only; signed-out visitors use YOUR INTERESTS above)
          ================================================================ */}
      {isAuthenticated && user && (
        <section
          className="bg-surface-card rounded-xl border border-surface-border p-4 lg:col-start-1 lg:col-span-5 lg:row-start-2"
          data-testid="preferences-account-section"
        >
          <h2 className="text-sm font-semibold text-text-secondary uppercase tracking-wide mb-3">
            Account
          </h2>
          <div className="flex items-center gap-3 mb-4">
            {user.photoURL ? (
              <img
                src={user.photoURL}
                alt=""
                className="w-10 h-10 rounded-full border border-surface-border"
                referrerPolicy="no-referrer"
              />
            ) : (
              <div className="w-10 h-10 rounded-full bg-text-primary text-surface-deep flex items-center justify-center text-sm font-medium">
                {user.displayName?.charAt(0)?.toUpperCase() || "?"}
              </div>
            )}
            <div>
              <p className="text-sm font-medium text-text-primary">{user.displayName || "User"}</p>
              <p className="text-xs text-text-secondary">{user.email}</p>
            </div>
          </div>

          {(accessLevelMeets(accessLevel, "labeler") ||
            accessLevelMeets(accessLevel, "admin")) && (
            <div className="flex gap-2 mb-2" data-testid="preferences-role-shortcuts">
              {accessLevelMeets(accessLevel, "labeler") && (
                <Link
                  href="/grade"
                  data-testid="preferences-grade-link"
                  className="flex-1 text-center py-2 text-xs font-semibold text-kit-accent bg-accent-brand/10 border border-surface-border rounded-lg hover:bg-surface-elevated transition-colors"
                >
                  Grade cards
                </Link>
              )}
              {accessLevelMeets(accessLevel, "admin") && (
                <Link
                  href="/admin"
                  data-testid="preferences-admin-link"
                  className="flex-1 text-center py-2 text-xs font-semibold text-text-primary border border-surface-border rounded-lg hover:bg-surface-elevated transition-colors"
                >
                  Admin
                </Link>
              )}
            </div>
          )}

          <div className="flex gap-2">
            <Link
              href="/onboarding"
              className="flex-1 text-center py-2 text-xs font-medium text-text-secondary border border-surface-border rounded-lg hover:bg-surface-elevated transition-colors"
            >
              Redo onboarding
            </Link>
            <button
              onClick={async () => {
                await signOut();
                router.push("/");
              }}
              className="flex-1 py-2 text-xs font-medium text-text-secondary border border-surface-border rounded-lg hover:bg-surface-elevated transition-colors"
            >
              Sign out
            </button>
          </div>
        </section>
      )}

      {/* ================================================================
          Privacy & analytics — the reachable telemetry control (L2-220 /
          #1453).
          ================================================================ */}
      <div
        data-testid="preferences-telemetry-section"
        className={`lg:col-start-1 lg:col-span-5 ${
          isAuthenticated ? "lg:row-start-3" : "lg:row-start-1 lg:row-span-2"
        }`}
      >
        <TelemetryPreferences />
      </div>
      </div>

      <SignInToPersonalizeInvite
        open={showSignInModal}
        onClose={() => setShowSignInModal(false)}
        onSignInGoogle={signInWithGoogle}
        onSignInApple={signInWithApple}
      />
    </div>
    </ErrorBoundary>
  );
}

// ---------------------------------------------------------------------------
// Interest row with 4-level selector
// ---------------------------------------------------------------------------

function InterestRow({
  category,
  label,
  emoji,
  value,
  onUpdate,
  variant,
}: {
  category: string;
  label: string;
  emoji: string;
  /** `undefined` = never chosen. See `getInterestLabel` (#2586). */
  value: number | undefined;
  onUpdate: (category: string, value: number) => void;
  variant: "mobile" | "desktop";
}) {
  const [isEditing, setIsEditing] = useState(false);

  const currentLabel = getInterestLabel(value);
  const renderButtons = (collapseOnSelect: boolean) => (
    <div className="flex gap-1">
      {LEVEL_OPTIONS.map((opt) => (
        <button
          key={opt.value}
          type="button"
          onClick={() => {
            onUpdate(category, opt.value);
            if (collapseOnSelect) setIsEditing(false);
          }}
          className={`px-2 py-0.5 rounded text-[11px] font-medium transition-colors whitespace-nowrap ${
            isChosenLevel(value, opt.value)
              ? "bg-text-primary text-surface-deep"
              : "bg-surface-elevated text-text-secondary hover:bg-surface-border"
          }`}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );

  return (
    <div className="flex items-center justify-between gap-2 text-xs py-1" data-testid={`interest-row-${category}`}>
      <span className="flex items-center gap-1.5 text-text-primary font-medium">
        <span>{emoji}</span>
        {label}
      </span>
      {variant === "desktop" ? (
        <div className="hidden md:flex shrink-0" data-testid={`interest-desktop-choices-${category}`}>
          {renderButtons(false)}
        </div>
      ) : (
        <div className="md:hidden">
          {isEditing ? (
            renderButtons(true)
          ) : (
            <button
              type="button"
              onClick={() => setIsEditing(true)}
              className="text-text-secondary hover:text-text-primary transition-colors"
            >
              {currentLabel} ›
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Team chip with remove button
// ---------------------------------------------------------------------------

function TeamChip({
  team,
  relationTypes,
  sportLabel,
  variant,
  onRemove,
}: {
  team: UserFavoriteItem;
  relationTypes: TeamRelation[];
  sportLabel?: string | null;
  variant: "rival" | "follow";
  onRemove: () => void;
}) {
  const [removing, setRemoving] = useState(false);

  const handleRemove = async () => {
    setRemoving(true);
    // One list that fails does not keep the team on the others, and the refresh
    // after them all shows what is really still saved.
    for (const relationType of relationTypes) {
      try {
        await removeFavorite(team.team_id, relationType);
        trackFollowTeam({
          action: "unfollow",
          sport: team.sport_key,
          relation_type: relationType,
          surface: "preferences",
        });
      } catch (err) {
        console.error("Failed to remove:", err);
      }
    }
    onRemove();
    setRemoving(false);
  };

  const colorClasses =
    variant === "rival"
      ? "bg-red-500/15 text-red-400 border-red-500/30"
      : "bg-accent-brand/15 text-accent-brand border-accent-brand/30";

  return (
    <span
      className={`inline-flex items-center gap-1 ${colorClasses} px-2 py-0.5 rounded-lg text-[11px] font-medium border transition-opacity ${
        removing ? "opacity-50" : ""
      }`}
    >
      {team.logo_url && (
        <img src={team.logo_url} alt="" className="w-3.5 h-3.5 object-contain" />
      )}
      {team.team_name}
      {sportLabel ? ` · ${sportLabel}` : ""}
      <button
        onClick={handleRemove}
        disabled={removing}
        className="ml-0.5 text-current opacity-40 hover:opacity-100 transition-opacity disabled:opacity-20"
        title="Remove"
      >
        ×
      </button>
    </span>
  );
}
