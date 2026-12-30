# #15273 Synthetic Phone Views & Call 381 Reader Counts

All screenshots in this folder are **synthetic, redacted previews** at `375x553` (short phone) and `390x844` (standard phone), with zero real market copy, zero scores, zero personal details, and zero live counts.

This documentation-only archive closes the evidence follow-ups tracked on `#16948`, `#16936`, `#16926`, and `#16921` without touching `frontend/app/guess/*` or `backend/app/routes/guess_*`.

## #16948 (PRs #16930 `835e68a91d` and #16931 `30fd3825bf`)
- Card-1 openings (`#16930`):
  - [`16948-card1-openings-375x553.png`](16948-card1-openings-375x553.png)
  - [`16948-card1-openings-390x844.png`](16948-card1-openings-390x844.png)
- 5-card result calendar fallback (`#16931`):
  - [`16948-calendar-fallback-375x553.png`](16948-calendar-fallback-375x553.png)
  - [`16948-calendar-fallback-390x844.png`](16948-calendar-fallback-390x844.png)
- Note: a reminder tap counts use of the calendar action only, not a confirmed calendar save.
- Scope notes: `#16930` adds one entry draw, one split layout caller, and one version-count route. `#16931` adds one reminder caller, two users of the visibility hook, and two steps in one funnel endpoint and one admin table. No native changes.

### Call 381 Counts (measured on `origin/master` `07d94716a9`, matches/files)
| Token | Website (matches/files) | Backend (matches/files) |
| --- | ---: | ---: |
| `CardOneSplit` | 3/2 | 0/0 |
| `guess_versions` | 1/1 | 11/4 |
| `FiveCardRemindMe` | 6/4 | 0/0 |
| `remindTomorrow` | 6/5 | 0/0 |
| `useSeenClear` | 5/3 | 0/0 |

## #16936 (PR #16919 `f978d14924`)
- 5-card iPhone app link with privacy banner visible and after scrolling:
  - [`16936-app-link-banner-375x553.png`](16936-app-link-banner-375x553.png)
  - [`16936-app-link-scrolled-375x553.png`](16936-app-link-scrolled-375x553.png)
  - [`16936-app-link-banner-390x844.png`](16936-app-link-banner-390x844.png)
  - [`16936-app-link-scrolled-390x844.png`](16936-app-link-scrolled-390x844.png)
- Note: a tap measures link use only. Existing rollout and gates stay unchanged.

### Call 381 Counts (measured on `origin/master` `07d94716a9`, matches/files)
| Token | Website (matches/files) | Backend (matches/files) |
| --- | ---: | ---: |
| `FiveCardAppLink` | 7/4 | 0/0 |
| `FiveCardResult` | 2/2 | 0/0 |
| `useSeenClear` | 5/3 | 0/0 |

Coordinator filename-reference check recorded on `#16936`: 18 web tests and 3 backend tests.

## #16926 (PRs #16914 `e17306c948` and #16917 `f0742242f9`)
- One-card share from 5-card score (`#16914`, delayed save guarded) and friend pass-it-on (`#16917`, comparison + next action):
  - [`16926-share-and-passiton-375x553.png`](16926-share-and-passiton-375x553.png)
  - [`16926-share-and-passiton-390x844.png`](16926-share-and-passiton-390x844.png)
- Note (`#16917`): `question_share` on a `one_question_passed_on` row marks another onward share.
- `sharedFrom` audit (`#16914`): `buildChallengeShareUrl` in `frontend/app/guess/useDailyGame.ts:5146` still accepts an optional `sharedFrom?: string` forwarded to `utm_content`, and every current caller passes 0 or 1 argument (`DailyResults.tsx:695`, `useDailyGame.ts:5179`). Left untouched here while active `#16920`/`#16932`/`#16933` work settles on `useDailyGame.ts`; ready to drop in a follow-up cleanup PR.

### Call 381 Counts (Coordinator verdicts `#8196549307` and `#8196554707`, verified on `07d94716a9`)
| Token | Website (matches/files) | Backend (matches/files) |
| --- | ---: | ---: |
| `FiveCardResult` | 2/2 | 0/0 |
| `OneQuestion` | 32/8 | 3/3 |
| `SharePanel` | 6/4 | 0/0 |
| `useAdVisitorFit` | 4/3 | 0/0 |
| `oneQuestion` | 29/13 | 0/0 |
| `DailyCard` | 11/8 | 0/0 |

Server change in both PRs was documentation only; no native contract change.

## #16921 (PR #16912 `dcb267832d`)
- Shortened single-line paid entry header (early-result and slider paths):
  - [`16921-paid-header-375x553.png`](16921-paid-header-375x553.png)
  - [`16921-paid-header-390x844.png`](16921-paid-header-390x844.png)

### Call 381 Counts (Coordinator verdict `#8188614165`, verified on `07d94716a9`)
| Token | Website (matches/files) | Backend (matches/files) |
| --- | ---: | ---: |
| `DailyCard` | 11/8 | 0/0 |
| `FirstScreenHero` | 11/6 | 1/1 |
| `useDailyGame` | 16/10 | 0/0 |

Website only; no native change.

## #16968 (PR #16920 `3f7536d9f7`)
- Surprise-card share action, alternate choice, and friend comparison flow (controls only, redacted):
  - [`16968-surprise-share-375x553.png`](16968-surprise-share-375x553.png)
  - [`16968-surprise-share-scrolled-375x553.png`](16968-surprise-share-scrolled-375x553.png)
  - [`16968-surprise-share-390x844.png`](16968-surprise-share-390x844.png)

### Call 381 Counts (measured on `origin/master` `07d94716a9`, matches/files; Coordinator verdict `#8210641221` also recorded `GuessPageClient` 62/28 on `#16920`'s branch head)
| Token | Website (matches/files) | Backend tests (files) |
| --- | ---: | ---: |
| `GuessPageClient` | 60/27 | - |
| `useDailyGame` | 16/10 | - |
| `FiveCardResult` | 2/2 | - |
| `guess_funnel` | - | 4 |
