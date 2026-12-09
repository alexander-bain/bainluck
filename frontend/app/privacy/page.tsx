"use client";

import { SHOW_WEBSITE_DAILY_EMAIL_REMINDER } from "@/app/guess/BackTomorrowChecklist";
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
          Last updated: December 4, 2026
        </p>
      </header>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-text-primary">
          The short version
        </h2>
        <ul className="space-y-2 text-base text-text-primary leading-relaxed list-disc pl-5">
          <li>You can use Bain Luck without an account.</li>
          <li>
            Sign in and what you follow and your game history go with you from
            phone to laptop. You sign in with Google or Apple, so there is no
            password to make.
          </li>
          <li>
            We count how Bain Luck is used so we can make it better. The
            detailed kind of measuring is on only if you say yes, and you can
            switch it off.
          </li>
          <li>Delete your account whenever you like.</li>
          <li>We never sell information about you.</li>
        </ul>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-text-primary">
          What Bain Luck is
        </h2>
        <p className="text-base text-text-primary leading-relaxed">
          Bain Luck shows what the world thinks will happen as one percentage
          you can read at a glance: sports, politics, the economy,
          entertainment, weather and more.
        </p>
        <div className="bg-surface-card border border-surface-border rounded-xl p-4">
          <p className="text-base text-text-primary leading-relaxed">
            This is NOT a gambling product. We show you one clean number,
            thoughtfully blended from algorithms, prediction markets, and
            sportsbooks. Nothing to bet, nothing to buy.
          </p>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold text-text-primary">
          If you never sign in
        </h2>
        <p className="text-base text-text-primary leading-relaxed">
          Here is what is kept when you use Bain Luck without an account.
        </p>
        <p className="text-base text-text-primary leading-relaxed">
          <strong className="font-semibold text-text-primary">
            Kept on your own device.
          </strong>{" "}
          The daily game keeps your place, your guesses, your ratings and any
          name you typed for a board in your browser&apos;s storage, or in the
          app&apos;s storage on an iPhone. The topics you picked for Discover
          are kept there too. So is the first-day guess about whether you will
          be back tomorrow. So are a few small notes that stop us counting you
          twice: the first day you opened Bain Luck, which steps you have
          already been counted for, and the campaign name from the link you
          first followed, if it carried one. The first two stay on your device
          and are never sent to us. The campaign name is sent with the anonymous
          counts described below; it names a link, not you. Clearing the
          site&apos;s data, or deleting the app, removes them.
        </p>
        <div className="space-y-3">
          <h3 className="text-base font-semibold text-text-primary">
            Kept on our servers.
          </h3>
          <ul className="space-y-3 text-base text-text-primary leading-relaxed list-disc pl-5">
            <li>
              <strong className="font-semibold text-text-primary">
                A board entry, only if you save one.
              </strong>{" "}
              When you finish a game and add it to a group board, we keep the
              name you typed, your answers and your times. Anyone with that
              board&apos;s link can see the name and the score. Nothing about
              your phone or network address is kept with it. If you are signed
              in, the entry is linked to the play saved on your account; for a
              guest it is linked to nothing.
            </li>
            <li>
              <strong className="font-semibold text-text-primary">
                Totals for ratings.
              </strong>{" "}
              When you rate a card, a total goes up by one. The rating is not
              stored as yours.
            </li>
            <li>
              <strong className="font-semibold text-text-primary">
                A short-lived marker against repeat ratings.
              </strong>{" "}
              To stop one person rating a card a hundred times, we keep a
              scrambled marker made from your network address and a secret that
              changes every day. It is gone within 26 hours.
            </li>
            <li>
              <strong className="font-semibold text-text-primary">
                Anonymous counts.
              </strong>{" "}
              When you reach certain steps, such as arriving, answering a first
              card, finishing the game, following something or coming back the
              next day, a counter for that day goes up by one. The message that
              does this says which step, which day, which of three ways you came
              in, a campaign name if the link you followed carried one, and which
              version of the app. It carries no cookie, no account and nothing
              that identifies your phone. For the daily game we also count plays
              by the first day played and the number of days since. Because
              nothing in these counts points to a person, they run for everyone,
              whether or not you accepted analytics.
            </li>
            <li>
              <strong className="font-semibold text-text-primary">
                Request logs.
              </strong>{" "}
              Like any website, our servers record the network address a request
              came from and what was asked for. We keep these logs for 90 days
              to keep the service running and to stop abuse.
            </li>
            <li>
              <strong className="font-semibold text-text-primary">
                A random session code.
              </strong>{" "}
              The first time you use Discover, your browser or the app makes up
              a random code and sends it with Discover and search requests, so
              we can count what gets seen without knowing who saw it. It is not
              your name or your email. With that code we keep what you do on
              Discover: which cards you were shown, opened or shared, any
              prediction you make on a card, and a challenge you send or accept.
              Likes and dismissals are not kept with it: liking a card asks you
              to sign in, and a card you dismiss is hidden on your device for
              that visit. If you send a bug report, or turn notifications on
              without an account, the report or your phone&apos;s notification
              address is kept with the code too.
            </li>
            <li>
              <strong className="font-semibold text-text-primary">
                What you type in search.
              </strong>{" "}
              We keep each search with that session code, or with your account
              if you are signed in: the words, how many results came back and
              which came first. We use it to make search better.
            </li>
          </ul>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold text-text-primary">If you sign in</h2>
        <p className="text-base text-text-primary leading-relaxed">
          Signing in is optional. It lets what you follow and what you play move
          with you between devices. Here is everything we keep with an account.
        </p>
        <ul className="space-y-3 text-base text-text-primary leading-relaxed list-disc pl-5">
          <li>
            <strong className="font-semibold text-text-primary">
              Who you are.
            </strong>{" "}
            Your email address, your name and the address of your profile
            picture, as Google or Apple give them to us when you sign in. We
            never see your password, contacts, calendar or files.
          </li>
          <li>
            <strong className="font-semibold text-text-primary">
              What you follow.
            </strong>{" "}
            The teams, leagues and markets you follow or pin, and the topics you
            picked for Discover.
          </li>
          <li>
            <strong className="font-semibold text-text-primary">
              What you do in the game.
            </strong>{" "}
            The ratings you give cards, the predictions you make on Discover,
            and your plays and streaks.
          </li>
          <li>
            <strong className="font-semibold text-text-primary">
              A guess about tomorrow, on your first day.
            </strong>{" "}
            When you finish your first game we show a playful chance that you
            will be back tomorrow, and the next day we tell you whether we were
            right. It comes from how often first-day players have come back
            before and how far you got in today&apos;s game. Until then the
            number is kept on your device. If you are signed in we also keep it
            with your account, so we can check how good our guesses are.
          </li>
          <li>
            <strong className="font-semibold text-text-primary">
              A notification address for your phone.
            </strong>{" "}
            Only if you turn notifications on. Turning them off in Settings
            stops them.
          </li>
          <li>
            <strong className="font-semibold text-text-primary">
              Answers you give as an invited helper.
            </strong>{" "}
            If we invite you to help us judge cards and you accept, the answers
            you give are kept with your account. Only the owner of Bain Luck
            sees them by person.
          </li>
          {SHOW_WEBSITE_DAILY_EMAIL_REMINDER && (
            <li>
              <strong className="font-semibold text-text-primary">
                The daily email, if you ask for it,
              </strong>{" "}
              and what you open and tap in it.
            </li>
          )}
        </ul>
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold text-text-primary">
          Analytics, reports and models
        </h2>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Analytics you choose
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            If you say yes at the banner, Google Analytics records how the site
            and the app are used: pages opened, how far you scroll, how long
            you stay and what you tap. No name or email is sent with it. If you
            say no, none of it loads. You can change your answer at any time
            from &quot;Privacy choices&quot; at the foot of any page, or in
            Preferences.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Two measurements that run for everyone
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            Our web host measures how fast each page loaded and counts visits by
            page, country and kind of device. Neither sets a cookie, reads
            anything from your browser or can recognize you on your next visit.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Bug reports
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            When you send a bug report, and only then, it includes your device
            model, system version, app version, kind of connection, the page you
            were on and a screenshot. We use it to fix the problem.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Crash and error reports
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            If the iPhone app crashes, a crash report is sent to our
            crash-report service with the device model, the system version and
            what the app was doing. If you are signed in, your account&apos;s
            number is attached so we can find the fault. Errors on the website
            and our servers go to our error-report service with the page
            address, the error and timings.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Where a model writes or reads
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            Some words in Bain Luck are written by an AI model, such as the daily
            game&apos;s cards and short descriptions of markets. Those models
            are sent a market&apos;s public details and nothing about you. Each
            night a model also reads totals, such as how many people played and
            how many came back, to tune the guess about tomorrow. It never
            reads any one person&apos;s record.
          </p>
        </div>
      </section>

      <section className="space-y-6">
        <h2 className="text-xl font-bold text-text-primary">The rest</h2>

        <div className="space-y-3">
          <h3 className="text-base font-semibold text-text-primary">
            What we never collect
          </h3>
          <ul className="space-y-2 text-base text-text-primary leading-relaxed list-disc pl-5">
            <li>
              Your precise location. We never ask for it. Our web host works
              out a country from your network address for its visit count, and
              nothing finer is kept.
            </li>
            <li>Your contacts, photos, calendar or health data.</li>
            <li>Payment details. There is nothing to buy.</li>
          </ul>
          <p className="text-base text-text-primary leading-relaxed">
            We never sell or rent information about you.
          </p>
        </div>

        <div className="space-y-3">
          <h3 className="text-base font-semibold text-text-primary">
            Who else handles data for us
          </h3>
          <div className="overflow-x-auto bg-surface-card border border-surface-border rounded-xl">
            <table className="w-full text-left border-collapse text-sm text-text-primary">
              <thead>
                <tr className="border-b border-surface-border bg-surface-elevated">
                  <th className="py-3 px-4 font-semibold">Service</th>
                  <th className="py-3 px-4 font-semibold">What it does for us</th>
                  <th className="py-3 px-4 font-semibold">What it receives</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-surface-border">
                <tr>
                  <td className="py-3 px-4 font-medium">
                    Google (Firebase sign-in)
                  </td>
                  <td className="py-3 px-4">
                    Signs you in with Google or Apple
                  </td>
                  <td className="py-3 px-4">Your sign-in, when you sign in</td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">Google Analytics</td>
                  <td className="py-3 px-4">
                    Usage measurement, only with your yes
                  </td>
                  <td className="py-3 px-4">
                    Usage events, no name or email
                  </td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">
                    A crash-report service
                  </td>
                  <td className="py-3 px-4">
                    Crash reports from the iPhone app
                  </td>
                  <td className="py-3 px-4">
                    Device model, system version, the crash
                  </td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">
                    An error-report service
                  </td>
                  <td className="py-3 px-4">
                    Error reports from the website and servers
                  </td>
                  <td className="py-3 px-4">Page address, error, timings</td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">Our web host</td>
                  <td className="py-3 px-4">
                    Hosts the website; page speed and visit counts
                  </td>
                  <td className="py-3 px-4">Ordinary web requests</td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">Our server host</td>
                  <td className="py-3 px-4">Hosts our servers and database</td>
                  <td className="py-3 px-4">
                    Everything described on this page
                  </td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">Our log store</td>
                  <td className="py-3 px-4">
                    Holds our servers&apos; request logs
                  </td>
                  <td className="py-3 px-4">
                    Network address and what was asked for
                  </td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">Apple</td>
                  <td className="py-3 px-4">Delivers notifications</td>
                  <td className="py-3 px-4">
                    Your phone&apos;s notification address
                  </td>
                </tr>
                <tr>
                  <td className="py-3 px-4 font-medium">AI model providers</td>
                  <td className="py-3 px-4">
                    Write some of the words you read
                  </td>
                  <td className="py-3 px-4">
                    A market&apos;s public details, nothing about you
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="text-base text-text-primary leading-relaxed">
            The numbers themselves come from public sources we read: prediction
            markets and sportsbooks. Pictures and film details come from Pexels
            and TMDB. We send none of them anything about you. Your browser loads
            some pictures straight from Pexels and TMDB, as it would on any
            website.
          </p>
        </div>

        <div className="space-y-3">
          <h3 className="text-base font-semibold text-text-primary">
            How long we keep things
          </h3>
          <ul className="space-y-2 text-base text-text-primary leading-relaxed list-disc pl-5">
            <li>Your account and what goes with it: until you delete it.</li>
            <li>A board entry you saved: for as long as its board exists.</li>
            <li>Request logs: 90 days.</li>
            <li>The marker against repeat ratings: 26 hours.</li>
            <li>Analytics you agreed to: as set in Google Analytics.</li>
          </ul>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Deleting your data
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            You can delete your account from My Stuff in the app, or by writing
            to{" "}
            <a
              href="mailto:privacy@bainluck.com"
              className="text-accent-brand underline hover:no-underline"
            >
              privacy@bainluck.com
            </a>
            . That removes your account, what you follow, your ratings and
            predictions, your first-day guess and your phone&apos;s notification
            address. It cannot be undone. A board entry saved under a name you
            typed is not tied to your account.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">Children</h3>
          <p className="text-base text-text-primary leading-relaxed">
            Bain Luck is not directed at children under 13, or under 16 in the
            European Economic Area. We do not knowingly collect personal
            information from children. If you believe a child has given us
            personal information, write to{" "}
            <a
              href="mailto:privacy@bainluck.com"
              className="text-accent-brand underline hover:no-underline"
            >
              privacy@bainluck.com
            </a>{" "}
            and we will delete it.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Your rights
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            Depending on where you live, you may have the right to see what we
            hold about you, to correct it, to delete it, to object to how we use
            it, or to take a copy with you. Write to{" "}
            <a
              href="mailto:privacy@bainluck.com"
              className="text-accent-brand underline hover:no-underline"
            >
              privacy@bainluck.com
            </a>{" "}
            and we will answer within 30 days.
          </p>
        </div>

        <div className="space-y-2">
          <h3 className="text-base font-semibold text-text-primary">
            Changes to this page
          </h3>
          <p className="text-base text-text-primary leading-relaxed">
            When we change this page we change the date at the top.
          </p>
        </div>

        <div className="space-y-2 pb-8">
          <h3 className="text-base font-semibold text-text-primary">Contact</h3>
          <p className="text-base text-text-primary leading-relaxed">
            <a
              href="mailto:privacy@bainluck.com"
              className="text-accent-brand underline hover:no-underline"
            >
              privacy@bainluck.com
            </a>
          </p>
        </div>
      </section>
    </div>
  );
}
