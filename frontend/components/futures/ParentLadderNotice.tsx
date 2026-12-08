import Link from "next/link";

export function ParentLadderNotice({
  parentLadder,
}: {
  parentLadder?: { id?: unknown; name?: unknown } | null;
}) {
  const id =
    typeof parentLadder?.id === "number" &&
    Number.isInteger(parentLadder.id) &&
    parentLadder.id > 0
      ? parentLadder.id
      : null;
  const name =
    typeof parentLadder?.name === "string" && parentLadder.name.trim()
      ? parentLadder.name.trim()
      : null;
  if (id === null || name === null) return null;

  return (
    <p className="text-sm text-text-secondary" data-testid="parent-ladder-link">
      One date of{" "}
      <Link
        href={`/futures/${id}`}
        className="font-semibold text-accent-brand underline underline-offset-2 hover:opacity-80"
      >
        {name}
      </Link>
    </p>
  );
}
