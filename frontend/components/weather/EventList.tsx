import { type EventMarket, probColor, weatherProbability, weatherRowSettled } from "./data";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { ATLAS_STATE_COPY } from "@/components/atlas/atlasStateCopy";
import { SourceBadge } from "./SourceBadge";
import MarketLink from "./MarketLink";

interface EventListProps {
  title: string;
  sub: string;
  icon: string;
  items: EventMarket[];
  accent: string;
}

export default function EventList({ title, sub, icon, items, accent }: EventListProps) {
  return (
    <div
      style={{
        backgroundColor: "var(--surface-card)",
        borderRadius: 16,
        padding: 22,
      }}
    >
      {/* Header */}
      <div className="flex items-center" style={{ gap: 10, marginBottom: 16 }}>
        <div
          className="flex items-center justify-center"
          style={{
            width: 28,
            height: 28,
            borderRadius: 8,
            backgroundColor: `${accent}14`,
            fontSize: 15,
            color: accent,
            flexShrink: 0,
          }}
        >
          {icon}
        </div>
        <div>
          <h3
            style={{
              fontSize: 18,
              fontWeight: 600,
              color: "var(--text-primary)",
              margin: 0,
              lineHeight: 1.2,
            }}
          >
            {title}
          </h3>
          <span style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>{sub}</span>
        </div>
      </div>

      {/* Item rows */}
      <div className="flex flex-col" style={{ gap: 0 }}>
        {items.map((item, i) => (
          // Each row opens its market when the route names one (#9478).
          <MarketLink
            key={i}
            marketId={item.market_id}
            className="block"
            style={{
              borderTop: i > 0 ? "1px solid var(--surface-border)" : undefined,
              padding: "10px 0",
            }}
          >
            <div className="flex items-center justify-between" style={{ gap: 10 }}>
              <div className="flex-1" style={{ minWidth: 0 }}>
                <div style={{ fontSize: 13, color: "var(--text-primary)", marginBottom: 4 }}>
                  {item.q}
                </div>
                {/* Wraps rather than truncates. Three items on one line inside
                    a column this narrow is a squeeze, not a layout: measured on
                    production copy, even a leader as short as "50 - 74" was cut
                    to "50 -…" at 390px AND at 1280px, and the close date broke
                    mid-date across two lines. Each piece now stays whole and
                    takes the next line when it must. ux/1083, #3147. */}
                <div className="flex items-center flex-wrap" style={{ gap: 6 }}>
                  <span style={{ display: "inline-flex", flexShrink: 0 }}>
                    <SourceBadge src={item.src} />
                  </span>
                  {/* Which outcome the row's percentage prices. "Hurricane
                      Marie category? — 95%" is 95% of "Category 4 or above",
                      and Category 4 is not Category 5. Omitted when the
                      question already answers itself. See EventMarket.leader. */}
                  {item.leader ? (
                    <span
                      data-testid="event-leader"
                      style={{
                        fontSize: 11,
                        fontWeight: 600,
                        color: "var(--text-secondary)",
                      }}
                    >
                      {item.leader}
                    </span>
                  ) : null}
                  <span
                    className="font-mono"
                    style={{ fontSize: 11, color: "var(--text-muted)", flexShrink: 0 }}
                  >
                    {item.closes}
                  </span>
                </div>
              </div>

              <div className="flex items-center" style={{ gap: 8, flexShrink: 0 }}>
                <div
                  style={{
                    width: 56,
                    height: 4,
                    backgroundColor: "var(--surface-elevated)",
                    borderRadius: 2,
                    overflow: "hidden",
                  }}
                >
                  <div
                    style={{
                      width: `${item.prob}%`,
                      height: "100%",
                      backgroundColor: probColor(item.prob),
                      borderRadius: 2,
                    }}
                  />
                </div>
                <span
                  className="font-mono whitespace-nowrap"
                  style={{
                    fontSize: 18,
                    fontWeight: 600,
                    color: probColor(item.prob),
                    minWidth: 40,
                    textAlign: "right",
                  }}
                >
                  {/* UX-P046 on the value (#6616) and result word on settled
                      rows (#12093): settled outcomes show "✓ Won" rather than
                      a bare "100%". */}
                  {weatherRowSettled(item)
                    ? ATLAS_STATE_COPY.wonWithCheck
                    : formatProbabilityPercent(weatherProbability(item), {
                        rendered: item.prob,
                        open: true,
                      })}
                </span>
              </div>
            </div>
          </MarketLink>
        ))}
      </div>
    </div>
  );
}
