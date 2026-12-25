'use client';

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useRef,
  type ReactNode,
} from 'react';
import { usePathname } from 'next/navigation';
import { SEARCH_DEST_KEY, SEARCH_DEST_MAX_AGE_MS, type SearchDestCrumb } from '@/lib/searchFunnel';
import {
  initTelemetryConsent,
  getTelemetryConsent,
  startTelemetryConsentSync,
  subscribeTelemetryConsent,
  applyTelemetryChange,
  setUserId,
  setUserProperties,
  trackEvent,
  trackPageView,
  recordEventViewed,
  recordFilterUsed,
  recordChartViewed,
  type AnalyticsEventMap,
  type AnalyticsEventName,
  type UserProperties,
} from '@/lib/analytics';
import {
  CONSENT_BANNER_SCROLL_THRESHOLD_PX,
  GUESS_FIRST_RESULT_EVENT,
  isGuessLandingPath,
  isRoundLandingPath,
  isSharedSetLandingPath,
  shouldReleaseDeferredBannerOnRouteChange,
  startConsentBannerScheduler,
} from '@/lib/analytics/consentBanner';

// ============================================================================
// Context Types
// ============================================================================

type ConsentLevel = 'all' | 'analytics' | 'none' | null;

interface AnalyticsContextValue {
  /** Current consent level (null = not yet chosen) */
  consent: ConsentLevel;
  /** Whether consent banner should be shown */
  showConsentBanner: boolean;
  /** Update consent level */
  setConsent: (level: 'all' | 'analytics' | 'none') => void;
  /** Dismiss banner without choice (uses defaults) */
  dismissBanner: () => void;
  /** Track an event */
  track: <E extends AnalyticsEventName>(
    eventName: E,
    params: AnalyticsEventMap[E]
  ) => void;
  /** Track a page view */
  pageView: (params: AnalyticsEventMap['page_view']) => void;
  /** Set user ID (on login) */
  setUser: (userId: string | undefined) => void;
  /** Set user properties */
  setProperties: (properties: Partial<UserProperties>) => void;
  /** Record event viewed (for session stats) */
  recordEvent: (eventId: number, sport?: string) => void;
  /** Record filter used */
  recordFilter: () => void;
  /** Record chart viewed */
  recordChart: () => void;
}

// ============================================================================
// Context
// ============================================================================

const AnalyticsContext = createContext<AnalyticsContextValue | null>(null);

// ============================================================================
// Provider Component
// ============================================================================

interface AnalyticsProviderProps {
  children: ReactNode;
}

export function AnalyticsProvider({ children }: AnalyticsProviderProps) {
  const [consent, setConsentState] = useState<ConsentLevel>(null);
  const [showConsentBanner, setShowConsentBanner] = useState(false);
  const pathname = usePathname();
  const initialPathnameRef = useRef<string | null>(pathname ?? null);
  const releaseDeferredBannerRef = useRef<(() => void) | null>(null);

  // Mirror the ONE consent authority. This provider no longer reads or writes
  // the persisted choice itself — `lib/analytics/telemetryConsent` is the only
  // writer, so the banner and the GA rail cannot drift apart (C90 P1). The two
  // Vercel providers are outside that authority entirely (D30, D96) and so are
  // outside this mirror. Subscribing also keeps the banner correct when the
  // choice is changed from somewhere else (e.g. a revoke in Preferences).
  useEffect(() => {
    const sync = () => setConsentState(getTelemetryConsent());
    const unsubscribe = subscribeTelemetryConsent(sync);
    // Adopt a choice made in another tab: closes this tab's gate immediately and
    // reloads only on a verified stored denial (see telemetryConsent).
    const stopSync = startTelemetryConsentSync();
    initTelemetryConsent();
    sync();

    const landingPath =
      initialPathnameRef.current ??
      (typeof window !== 'undefined' ? window.location.pathname : null);
    initialPathnameRef.current = landingPath;
    const deferForSharedSet = isSharedSetLandingPath(landingPath);
    const deferForGuess = isGuessLandingPath(landingPath) || isRoundLandingPath(landingPath);
    const deferOnArrival = deferForSharedSet || deferForGuess;

    // The banner's raise rule lives in `lib/analytics/consentBanner` so the
    // timing matrix — including "a Preferences grant at t<1.5s must never raise
    // a stale banner" and Ruling 279: A shared-set arrival deferral — is
    // provable under fake timers without a DOM.
    const stopBanner = startConsentBannerScheduler({
      getConsent: getTelemetryConsent,
      subscribe: subscribeTelemetryConsent,
      setVisible: setShowConsentBanner,
      deferUntilEngaged: deferOnArrival,
      subscribeEngagement: deferForGuess
        ? (onEngage) => {
            releaseDeferredBannerRef.current = onEngage;
            const handleGuessResult = () => {
              releaseDeferredBannerRef.current = null;
              if (typeof window !== 'undefined') {
                window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handleGuessResult);
              }
              onEngage();
            };
            if (typeof window !== 'undefined') {
              window.addEventListener(GUESS_FIRST_RESULT_EVENT, handleGuessResult);
            }
            return () => {
              if (releaseDeferredBannerRef.current === onEngage) {
                releaseDeferredBannerRef.current = null;
              }
              if (typeof window !== 'undefined') {
                window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handleGuessResult);
              }
            };
          }
        : deferForSharedSet
          ? (onEngage) => {
              releaseDeferredBannerRef.current = onEngage;
              const handleScroll = () => {
                if (
                  typeof window !== 'undefined' &&
                  window.scrollY > CONSENT_BANNER_SCROLL_THRESHOLD_PX
                ) {
                  releaseDeferredBannerRef.current = null;
                  window.removeEventListener('scroll', handleScroll);
                  onEngage();
                }
              };
              if (typeof window !== 'undefined') {
                window.addEventListener('scroll', handleScroll, { passive: true });
              }
              return () => {
                if (releaseDeferredBannerRef.current === onEngage) {
                  releaseDeferredBannerRef.current = null;
                }
                if (typeof window !== 'undefined') {
                  window.removeEventListener('scroll', handleScroll);
                }
              };
            }
          : undefined,
    });

    return () => {
      stopBanner();
      stopSync();
      unsubscribe();
    };
  }, []);

  // Ruling 279: A (#13103) + Decision 613: A: if a visitor arrived on a shared
  // set and opens a second page without scrolling first, release the deferred
  // consent banner. Moving from `/guess/start` -> `/guess` keeps it held until
  // the first result; leaving `/guess/*` to a non-game page releases it.
  useEffect(() => {
    if (!shouldReleaseDeferredBannerOnRouteChange(initialPathnameRef.current, pathname)) {
      return;
    }
    if (releaseDeferredBannerRef.current) {
      const release = releaseDeferredBannerRef.current;
      releaseDeferredBannerRef.current = null;
      release();
    }
  }, [pathname]);

  // Return-visit bookkeeping. Runs on EVERY visit: it previously sat after an
  // early `return` in the consent effect, so it silently never ran for a
  // first-time visitor. The `return_visit` event itself is still subject to the
  // consent gate in `trackEvent`, so this emits nothing before a grant.
  useEffect(() => {
    try {
      const lastVisit = localStorage.getItem('bainluck_last_visit');
      const sessionCount = parseInt(localStorage.getItem('bainluck_session_count') || '0', 10) + 1;
      localStorage.setItem('bainluck_session_count', String(sessionCount));
      const now = new Date().toISOString().split('T')[0];

      // Queue 310 Item 1 — `session_open`, the first-session depth cut.
      // Deliberately folded into THIS effect rather than a new one: it is the
      // effect that already owns the session counter, and two effects both
      // incrementing it would double-count on any remount (StrictMode, a
      // provider re-mount) and silently corrupt `session_number` for everyone.
      // Read `bainluck_last_visit` BEFORE the write below, or every session
      // looks like a first session.
      const isFirstSession = !lastVisit && sessionCount === 1;
      let firstSeen = localStorage.getItem('bainluck_first_seen');
      if (!firstSeen) {
        firstSeen = now;
        localStorage.setItem('bainluck_first_seen', firstSeen);
      }
      trackEvent('session_open', {
        is_first_session: isFirstSession,
        session_number: sessionCount,
        first_seen_date: firstSeen,
      }, { immediate: true });

      localStorage.setItem('bainluck_last_visit', now);
      if (lastVisit && lastVisit !== now) {
        const daysSince = Math.round(
          (new Date(now).getTime() - new Date(lastVisit).getTime()) / 86400000
        );
        if (daysSince > 0) {
          trackEvent('return_visit', {
            days_since_last: daysSince,
            session_number: sessionCount,
          }, { immediate: true });
        }
      }
    } catch { /* localStorage unavailable */ }
  }, []);

  // SEARCH funnel step 4 (measurement_spec §2): the "Lisa metric". When the route
  // changes to a non-search destination and a fresh search-click breadcrumb exists,
  // emit `destination_engaged` once the user engages (first scroll, or a >=4s dwell).
  // The breadcrumb is consumed immediately so a bounce (navigating away before
  // engaging) correctly yields no event, and engagement is only ever attributed to
  // the FIRST destination after the click.
  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (!pathname || pathname.startsWith('/search')) return;

    let raw: string | null = null;
    try {
      raw = sessionStorage.getItem(SEARCH_DEST_KEY);
    } catch {
      return;
    }
    if (!raw) return;

    try {
      sessionStorage.removeItem(SEARCH_DEST_KEY);
    } catch { /* ignore */ }

    let crumb: SearchDestCrumb;
    try {
      crumb = JSON.parse(raw) as SearchDestCrumb;
    } catch {
      return;
    }
    if (Date.now() - (crumb.ts || 0) > SEARCH_DEST_MAX_AGE_MS) return;

    const start = Date.now();
    let fired = false;
    const fire = () => {
      if (fired) return;
      fired = true;
      trackEvent('destination_engaged', {
        query: crumb.query,
        result_type: crumb.result_type,
        result_id: crumb.result_id,
        rank: crumb.rank,
        dwell_ms: Date.now() - start,
        surface: 'search',
      }, { immediate: true });
    };

    const timer = window.setTimeout(fire, 4000);
    const onScroll = () => fire();
    window.addEventListener('scroll', onScroll, { passive: true, once: true });

    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('scroll', onScroll);
    };
  }, [pathname]);

  // Handle consent change. ONE UI PATH (L2-222 Item 2): every grant, decline and
  // revoke — banner, dismiss, and the Preferences control — routes through
  // `applyTelemetryChange`, which persists through the single writer and then
  // hard-reloads if (and only if) providers are actually live and the denial
  // verifiably persisted.
  //
  // The banner used to call `setTelemetryConsent` directly, skipping the
  // planner. That was survivable only because the banner is normally raised
  // before anything has been granted; the moment a Decline lands on a page where
  // providers ARE running — another tab's grant syncing in, a re-raised banner —
  // it left them running while reporting the choice as applied. Two paths to the
  // same decision is one path too many.
  const setConsent = useCallback((level: 'all' | 'analytics' | 'none') => {
    applyTelemetryChange(level);
    setConsentState(level);
    setShowConsentBanner(false);
  }, []);

  // Dismiss banner = explicit denial, through the same one path.
  const dismissBanner = useCallback(() => {
    applyTelemetryChange('none');
    setConsentState('none');
    setShowConsentBanner(false);
  }, []);

  // Track event wrapper
  const track = useCallback(<E extends AnalyticsEventName>(
    eventName: E,
    params: AnalyticsEventMap[E]
  ) => {
    trackEvent(eventName, params);
  }, []);

  // Page view wrapper
  const pageView = useCallback((params: AnalyticsEventMap['page_view']) => {
    trackPageView(params);
  }, []);

  // Set user wrapper
  const setUser = useCallback((userId: string | undefined) => {
    setUserId(userId);
    if (userId) {
      setUserProperties({ login_status: 'logged_in' });
    } else {
      setUserProperties({ login_status: 'anonymous' });
    }
  }, []);

  // Set properties wrapper
  const setProperties = useCallback((properties: Partial<UserProperties>) => {
    setUserProperties(properties);
  }, []);

  // Record event wrapper
  const recordEvent = useCallback((eventId: number, sport?: string) => {
    recordEventViewed(eventId, sport);
  }, []);

  // Record filter wrapper
  const recordFilter = useCallback(() => {
    recordFilterUsed();
  }, []);

  // Record chart wrapper
  const recordChart = useCallback(() => {
    recordChartViewed();
  }, []);

  const value: AnalyticsContextValue = {
    consent,
    showConsentBanner,
    setConsent,
    dismissBanner,
    track,
    pageView,
    setUser,
    setProperties,
    recordEvent,
    recordFilter,
    recordChart,
  };

  return (
    <AnalyticsContext.Provider value={value}>
      {children}
    </AnalyticsContext.Provider>
  );
}

// ============================================================================
// Hook
// ============================================================================

/**
 * Hook to access analytics context
 */
export function useAnalyticsContext(): AnalyticsContextValue {
  const context = useContext(AnalyticsContext);
  if (!context) {
    throw new Error('useAnalyticsContext must be used within an AnalyticsProvider');
  }
  return context;
}

export default AnalyticsProvider;
