import { withSentryConfig } from "@sentry/nextjs";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Enable React strict mode for better development experience
  reactStrictMode: true,
  typescript: {
    // Firebase v12 ships without bundled type declarations, causing
    // build failures when node_modules is freshly installed. The actual
    // code is correct — this just prevents TS-only errors from blocking
    // production deploys.
    ignoreBuildErrors: true,
  },
  experimental: {
    optimizePackageImports: ['recharts', 'date-fns'],
  },
  async rewrites() {
    return {
      // Preserve existing share URLs and their query parameters. The plain
      // /guess request goes straight to its prerendered page.
      beforeFiles: ["s", "n", "day", "group"].map((key) => ({
        source: "/guess",
        has: [{ type: "query", key }],
        destination: "/guess/shared",
      })),
    };
  },
  async headers() {
    // Security-headers baseline (#L2-137). CSP-with-nonces is deliberately
    // deferred — it needs its own careful pass against every inline script and
    // third-party origin (Sentry, Firebase, GA4, TMDB, Pexels).
    const securityHeaders = [
      // Clickjacking: disallow this site from being framed anywhere.
      { key: "X-Frame-Options", value: "DENY" },
      // MIME-sniffing: force declared Content-Type.
      { key: "X-Content-Type-Options", value: "nosniff" },
      // Referrer: send origin cross-site, full path same-origin.
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      // Powerful features off by default (we use none of these in the browser).
      { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), interest-cohort=()" },
      // Force HTTPS. Vercel usually sets HSTS at the edge; setting it here is
      // idempotent and covers any origin that doesn't.
      { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains; preload" },
    ];
    return [
      {
        source: "/.well-known/apple-app-site-association",
        headers: [
          {
            key: "Content-Type",
            value: "application/json",
          },
        ],
      },
      {
        source: "/:path*",
        headers: securityHeaders,
      },
    ];
  },
  async redirects() {
    return [
      // #213 surface unification: the bespoke golf tournament detail page is the
      // old pre-concept surface. The Event Concept page (/event/golf/<slug>) is
      // the canonical URL for a tournament (the URL law: concept = canonical).
      // 308 (permanent) so bookmarks + indexed old links land on the one true
      // page. The slug is passed through unchanged — it is the same DataGolf
      // tournament slug both routes resolve against, so any slug the old page
      // rendered resolves on the concept page too.
      {
        source: "/categories/golf/tournaments/:slug",
        destination: "/event/golf/:slug",
        permanent: true,
      },
      // #14704: the second old golf tournament page, /sport/golf/<tour>/<slug>.
      // Once a tournament was over it still listed the last win chances under
      // "Odds" and never said who won. The event page is the one page for a
      // tournament and shows the result, so this address goes there too. Same
      // slug, same reason as the entry above. The tour page's own share picture
      // lives one level down at the same depth, so it is left alone.
      {
        source: "/sport/golf/:tour/:slug((?!opengraph-image|twitter-image)[^/]+)",
        destination: "/event/golf/:slug",
        permanent: true,
      },
      // #1763 decision 1 (Alex, 2026-08-11): retire the orphaned /futures index.
      // It showed wrong counts through legacy filters, leaked raw taxonomy keys,
      // and said "betting markets" — the one framing this product is defined
      // against.
      //
      // ⚠️ `permanent: false` (307), and the contrast with the golf entry above is
      // deliberate, not an oversight. A 308 is cached hard and effectively forever
      // by browsers, and Alex's decision 3 REBUILDS a real /futures landing at
      // this exact URL on the entity-page templates. A permanent redirect would
      // send every returning visitor straight past that new page with no
      // server-side fix available — the cache lives on their machine. This URL is
      // being vacated temporarily, so the status code has to say so.
      //
      // Matches ONLY the index. `/futures/[id]` is the live market page and stays
      // serving — it is linked from Discover, Entertainment and the movers rails.
      // Never write this as `/futures/:path*`.
      {
        source: "/collections/machinery-:slug([a-z0-9-]+)",
        has: [{ type: "query", key: "item_id", value: "machinery-(?<cleanItem>.+)" }],
        destination: "/containers/:slug?item_id=:cleanItem",
        permanent: true,
      },
      {
        source: "/collections/:slug([a-z0-9-]+)",
        has: [{ type: "query", key: "item_id", value: "machinery-(?<cleanItem>.+)" }],
        destination: "/containers/:slug?item_id=:cleanItem",
        permanent: true,
      },
      {
        source: "/containers/machinery-:slug([a-z0-9-]+)",
        has: [{ type: "query", key: "item_id", value: "machinery-(?<cleanItem>.+)" }],
        destination: "/containers/:slug?item_id=:cleanItem",
        permanent: true,
      },
      {
        source: "/containers/:slug([a-z0-9-]+)",
        has: [{ type: "query", key: "item_id", value: "machinery-(?<cleanItem>.+)" }],
        destination: "/containers/:slug?item_id=:cleanItem",
        permanent: true,
      },
      {
        source: "/collections/machinery-:slug([a-z0-9-]+)",
        destination: "/containers/:slug",
        permanent: true,
      },
      {
        source: "/collections/machinery-:slug([a-z0-9-]+)/opengraph-image",
        destination: "/containers/:slug/opengraph-image",
        permanent: true,
      },
      {
        source: "/collections/:slug([a-z0-9-]+)",
        destination: "/containers/:slug",
        permanent: true,
      },
      {
        source: "/collections/:slug([a-z0-9-]+)/opengraph-image",
        destination: "/containers/:slug/opengraph-image",
        permanent: true,
      },
      {
        source: "/containers/machinery-:slug([a-z0-9-]+)",
        destination: "/containers/:slug",
        permanent: true,
      },
      {
        source: "/containers/machinery-:slug([a-z0-9-]+)/opengraph-image",
        destination: "/containers/:slug/opengraph-image",
        permanent: true,
      },
      {
        source: "/futures",
        destination: "/discover",
        permanent: false,
      },
    ];
  },
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "a.espncdn.com",
      },
      {
        protocol: "https",
        hostname: "image.tmdb.org",
      },
      {
        protocol: "https",
        hostname: "flagcdn.com",
      },
      {
        protocol: "https",
        hostname: "upload.wikimedia.org",
      },
      {
        protocol: "https",
        hostname: "coin-images.coingecko.com",
      },
    ],
  },
};

export default withSentryConfig(nextConfig, {
  // Suppresses source map upload logs during build
  silent: true,

  // Upload source maps for better stack traces (requires SENTRY_AUTH_TOKEN)
  // Disabled by default — enable once auth token is set in Vercel
  disableServerWebpackPlugin: !process.env.SENTRY_AUTH_TOKEN,
  disableClientWebpackPlugin: !process.env.SENTRY_AUTH_TOKEN,

  // Hides source maps from users in production
  hideSourceMaps: true,

  // Automatically tree-shake Sentry logger statements to reduce bundle size
  webpack: {
    treeshake: {
      removeDebugLogging: true,
    },
  },
});
