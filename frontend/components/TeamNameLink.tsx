"use client";

import Link from "next/link";
import { collegeSchoolName, isCollegeSport } from "@/lib/teamShortName";
import { buildTeamPageUrl } from "@/lib/teamUrls";

interface TeamNameLinkProps {
  name: string;
  sportKey: string | null | undefined;
  teamSlug?: string | null;
  className?: string;
  /**
   * Classes that only belong on a real link, such as `hover:underline`. A name
   * with no team page renders as plain text and must not look tappable (#11492).
   */
  linkClassName?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export default function TeamNameLink({
  name,
  sportKey,
  teamSlug,
  className,
  linkClassName,
  style,
  children,
}: TeamNameLinkProps) {
  const player = /^(atp|wta)-player-[1-9][0-9]*$/.exec(teamSlug ?? "");
  const url = sportKey?.startsWith("tennis_")
    ? (player ? buildTeamPageUrl(player[0], `tennis_${player[1]}`) : null)
    : buildTeamPageUrl(name, sportKey);
  const label = children ?? (isCollegeSport(sportKey) ? collegeSchoolName(name) : name);

  if (!url) {
    return <span className={className} style={style}>{label}</span>;
  }

  return (
    <Link
      href={url}
      onClick={(e) => e.stopPropagation()}
      className={linkClassName ? `${className ?? ""} ${linkClassName}`.trim() : className}
      style={style}
    >
      {label}
    </Link>
  );
}
