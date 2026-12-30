"use client";

import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";

export default function PrivacyPage() {
  usePageTracking({ pageType: "privacy", pageTitle: "Privacy" });
  useScrollDepth({ pageType: "privacy" });
  useEngagementTime({ pageType: "privacy" });

  return (
    <div className="max-w-3xl mx-auto space-y-8 px-4 py-6">
      <header className="space-y-2 pb-6 border-b border-surface-border">
        <h1 className="text-title-1 text-text-primary">Privacy</h1>
        <p className="text-base text-text-primary">
          Updated December 2026
        </p>
      </header>

      <p className="text-base text-text-primary leading-relaxed">
        Bain Luck shows what the world thinks will happen, as one clear
        percentage. You can use it without an account.
      </p>

      <section className="space-y-3">
        <h2 className="text-xl font-bold text-text-primary">What we keep</h2>
        <ul className="space-y-2 text-base text-text-primary leading-relaxed list-disc pl-5">
          <li>
            If you sign in: your name and email from Apple or Google, and what
            you do with your account, such as what you follow, your settings,
            and your games and scores.
          </li>
          <li>
            If you play: your answers, your score, and the name shown with it.
            Scores on a board can be seen by other people.
          </li>
          <li>If you ask for them: notifications and email.</li>
          <li>
            If you write to us or send a report: what you send, including any
            picture.
          </li>
          <li>
            As most apps and sites do: usage and device information, crash
            reports and server logs.
          </li>
        </ul>
      </section>

      <section className="space-y-3">
        <h2 className="text-xl font-bold text-text-primary">
          What we use it for
        </h2>
        <p className="text-base text-text-primary leading-relaxed">
          To run Bain Luck, improve it, and tell people about it. We keep
          information for as long as we need it for that.
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-xl font-bold text-text-primary">Who helps us</h2>
        <p className="text-base text-text-primary leading-relaxed">
          Other companies help us run, measure and promote Bain Luck, such as
          hosting, sign-in, analytics, notifications, email and AI services.
          They handle information for that work.
        </p>
        <p className="text-base text-text-primary leading-relaxed">
          If you come from one of our ads on Facebook or Instagram, we tell Meta
          when you play your fifth card, so it can show our ads to people who
          like to play. We do not send your answers, name or email. Meta&apos;s
          code also collects your IP address, browser and device details and the
          page address, and uses cookies. Meta may use this to measure ads and
          choose who sees them, on its own apps and elsewhere.
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-xl font-bold text-text-primary">Your choices</h2>
        <p className="text-base text-text-primary leading-relaxed">
          You can turn notifications and email off. To delete your account or
          ask about your information, write to us. Where you live may give you
          more rights; write to us for those too.
        </p>
        <p className="text-base text-text-primary leading-relaxed">
          If you do not want us to tell Meta, press Decline on the privacy notice
          before your fifth card, or press either button in{" "}
          <a
            href="/preferences#telemetry"
            className="text-accent-brand underline hover:no-underline"
          >
            Privacy choices
          </a>
          . If your browser asks sites not to track or share, we do not tell Meta.
          For ads across other sites, see{" "}
          <a
            href="https://www.aboutads.info/choices"
            className="text-accent-brand underline hover:no-underline"
          >
            aboutads.info/choices
          </a>
          .
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-xl font-bold text-text-primary">Children</h2>
        <p className="text-base text-text-primary leading-relaxed">
          Bain Luck is not for children under 13.
        </p>
      </section>

      <section className="space-y-3 pb-8">
        <h2 className="text-xl font-bold text-text-primary">Contact</h2>
        <p className="text-base text-text-primary leading-relaxed">
          <a
            href="mailto:privacy@bainluck.com"
            className="text-accent-brand underline hover:no-underline"
          >
            privacy@bainluck.com
          </a>
        </p>
      </section>
    </div>
  );
}
