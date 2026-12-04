"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { useRouter } from "next/navigation";
import { useAuthContext } from "@/components/AuthProvider";
import { searchTeamsByLocation, searchTeams, submitOnboarding, fetchUserPreferences } from "@/lib/api";
import { SPORT_CATEGORIES, getLeagueDisplay, getEmojiForLeague } from "@/lib/sportCategories";
import type { TeamSearchResult, OnboardingSubmission, UserFavoriteItem } from "@/lib/types";
import { usePageTracking, useScrollDepth, useEngagementTime, useAnalytics } from "@/hooks";
import { trackFollowTeam } from "@/lib/analytics/followPin";

const STEP_NAMES = ['location', 'follow', 'alma_maters', 'interests', 'rivals'] as const;

// =============================================================================
// Types
// =============================================================================

interface SelectedTeam {
  id: number;
  name: string;
  sport_key: string | null;
  logo_url: string | null;
  selected: boolean; // For toggle-able chips (location teams)
}

type SportLevel = 1.0 | 0.3 | 0.1 | 0;

const SPORT_LEVELS: { label: string; value: SportLevel; description: string }[] = [
  { label: "Love it", value: 1.0, description: "Always show" },
  { label: "Big moments", value: 0.3, description: "Big moments only" },
  { label: "If wild", value: 0.1, description: "Only if exciting" },
  { label: "Nah", value: 0, description: "Not for me" },
];

// Non-sports categories from prediction markets (Polymarket, Kalshi)
const BEYOND_SPORTS_KEYS = new Set([
  "politics", "entertainment", "economics", "tech", "weather",
  "geopolitics", "culture",
]);

// Parent keys that are split into pro/college sub-categories
const SPLIT_PARENT_KEYS = new Set(["football", "basketball", "golf"]);

// Sports to show in the grid — tier 1 + tier 2 from sportCategories.ts,
// excluding non-sports categories (those go in Beyond Sports section below)
// and parent keys that have been split (football, basketball).
const ONBOARDING_SPORTS = SPORT_CATEGORIES.filter(
  (s) => (s.tier === 1 || s.tier === 2) && !BEYOND_SPORTS_KEYS.has(s.key) && !SPLIT_PARENT_KEYS.has(s.key)
);
const ONBOARDING_BEYOND_SPORTS = SPORT_CATEGORIES.filter(
  (s) => BEYOND_SPORTS_KEYS.has(s.key)
);

/**
 * Format sport_key into a short readable league label.
 * e.g., "basketball_nba" → "NBA", "lacrosse_ncaa" → "NCAA Lacrosse"
 */
function sportLabel(sportKey: string | null): string | null {
  if (!sportKey) return null;
  return getLeagueDisplay(sportKey);
}

// Default affinities — Big US sports default to "Love it"
const DEFAULT_AFFINITIES: Record<string, SportLevel> = {};
for (const sport of ONBOARDING_SPORTS) {
  if (["nfl", "nba", "baseball"].includes(sport.key)) {
    DEFAULT_AFFINITIES[sport.key] = 1.0;
  } else if (["college_football", "college_basketball"].includes(sport.key)) {
    DEFAULT_AFFINITIES[sport.key] = 1.0;
  } else {
    DEFAULT_AFFINITIES[sport.key] = 0;
  }
}
for (const cat of ONBOARDING_BEYOND_SPORTS) {
  DEFAULT_AFFINITIES[cat.key] = 0;
}

// =============================================================================
// Main Component
// =============================================================================

export default function OnboardingPage() {
  const auth = useAuthContext();
  const { isAuthenticated, isLoading } = auth;
  const router = useRouter();
  const { track } = useAnalytics();

  // Analytics hooks must be called before conditional returns
  usePageTracking({ pageType: 'onboarding', pageTitle: 'Get Started' });
  useScrollDepth({ pageType: 'onboarding' });
  useEngagementTime({ pageType: 'onboarding' });

  // Track onboarding start and skip
  const onboardingCompleted = useRef(false);
  useEffect(() => {
    track('onboarding_start', { entry_point: 'onboarding_page' });
    return () => {
      if (!onboardingCompleted.current) {
        track('onboarding_skip', {
          last_step_completed: step,
          last_step_name: STEP_NAMES[step - 1] || 'unknown',
        });
      }
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Step state — 5 steps now
  const [step, setStep] = useState(1);
  const TOTAL_STEPS = 5;

  // Step 1: Location
  const [locationQuery, setLocationQuery] = useState("");
  const [locationTeams, setLocationTeams] = useState<SelectedTeam[]>([]);
  const [selectedLocation, setSelectedLocation] = useState<string | null>(null);
  const [locationSearching, setLocationSearching] = useState(false);
  const [locationSearchError, setLocationSearchError] = useState(false);

  // Step 2: Follow (favorite teams, any location)
  const [followQuery, setFollowQuery] = useState("");
  const [followResults, setFollowResults] = useState<TeamSearchResult[]>([]);
  const [followTeams, setFollowTeams] = useState<SelectedTeam[]>([]);
  const [followSearching, setFollowSearching] = useState(false);
  const [followSearchError, setFollowSearchError] = useState(false);

  // Step 3: Alma maters
  const [schoolQuery, setSchoolQuery] = useState("");
  const [schoolResults, setSchoolResults] = useState<TeamSearchResult[]>([]);
  const [almaMaterTeams, setAlmaMaterTeams] = useState<SelectedTeam[]>([]);
  const [schoolSearching, setSchoolSearching] = useState(false);
  const [schoolSearchError, setSchoolSearchError] = useState(false);

  // Step 4: Sport affinities
  const [sportAffinities, setSportAffinities] = useState<Record<string, SportLevel>>(
    { ...DEFAULT_AFFINITIES }
  );

  // Step 5: Rivals
  const [rivalQuery, setRivalQuery] = useState("");
  const [rivalResults, setRivalResults] = useState<TeamSearchResult[]>([]);
  const [rivalTeams, setRivalTeams] = useState<SelectedTeam[]>([]);
  const [rivalSearching, setRivalSearching] = useState(false);
  const [rivalSearchError, setRivalSearchError] = useState(false);

  // Submission state
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Redirect if not authenticated
  useEffect(() => {
    if (!isLoading && !isAuthenticated) {
      router.push("/");
    }
  }, [isLoading, isAuthenticated, router]);

  // Pre-populate from existing preferences when re-visiting onboarding
  const [prePopulated, setPrePopulated] = useState(false);
  const [preferencesLoaded, setPreferencesLoaded] = useState(false);
  useEffect(() => {
    if (!isAuthenticated) {
      setPrePopulated(false);
      setPreferencesLoaded(false);
      return;
    }
    if (prePopulated) return;
    let cancelled = false;
    (async () => {
      try {
        const prefs = await fetchUserPreferences();
        if (cancelled) return;
        const hasStoredState =
          prefs.onboarding_completed ||
          (prefs.favorites?.length ?? 0) > 0 ||
          Boolean(prefs.home_location) ||
          Boolean(
            prefs.sport_affinities &&
              Object.keys(prefs.sport_affinities).length > 0
          );

        if (hasStoredState) {
          // Helper to convert favorites to SelectedTeam[]
          const toSelected = (items: UserFavoriteItem[]): SelectedTeam[] =>
            items.map((f) => ({
              id: f.team_id,
              name: f.team_name,
              sport_key: f.sport_key,
              logo_url: f.logo_url,
              selected: true,
            }));

          // Location
          if (prefs.home_location) {
            setLocationQuery(prefs.home_location);
            setSelectedLocation(prefs.home_location);
          }
          const locals = prefs.favorites.filter(
            (f) => f.relation_type === "local"
          );
          if (locals.length > 0) setLocationTeams(toSelected(locals));

          // Follow
          const follows = prefs.favorites.filter(
            (f) => f.relation_type === "follow"
          );
          if (follows.length > 0) setFollowTeams(toSelected(follows));

          // Alma maters
          const almas = prefs.favorites.filter(
            (f) => f.relation_type === "alma_mater"
          );
          if (almas.length > 0) setAlmaMaterTeams(toSelected(almas));

          // Rivals
          const rivals = prefs.favorites.filter(
            (f) => f.relation_type === "rival"
          );
          if (rivals.length > 0) setRivalTeams(toSelected(rivals));

          // Sport affinities
          if (
            prefs.sport_affinities &&
            Object.keys(prefs.sport_affinities).length > 0
          ) {
            const mapped: Record<string, SportLevel> = {
              ...DEFAULT_AFFINITIES,
            };
            for (const [key, val] of Object.entries(prefs.sport_affinities)) {
              if (key in mapped) {
                // Snap to nearest level
                if (val >= 0.8) mapped[key] = 1.0;
                else if (val >= 0.2) mapped[key] = 0.3;
                else if (val > 0) mapped[key] = 0.1;
                else mapped[key] = 0;
              }
            }
            setSportAffinities(mapped);
          }
        }

        // Only ask the server to replace when preferences loaded cleanly
        // (returning user's whole state loaded, or new user confirmed). A
        // failed fetch falls back to defaults and must stay additive.
        setPreferencesLoaded(true);
        setPrePopulated(true);
      } catch {
        // If fetch fails, proceed with defaults and keep preferencesLoaded=false
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, prePopulated]);

  // =========================================================================
  // Step 1: Location search
  // =========================================================================

  const locationDebounce = useRef<ReturnType<typeof setTimeout>>();

  const runLocationSearch = useCallback(async (value: string) => {
    setLocationSearchError(false);
    setLocationSearching(true);
    try {
      const results = await searchTeamsByLocation(value);
      // Group by location and show as toggleable chips
      const teams: SelectedTeam[] = results.map((t) => ({
        id: t.id,
        name: t.name,
        sport_key: t.sport_key,
        logo_url: t.logo_url,
        selected: true, // All on by default
      }));
      setLocationTeams(teams);
      if (results.length > 0 && results[0].location) {
        setSelectedLocation(results[0].location);
      }
    } catch {
      setLocationTeams([]);
      setLocationSearchError(true);
    } finally {
      setLocationSearching(false);
    }
  }, []);

  const handleLocationSearch = useCallback(
    (value: string) => {
      setLocationQuery(value);
      setSelectedLocation(null);
      setLocationTeams([]);
      setLocationSearchError(false);

      if (locationDebounce.current) clearTimeout(locationDebounce.current);

      if (value.length < 2) {
        setLocationSearching(false);
        return;
      }

      setLocationSearching(true);
      locationDebounce.current = setTimeout(() => {
        void runLocationSearch(value);
      }, 300);
    },
    [runLocationSearch]
  );

  const retryLocationSearch = useCallback(() => {
    if (locationDebounce.current) clearTimeout(locationDebounce.current);
    if (locationQuery.length < 2) return;
    void runLocationSearch(locationQuery);
  }, [locationQuery, runLocationSearch]);

  const toggleLocationTeam = (teamId: number) => {
    setLocationTeams((prev) =>
      prev.map((t) => (t.id === teamId ? { ...t, selected: !t.selected } : t))
    );
  };

  // =========================================================================
  // Step 2: Follow search (favorite teams, any location)
  // =========================================================================

  const followDebounce = useRef<ReturnType<typeof setTimeout>>();

  const handleFollowSearch = useCallback(
    (value: string) => {
      setFollowQuery(value);
      setFollowSearchError(false);

      if (followDebounce.current) clearTimeout(followDebounce.current);

      if (value.length < 2) {
        setFollowResults([]);
        setFollowSearching(false);
        return;
      }

      setFollowSearching(true);
      followDebounce.current = setTimeout(async () => {
        try {
          const results = await searchTeams(value);
          // Filter out teams already selected as local or follow
          const localIds = new Set(
            locationTeams.filter((t) => t.selected).map((t) => t.id)
          );
          const followIds = new Set(followTeams.map((t) => t.id));
          setFollowResults(
            results.filter((t) => !localIds.has(t.id) && !followIds.has(t.id))
          );
        } catch {
          setFollowResults([]);
          setFollowSearchError(true);
        } finally {
          setFollowSearching(false);
        }
      }, 300);
    },
    [locationTeams, followTeams]
  );

  const addFollowTeam = (team: TeamSearchResult) => {
    if (followTeams.some((t) => t.id === team.id)) return;

    setFollowTeams((prev) => [
      ...prev,
      {
        id: team.id,
        name: team.name,
        sport_key: team.sport_key,
        logo_url: team.logo_url,
        selected: true,
      },
    ]);
    setFollowQuery("");
    setFollowResults([]);
  };

  const removeFollowTeam = (teamId: number) => {
    setFollowTeams((prev) => prev.filter((t) => t.id !== teamId));
  };

  // =========================================================================
  // Step 3: School search
  // =========================================================================

  const schoolDebounce = useRef<ReturnType<typeof setTimeout>>();

  const handleSchoolSearch = useCallback((value: string) => {
    setSchoolQuery(value);
    setSchoolSearchError(false);

    if (schoolDebounce.current) clearTimeout(schoolDebounce.current);

    if (value.length < 2) {
      setSchoolResults([]);
      setSchoolSearching(false);
      return;
    }

    setSchoolSearching(true);
    schoolDebounce.current = setTimeout(async () => {
      try {
        const results = await searchTeams(value);
        // Filter to college teams only (sport_key contains "ncaa" or "wncaab")
        const collegeResults = results.filter(
          (t) =>
            t.sport_key &&
            (t.sport_key.includes("ncaa") || t.sport_key.includes("wncaab"))
        );
        // Don't show teams already selected
        const selectedIds = new Set(almaMaterTeams.map((t) => t.id));
        setSchoolResults(collegeResults.filter((t) => !selectedIds.has(t.id)));
      } catch {
        setSchoolResults([]);
        setSchoolSearchError(true);
      } finally {
        setSchoolSearching(false);
      }
    }, 300);
  }, [almaMaterTeams]);

  const addAlmaMater = (team: TeamSearchResult) => {
    // Check if this exact team is already added (by ID)
    if (almaMaterTeams.some((t) => t.id === team.id)) return;

    setAlmaMaterTeams((prev) => [
      ...prev,
      {
        id: team.id,
        name: team.name,
        sport_key: team.sport_key,
        logo_url: team.logo_url,
        selected: true,
      },
    ]);
    setSchoolQuery("");
    setSchoolResults([]);
  };

  const removeAlmaMater = (teamId: number) => {
    setAlmaMaterTeams((prev) => prev.filter((t) => t.id !== teamId));
  };

  // =========================================================================
  // Step 5: Rival search
  // =========================================================================

  const rivalDebounce = useRef<ReturnType<typeof setTimeout>>();

  const handleRivalSearch = useCallback((value: string) => {
    setRivalQuery(value);
    setRivalSearchError(false);

    if (rivalDebounce.current) clearTimeout(rivalDebounce.current);

    if (value.length < 2) {
      setRivalResults([]);
      setRivalSearching(false);
      return;
    }

    setRivalSearching(true);
    rivalDebounce.current = setTimeout(async () => {
      try {
        const results = await searchTeams(value);
        const selectedIds = new Set(rivalTeams.map((t) => t.id));
        setRivalResults(results.filter((t) => !selectedIds.has(t.id)));
      } catch {
        setRivalResults([]);
        setRivalSearchError(true);
      } finally {
        setRivalSearching(false);
      }
    }, 300);
  }, [rivalTeams]);

  const addRival = (team: TeamSearchResult) => {
    if (rivalTeams.some((t) => t.id === team.id)) return;

    setRivalTeams((prev) => [
      ...prev,
      {
        id: team.id,
        name: team.name,
        sport_key: team.sport_key,
        logo_url: team.logo_url,
        selected: true,
      },
    ]);
    setRivalQuery("");
    setRivalResults([]);
  };

  const removeRival = (teamId: number) => {
    setRivalTeams((prev) => prev.filter((t) => t.id !== teamId));
  };

  // =========================================================================
  // Submission
  // =========================================================================

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);

    // Build submission data first (before any async ops)
    const data: OnboardingSubmission = {
      home_location: selectedLocation || locationQuery || null,
      local_teams: locationTeams
        .filter((t) => t.selected)
        .map((t) => ({ team_id: t.id })),
      follow_teams: followTeams.map((t) => ({ team_id: t.id })),
      alma_mater_teams: almaMaterTeams.map((t) => ({ team_id: t.id })),
      rival_teams: rivalTeams.map((t) => ({ team_id: t.id })),
      sport_affinities: sportAffinities,
      raw_inputs: {
        location_query: locationQuery,
        follow_selections: followTeams.map((t) => t.name),
        school_selections: almaMaterTeams.map((t) => t.name),
        rival_selections: rivalTeams.map((t) => t.name),
      },
      replace: preferencesLoaded,
    };

    // Get a fresh auth token — pass it DIRECTLY to the API call so it
    // doesn't rely on the global _getAuthToken getter (which can be stale
    // or null during re-render cycles).
    const { getToken, signInWithGoogle } = auth;
    let token: string | null = null;
    try {
      token = await getToken();
    } catch {
      token = null;
    }

    // If no token, offer to re-sign-in inline rather than redirecting away
    if (!token) {
      try {
        // Token expired — attempt silent re-auth
        await signInWithGoogle();
        // Wait a moment for auth state to propagate
        await new Promise((r) => setTimeout(r, 500));
        token = await getToken();
      } catch {
        token = null;
      }

      if (!token) {
        setError(
          "Your session expired. Please sign in again from the homepage and return to finish onboarding — your selections are saved in the browser."
        );
        setSubmitting(false);
        return;
      }
    }

    // Submit with retry — pass the token directly to bypass the global getter.
    // This ensures the exact token we validated above is used in the request.
    let lastError: string = "Something went wrong";
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        await submitOnboarding(data, token);
        onboardingCompleted.current = true;
        track('onboarding_complete', {
          total_teams: data.local_teams.length + data.follow_teams.length + data.alma_mater_teams.length,
          total_sports: Object.values(sportAffinities).filter(v => v > 0).length,
          total_rivals: rivalTeams.length,
        });
        for (const team of locationTeams) {
          if (team.selected) {
            trackFollowTeam({
              action: 'follow',
              sport: team.sport_key,
              relation_type: 'local',
              surface: 'onboarding',
            });
          }
        }
        for (const team of followTeams) {
          trackFollowTeam({
            action: 'follow',
            sport: team.sport_key,
            relation_type: 'follow',
            surface: 'onboarding',
          });
        }
        for (const team of almaMaterTeams) {
          trackFollowTeam({
            action: 'follow',
            sport: team.sport_key,
            relation_type: 'alma_mater',
            surface: 'onboarding',
          });
        }
        for (const team of rivalTeams) {
          trackFollowTeam({
            action: 'follow',
            sport: team.sport_key,
            relation_type: 'rival',
            surface: 'onboarding',
          });
        }
        router.push("/?onboarded=1");
        return; // Success!
      } catch (err) {
        lastError = err instanceof Error ? err.message : "Something went wrong";
        console.error(`[Onboarding] Submit attempt ${attempt + 1} failed:`, lastError);

        // If auth error, try refreshing token before retry
        if (attempt === 0 && (lastError.includes("401") || lastError.includes("Authentication"))) {
          try {
            // Try re-auth to get a fresh token
            await signInWithGoogle();
            await new Promise((r) => setTimeout(r, 500));
            token = await getToken();
            if (token) {
              continue; // Retry with fresh token
            }
          } catch {
            // Give up on re-auth
          }
        }
        break; // Non-auth error or re-auth failed, don't retry
      }
    }

    // All attempts failed
    if (lastError.includes("Authentication") || lastError.includes("401")) {
      setError("Save failed — please try clicking Done again. If it keeps happening, sign out and back in from the homepage.");
    } else {
      setError(`Save failed: ${lastError}. Please try again.`);
    }
    setSubmitting(false);
  };

  // =========================================================================
  // Navigation
  // =========================================================================

  const getStepSelections = (s: number): number => {
    switch (s) {
      case 1: return locationTeams.filter(t => t.selected).length;
      case 2: return followTeams.length;
      case 3: return almaMaterTeams.length;
      case 4: return Object.values(sportAffinities).filter(v => v > 0).length;
      case 5: return rivalTeams.length;
      default: return 0;
    }
  };

  const goNext = () => {
    track('onboarding_step', {
      step,
      step_name: STEP_NAMES[step - 1],
      selections_count: getStepSelections(step),
    });
    setStep((s) => Math.min(s + 1, TOTAL_STEPS));
  };
  const goBack = () => setStep((s) => Math.max(s - 1, 1));
  const skip = () => router.push("/");

  if (isLoading || !isAuthenticated) {
    return null;
  }

  return (
    <div className="min-h-screen bg-surface-deep">
      <div className="max-w-lg mx-auto px-4 py-8">
        {/* Progress indicator */}
        <div className="flex items-center justify-between mb-8">
          <div className="flex gap-2">
            {Array.from({ length: TOTAL_STEPS }, (_, i) => (
              <div
                key={i}
                className={`h-1.5 rounded-full transition-all ${
                  i + 1 <= step ? "w-8 bg-graphite" : "w-8 bg-surface-border"
                }`}
              />
            ))}
          </div>
          <button
            onClick={skip}
            className="text-xs text-text-secondary hover:text-text-primary transition-colors"
          >
            Skip for now
          </button>
        </div>

        {/* Step content */}
        {step === 1 && (
          <StepLocation
            query={locationQuery}
            onSearch={handleLocationSearch}
            teams={locationTeams}
            onToggle={toggleLocationTeam}
            searching={locationSearching}
            selectedLocation={selectedLocation}
            searchError={locationSearchError}
            onRetry={retryLocationSearch}
          />
        )}

        {step === 2 && (
          <StepFollow
            query={followQuery}
            onSearch={handleFollowSearch}
            results={followResults}
            selected={followTeams}
            onAdd={addFollowTeam}
            onRemove={removeFollowTeam}
            searching={followSearching}
            searchError={followSearchError}
          />
        )}

        {step === 3 && (
          <StepAlmaMaters
            query={schoolQuery}
            onSearch={handleSchoolSearch}
            results={schoolResults}
            selected={almaMaterTeams}
            onAdd={addAlmaMater}
            onRemove={removeAlmaMater}
            searching={schoolSearching}
            searchError={schoolSearchError}
          />
        )}

        {step === 4 && (
          <StepSports
            affinities={sportAffinities}
            onChange={(key, value) =>
              setSportAffinities((prev) => ({ ...prev, [key]: value }))
            }
          />
        )}

        {step === 5 && (
          <StepRivals
            query={rivalQuery}
            onSearch={handleRivalSearch}
            results={rivalResults}
            selected={rivalTeams}
            onAdd={addRival}
            onRemove={removeRival}
            searching={rivalSearching}
            searchError={rivalSearchError}
          />
        )}

        {/* Summary before submit (on last step) */}
        {step === TOTAL_STEPS && (
          <OnboardingSummary
            location={selectedLocation || locationQuery}
            localTeams={locationTeams.filter((t) => t.selected)}
            followTeams={followTeams}
            almaMaterTeams={almaMaterTeams}
            rivalTeams={rivalTeams}
            sportAffinities={sportAffinities}
          />
        )}

        {/* Error message */}
        {error && (
          <div className="mt-4 p-3 bg-red-500/150/15 text-red-400 rounded-lg text-sm">
            {error}
          </div>
        )}

        {/* Navigation buttons */}
        <div className="flex items-center justify-between mt-8">
          {step > 1 ? (
            <button
              onClick={goBack}
              className="text-sm text-text-secondary hover:text-text-primary transition-colors"
            >
              &larr; Back
            </button>
          ) : (
            <div />
          )}

          {step < TOTAL_STEPS ? (
            <button
              onClick={goNext}
              className="px-6 py-2.5 bg-text-primary text-surface-deep rounded-xl text-sm font-medium hover:bg-text-primary/90 transition-colors"
            >
              Continue
            </button>
          ) : (
            <button
              onClick={handleSubmit}
              disabled={submitting}
              className="px-6 py-2.5 bg-text-primary text-surface-deep rounded-xl text-sm font-medium hover:bg-text-primary/90 transition-colors disabled:opacity-50"
            >
              {submitting ? "Saving..." : "Done"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// =============================================================================
// Step Components
// =============================================================================

function StepLocation({
  query,
  onSearch,
  teams,
  onToggle,
  searching,
  selectedLocation,
  searchError,
  onRetry,
}: {
  query: string;
  onSearch: (q: string) => void;
  teams: SelectedTeam[];
  onToggle: (teamId: number) => void;
  searching: boolean;
  selectedLocation: string | null;
  searchError: boolean;
  onRetry: () => void;
}) {
  return (
    <div>
      <h1 className="text-2xl font-bold text-text-primary mb-2">
        Where do you follow sports?
      </h1>
      <p className="text-sm text-text-secondary mb-6">
        We&apos;ll boost your local teams in the feed.
      </p>

      <input
        type="text"
        value={query}
        onChange={(e) => onSearch(e.target.value)}
        placeholder="City or region (e.g., Boston, Bay Area)"
        className="w-full px-4 py-3 bg-surface-card border border-surface-border rounded-xl text-sm text-text-primary placeholder:text-text-muted focus:outline-none focus:ring-2 focus:ring-accent-brand/30"
        autoFocus
      />

      {searching && (
        <p className="text-xs text-text-secondary mt-3">Searching...</p>
      )}

      {teams.length > 0 && (
        <div className="mt-4">
          <p className="text-xs text-text-secondary mb-2 font-medium uppercase tracking-wide">
            {selectedLocation ? `Teams near ${selectedLocation}` : "Teams found"}
          </p>
          <div className="flex flex-wrap gap-2">
            {teams.map((team) => (
              <button
                key={team.id}
                onClick={() => onToggle(team.id)}
                className={`inline-flex items-center gap-2 px-3 py-2 rounded-xl text-sm border transition-all ${
                  team.selected
                    ? "bg-text-primary text-surface-deep border-text-primary"
                    : "bg-surface-card text-text-secondary border-surface-border hover:border-text-secondary"
                }`}
              >
                {team.logo_url && (
                  <img
                    src={team.logo_url}
                    alt=""
                    className="w-5 h-5 object-contain"
                  />
                )}
                <span className="font-medium">{team.name}</span>
                {team.sport_key && (
                  <span className="text-xs opacity-70">
                    {sportLabel(team.sport_key)}
                  </span>
                )}
                {team.selected && (
                  <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 20 20">
                    <path
                      fillRule="evenodd"
                      d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"
                      clipRule="evenodd"
                    />
                  </svg>
                )}
              </button>
            ))}
          </div>
        </div>
      )}

      {query.length >= 2 && !searching && searchError && (
        <div className="mt-4 flex items-center gap-3" data-testid="location-search-error">
          <p className="text-sm text-text-primary">Couldn&apos;t search right now.</p>
          <button
            type="button"
            onClick={onRetry}
            data-testid="location-search-retry"
            className="text-sm font-semibold text-accent-brand hover:underline"
          >
            Try again
          </button>
        </div>
      )}

      {query.length >= 2 && !searching && !searchError && teams.length === 0 && (
        <p className="text-sm text-text-secondary mt-4">
          No teams found for &quot;{query}&quot;. Try a major city name, abbreviation, or nickname.
        </p>
      )}
    </div>
  );
}

function StepFollow({
  query,
  onSearch,
  results,
  selected,
  onAdd,
  onRemove,
  searching,
  searchError,
}: {
  query: string;
  onSearch: (q: string) => void;
  results: TeamSearchResult[];
  selected: SelectedTeam[];
  onAdd: (team: TeamSearchResult) => void;
  onRemove: (teamId: number) => void;
  searching: boolean;
  searchError: boolean;
}) {
  return (
    <div>
      <h1 className="text-2xl font-bold text-text-primary mb-2">
        Any other favorite teams?
      </h1>
      <p className="text-sm text-text-secondary mb-6">
        Teams you root for, even if they&apos;re not local. These get the biggest
        boost in your feed.
      </p>

      <div className="relative">
        <input
          type="text"
          value={query}
          onChange={(e) => onSearch(e.target.value)}
          placeholder="Search for a team (e.g., Cowboys, Warriors)"
          className="w-full px-4 py-3 bg-surface-card border border-surface-border rounded-xl text-sm text-text-primary placeholder:text-text-muted focus:outline-none focus:ring-2 focus:ring-accent-brand/30"
          autoFocus
        />

        {/* Dropdown results */}
        {results.length > 0 && (
          <div className="absolute z-10 mt-1 w-full bg-surface-card border border-surface-border rounded-xl shadow-lg max-h-60 overflow-y-auto">
            {results.map((team) => (
              <button
                key={team.id}
                onClick={() => onAdd(team)}
                className="w-full flex items-center gap-3 px-4 py-3 hover:bg-surface-elevated transition-colors text-left border-b border-surface-border/50 last:border-0"
              >
                {team.logo_url && (
                  <img src={team.logo_url} alt="" className="w-5 h-5 object-contain" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-text-primary truncate">{team.name}</p>
                  <p className="text-xs text-text-secondary">
                    {[sportLabel(team.sport_key), team.location].filter(Boolean).join(" · ")}
                  </p>
                </div>
              </button>
            ))}
          </div>
        )}
      </div>

      {searching && <p className="text-xs text-text-secondary mt-3">Searching...</p>}

      {!searching && searchError && (
        <p className="text-xs text-text-secondary mt-3" data-testid="follow-search-error">
          Couldn&apos;t load suggestions.
        </p>
      )}

      {/* Selected teams */}
      {selected.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {selected.map((team) => (
            <span
              key={team.id}
              className="inline-flex items-center gap-2 px-3 py-2 bg-text-primary text-surface-deep rounded-xl text-sm"
            >
              {team.logo_url && (
                <img src={team.logo_url} alt="" className="w-4 h-4 object-contain" />
              )}
              {team.name}
              {team.sport_key && (
                <span className="text-xs opacity-70">{sportLabel(team.sport_key)}</span>
              )}
              <button
                onClick={() => onRemove(team.id)}
                className="ml-1 hover:text-surface-deep/70"
              >
                <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 20 20">
                  <path
                    fillRule="evenodd"
                    d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z"
                    clipRule="evenodd"
                  />
                </svg>
              </button>
            </span>
          ))}
        </div>
      )}

      {selected.length === 0 && (
        <p className="text-xs text-text-secondary mt-4">
          This step is optional &mdash; skip if your local teams cover it.
        </p>
      )}
    </div>
  );
}

function StepAlmaMaters({
  query,
  onSearch,
  results,
  selected,
  onAdd,
  onRemove,
  searching,
  searchError,
}: {
  query: string;
  onSearch: (q: string) => void;
  results: TeamSearchResult[];
  selected: SelectedTeam[];
  onAdd: (team: TeamSearchResult) => void;
  onRemove: (teamId: number) => void;
  searching: boolean;
  searchError: boolean;
}) {
  return (
    <div>
      <h1 className="text-2xl font-bold text-text-primary mb-2">Any alma maters?</h1>
      <p className="text-sm text-text-secondary mb-6">
        We&apos;ll highlight your school&apos;s games and championship odds.
      </p>

      <div className="relative">
        <input
          type="text"
          value={query}
          onChange={(e) => onSearch(e.target.value)}
          placeholder="Search for a school (e.g., Duke, Stanford)"
          className="w-full px-4 py-3 bg-surface-card border border-surface-border rounded-xl text-sm text-text-primary placeholder:text-text-muted focus:outline-none focus:ring-2 focus:ring-accent-brand/30"
          autoFocus
        />

        {/* Dropdown results */}
        {results.length > 0 && (
          <div className="absolute z-10 mt-1 w-full bg-surface-card border border-surface-border rounded-xl shadow-lg max-h-60 overflow-y-auto">
            {results.map((team) => (
              <button
                key={team.id}
                onClick={() => onAdd(team)}
                className="w-full flex items-center gap-3 px-4 py-3 hover:bg-surface-elevated transition-colors text-left border-b border-surface-border/50 last:border-0"
              >
                {team.logo_url && (
                  <img src={team.logo_url} alt="" className="w-5 h-5 object-contain" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-text-primary truncate">{team.name}</p>
                  {team.sport_key && (
                    <p className="text-xs text-text-secondary">{sportLabel(team.sport_key)}</p>
                  )}
                </div>
              </button>
            ))}
          </div>
        )}
      </div>

      {searching && <p className="text-xs text-text-secondary mt-3">Searching...</p>}

      {!searching && searchError && (
        <p className="text-xs text-text-secondary mt-3" data-testid="school-search-error">
          Couldn&apos;t load suggestions.
        </p>
      )}

      {/* Selected schools */}
      {selected.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {selected.map((team) => (
            <span
              key={team.id}
              className="inline-flex items-center gap-2 px-3 py-2 bg-text-primary text-surface-deep rounded-xl text-sm"
            >
              {team.logo_url && (
                <img src={team.logo_url} alt="" className="w-4 h-4 object-contain" />
              )}
              {team.name}
              {team.sport_key && (
                <span className="text-xs opacity-70">{sportLabel(team.sport_key)}</span>
              )}
              <button
                onClick={() => onRemove(team.id)}
                className="ml-1 hover:text-surface-deep/70"
              >
                <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 20 20">
                  <path
                    fillRule="evenodd"
                    d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z"
                    clipRule="evenodd"
                  />
                </svg>
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

function StepSports({
  affinities,
  onChange,
}: {
  affinities: Record<string, SportLevel>;
  onChange: (key: string, value: SportLevel) => void;
}) {
  // Group split sub-categories under visual headers
  const SPLIT_GROUPS: Record<string, { emoji: string; label: string; keys: string[] }> = {
    "nfl": { emoji: "🏈", label: "Football", keys: ["nfl", "college_football"] },
    "nba": { emoji: "🏀", label: "Basketball", keys: ["nba", "college_basketball"] },
    "golf_pga": { emoji: "⛳", label: "Golf", keys: ["golf_pga", "golf_dp_world", "golf_lpga", "golf_liv"] },
  };
  const splitChildKeys = new Set(Object.values(SPLIT_GROUPS).flatMap(g => g.keys));
  const seenGroups = new Set<string>();

  return (
    <div>
      <h1 className="text-2xl font-bold text-text-primary mb-2">
        What do you care about?
      </h1>
      <p className="text-sm text-text-secondary mb-6">
        This helps us show you the most relevant games and markets.
      </p>

      <div className="space-y-3">
        {ONBOARDING_SPORTS.map((sport) => {
          // If this is a split sub-category, render as part of a group
          const groupKey = Object.keys(SPLIT_GROUPS).find(k =>
            SPLIT_GROUPS[k].keys.includes(sport.key)
          );

          if (groupKey && !seenGroups.has(groupKey)) {
            seenGroups.add(groupKey);
            const group = SPLIT_GROUPS[groupKey];
            return (
              <div key={`group-${groupKey}`} className="space-y-1.5">
                <div className="flex items-center gap-2 pl-1 pt-1">
                  <span className="text-lg">{group.emoji}</span>
                  <span className="text-xs font-semibold text-text-secondary uppercase tracking-wide">
                    {group.label}
                  </span>
                </div>
                {group.keys.map((subKey) => {
                  const subSport = ONBOARDING_SPORTS.find(s => s.key === subKey);
                  if (!subSport) return null;
                  const currentLevel = affinities[subSport.key] ?? 0;
                  return (
                    <div
                      key={subSport.key}
                      className="flex items-center justify-between bg-surface-card border border-surface-border rounded-xl px-4 py-3 ml-4"
                    >
                      <span className="text-sm font-medium text-text-primary">{subSport.name}</span>
                      <div className="flex gap-1">
                        {SPORT_LEVELS.map((level) => (
                          <button
                            key={level.value}
                            onClick={() => onChange(subSport.key, level.value)}
                            title={level.description}
                            className={`px-2.5 py-1 rounded-lg text-xs font-medium transition-all ${
                              currentLevel === level.value
                                ? "bg-text-primary text-surface-deep"
                                : "bg-surface-elevated text-text-secondary hover:bg-surface-elevated"
                            }`}
                          >
                            {level.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            );
          }

          // Skip if already rendered as part of a group
          if (groupKey && seenGroups.has(groupKey)) return null;

          // Regular (non-split) sport row
          const currentLevel = affinities[sport.key] ?? 0;
          return (
            <div
              key={sport.key}
              className="flex items-center justify-between bg-surface-card border border-surface-border rounded-xl px-4 py-3"
            >
              <div className="flex items-center gap-3">
                <span className="text-lg">{sport.emoji}</span>
                <span className="text-sm font-medium text-text-primary">{sport.name}</span>
              </div>
              <div className="flex gap-1">
                {SPORT_LEVELS.map((level) => (
                  <button
                    key={level.value}
                    onClick={() => onChange(sport.key, level.value)}
                    title={level.description}
                    className={`px-2.5 py-1 rounded-lg text-xs font-medium transition-all ${
                      currentLevel === level.value
                        ? "bg-text-primary text-surface-deep"
                        : "bg-surface-elevated text-text-secondary hover:bg-surface-elevated"
                    }`}
                  >
                    {level.label}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>

      {/* Beyond Sports — prediction market categories */}
      {ONBOARDING_BEYOND_SPORTS.length > 0 && (
        <>
          <p className="text-xs font-semibold text-text-secondary uppercase tracking-wide mt-6 mb-3">
            Beyond Sports
          </p>
          <p className="text-xs text-text-secondary mb-3">
            We also track prediction markets for these categories.
          </p>
          <div className="space-y-3">
            {ONBOARDING_BEYOND_SPORTS.map((cat) => {
              const currentLevel = affinities[cat.key] ?? 0;
              return (
                <div
                  key={cat.key}
                  className="flex items-center justify-between bg-surface-card border border-surface-border rounded-xl px-4 py-3"
                >
                  <div className="flex items-center gap-3">
                    <span className="text-lg">{cat.emoji}</span>
                    <span className="text-sm font-medium text-text-primary">{cat.name}</span>
                  </div>
                  <div className="flex gap-1">
                    {SPORT_LEVELS.map((level) => (
                      <button
                        key={level.value}
                        onClick={() => onChange(cat.key, level.value)}
                        title={level.description}
                        className={`px-2.5 py-1 rounded-lg text-xs font-medium transition-all ${
                          currentLevel === level.value
                            ? "bg-text-primary text-surface-deep"
                            : "bg-surface-elevated text-text-secondary hover:bg-surface-elevated"
                        }`}
                      >
                        {level.label}
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}

function StepRivals({
  query,
  onSearch,
  results,
  selected,
  onAdd,
  onRemove,
  searching,
  searchError,
}: {
  query: string;
  onSearch: (q: string) => void;
  results: TeamSearchResult[];
  selected: SelectedTeam[];
  onAdd: (team: TeamSearchResult) => void;
  onRemove: (teamId: number) => void;
  searching: boolean;
  searchError: boolean;
}) {
  return (
    <div>
      <h1 className="text-2xl font-bold text-text-primary mb-2">Any rivals?</h1>
      <p className="text-sm text-text-secondary mb-6">
        Teams you love to hate. We&apos;ll make sure you see it when they&apos;re losing.
      </p>

      <div className="relative">
        <input
          type="text"
          value={query}
          onChange={(e) => onSearch(e.target.value)}
          placeholder="Search for a team (e.g., Yankees, Lakers)"
          className="w-full px-4 py-3 bg-surface-card border border-surface-border rounded-xl text-sm text-text-primary placeholder:text-text-muted focus:outline-none focus:ring-2 focus:ring-accent-brand/30"
          autoFocus
        />

        {/* Dropdown results */}
        {results.length > 0 && (
          <div className="absolute z-10 mt-1 w-full bg-surface-card border border-surface-border rounded-xl shadow-lg max-h-60 overflow-y-auto">
            {results.map((team) => (
              <button
                key={team.id}
                onClick={() => onAdd(team)}
                className="w-full flex items-center gap-3 px-4 py-3 hover:bg-surface-elevated transition-colors text-left border-b border-surface-border/50 last:border-0"
              >
                {team.logo_url && (
                  <img src={team.logo_url} alt="" className="w-5 h-5 object-contain" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-text-primary truncate">{team.name}</p>
                  <p className="text-xs text-text-secondary">
                    {[sportLabel(team.sport_key), team.location].filter(Boolean).join(" · ")}
                  </p>
                </div>
              </button>
            ))}
          </div>
        )}
      </div>

      {searching && <p className="text-xs text-text-secondary mt-3">Searching...</p>}

      {!searching && searchError && (
        <p className="text-xs text-text-secondary mt-3" data-testid="rival-search-error">
          Couldn&apos;t load suggestions.
        </p>
      )}

      {/* Selected rivals */}
      {selected.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {selected.map((team) => (
            <span
              key={team.id}
              className="inline-flex items-center gap-2 px-3 py-2 bg-red-500/150/15 text-red-400 border border-red-500/30 rounded-xl text-sm"
            >
              {team.logo_url && (
                <img src={team.logo_url} alt="" className="w-4 h-4 object-contain" />
              )}
              {team.name}
              {team.sport_key && (
                <span className="text-xs opacity-70">{sportLabel(team.sport_key)}</span>
              )}
              <button
                onClick={() => onRemove(team.id)}
                className="ml-1 hover:text-red-300"
              >
                <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 20 20">
                  <path
                    fillRule="evenodd"
                    d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z"
                    clipRule="evenodd"
                  />
                </svg>
              </button>
            </span>
          ))}
        </div>
      )}

      {selected.length === 0 && (
        <p className="text-xs text-text-secondary mt-4">
          This step is totally optional. Skip if you don&apos;t have any rivals.
        </p>
      )}
    </div>
  );
}

// =============================================================================
// Summary Component (shown on last step before submit)
// =============================================================================

function OnboardingSummary({
  location,
  localTeams,
  followTeams,
  almaMaterTeams,
  rivalTeams,
  sportAffinities,
}: {
  location: string | null | undefined;
  localTeams: SelectedTeam[];
  followTeams: SelectedTeam[];
  almaMaterTeams: SelectedTeam[];
  rivalTeams: SelectedTeam[];
  sportAffinities: Record<string, SportLevel>;
}) {
  const activeSports = Object.entries(sportAffinities)
    .filter(([, v]) => v > 0)
    .sort(([, a], [, b]) => b - a);

  const hasAnything =
    location ||
    localTeams.length > 0 ||
    followTeams.length > 0 ||
    almaMaterTeams.length > 0 ||
    rivalTeams.length > 0 ||
    activeSports.length > 0;

  if (!hasAnything) return null;

  const sportLabel = (key: string) =>
    ONBOARDING_SPORTS.find((s) => s.key === key)?.name ||
    ONBOARDING_BEYOND_SPORTS.find((s) => s.key === key)?.name ||
    key;

  const levelEmoji = (val: number) => {
    if (val >= 0.8) return "❤️";
    if (val >= 0.2) return "👀";
    return "🤏";
  };

  return (
    <div className="mt-6 p-4 bg-surface-card border border-surface-border rounded-xl">
      <p className="text-xs font-semibold text-text-secondary uppercase tracking-wide mb-3">
        Your selections
      </p>
      <div className="space-y-2 text-xs text-text-primary">
        {location && (
          <p>
            <span className="text-text-secondary">Home:</span> {location}
          </p>
        )}
        {localTeams.length > 0 && (
          <p>
            <span className="text-text-secondary">Local:</span>{" "}
            {localTeams.map((t) => t.name).join(", ")}
          </p>
        )}
        {followTeams.length > 0 && (
          <p>
            <span className="text-text-secondary">Following:</span>{" "}
            {followTeams.map((t) => t.name).join(", ")}
          </p>
        )}
        {almaMaterTeams.length > 0 && (
          <p>
            <span className="text-text-secondary">Alma maters:</span>{" "}
            {almaMaterTeams.map((t) => t.name).join(", ")}
          </p>
        )}
        {rivalTeams.length > 0 && (
          <p>
            <span className="text-text-secondary">Rivals:</span>{" "}
            {rivalTeams.map((t) => t.name).join(", ")}
          </p>
        )}
        {activeSports.length > 0 && (
          <p>
            <span className="text-text-secondary">Sports:</span>{" "}
            {activeSports.map(([key, val]) => `${levelEmoji(val)} ${sportLabel(key)}`).join(", ")}
          </p>
        )}
      </div>
      <p className="text-[10px] text-text-muted mt-2">
        You can update these anytime from Preferences.
      </p>
    </div>
  );
}
