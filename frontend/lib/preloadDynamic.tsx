import { useState, type ComponentType } from "react";
import dynamic from "next/dynamic";

export type DynamicComponentModule<P> = ComponentType<P> | { default: ComponentType<P> };

function pickLoadedComponent<P extends object>(mod: DynamicComponentModule<P>): ComponentType<P> {
  if (mod && (typeof mod === "object" || typeof mod === "function") && "default" in mod && mod.default) {
    return mod.default;
  }
  return mod as ComponentType<P>;
}

/**
 * Wraps `next/dynamic(..., { ssr: false })` with a working `.preload()` method.
 *
 * Next.js 14 App Router's `next/dynamic` returns a React.lazy wrapper without
 * `.preload()`, so calling `preload(Component)` on it is a no-op and mounting
 * after `gameMarkets` arrives still paints `<Suspense>` fallbacks while chunks
 * download. Preloading through this wrapper warms the chunk once and renders
 * the resolved component synchronously on mount with zero skeleton flash.
 */
export function preloadableDynamic<P extends object>(
  loader: () => Promise<DynamicComponentModule<P>>,
  options?: { loading?: () => JSX.Element }
): ComponentType<P> & { preload: () => Promise<ComponentType<P>> } {
  let resolved: ComponentType<P> | null = null;
  let inflight: Promise<ComponentType<P>> | null = null;

  const preload = () => {
    if (resolved) return Promise.resolve(resolved);
    if (!inflight) {
      inflight = loader().then((mod) => {
        resolved = pickLoadedComponent(mod);
        return resolved;
      });
    }
    return inflight;
  };

  const Lazy = dynamic(loader, { ssr: false, ...options });

  function PreloadableSection(props: P) {
    const [Loaded] = useState(() => resolved);
    return Loaded ? <Loaded {...props} /> : <Lazy {...props} />;
  }

  PreloadableSection.preload = preload;
  PreloadableSection.displayName = `Preloadable(${Lazy.displayName || Lazy.name || "Dynamic"})`;
  return PreloadableSection;
}
