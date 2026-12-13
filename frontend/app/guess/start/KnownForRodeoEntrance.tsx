"use client";

import Link from "next/link";
import { useEffect, useRef, type ReactNode } from "react";

const PULL_DISTANCE = 76;
// Leave room for the site header, bottom tab bar and any consent banner.
const MENU_SCROLL = "max-md:max-h-[calc(100dvh-4.75rem-57px-env(safe-area-inset-bottom)-var(--consent-banner-height,0px))] max-md:overflow-y-auto max-md:overscroll-y-contain";

export default function KnownForRodeoEntrance({ children }: { children: ReactNode }) {
  const menu = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const area = menu.current;
    if (!area) return;
    let pull: { id: number; x: number; y: number; distance: number } | null = null;
    let leaving = false;

    const start = (event: TouchEvent) => {
      const touch = event.touches[0];
      pull = !leaving && area.scrollTop <= 0 && event.touches.length === 1
        ? { id: touch.identifier, x: touch.clientX, y: touch.clientY, distance: 0 }
        : null;
    };

    function move(event: TouchEvent) {
      if (!pull) return;
      const touch = event.touches[0];
      if (event.touches.length !== 1 || touch.identifier !== pull.id) {
        pull = null;
        return;
      }
      const x = Math.abs(touch.clientX - pull.x);
      const y = touch.clientY - pull.y;
      if ((y < 0 && -y >= 4) || (x >= 4 && x >= y) || !event.cancelable) {
        pull = null;
        return;
      }
      pull.distance = y;
      if (y >= 4) event.preventDefault();
    }

    const finish = () => {
      const link = area.querySelector<HTMLAnchorElement>("[data-known-for-entry]");
      if (pull && pull.distance >= PULL_DISTANCE && link) {
        leaving = true;
        link.click();
      }
      pull = null;
    };

    function cancel() { pull = null; }

    area.addEventListener("touchstart", start, { passive: true });
    // A React touchmove listener is passive. Cancel just this downward pull so
    // it can end inside the menu without reaching the browser's reload gesture.
    area.addEventListener("touchmove", move, { passive: false });
    area.addEventListener("touchend", finish);
    area.addEventListener("touchcancel", cancel);
    return () => {
      area.removeEventListener("touchstart", start);
      area.removeEventListener("touchmove", move);
      area.removeEventListener("touchend", finish);
      area.removeEventListener("touchcancel", cancel);
    };
  }, []);

  return (
    <div
      ref={menu}
      data-known-for-menu
      className={`relative px-1 ${MENU_SCROLL}`}
    >
      <div className="pb-8">
        {children}
        <Link
          href="/guess/known-for-rodeo"
          prefetch={false}
          data-known-for-entry
          className="sr-only focus:not-sr-only focus:mx-auto focus:my-4 focus:flex focus:min-h-11 focus:w-fit focus:items-center focus:rounded focus:px-4 focus:font-bold focus:text-text-primary focus:underline"
        >
          Play Known For Rodeo
        </Link>
      </div>
    </div>
  );
}
