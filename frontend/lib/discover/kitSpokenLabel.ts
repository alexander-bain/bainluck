// A Kit v1 card in words, for a screen reader (#13551): the headline, the
// sentence, then every row with its chances, in the order they are drawn.

import type {
  KitV1AxisBody,
  KitV1CalendarBody,
  KitV1CardSpec,
  KitV1GridBody,
  KitV1Mark,
  KitV1StackBody,
} from "@/components/discover/kit/types";

const joined = (parts: (string | null | undefined | false)[], by: string) =>
  parts.filter(Boolean).join(by);

/** One row. A short team code ("MIL") is spoken as the name on its crest. */
function row(marks: KitV1Mark[] = []): string {
  const teams = marks.flatMap((m) =>
    m.mark === "picture" && m.subject_kind === "team" ? [m.alt] : [],
  );
  const names: string[] = [];
  const values: string[] = [];
  for (const mark of marks) {
    if (mark.mark === "word" && mark.style !== "rank") {
      const code = /^((?:vs|at) )?[A-Z]{2,4}$/.exec(mark.text);
      const name = code && teams.length ? `${code[1] ?? ""}${teams.shift()}` : mark.text;
      names.push(joined([!mark.deadline_iso && name, mark.secondary_text], " "));
    } else if (mark.mark === "number" && !mark.deadline_iso) {
      values.push(mark.display);
    } else if (mark.mark === "tile") {
      values.push(joined([mark.top_label, mark.center_label, mark.bottom_label], " "));
    } else if (mark.mark === "ring") {
      values.push(mark.label ?? "");
    }
  }
  // Two sides and two chances: each chance follows its own side.
  if (names.length === values.length) {
    return names.map((name, i) => joined([name, values[i]], " ")).join(", ");
  }
  return joined([...names, ...values], ", ");
}

function rows(spec: KitV1CardSpec): string[] {
  if (spec.layout === "stack") {
    const body = spec.body as KitV1StackBody;
    const items = body.items.map((i) => joined([row(i.marks), row(i.sub_marks)], ", "));
    return [row(body.header_marks), ...items, row(body.footer_marks)];
  }
  if (spec.layout === "grid") {
    const body = spec.body as KitV1GridBody;
    const heading = new Map(body.columns.map((c) => [c.key, c.label]));
    return body.rows.map((r) => {
      const cells = r.cells.map((cell) =>
        joined([body.show_column_headers && heading.get(cell.column_key), row(cell.marks)], " "),
      );
      return `${row(r.leading)}: ${joined(cells, ", ")}`;
    });
  }
  if (spec.layout === "calendar") {
    const body = spec.body as KitV1CalendarBody;
    return [row(body.header_marks), ...body.days.map((d) => row(d.marks)), row(body.footer_marks)];
  }
  const body = spec.body as KitV1AxisBody;
  const named = (body.marks ?? []).flatMap((m) => (m.mark === "dot" && m.picture ? [m] : []));
  return [
    ...named.sort((a, b) => b.x - a.x).map((dot) => dot.label),
    ...(body.series ?? []).map((s) => row([...(s.leading ?? []), ...s.marks])),
    ...(body.summary_marks ?? []).map((m) => row([m])),
    row(body.footer_marks),
  ];
}

export function kitSpokenLabel(spec: KitV1CardSpec): string {
  const sentences = [spec.common_headline, spec.stat_caption, ...rows(spec), spec.footnote];
  return joined(
    sentences.map((s) => s && s.trim().replace(/([^.?!])$/, "$1.")),
    " ",
  )
    .replace(/<(?=\d)/g, "under ")
    .replace(/>(?=\d)/g, "over ");
}
