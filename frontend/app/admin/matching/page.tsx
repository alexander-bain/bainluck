"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";

import AdminSectionPage from "@/components/admin/AdminSectionPage";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { adminScreenKey, adminSection, resolveAdminPlace } from "@/lib/adminSections";

import { ADMIN_SCREENS } from "../_views/screens";

const SECTION = adminSection("data");

export default function DataAndMatchingPage() {
  return (
    <Suspense fallback={null}>
      <DataAndMatching />
    </Suspense>
  );
}

function DataAndMatching() {
  const place = resolveAdminPlace(SECTION, useSearchParams());
  const screen = adminScreenKey(SECTION, place);
  usePageTracking({ pageType: "admin_matching", pageTitle: `Admin: ${screen}`, deps: [screen] });
  useScrollDepth({ pageType: "admin_matching" });
  useEngagementTime({ pageType: "admin_matching" });

  const Screen = ADMIN_SCREENS[screen];
  return (
    <AdminSectionPage section={SECTION} place={place}>
      <Screen />
    </AdminSectionPage>
  );
}
