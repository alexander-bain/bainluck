/** Types and pure validation/draft helpers for /admin/cu-labeling. */

export type CuSplit = "practice" | "sealed" | "dev";
export type CuRole = "helper" | "primary" | "second" | "tiebreak";
export type CuScope = "shared_100" | "all";
export type CuSubjectMode = "candidate" | "custom" | "none_of_these" | "not_sure";
export type CuEventDateMode = "date" | "no_single_day" | "cannot_tell" | "date_unknown" | "";

export const EVENT_DATE_CANNOT_TELL = "cannot_tell";
export const EVENT_DATE_UNKNOWN = "date_unknown";

// Alphabetical ISO 3166-1 alpha-2 country list (excluding US, which has its own button).
export const COUNTRY_OPTIONS: ReadonlyArray<{ code: string; name: string }> = [
  { code: "AF", name: "Afghanistan" },
  { code: "AL", name: "Albania" },
  { code: "DZ", name: "Algeria" },
  { code: "AD", name: "Andorra" },
  { code: "AO", name: "Angola" },
  { code: "AG", name: "Antigua and Barbuda" },
  { code: "AR", name: "Argentina" },
  { code: "AM", name: "Armenia" },
  { code: "AU", name: "Australia" },
  { code: "AT", name: "Austria" },
  { code: "AZ", name: "Azerbaijan" },
  { code: "BS", name: "Bahamas" },
  { code: "BH", name: "Bahrain" },
  { code: "BD", name: "Bangladesh" },
  { code: "BB", name: "Barbados" },
  { code: "BY", name: "Belarus" },
  { code: "BE", name: "Belgium" },
  { code: "BZ", name: "Belize" },
  { code: "BJ", name: "Benin" },
  { code: "BT", name: "Bhutan" },
  { code: "BO", name: "Bolivia" },
  { code: "BA", name: "Bosnia and Herzegovina" },
  { code: "BW", name: "Botswana" },
  { code: "BR", name: "Brazil" },
  { code: "BN", name: "Brunei" },
  { code: "BG", name: "Bulgaria" },
  { code: "BF", name: "Burkina Faso" },
  { code: "BI", name: "Burundi" },
  { code: "CV", name: "Cabo Verde" },
  { code: "KH", name: "Cambodia" },
  { code: "CM", name: "Cameroon" },
  { code: "CA", name: "Canada" },
  { code: "CF", name: "Central African Republic" },
  { code: "TD", name: "Chad" },
  { code: "CL", name: "Chile" },
  { code: "CN", name: "China" },
  { code: "CO", name: "Colombia" },
  { code: "KM", name: "Comoros" },
  { code: "CG", name: "Congo" },
  { code: "CD", name: "DR Congo" },
  { code: "CR", name: "Costa Rica" },
  { code: "CI", name: "Cote d'Ivoire" },
  { code: "HR", name: "Croatia" },
  { code: "CU", name: "Cuba" },
  { code: "CY", name: "Cyprus" },
  { code: "CZ", name: "Czech Republic" },
  { code: "DK", name: "Denmark" },
  { code: "DJ", name: "Djibouti" },
  { code: "DM", name: "Dominica" },
  { code: "DO", name: "Dominican Republic" },
  { code: "EC", name: "Ecuador" },
  { code: "EG", name: "Egypt" },
  { code: "SV", name: "El Salvador" },
  { code: "GQ", name: "Equatorial Guinea" },
  { code: "ER", name: "Eritrea" },
  { code: "EE", name: "Estonia" },
  { code: "SZ", name: "Eswatini" },
  { code: "ET", name: "Ethiopia" },
  { code: "FJ", name: "Fiji" },
  { code: "FI", name: "Finland" },
  { code: "FR", name: "France" },
  { code: "GA", name: "Gabon" },
  { code: "GM", name: "Gambia" },
  { code: "GE", name: "Georgia" },
  { code: "DE", name: "Germany" },
  { code: "GH", name: "Ghana" },
  { code: "GR", name: "Greece" },
  { code: "GD", name: "Grenada" },
  { code: "GT", name: "Guatemala" },
  { code: "GN", name: "Guinea" },
  { code: "GW", name: "Guinea-Bissau" },
  { code: "GY", name: "Guyana" },
  { code: "HT", name: "Haiti" },
  { code: "HN", name: "Honduras" },
  { code: "HK", name: "Hong Kong" },
  { code: "HU", name: "Hungary" },
  { code: "IS", name: "Iceland" },
  { code: "IN", name: "India" },
  { code: "ID", name: "Indonesia" },
  { code: "IR", name: "Iran" },
  { code: "IQ", name: "Iraq" },
  { code: "IE", name: "Ireland" },
  { code: "IL", name: "Israel" },
  { code: "IT", name: "Italy" },
  { code: "JM", name: "Jamaica" },
  { code: "JP", name: "Japan" },
  { code: "JO", name: "Jordan" },
  { code: "KZ", name: "Kazakhstan" },
  { code: "KE", name: "Kenya" },
  { code: "KI", name: "Kiribati" },
  { code: "XK", name: "Kosovo" },
  { code: "KW", name: "Kuwait" },
  { code: "KG", name: "Kyrgyzstan" },
  { code: "LA", name: "Laos" },
  { code: "LV", name: "Latvia" },
  { code: "LB", name: "Lebanon" },
  { code: "LS", name: "Lesotho" },
  { code: "LR", name: "Liberia" },
  { code: "LY", name: "Libya" },
  { code: "LI", name: "Liechtenstein" },
  { code: "LT", name: "Lithuania" },
  { code: "LU", name: "Luxembourg" },
  { code: "MO", name: "Macao" },
  { code: "MG", name: "Madagascar" },
  { code: "MW", name: "Malawi" },
  { code: "MY", name: "Malaysia" },
  { code: "MV", name: "Maldives" },
  { code: "ML", name: "Mali" },
  { code: "MT", name: "Malta" },
  { code: "MH", name: "Marshall Islands" },
  { code: "MR", name: "Mauritania" },
  { code: "MU", name: "Mauritius" },
  { code: "MX", name: "Mexico" },
  { code: "FM", name: "Micronesia" },
  { code: "MD", name: "Moldova" },
  { code: "MC", name: "Monaco" },
  { code: "MN", name: "Mongolia" },
  { code: "ME", name: "Montenegro" },
  { code: "MA", name: "Morocco" },
  { code: "MZ", name: "Mozambique" },
  { code: "MM", name: "Myanmar" },
  { code: "NA", name: "Namibia" },
  { code: "NR", name: "Nauru" },
  { code: "NP", name: "Nepal" },
  { code: "NL", name: "Netherlands" },
  { code: "NZ", name: "New Zealand" },
  { code: "NI", name: "Nicaragua" },
  { code: "NE", name: "Niger" },
  { code: "NG", name: "Nigeria" },
  { code: "KP", name: "North Korea" },
  { code: "MK", name: "North Macedonia" },
  { code: "NO", name: "Norway" },
  { code: "OM", name: "Oman" },
  { code: "PK", name: "Pakistan" },
  { code: "PW", name: "Palau" },
  { code: "PS", name: "Palestine" },
  { code: "PA", name: "Panama" },
  { code: "PG", name: "Papua New Guinea" },
  { code: "PY", name: "Paraguay" },
  { code: "PE", name: "Peru" },
  { code: "PH", name: "Philippines" },
  { code: "PL", name: "Poland" },
  { code: "PT", name: "Portugal" },
  { code: "PR", name: "Puerto Rico" },
  { code: "QA", name: "Qatar" },
  { code: "RO", name: "Romania" },
  { code: "RU", name: "Russia" },
  { code: "RW", name: "Rwanda" },
  { code: "KN", name: "Saint Kitts and Nevis" },
  { code: "LC", name: "Saint Lucia" },
  { code: "VC", name: "Saint Vincent and the Grenadines" },
  { code: "WS", name: "Samoa" },
  { code: "SM", name: "San Marino" },
  { code: "ST", name: "Sao Tome and Principe" },
  { code: "SA", name: "Saudi Arabia" },
  { code: "SN", name: "Senegal" },
  { code: "RS", name: "Serbia" },
  { code: "SC", name: "Seychelles" },
  { code: "SL", name: "Sierra Leone" },
  { code: "SG", name: "Singapore" },
  { code: "SK", name: "Slovakia" },
  { code: "SI", name: "Slovenia" },
  { code: "SB", name: "Solomon Islands" },
  { code: "SO", name: "Somalia" },
  { code: "ZA", name: "South Africa" },
  { code: "KR", name: "South Korea" },
  { code: "SS", name: "South Sudan" },
  { code: "ES", name: "Spain" },
  { code: "LK", name: "Sri Lanka" },
  { code: "SD", name: "Sudan" },
  { code: "SR", name: "Suriname" },
  { code: "SE", name: "Sweden" },
  { code: "CH", name: "Switzerland" },
  { code: "SY", name: "Syria" },
  { code: "TW", name: "Taiwan" },
  { code: "TJ", name: "Tajikistan" },
  { code: "TZ", name: "Tanzania" },
  { code: "TH", name: "Thailand" },
  { code: "TL", name: "Timor-Leste" },
  { code: "TG", name: "Togo" },
  { code: "TO", name: "Tonga" },
  { code: "TT", name: "Trinidad and Tobago" },
  { code: "TN", name: "Tunisia" },
  { code: "TR", name: "Turkey" },
  { code: "TM", name: "Turkmenistan" },
  { code: "TV", name: "Tuvalu" },
  { code: "UG", name: "Uganda" },
  { code: "UA", name: "Ukraine" },
  { code: "AE", name: "United Arab Emirates" },
  { code: "GB", name: "United Kingdom" },
  { code: "UY", name: "Uruguay" },
  { code: "UZ", name: "Uzbekistan" },
  { code: "VU", name: "Vanuatu" },
  { code: "VA", name: "Vatican City" },
  { code: "VE", name: "Venezuela" },
  { code: "VN", name: "Vietnam" },
  { code: "YE", name: "Yemen" },
  { code: "ZM", name: "Zambia" },
  { code: "ZW", name: "Zimbabwe" },
];

export interface CuFactLabelDraft {
  subjectMode: CuSubjectMode;
  selectedCandidates: string[];
  customSubjects: string[];
  customSubject: string;
  eventDateMode: CuEventDateMode;
  eventDate: string;
  geography: string;
  stakes: number | null;
  breadth: number | null;
  evidenceNote: string;
  flaggedUnsure: boolean;
}

export interface CuQueueOutcome {
  name: string;
  prob?: number | null;
}

export interface CuDateCandidate {
  date: string;
  label: string;
  source: string;
}

export interface CuOwnLabelRecord {
  id?: number;
  market_id?: number;
  rater?: string;
  role?: CuRole;
  subjects_answer?: { selection_kind: CuSubjectMode; selected: string[] } | null;
  event_date_answer?: string | null;
  no_single_day?: boolean;
  geography_answer?: string | null;
  stakes?: number | null;
  breadth?: number | null;
  evidence_note?: string | null;
  flagged_unsure?: boolean;
  revision_count?: number;
  changed_fields?: string[];
  first_submission?: Record<string, unknown> | null;
  revised_at?: string | null;
  [key: string]: unknown;
}

export interface CuPeerFactAnswer {
  rater: string;
  role: CuRole;
  subjects_answer: { selection_kind: CuSubjectMode; selected: string[] } | null;
  event_date_answer: string | null;
  no_single_day: boolean;
  geography_answer: string | null;
}

export interface CuPracticeFeedbackField {
  field: string;
  label: string;
  matched: boolean;
  your_answer: string;
  right_answer: string;
}

export interface CuPracticeFeedback {
  market_id: number;
  all_facts_matched: boolean;
  fields: CuPracticeFeedbackField[];
  typical_stakes: [number, number];
  typical_breadth: [number, number];
  rule_sentence?: string;
  explanation: string;
}

export interface CuPracticeStatus {
  required: number;
  pass_threshold?: number;
  completed: number;
  correct?: number;
  unlocked_sealed: boolean;
  needs_retry?: boolean;
  completed_ids: number[];
  correct_ids?: number[];
  missed_ids?: number[];
  unattempted_ids?: number[];
  practice_card_ids: number[];
}

export interface CuQueueItem {
  market_id: number;
  title: string;
  source: string;
  category: string;
  draw_bucket?: string | null;
  rules_text: string;
  linked_start?: string | null;
  resolution_date?: string | null;
  venue_url: string;
  venue_link_label: string;
  outcomes: CuQueueOutcome[];
  outcome_names: string[];
  subject_candidates: string[];
  date_candidates?: CuDateCandidate[];
  own_label: CuOwnLabelRecord | null;
  practice_feedback?: CuPracticeFeedback | null;
  pair_complete: boolean;
  peer_labels: CuPeerFactAnswer[];
  third_opinion?: CuPeerFactAnswer | null;
  disagreeing_fact_fields: string[];
  is_retry?: boolean;
}

export interface CuQueueResponse {
  split: CuSplit;
  role: CuRole;
  scope: CuScope;
  rater: string;
  dataset_file_present: boolean;
  dataset_file_missing_message: string | null;
  sealed_locked: boolean;
  practice_status: CuPracticeStatus;
  own_revision_summary?: {
    total_finished: number;
    flagged_unsure_count: number;
    cards_revised: number;
    answers_changed: number;
  };
  total_in_scope: number;
  completed_by_rater: number;
  remaining: number;
  items: CuQueueItem[];
}

export interface CuLabelSubmitResponse {
  saved: boolean;
  label: CuOwnLabelRecord;
  practice_feedback?: CuPracticeFeedback | null;
  practice_status?: CuPracticeStatus;
}

export interface CuAgreementFieldRow {
  field: string;
  metric: "exact" | "within_1";
  agreed: number;
  total: number;
  agreement_rate: number | null;
  below_80_pct: boolean;
  tiebreak_allowed: boolean;
  taste_key_source?: "owner" | "raters";
}

export interface CuTasteComparisonField {
  field: "stakes" | "breadth";
  owner_answered: number;
  helper_comparisons: number;
  within_1_of_owner: number;
  within_1_rate: number | null;
}

export interface CuTasteComparisonSample {
  market_id: number;
  title?: string | null;
  owner: { rater?: string | null; stakes?: number | null; breadth?: number | null };
  helpers: Array<{ rater?: string | null; stakes?: number | null; breadth?: number | null }>;
}

export interface CuRevisionRaterRow {
  rater: string;
  role: string;
  total_cards: number;
  cards_revised: number;
  answers_changed: number;
  flagged_unsure_count: number;
}

export interface CuExtraHelperMarket {
  market_id: number;
  title?: string | null;
  helper_names: Array<string | null>;
  paired_helpers: Array<string | null>;
  extra_helpers: Array<string | null>;
}

export interface CuAgreementResponse {
  split: CuSplit;
  protocol_mode?: "two_helpers_facts_owner_taste" | "legacy_dual_rater";
  paired_markets: number;
  needs_tiebreak: number;
  resolved_tiebreaks: number;
  below_80_fields: string[];
  fields: CuAgreementFieldRow[];
  taste_comparison?: {
    mode: string;
    owner_taste_cards: number;
    fields: CuTasteComparisonField[];
    samples: CuTasteComparisonSample[];
  };
  revision_summary?: {
    cards_revised: number;
    answers_changed: number;
    flagged_unsure_count: number;
    by_field: Record<string, number>;
    by_rater: CuRevisionRaterRow[];
  };
  extra_helper_markets?: CuExtraHelperMarket[];
  event_date_disagreements_total?: number;
  event_date_unknown_disagreements?: number;
}

export const RATER_STORAGE_KEY = "bainluck_cu_fact_rater_name";

export function emptyCuDraft(): CuFactLabelDraft {
  return {
    subjectMode: "candidate",
    selectedCandidates: [],
    customSubjects: [],
    customSubject: "",
    eventDateMode: "",
    eventDate: "",
    geography: "",
    stakes: null,
    breadth: null,
    evidenceNote: "",
    flaggedUnsure: false,
  };
}

export function splitSubjectsForDraft(
  selected: ReadonlyArray<string>,
  subjectCandidates: ReadonlyArray<string>
): { selectedCandidates: string[]; customSubjects: string[] } {
  const candByLower = new Map<string, string>();
  for (const c of subjectCandidates) {
    candByLower.set(c.trim().toLowerCase(), c);
  }
  const chips: string[] = [];
  const custom: string[] = [];
  const seen = new Set<string>();
  for (const raw of selected) {
    const clean = raw.trim().replace(/\s+/g, " ");
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    const matchedChip = candByLower.get(key);
    if (matchedChip) {
      chips.push(matchedChip);
    } else {
      custom.push(clean);
    }
  }
  return { selectedCandidates: chips, customSubjects: custom };
}

export function draftFromLabel(
  label: CuOwnLabelRecord | null | undefined,
  subjectCandidates: ReadonlyArray<string>
): { draft: CuFactLabelDraft; geoPreset: string; countryInput: string } {
  const base = emptyCuDraft();
  if (!label) {
    return { draft: base, geoPreset: "", countryInput: "" };
  }
  const subj = label.subjects_answer;
  if (subj && (subj.selection_kind === "none_of_these" || subj.selection_kind === "not_sure")) {
    base.subjectMode = subj.selection_kind;
  } else if (subj && Array.isArray(subj.selected)) {
    const { selectedCandidates, customSubjects } = splitSubjectsForDraft(
      subj.selected,
      subjectCandidates
    );
    base.subjectMode = "candidate";
    base.selectedCandidates = selectedCandidates;
    base.customSubjects = customSubjects;
  }

  const rawDate = (label.event_date_answer || "").trim();
  if (label.no_single_day) {
    base.eventDateMode = "no_single_day";
  } else if (rawDate.toLowerCase() === EVENT_DATE_CANNOT_TELL) {
    base.eventDateMode = "cannot_tell";
  } else if (rawDate.toLowerCase() === EVENT_DATE_UNKNOWN) {
    base.eventDateMode = "date_unknown";
  } else if (rawDate) {
    base.eventDateMode = "date";
    base.eventDate = rawDate.slice(0, 10);
  }

  const rawGeo = (label.geography_answer || "").trim();
  let geoPreset = "";
  let countryInput = "";
  if (rawGeo === "local" || rawGeo === "us" || rawGeo === "global") {
    geoPreset = rawGeo;
  } else if (rawGeo) {
    geoPreset = "country";
    countryInput = rawGeo;
  }
  base.geography = rawGeo;
  base.stakes = typeof label.stakes === "number" ? label.stakes : null;
  base.breadth = typeof label.breadth === "number" ? label.breadth : null;
  base.evidenceNote = typeof label.evidence_note === "string" ? label.evidence_note : "";
  base.flaggedUnsure = Boolean(label.flagged_unsure);

  return { draft: base, geoPreset, countryInput };
}

export function normalizeRaterName(raw: string): string {
  return raw.trim().replace(/\s+/g, " ");
}

const MONTH_SHORT = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
] as const;

export function formatVenueSourceName(rawSource: string | null | undefined): string {
  const s = (rawSource || "").trim().toLowerCase();
  if (s === "polymarket") return "Polymarket";
  if (s === "kalshi") return "Kalshi";
  if (s === "odds_api") return "Odds API";
  if (s === "datagolf") return "DataGolf";
  return rawSource?.trim() || "The venue";
}

export function formatPayoutDateSentence(
  raw: string | null | undefined,
  source?: string | null | undefined
): string | null {
  if (!raw || !raw.trim()) return null;
  const trimmed = raw.trim();
  const venue = formatVenueSourceName(source);
  const parsed = new Date(trimmed);
  if (Number.isNaN(parsed.getTime())) {
    return `${venue} settles this on ${trimmed}. That is often not the day the thing itself happens.`;
  }
  const etDate = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(parsed);
  return `${venue} settles this on ${etDate} (US Eastern). That is often not the day the thing itself happens.`;
}

export function formatEventStartSentence(raw: string | null | undefined): string | null {
  if (!raw || !raw.trim()) return null;
  const parsed = new Date(raw.trim());
  if (Number.isNaN(parsed.getTime())) return null;
  const etDate = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(parsed);
  return `Event starts ${etDate} (US Eastern).`;
}

export function formatPeerEventDate(
  eventDateAnswer: string | null | undefined,
  noSingleDay: boolean
): string {
  if (noSingleDay) return "No single day";
  const text = (eventDateAnswer || "").trim();
  if (text.toLowerCase() === EVENT_DATE_CANNOT_TELL) {
    return "Cannot tell";
  }
  if (text.toLowerCase() === EVENT_DATE_UNKNOWN) {
    return "It has a date, I don't know it";
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(text);
  if (match) {
    const year = Number(match[1]);
    const monthIdx = Number(match[2]) - 1;
    const day = Number(match[3]);
    if (monthIdx >= 0 && monthIdx < MONTH_SHORT.length && day >= 1 && day <= 31) {
      return `${MONTH_SHORT[monthIdx]} ${day}, ${year}`;
    }
  }
  return text || "blank";
}

export function formatRemainingProgress(params: {
  completedCount: number;
  totalInScope: number;
  remainingCount: number;
  secondsPerCard?: number | null;
}): string {
  const total = Math.max(0, params.totalInScope);
  if (total === 0) return "";
  const currentNum = Math.min(total, Math.max(1, params.completedCount + 1));
  if (params.secondsPerCard === undefined || params.secondsPerCard === null) {
    return `Card ${currentNum} of ${total}`;
  }
  const cardsLeft = Math.max(1, params.remainingCount);
  const sec = Math.max(8, Math.min(180, params.secondsPerCard));
  const mins = Math.max(1, Math.round((cardsLeft * sec) / 60));
  return `Card ${currentNum} of ${total} · about ${mins} ${mins === 1 ? "minute" : "minutes"} left`;
}

export function collectSelectedSubjects(draft: CuFactLabelDraft): string[] {
  const combined: string[] = [];
  const seen = new Set<string>();
  const push = (val: string) => {
    const clean = val.trim().replace(/\s+/g, " ");
    if (!clean) return;
    const key = clean.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    combined.push(clean);
  };
  for (const s of draft.selectedCandidates || []) push(s);
  for (const s of draft.customSubjects || []) push(s);
  for (const s of (draft.customSubject || "").split(",")) push(s);
  return combined;
}

export function buildSubmissionPayload(params: {
  split: CuSplit;
  role: CuRole;
  rater: string;
  marketId: number;
  draft: CuFactLabelDraft;
}): { ok: true; payload: Record<string, unknown> } | { ok: false; error: string } {
  const rater = normalizeRaterName(params.rater);
  if (!rater || rater.length > 64) {
    return { ok: false, error: "Type your name (1-64 characters) first." };
  }

  const { draft, role, split, marketId } = params;

  let selected: string[] = [];
  let selectionKind: CuSubjectMode = draft.subjectMode;
  if (draft.subjectMode === "candidate" || draft.subjectMode === "custom") {
    selected = collectSelectedSubjects(draft);
    if (selected.length === 0) {
      return {
        ok: false,
        error:
          draft.subjectMode === "custom"
            ? "Type at least one name after clicking Add a name."
            : "Pick at least one chip, Add a name, 'None of these', or 'Not sure'.",
      };
    }
    selectionKind = draft.selectedCandidates.length > 0 ? "candidate" : "custom";
  }

  let eventDateAnswer: string | null = null;
  let noSingleDay = false;
  if (draft.eventDateMode === "no_single_day") {
    noSingleDay = true;
    eventDateAnswer = null;
  } else if (draft.eventDateMode === "cannot_tell") {
    noSingleDay = false;
    eventDateAnswer = EVENT_DATE_CANNOT_TELL;
  } else if (draft.eventDateMode === "date_unknown") {
    noSingleDay = false;
    eventDateAnswer = EVENT_DATE_UNKNOWN;
  } else if (draft.eventDateMode === "date") {
    const cleaned = draft.eventDate.trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(cleaned)) {
      return {
        ok: false,
        error: "Pick a calendar day, 'No single day', 'Cannot tell', or 'It has a date, I don't know it'.",
      };
    }
    eventDateAnswer = cleaned;
  } else {
    return {
      ok: false,
      error: "Choose one option for the event's own day.",
    };
  }

  const geography = draft.geography.trim();
  if (!geography) {
    return { ok: false, error: "Choose one option under Where before saving." };
  }

  if (role === "tiebreak") {
    if (!draft.evidenceNote.trim()) {
      return { ok: false, error: "Write a short note quoting the evidence before saving." };
    }
  } else {
    if (draft.stakes === null || draft.stakes < 1 || draft.stakes > 5) {
      return { ok: false, error: "Rate how much this matters from 1 to 5." };
    }
    if (draft.breadth === null || draft.breadth < 1 || draft.breadth > 5) {
      return { ok: false, error: "Rate how many people care from 1 to 5." };
    }
  }

  return {
    ok: true,
    payload: {
      dataset_split: split,
      market_id: marketId,
      rater,
      role,
      subjects_answer: {
        selection_kind: selectionKind,
        selected,
      },
      event_date_answer: eventDateAnswer,
      no_single_day: noSingleDay,
      geography_answer: geography,
      // Taste scores are never submitted or tie-broken in tie-break mode.
      stakes: role === "tiebreak" ? null : draft.stakes,
      breadth: role === "tiebreak" ? null : draft.breadth,
      evidence_note: draft.evidenceNote.trim() || null,
      flagged_unsure: Boolean(draft.flaggedUnsure),
    },
  };
}
