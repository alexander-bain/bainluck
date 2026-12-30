import type { NextRequest } from "next/server";

import { newAdminAddress } from "@/lib/adminSections";

/**
 * Old admin addresses (#16556). Twenty-two pages became six, and a bookmark to
 * one that moved lands on the exact tab that replaced it.
 *
 * Each old address keeps a folder of its own beside this file, holding only a
 * `route.ts`, so an address that never existed still gets the site's "not found".
 *
 * A real HTTP redirect, not a page that redirects: the admin sign-in wrapper
 * draws nothing on the server, so a page would answer 200 and wait for
 * JavaScript. It is temporary (307) because browsers keep a permanent one for
 * good, and relative so it works on every host the site runs on.
 */
export function GET(request: NextRequest): Response {
  const { pathname, searchParams } = request.nextUrl;
  const to = newAdminAddress(pathname.split("/").pop() ?? "", searchParams) ?? "/admin";
  return new Response(null, { status: 307, headers: { Location: to } });
}
