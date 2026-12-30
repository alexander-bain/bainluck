'use client';

/**
 * The reachable telemetry control (L2-220 Item 2 / #1453).
 *
 * BEFORE: the consent banner was the ONLY way to express a choice, and it is
 * shown exactly once — `AnalyticsProvider` only raises it when nothing is
 * stored. So a user who pressed Accept had no way back: the banner never
 * returned, and no other surface could change the decision. "You can change
 * your preferences at any time" (banner copy) was not true.
 *
 * NOW: this section lives on `/preferences` and is linked from the footer of
 * every page, so the choice is reachable after it has been made. Turning
 * analytics off routes through `applyTelemetryChange`, which persists the
 * denial and then hard-reloads when providers are actually running — see
 * `lib/analytics/telemetryRevoke` for why unmounting is not teardown.
 *
 * The copy here states exactly what the code does, including the reload. It
 * makes no legal claim and names no provider the app does not load.
 */

import { useCallback, useEffect, useState } from 'react';
import {
  getTelemetryConsent,
  getConsentPersistence,
  subscribeTelemetryConsent,
  initTelemetryConsent,
  type ConsentLevel,
} from '@/lib/analytics';
import { applyTelemetryChange } from '@/lib/analytics/telemetryRevoke';

/**
 * The status sentence. Pure so the copy contract is directly assertable — this
 * is the surface that must never say "saved" or "off" when neither is true.
 *
 * `notDurable` is the recoverable failure state: the choice IS in force right
 * now, but durable storage refused the write, so it will not survive a reload.
 * Saying "Analytics is OFF" there would be a straightforward lie the moment the
 * user navigates.
 */
export function telemetryStatusText(
  consent: ConsentLevel,
  opts: { hydrated: boolean; notDurable: boolean },
): string {
  if (!opts.hydrated) return 'Checking your saved choice…';
  const isOn = consent === 'all' || consent === 'analytics';
  if (opts.notDurable) {
    return isOn
      ? 'Analytics is ON for this page, but your browser would not save the choice — it will be off again when you reload.'
      : 'Analytics is OFF for this page, but your browser would not save the choice — it may load again when you reload. Private browsing or blocked site storage is the usual cause.';
  }
  if (isOn) {
    return 'Analytics is ON. Google Analytics loads on this site.';
  }
  if (consent === 'none') return 'Analytics is OFF. Google Analytics does not load.';
  return "You haven't chosen yet. Analytics is off until you turn it on.";
}

export function TelemetryPreferences() {
  // `null` until the client has read the persisted choice — the server render
  // must not assert a state it cannot know.
  const [consent, setConsent] = useState<ConsentLevel>(null);
  const [notDurable, setNotDurable] = useState(false);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    const sync = () => {
      setConsent(getTelemetryConsent());
      setNotDurable(getConsentPersistence() === 'unavailable');
    };
    const unsubscribe = subscribeTelemetryConsent(sync);
    initTelemetryConsent();
    sync();
    setHydrated(true);
    return unsubscribe;
  }, []);

  const choose = useCallback((level: 'analytics' | 'none') => {
    // May hard-reload when providers are live AND the denial verifiably
    // persisted; an unverifiable write deliberately keeps the page (a reload
    // would come back up on whatever is actually stored).
    const plan = applyTelemetryChange(level);
    setNotDurable(plan.persistence === 'unavailable');
  }, []);

  const isOn = consent === 'all' || consent === 'analytics';
  const status = telemetryStatusText(consent, { hydrated, notDurable });

  return (
    <section
      id="telemetry"
      aria-labelledby="telemetry-heading"
      className="scroll-mt-20 bg-surface-card rounded-xl border border-surface-border p-4"
    >
      <h2
        id="telemetry-heading"
        className="text-sm font-semibold text-text-secondary uppercase tracking-wide mb-3"
      >
        Privacy &amp; analytics
      </h2>

      <p aria-live="polite" className="text-sm text-text-primary leading-relaxed">
        {status}
      </p>

      <p className="mt-2 text-sm text-text-primary leading-relaxed">
        We count how Bain Luck is used so we can make it better. The detailed
        kind of measuring is on only if you say yes, and you can switch it off.
      </p>

      <p className="mt-2 text-sm text-text-primary leading-relaxed">
        Our ads work differently. If you come from one of our ads on Facebook or
        Instagram, we tell Meta when you play your fifth card, unless you said no.
        Press either button here and we stop.
      </p>

      <p className="mt-2 text-sm text-text-primary leading-relaxed">
        Our web host measures how fast each page loaded and counts visits by
        page, country and kind of device. Neither sets a cookie, reads anything
        from your browser or can recognize you on your next visit.
      </p>

      <div className="mt-4 flex flex-row gap-2 sm:gap-3">
        <button
          type="button"
          onClick={() => choose('analytics')}
          aria-pressed={hydrated && isOn}
          disabled={!hydrated}
          className={`px-4 py-2 text-sm font-medium rounded-lg transition-colors disabled:opacity-50 ${
            hydrated && isOn
              ? 'bg-graphite text-white'
              : 'bg-surface-border text-text-primary hover:bg-charcoal/20'
          }`}
        >
          Allow analytics
        </button>
        <button
          type="button"
          onClick={() => choose('none')}
          aria-pressed={hydrated && !isOn}
          disabled={!hydrated}
          className={`px-4 py-2 text-sm font-medium rounded-lg transition-colors disabled:opacity-50 ${
            hydrated && !isOn
              ? 'bg-graphite text-white'
              : 'bg-charcoal/10 text-text-secondary hover:bg-charcoal/20'
          }`}
        >
          Turn analytics off
        </button>
      </div>

      <p className="mt-3 text-sm text-text-primary">
        More detail on our{" "}
        <a
          href="/privacy"
          className="text-accent-brand underline hover:text-text-secondary"
        >
          Privacy page
        </a>
        .
      </p>
    </section>
  );
}

export default TelemetryPreferences;
