"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { recordReminderArrival } from "@/lib/funnelCount";

export default function ReminderArrivalTracker() {
  const pathname = usePathname();

  useEffect(() => {
    if (typeof window === "undefined") return;
    recordReminderArrival({
      pathname: pathname || window.location.pathname || "",
      search: window.location.search || "",
    });
  }, [pathname]);

  return null;
}
