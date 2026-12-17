"use client";

import Link from "next/link";
import { collegeSchoolName, isCollegeSport } from "@/lib/teamShortName";
import { buildTeamPageUrl } from "@/lib/teamUrls";

interface TeamNameLinkProps {
  name: string;
  sportKey: string | null | undefined;
  teamSlug?: string | null;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export default function TeamNameLink({
  name,
  sportKey,
  teamSlug,
  className,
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
      className={className}
      style={style}
    >
      {label}
    </Link>
  );
}
