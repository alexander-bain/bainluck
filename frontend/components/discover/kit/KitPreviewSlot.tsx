"use client";

import {
  Component,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ComponentType,
  type ReactNode,
} from "react";
import { kitPreview, sentCard, type KitCardProps } from "@/lib/discover/kitPreview";
import { buildRoundupCardModel } from "@/lib/discover/roundupCard";
import type { FeedBundleData, FeedItem } from "@/lib/types";
import { admitCollectionRef } from "../shared";
import type { KitV1CardSpec } from "./types";

const no = () => false;

/** The placeholder over a card that waits: today's card holds the room, unseen. */
export const KIT_WAITING_CLASS = " animate-pulse rounded-2xl bg-surface-elevated [&>*]:invisible";

/** True only while the owner's first cards wait for their kit looks (#13551). */
export function useKitWaiting(): boolean {
  return useSyncExternalStore(kitPreview.subscribe, kitPreview.isWaiting, no);
}

/** A card whose look today says something the kit has no place for. */
function staysToday({
  kind,
  title,
  roundup,
  deadline_family,
  collection_ref,
}: FeedBundleData): boolean {
  if (kind !== "roundup") return Boolean(deadline_family);
  // Today a round-up without a page to open is not drawn at all.
  if (!admitCollectionRef(collection_ref)) return true;
  if (roundup?.machinery_card || roundup?.paired_metric_set) return false;
  // The other round-ups print how old a price is, once it is old.
  const { model } = buildRoundupCardModel(title, roundup, Date.now());
  return Boolean(model?.cardMarkObservedAt || model?.rows.some((row) => row.rowMark));
}

interface KitPreviewSlotProps {
  headline: FeedItem["headline"];
  data: FeedBundleData;
  /** The kit card. `openAll` puts today's card in its place, with every member showing. */
  kit: (
    KitPreviewCard: ComponentType<KitCardProps>,
    spec: KitV1CardSpec,
    openAll: () => void,
  ) => ReactNode;
  /** Today's card. `open` draws it with every member showing. */
  today: (open: boolean) => ReactNode;
}

/**
 * A grouped Discover card, or its Kit v1 look for the owner behind `?kit=1`
 * (#13551). For everybody else this is today's card and nothing more: no
 * element around it, no request, no code loaded.
 */
export function KitPreviewSlot(props: KitPreviewSlotProps) {
  const on = useSyncExternalStore(kitPreview.subscribe, kitPreview.isOn, no);
  return on ? <OwnerSlot {...props} /> : <>{props.today(false)}</>;
}

function OwnerSlot({ headline, data, kit, today }: KitPreviewSlotProps) {
  const box = useRef<HTMLDivElement>(null);
  const [opened, setOpened] = useState(false);
  const sent = useMemo(
    () => (staysToday(data) ? null : sentCard({ headline, data })),
    [headline, data],
  );
  const spec = useSyncExternalStore(
    kitPreview.subscribe,
    () => kitPreview.lookFor(sent),
    () => null,
  );
  useEffect(() => {
    const isBelow = () => (box.current?.getBoundingClientRect().top ?? 0) >= window.innerHeight;
    kitPreview.want(sent, isBelow);
  }, [sent]);

  const Card = kitPreview.Card();
  return (
    <div ref={box}>
      {spec && Card && !opened ? (
        <TodayOnError today={today(false)}>
          {kit(Card, spec, () => setOpened(true))}
        </TodayOnError>
      ) : (
        today(opened)
      )}
    </div>
  );
}

/** A kit card that cannot be drawn gives its place back to today's card. */
class TodayOnError extends Component<
  { today: ReactNode; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.today : this.props.children;
  }
}
