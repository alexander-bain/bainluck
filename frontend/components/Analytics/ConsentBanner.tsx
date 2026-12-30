'use client';

import { useEffect, useRef, useState } from 'react';
import { useAnalyticsContext } from './AnalyticsProvider';
import { isMetaAdVisit, noteMetaNoticeShown, rememberMetaAccepted } from '@/lib/metaAdVisit';

/**
 * GDPR/Privacy Consent Banner
 *
 * Displays a non-intrusive banner at the bottom of the screen
 * asking users for consent to track analytics.
 *
 * Supports three consent levels:
 * - All: Analytics, and telling Meta when a visitor from our ads plays card 5
 * - Analytics only: Just analytics, no ad tracking
 * - None: No tracking (still allows site to function)
 */
export function ConsentBanner() {
  const { showConsentBanner, setConsent, dismissBanner } = useAnalyticsContext();
  const [showDetails, setShowDetails] = useState(false);
  const bannerRef = useRef<HTMLDivElement | null>(null);
  // The banner only ever draws in the browser, after the first effects.
  const fromMetaAd = showConsentBanner && isMetaAdVisit();

  useEffect(() => {
    if (fromMetaAd) noteMetaNoticeShown();
  }, [fromMetaAd]);

  useEffect(() => {
    const root = typeof document !== 'undefined' ? document.documentElement : null;
    if (!root) return;
    if (!showConsentBanner) {
      root.style.setProperty('--consent-banner-height', '0px');
      return;
    }
    const updateHeight = () => {
      const el = bannerRef.current;
      const height = el ? Math.ceil(el.getBoundingClientRect().height) : 0;
      root.style.setProperty('--consent-banner-height', `${height}px`);
    };
    updateHeight();
    const observer =
      typeof ResizeObserver !== 'undefined' && bannerRef.current
        ? new ResizeObserver(() => updateHeight())
        : null;
    if (observer && bannerRef.current) {
      observer.observe(bannerRef.current);
    }
    return () => {
      observer?.disconnect();
      root.style.setProperty('--consent-banner-height', '0px');
    };
  }, [showConsentBanner, showDetails]);

  if (!showConsentBanner) {
    return null;
  }

  return (
    <div
      ref={bannerRef}
      className="fixed bottom-[calc(57px+env(safe-area-inset-bottom))] md:bottom-4 left-0 right-0 z-[100] px-2 pb-1 sm:p-4 animate-slide-up"
      data-testid="consent-banner"
    >
      <div
        className="max-w-4xl mx-auto bg-surface-card rounded-xl shadow-2xl border border-surface-border overflow-hidden flex flex-col max-h-[calc(100dvh-73px-env(safe-area-inset-bottom))] md:max-h-none"
        data-testid="consent-banner-card"
      >
        {/* Main Banner — one slim horizontal row directly above BottomNav + safe-area inset on phones (#14729 Row 1) */}
        <div className="px-3 py-2 sm:p-6 flex flex-col min-h-0">
          <div className="flex flex-row items-center justify-between flex-wrap gap-x-2 gap-y-2 sm:flex-nowrap sm:items-start sm:gap-4 shrink-0">
            {/* Icon and Text */}
            <div className="min-w-fit max-w-full flex-1">
              <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 sm:mb-2">
                <span className={`text-sm sm:text-xl shrink-0 ${fromMetaAd ? 'hidden sm:inline' : ''}`} aria-hidden="true">🍪</span>
                <h3 className={`${fromMetaAd ? 'text-[11px]' : 'text-xs'} sm:text-base font-semibold text-text-primary break-words`}>
                  <span className="sm:hidden">{fromMetaAd ? 'We tell Meta you played' : 'Privacy'}</span>
                  <span className="hidden sm:inline">We value your privacy</span>
                </h3>
                <button
                  type="button"
                  onClick={() => setShowDetails(!showDetails)}
                  aria-expanded={showDetails}
                  data-testid="consent-mobile-details-toggle"
                  className="sm:hidden px-2 py-1 text-[11px] font-medium text-accent-brand underline underline-offset-2 shrink-0"
                >
                  {showDetails ? 'Hide' : 'Details'}
                </button>
              </div>
              <p className="text-xs sm:text-sm text-text-secondary leading-relaxed hidden sm:block">
                We use cookies and similar technologies to understand how you use Bain Luck
                and improve your experience. You can choose which types of tracking to allow.
                {fromMetaAd &&
                  ' You came from one of our ads, so we also tell Meta when you play your fifth card, unless you press Decline.'}
              </p>
              <button
                type="button"
                onClick={() => setShowDetails(!showDetails)}
                aria-expanded={showDetails}
                className="hidden sm:inline-block mt-2 text-sm text-blue-600 hover:text-blue-700 underline underline-offset-2"
              >
                {showDetails ? 'Hide details' : 'Learn more'}
              </button>
            </div>

            {/* Buttons */}
            <div className="flex flex-row flex-wrap items-center gap-1.5 sm:gap-3 ml-auto max-w-full">
              <button
                onClick={() => setConsent('none')}
                className="px-2.5 sm:px-4 py-1.5 sm:py-2 text-xs sm:text-sm font-medium text-text-secondary bg-charcoal/10 hover:bg-charcoal/20 rounded-lg transition-colors"
              >
                Decline
              </button>
              <button
                onClick={() => setConsent('analytics')}
                className="px-3 sm:px-4 py-1.5 sm:py-2 text-xs sm:text-sm font-medium text-text-primary bg-surface-border hover:bg-charcoal/20 rounded-lg transition-colors hidden sm:block"
              >
                Analytics only
              </button>
              <button
                onClick={() => {
                  // Only a yes given with the Meta wording on screen covers it.
                  if (fromMetaAd || showDetails) rememberMetaAccepted();
                  setConsent('all');
                }}
                className="px-2.5 sm:px-4 py-1.5 sm:py-2 text-xs sm:text-sm font-medium text-white bg-graphite hover:bg-ink rounded-lg transition-colors"
              >
                Accept
              </button>
            </div>
          </div>

          {/* Details Section */}
          {showDetails && (
            <div
              className="mt-3 sm:mt-4 pt-3 sm:pt-4 border-t border-surface-border overflow-y-auto overscroll-contain min-h-0"
              data-testid="consent-details-panel"
            >
              <div className="grid gap-4 sm:grid-cols-2">
                {/* Essential */}
                <div className="p-3 bg-charcoal/5 rounded-lg">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="w-2 h-2 rounded-full bg-emerald-500"></span>
                    <span className="text-sm font-medium text-text-primary">Essential</span>
                    <span className="text-xs text-text-secondary">(Always on)</span>
                  </div>
                  <p className="text-xs text-text-secondary">
                    Required for the site to function. Includes your consent preferences
                    and basic functionality, plus two Vercel measurements that set no
                    cookie and carry no identifier: Speed Insights (how fast each page
                    rendered) and Web Analytics (an anonymous count of visits). Both run
                    whatever you choose here.
                  </p>
                </div>

                {/* Analytics */}
                <div className="p-3 bg-charcoal/5 rounded-lg">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="w-2 h-2 rounded-full bg-blue-500"></span>
                    <span className="text-sm font-medium text-text-primary">Analytics</span>
                  </div>
                  <p className="text-xs text-text-secondary">
                    Helps us understand how you use the site so we can improve it.
                    This is Google Analytics, with anonymized data. Decline and it
                    never loads.
                  </p>
                </div>

                {/* Ads (ruling 924) */}
                <div className="p-3 bg-charcoal/5 rounded-lg">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="w-2 h-2 rounded-full bg-purple-500"></span>
                    <span className="text-sm font-medium text-text-primary">Ads</span>
                  </div>
                  <p className="text-xs text-text-secondary">
                    If you come from one of our ads on Facebook or Instagram, we tell
                    Meta when you play your fifth card, so it can show our ads to people
                    who like to play. Meta&apos;s code also collects your IP address, browser and
                    device details and the page address, and uses cookies. Press
                    Decline before then, and it does not load.
                  </p>
                </div>

                {/* Cross-platform */}
                <div className="p-3 bg-charcoal/5 rounded-lg">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="w-2 h-2 rounded-full bg-amber-500"></span>
                    <span className="text-sm font-medium text-text-primary">Cross-platform</span>
                  </div>
                  <p className="text-xs text-text-secondary">
                    If you log in, we connect your activity across web and mobile
                    to provide a seamless experience.
                  </p>
                </div>
              </div>

              <p className="mt-4 text-xs text-text-muted">
                You can change your preferences at any time. Your choice will be saved
                and remembered for future visits. For more information, see our{' '}
                <a href="/privacy" className="underline hover:text-text-secondary">
                  Privacy Policy
                </a>
                .
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Animation styles */}
      <style jsx>{`
        @keyframes slide-up {
          from {
            transform: translateY(100%);
            opacity: 0;
          }
          to {
            transform: translateY(0);
            opacity: 1;
          }
        }
        .animate-slide-up {
          animation: slide-up 0.3s ease-out;
        }
      `}</style>
    </div>
  );
}

export default ConsentBanner;
