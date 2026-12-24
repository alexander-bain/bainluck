"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";

import AdminSectionPage from "@/components/admin/AdminSectionPage";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { adminScreenKey, adminSection, resolveAdminPlace } from "@/lib/adminSections";

import { ADMIN_SCREENS } from "../_views/screens";

const SECTION = adminSection("content");

export default function ContentQualityPage() {
  return (
    <Suspense fallback={null}>
      <ContentQuality />
    </Suspense>
  );
}

function ContentQuality() {
  const place = resolveAdminPlace(SECTION, useSearchParams());
  const screen = adminScreenKey(SECTION, place);
  usePageTracking({ pageType: "admin_discover_quality", pageTitle: `Admin: ${screen}`, deps: [screen] });
  useScrollDepth({ pageType: "admin_discover_quality" });
  useEngagementTime({ pageType: "admin_discover_quality" });

  const Screen = ADMIN_SCREENS[screen];
  return (
    <AdminSectionPage section={SECTION} place={place}>
      <Screen />
    </AdminSectionPage>
  );
}
