import { useEffect, useState } from "react";
import { pacificTodayPackId } from "@/lib/guess/storage";

export default function usePacificDay(): string | null {
  const [day, setDay] = useState<string | null>(null);
  useEffect(() => {
    if (typeof window === "undefined" || typeof document === "undefined") return;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = () => {
      clearTimeout(timer);
      setDay(pacificTodayPackId());
      // Pacific midnight always falls on the hour, including either side of DST.
      const hour = 60 * 60 * 1000;
      timer = setTimeout(refresh, hour - (Date.now() % hour));
    };
    refresh();
    window.addEventListener("pageshow", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("pageshow", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);
  return day;
}
