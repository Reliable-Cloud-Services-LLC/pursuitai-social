# Operations

**What this is:** enough context to pick this up cold — on a different
laptop, after a break, or as a different person. The README explains how
the engine works; this explains where it currently stands, what has bitten
us, and what is still open.

Keep it current. A stale operations doc is worse than none, because it is
believed.

_Last reviewed: 2026-11-25._

---

## Where things stand

| | |
|---|---|
| **X** | Automated. Cron live, every post human-approved. |
| **Instagram** | Automated. System User token (never expires). Cards, screenshots and Reels all proven live. |
| **LinkedIn** | Page API posting is live to the Pursuit AI Page, after the same `social-publish` approval as X and Instagram. Community Management access is in place. The 60-day token re-auth and the expiry warning still apply. `scripts/preview.py --linkedin` is the manual fallback. See [LINKEDIN_ACCESS.md](LINKEDIN_ACCESS.md). |
| **Award posts** | Weekdays 12:47 UTC, `awards.yml`. LinkedIn only, up to 3 brand-new awards, same `social-publish` gate, its own `content/awards_pending.json`. |
| **Facebook** | Not wired. |
| **Rotation** | 25 of 26 topics publishable. `card → screenshot → card → ad`. |
| **Cron** | Mon–Sat 05:13 UTC, `daily.yml`. Late is normal (always); dropped happens. |

The one blocked topic is `capability-statement` — **UNVERIFIABLE**, not
pending work. Its central claim cannot be traced to a source, so it stays
out.

### The daily rhythm

1. Cron prepares a post and pushes it for review (Slack).
2. **It parks at the `social-publish` environment until a human approves.**
   GitHub enforces that pause, not our code — no flag or env var here can
   bypass it.
3. A run nobody approves simply expires. The topic is **not** consumed and
   comes round again.

### Award posts

A second workflow, `awards.yml`, weekdays at 12:47 UTC. It does not touch
the daily queue.

It reads `GET /api/v1/public-awards/feed` on `https://api.pursuitai.net`
(override with `PUBLIC_AWARDS_FEED_BASE_URL`) using
`PUBLIC_AWARDS_FEED_TOKEN`. The platform only mounts that route when
`PUBLIC_AWARD_PAGES_ENABLED` is on, so a 404 or an empty list is a quiet
day: nothing is queued and the cursor stays. A 401 (bad token), a 422
(bad `since`), or a 5xx fails the run.

The request uses `order=recent` and `limit=100`. `next_since` is only
populated for that order — `value_desc` always returns null. The page
arrives oldest first. The three posts are then the largest on that page,
where largest is the greater of `obligation` and `ceiling` (the same key
the server uses for `value_desc`).

What gets queued, in order:

1. `is_new_award` is true. Anything else is skipped, including a row where
   the flag is missing. The platform limits the feed to IT NAICS and at
   least $1M, and it leaves out modifications, options, and withdrawn
   awards. Task orders are included. `extent_competed` is not a filter:
   a sole-source award is still queued. An empty
   `generated_unique_award_id` is not a skip. FPDS can publish the page
   before USAspending has that id, and `official_urls.usaspending` may
   be empty until then.
2. Not already in `logs/award_posted.jsonl`. The key is the feed item
   `id` (the PursuitAI page id). A row with no page id uses
   PIID + `parent_award_piid` + awarding agency. Lines written earlier,
   keyed only by `generated_unique_award_id`, still count, so an award
   that already went out is not posted again when the feed adds a page id.
3. At most three, largest value first. Largest is the greater of
   obligation and ceiling, and that same figure leads the caption and
   the card. A ceiling is "valued at up to". An obligation is
   "obligated".

Copy is written from that row: `recipient_name`, `awarding_agency`, the
lead value, `naics_code`, PIID, the parent PIID, the vehicle, the signed
date, the release date, the feed's summary, and `set_aside` /
`extent_competed` when those are present. A task order is called a task
order. `contract_vehicle` is quoted only when the feed set it ("under
GSA MAS"); a null vehicle is not guessed from the parent PIID.

When `offers_received` is an integer from 2 through 999, and
`extent_competed` does not mark the award not competed, sole source, or
a follow-on, one line follows the value lines. N is `offers_received`
minus 1: "Beat N other bidders", or "Beat 1 other bidder". A task order
that names `contract_vehicle` says "Won over N other {vehicle} holders"
("Won over 1 other GSA MAS holder" when N is 1), because only holders of
that vehicle could bid. Codes B, C, E, G, and NDO omit the line, and so
does a description containing "not competed", "not available for
competition", "non-competitive", "sole source", or "follow on". A null
count, a count outside that range, or a non-competed extent leaves the
line out. The Slack review shows `Offers received: 7 → 'Beat 6 other
bidders'` or `Offers received: n/a (omitted)`. A feed that sends neither
field is unchanged.

When `action_date` is more than 14 days before `first_seen_at` (or
`first_published_at`), the caption says the record was recently released
and may cite the signed date. It is not taken from OrangeSlices or any
other outlet. The link is the feed's `url`
(`https://pursuitai.net/awards/<slug>`). Claude may rewrite the
template; a rewrite that adds a number, drops the recipient, invents a
vehicle, or calls a task order a new contract is thrown out and the
template is what gets queued. The card is the same square renderer as
the daily cards. Its eyebrow reads TASK ORDER or CONTRACT AWARD, and
the chip uses the lead value.

Nothing posts by itself. Prepare writes `content/awards_pending.json` and
Slack asks for review. Publish waits on the `social-publish` environment.
One approval covers that day's batch, because that file is what the gate
hashes. Rejecting the run posts none of them.

The Slack review names the proposed LinkedIn company tag and how it was
verified: the company website and the Page's website have the same
domain, or the feed `recipient_linkedin_url` resolved to a Page whose
name matches the recipient. No match, or more than one, and the caption
keeps the plain legal name. The mapping is stored in
`content/linkedin_mentions.json` (UEI, organization URN, source, verified
date) and reused. Fix it on the branch with `python engine/mentions.py
set-org`, `block-org`, or `unblock-org` before you approve; publish
checks that file out with the queue and a block or a fix wins over the
proposal.

Up to five executive candidates (Founder, CEO, President, VP, and
Business Development / Growth / Capture) are merged from the feed's
`recipient_executives` and from the company website. They are stored on
`content/awards_pending.json` and, after publish, on
`logs/award_posted.jsonl` with `executive_tagging_status: "pending"` so
a later browser pass can add clickable `@mentions`. They are not written
into the API caption as plain names. Confirmed people can still be
tagged through the API after you confirm them. Push the confirmation,
then approve — the publish job does not start until you approve, and
its checkout is what it posts:

```
python engine/mentions.py confirm-person --uei UEI --name "Jane Doe" \
  --title "CEO" --profile https://www.linkedin.com/in/example
```

A profile URL becomes a real member mention only when People Typeahead
returns a person URN (restricted permission, and only followers of the
PursuitAI Page). Otherwise the confirmed name is plain text. Pass
`--urn urn:li:person:…` when you already have the URN. Unconfirmed names
are left out. At most three mentions go on a post. If LinkedIn rejects
the mention, publish retries that post with the plain caption.

The feed cursor (`logs/award_cursor.json`, the `since` / `next_since`
pair) moves only once every eligible row on the page has been posted or
recorded in `logs/award_skipped.jsonl`. A skipped row failed the caption
rules; delete that line to try it again. Unapproved runs do not move the
cursor, so the same awards come back.

`workflow_dispatch` with **dry run** prints the three posts and writes
nothing. Prepare and dry-run both print, for each award, whether the
website came from the feed or the SAM fallback, the company-tag result,
and the executive candidates. If the feed has no website and
`SAM_API_KEY` is unset, that warning is printed without the key value.

Until `PUBLIC_AWARDS_FEED_TOKEN` is set, the scheduled run logs that and
queues nothing. Add it before expecting posts. See
[SECRETS.md](../SECRETS.md).

### Alarms

- **Missed-run alarm** — `missed-run.yml`, 17:07 UTC Mon–Sat. Alerts if no
  post landed on a day one was due. **It cannot cover the day GitHub drops
  every schedule, because it is dropped too** — see below.
- **Gap check** — a job on `daily.yml`, so it runs whenever the workflow
  fires rather than on a schedule of its own. Reports scheduled days
  immediately before today on which no run was created. This is the
  backstop for the alarm's blind spot; it is retroactive by nature.
- **Dark-channel alarm** — a step on `missed-run.yml`, so same schedule.
  The only one that asks whether a post actually **reached a channel**,
  rather than whether a run was created. Fires on the second consecutive
  scheduled day with no confirmed post, and names the run holding the
  approval gate when there is one. See below for why the other three could
  not see a six-day outage.
- **Heartbeat** — `heartbeat.yml`, Mondays 14:23 UTC. Weekly liveness.
  (UTC like the rest of this section — it used to be written in ET, which
  made it the one time here you had to convert before comparing it to a
  cron.)

---

### Pilot mode (off unless you turn it on)

A 21-day message test aimed at GovCon buyers: 8(a)/SDB owners, BD and capture leads, proposal managers. Five angles in [`content/pilot.json`](../content/pilot.json), posted to LinkedIn, X, and Instagram. The publish job still waits on the `social-publish` environment. The product topic cursor does not advance, so the normal feed resumes where it left off.

`content/pilot.json` still ships `"enabled": false`. The post log shows the switch on from 2026-11-06 through 2026-11-12 (`pilot: true`), starting with angle `fifty-percent` on the Page. Those rows are LinkedIn. Later runs post the same angle to X and Instagram as well. That history is a publish record, not a LinkedIn approval date. `PILOT_MODE=0` forces the test off.

**Settings.** Nothing here turns it on by itself. `content/pilot.json` has `"enabled": false`. To run the test, set one of:

| Switch | Value | Where |
|---|---|---|
| Repository variable `PILOT_MODE` | `1` | GitHub → Settings → Secrets and variables → Actions → Variables. `daily.yml` and `analytics.yml` read this first. |
| Repository secret `PILOT_MODE` | `1` | Same page, under Secrets. Used only when the variable is empty. |
| `content/pilot.json` `"enabled"` | `true` | A commit. Use this if you would rather the flag live in the repo than in Actions. |

`PILOT_MODE=0` forces it off even when the file says enabled. Only the digit `1` turns it on. `true` does not. Unset leaves the file in charge, and the file is off.

**One channel at a time.** `content/pilot.json` `"channels"` ships `x`, `instagram`, and `linkedin` all `true`. Set one to `false` to hold that network. The same switch exists as an Actions variable, and the variable wins:

| Channel | Variable | `0` | `1` | Unset |
|---|---|---|---|---|
| X | `PILOT_X` | off | on | follow `channels.x` |
| Instagram | `PILOT_INSTAGRAM` | off | on | follow `channels.instagram` |
| LinkedIn | `PILOT_LINKEDIN` | off | on | follow `channels.linkedin` |

`daily.yml` passes all three into prepare and publish, and falls back to a secret of the same name when the variable is empty. `true` does not count. A secret of the same name works only when the variable is empty.

Do not put a LinkedIn token in the repo. The token stays the existing `LINKEDIN_ACCESS_TOKEN` secret.

**Who the LinkedIn post is from.** `LINKEDIN_ORG_ID` set → the Pursuit AI Page, same as a normal LinkedIn publish. `LINKEDIN_ORG_ID` unset and the access token set → the member who owns that token. Pilot mode is the deliberate opt-in; it sets `LINKEDIN_ALLOW_MEMBER_POST=1` for that run and says so in the log. No token, or the API rejects the call → status `handoff`, not `skipped`. Slack gets the caption (the same webhook as everything else) and `posted.jsonl` keeps it. The angle still advances when any channel posts or LinkedIn is handed off, so tomorrow is the next message rather than the same one forever.

**X and Instagram when the credentials are not there.** X is attempted only when `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, and `X_ACCESS_SECRET` are all set. Instagram is attempted only when `IG_USER_ID`, `IG_ACCESS_TOKEN`, and `MEDIA_BASE_URL` are set and the portrait JPEG exists. A missing name is status `skipped`. The log prints the names. The channel is not recorded as posted. An expired or rejected token is the same skip: HTTP 401, or a message that says the session or token has expired. The log names the secrets to refresh. Any other API error stays `failed`, so a bad file or an outage still reddens the run.

**What each channel gets.** X uses `hook_x` with the tagged link in the body, inside the 280-character count. Instagram uses the portrait JPEG (`pilot-<id>_ig.jpg`, 1080×1350) and a caption that says the link is not tappable and still includes the URL for someone to copy. LinkedIn uses the landscape card and the full `post` body.

**Links and the log.** Every pilot URL is `https://pursuitai.net/` with:

```
utm_source=linkedin | x | instagram
utm_medium=organic
utm_campaign=pilot21
utm_content=<angle id>
```

The angle ids, in order, are `fifty-percent`, `sam-search`, `teaming`, `proposal-load`, `recompete`. The LinkedIn quartet is written on the `posted.jsonl` row as `utm`, beside `angle_id`. `utm_channels` holds the x, ig, and linkedin quartets the captions were built from. The weekly report groups on the angle id, which is `utm_content`. There is no per-angle landing page in the calendar, so the base URL stays the marketing site.

**Winner.** `analytics.yml` (Mondays 15:41 UTC), after it reads metrics, sends a per-angle summary through `notify`: impressions, engagement, clicks where the platform returned them. The account's own X reply is taken out of `reply_count` before the ranking — those replies are the CTA the bot posts under itself, and they are why a post nobody answered still shows `reply_count` 1. A pilot `handoff` counts as the channel having been addressed for the staleness alarm. A handoff that is not a pilot post does not.

Edit the angle copy in `content/pilot.json`. Leave an id alone once a post using it has shipped.

## Things that will surprise you

### Angles: several points of view on one feature

A topic carries one headline, one stat and one hook per channel, so each
time it comes round it renders the identical card and makes the identical
argument. The Claude rewrite varies the WORDS; an angle varies the POINT —
pain, proof, audience, objection.

```json
{ "id": "price-to-win",
  "headline": "...", "stat": "...", "hook_x": "...",
  "angles": [
    { "headline": "You lost on price. Nobody told you the number.",
      "body": "...", "stat": "...", "hook_x": "...", "hook_ig": "..." }
  ] }
```

The base fields are **angle zero**, not a special case — that copy is
already written, already verified and already clean through the gate, so a
topic adopts angles by ADDING rather than being rewritten, and a topic with
no `angles` key behaves exactly as it always did.

`cards.py`, `adspot.py`, `narration.py` and `captions.py` all read
`topic["headline"]`, `topic["stat"]` and so on, so `angles.apply_angle`
merges into a COPY of the topic dict and the card image and voiceover vary
along with the text — none of those modules changed.

**Selection is indexed by the topic's own post count**, deliberately.
`select_format`'s docstring is the cautionary tale: indexing one rotation
by a counter that also drives another silently re-locks whenever the
periods share a factor, which is how every topic once got pinned to a
single format. A per-topic count advances only when that topic ships, so it
shares no period with the topic cursor or the format cycle.

Compliance applies **per angle**, because an angle carries the three fields
drawn onto the card. A failing angle is dropped and SAID SO
(`[prepare] angle 2 of price-to-win dropped: ...`); an angle that vanished
quietly would leave a topic posting from two of its three forever.

Adoption is per topic. 3 of 23 carry angles today (recompete-radar,
price-to-win, sole-source) for 29 distinct creatives; all 23 at three
angles would be 69.

### Claude's `content` is a list of BLOCKS — never index [0]

`_claude_variant` read `r.json()["content"][0]["text"]`. The first block is
not guaranteed to be the text one; a model may emit a thinking block ahead
of it. On the first live run after the key was set, **two of three captions
died** on `KeyError: 'text'` while the third happened to get text first and
varied correctly — so the run looked two-thirds broken rather than cleanly
broken, and the post still shipped because the except falls back to the
template.

The blind index predates the model bump to `claude-haiku-5-5`; the bump
only exposed it. Fixed by scanning for the first `type == "text"` block
rather than pinning back to the old model — the array shape is the
contract, and an index that held by luck breaks again on the next model.

`copy_varied` now rides on every post record, per channel, so "is the feed
actually varying?" is answered from the log instead of a CI job log that
expires. Per channel because that failure was PARTIAL: one flag would have
read "varied" off LinkedIn and hidden the two that broke. It is computed
AFTER the compliance fallback, or a post reset to vetted copy would still
be recorded as varied.

### Copy variation is wired, safe, and switched off

`captions._claude_variant` rewrites every caption through Claude so a topic
does not ship identical words each time it comes round. In the first 90
posts it ran **zero** times — all 90 shipped the raw template hook, and
`subaward-intel` went out six times byte-identical.

`daily.yml` references `secrets.ANTHROPIC_API_KEY`, but that secret is not
set on the repository, so it arrives as an empty string and the fallback
fires in silence. The code now says so once per run; setting the secret is
the switch.

It is safe to flip. A rewrite can invent a claim, so `prepare()` re-checks
the **rendered** caption (not the template), falls back to the vetted copy
on a violation rather than losing the post, and then hard-asserts before
anything reaches review. `text_linkedin` was missing from that gate until
2026-11-05 — the one surface we publish as the company Page was the one
caption nothing claim-checked. Fixed, and the gate's field list is now
derived by a test so a fourth channel cannot repeat it.

### Rotation used to exile a topic on a single post

`build_rotation` drops the bottom 25% by mean engagement, and the mean was
taken over as little as ONE post. Five of 23 topics — teaming, mpjv,
agency-affinity, fit-scoring, mobile-app — had each posted once, drawn a
weak number, and been removed permanently.

Permanently, because exile is self-sealing: a dropped topic cannot post,
and the only way to earn a better mean is to post. The feed had quietly
shrunk to **18 unique topics** against a 14-day cooldown, which is what
made it repetitive.

`MIN_POSTS_FOR_WEIGHTING = 3` gates the judgement on evidence, applied
symmetrically — a thin topic is neither dropped nor doubled, because
promoting on n=1 is the same error inverted and doubling is the half that
actively causes repetition. Inventory went 18 → 23 unique, median repeat
gap 21d → 27d.

### A failed ad used to look like a chosen card

`prepare()` falls back to the card when an ad build or screenshot capture
fails — right, since losing the day's post is worse. But it rewrote `fmt`
to "card" and told nobody, so the format histogram could not distinguish an
editorial card from a spot that failed to render. Every ad could have been
failing for a month and the mix would have read as a deliberate 48% cards.

The log now carries `format_requested` on degraded posts only (absence is
the signal). Current real mix: 48% card, 23% screenshot, **27% ad** — the
`ad` is a genuine 24fps four-scene spot stretched to the voiceover, so
roughly a quarter of the feed moves.

### LinkedIn truncates a post at an unescaped "(" and reports success

`commentary` is **little text**, not plain text. Its grammar reserves

    |  {  }  @  [  ]  (  )  <  >  #  \  *  _  ~

and the format doc says: *"All reserved characters need to be escaped with
a backslash, even if those characters are not used in one of the supported
elements or templates."* ([little-text-format][ltf], read 2026-11-03.)

What the docs do **not** say is the consequence, and it is the worst one
available: LinkedIn returns **201 Created** and publishes everything up to
the offending character. A paren is mention syntax —
`MentionElement ::= '@' FallbackText? '(' 'Urn' ')'` — so an unescaped `(`
sends the parser looking for a URN and it drops the rest of the post.

Two confirmed cases, both found 2026-11-03:

| post | cut at | lost |
|---|---|---|
| proposal-drafting, 2026-11-03 | char 286 of 570 | 284 chars (50%) — CTA link + hashtags |
| exec-analytics, 2026-10-02 | char 247 of 595 | 348 chars (58%) |

The exec-analytics one had been live and truncated for **a month**. Nobody
noticed, because the surviving text ends on "…top contributors, at-risk
pursuits" — a plausible-looking phrase. That is the thing to watch for:
not an error, just less. **11 of 24 topics carry a paren**; the earliest
sits at character 5, which would have published a 5-character post.

Fixed by `post_linkedin.escape_commentary`, applied at the payload
boundary (not in the caption builder — X and Instagram share those
captions and would publish the backslashes).

**Verified live on 2026-11-03** via a draft (see below), using the worst
caption in the calendar: `8a-copilot`, whose `(` sits at **character 5** —
inside `8(a)`, the most-used term in the product's vocabulary. Unescaped,
LinkedIn publishes the string `The 8`. Escaped, it renders `8(a)` cleanly
with no visible backslashes and the caption runs through to the hashtags.

That matters beyond this one topic: every 8(a) caption was headed for the
same fate, and the surviving fragment would have been short enough that
nobody would have mistaken it for a real post — unlike exec-analytics,
which read plausibly and went unnoticed for a month.

`#` and `_` are deliberately **left unescaped**, against the blanket rule,
because escaping them breaks things that demonstrably work: recompete-radar
(2026-10-06) carries a `_` at char 430 and three hashtags and published
complete, link shortened to lnkd.in. Escaping `_` would put backslashes in
a UTM string; escaping `#` would publish literal `#GovCon` text.

[ltf]: https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/little-text-format

### Previewing a LinkedIn post before it is public

```bash
python engine/run.py --prepare
python engine/run.py --approve
python engine/run.py --publish --draft --skip-x --skip-ig
```

`--draft` sets `lifecycleState: "DRAFT"`. LinkedIn parses and renders the
post, Page admins see it under **Page → Admin tools → Manage posts →
Drafts**, members see nothing. Then look at it, and if it reads correctly
re-run without `--draft` to publish for real.

It exists because the escaping fix above cannot be verified any other way:
our token has `w_organization_social` but not `r_organization_social`, so
`GET /rest/posts/{urn}` is a 403 and there is no reading back what LinkedIn
stored. The only way to see how a caption survives the little-text parser
is to let it parse one.

**A draft is not a post**, and the code is careful about this in four
places, because a draft mode that is easy to leave on is a silent-failure
generator — the same shape as the truncation bug that prompted it:

| | behaviour |
|---|---|
| status | `drafted`, its own value — never `posted` |
| rotation | topic **not** consumed, section **not** burned |
| exit code | `0` — a deliberate draft is not an incident |
| summary line | "DRAFT ONLY — nothing is public", never "posted to" |

It is off unless `--draft` is passed (or `LINKEDIN_DRAFT=1` is exported —
the flag is the mechanism, and exactly `"1"`, matching
`LINKEDIN_ALLOW_MEMBER_POST`). Prefer the flag: argv cannot outlive the
command that typed it, and leaving this on is the whole hazard.

Drafts do not auto-expire. Delete one from the Page after reviewing it, or
they pile up in the admin view.

### The cron runs ~2 hours late, and that is normal

GitHub documents it: *"The `schedule` event can be delayed during periods
of high loads… If the load is sufficiently high enough, some queued jobs
may be dropped."*

**Not one scheduled run has ever started on time**, and the lag is
growing. Re-measured 2026-10-07 across all four crons in this repo:

| week of | median delay |
|---|---|
| 2026-08-17 | 29 min |
| 2026-08-24 | 86 min |
| 2026-08-31 | **208 min** — step change, cause unknown |
| 2026-09-28 | 299 min |
| 2026-10-05 | 442 min |

`daily.yml` alone, n=20: **min 171, median 259, max 456** minutes late.
It is not specific to this workflow or this repo — `pursuit-ai`'s 04:00 UTC
Sunday scan runs 78–248 min late too. The delay is in run CREATION, so
nothing in the workflow file can shorten it.

The response was to stop fighting it and give it room: the post cron moved
from 13:37 to **05:13**, so even the worst delay ever measured still lands
the review ping before 9 AM ET. The missed-run alarm sits at 17:07 —
**714 minutes after the cron** — because an alarm that cries wolf is
worse than no alarm: the next real one gets dismissed.

This is a buffer, not a cure. If the median passes ~7h the buffer is spent,
and the fix is to create the run over the API (`workflow_dispatch`) from a
scheduler that honours a clock.

**Do not "fix" a late run.** Only a *missing* one is a problem.

### …and some days it does not run at all

On **2026-08-27** GitHub dropped *every* scheduled run for this repo — the
post (then at 13:37) and the alarm at 17:07. No run records, no failures, no
incident on GitHub's status page. Nothing on our side had changed: cron
intact, workflow `active`, default branch correct, YAML valid.

Two things follow, and the second is the one that bites.

**A drop leaves no trace.** A late run is visible; a dropped one is
indistinguishable from a day nobody scheduled. Check for the *absence* of a
run record, not for a failure.

**The alarm shares the failure mode it detects.** `missed-run.yml` is itself
a scheduled workflow, so the day GitHub drops schedules it is dropped too.
It is structurally blind to its own case and no tuning fixes that — a
scheduled workflow cannot detect its own non-execution. That is why the gap
check lives on `daily.yml` and looks *backwards*: only a workflow that
actually fired can report one that did not.

The residual hole cannot be closed from inside GitHub Actions: if every
scheduled workflow is dropped for several days running, nothing reports
anything until one fires again — and then the gap check reports the whole
outage at once.

### An unapproved run blocks every run behind it

`daily.yml` declares `concurrency: {group: daily-post,
cancel-in-progress: false}`. A run parked at the `social-publish` approval
gate still **occupies** that group. GitHub allows one running plus one
queued, so every later day's run sits behind it, and each new day displaces
the previously queued one.

On 2026-09-24 a run was prepared, reviewed and never approved. What
followed:

| date | run | what happened |
|---|---|---|
| 09-23 | 35899069825 | posted — the last one for six days |
| 09-24 | 36037729396 | **waiting** on approval; holds the group |
| 09-25, 09-26, 09-28 | three runs | cancelled before starting a single job |
| 09-29 | 36614910522 | pending, zero jobs |

The review notification lives inside `prepare`, and `prepare` never ran —
so the outage **suppressed its own evidence**. No Slack arrived, which read
as "quiet day" rather than "blocked".

Every monitor said healthy, and each for a defensible reason:

- `missed_run.check` and `preceding_gap` ask whether a run was **created**,
  deliberately — an unapproved run is the operator exercising the gate.
  Runs were created every day.
- the weekly heartbeat counted two posts inside its trailing 7-day window,
  because they landed just before the outage began. A trailing count cannot
  distinguish "posting" from "stopped five days ago".

**If the channel goes quiet, look for a run in `waiting` first.** Approving
or rejecting it drains the queue. The dark-channel alarm now reports this
case by name, and the heartbeat's verdict is measured from the last post
rather than from a window total.

One more thing to expect when you drain it: approving the stale run puts
its `publish` and the released run's `prepare` in flight at once, and they
both write to `develop`. That collision is what lost the 2026-09-29 post —
all three writers now share `scripts/commit_and_push.sh`, which rebases and
retries.

### An `ad` takes 9–13 minutes to prepare, and that is not a hang

Observed: **8.8 min** on the first successful ad run (2026-07-29),
**~13 min** on 2026-08-07. A `card` finishes in well under a minute, so
the contrast reads as a stall when it is not.

The cost is real work: ~550 frames rendered in PIL at **3× supersampling**
(a 3240×3240 canvas per frame at 1:1) on a 2-core runner, plus a Claude
narration call and Kokoro TTS before any of it starts.

Before concluding a run is stuck, check **which step** it is on:

```bash
gh run view <run-id> --json jobs \
  --jq '.jobs[] | select(.name=="prepare") | .steps[]
        | select(.status!="completed") | .name'
```

`Prepare assets + captions` on an ad is patience. Anything else for that
long is worth looking at.

### apt can stall for tens of minutes

On 2026-08-07 the `Install ffmpeg` step hung past **17 minutes**. Nothing
was wrong with the render — a Debian mirror was simply not responding, and
the step had no bound, so it was on course to burn the whole 30-minute job
budget and lose the post window.

`daily.yml` now caps that step at **6 minutes** (a healthy install is under
two), matching the guard `test.yml` had carried since PR #9 — that lesson
existed for a year and was never back-ported to the job that actually
publishes. A test asserts every `apt-get install` across all workflows sits
under a step timeout.

**It resolved on its own.** If it happens again: cancel, re-dispatch, and
expect a fast failure rather than a long one. Nothing is lost — no post
published, no topic consumed.

**Every run installs ffmpeg and the ~1 GB voice model, including the three
formats that need neither.** Gating them would mean surfacing the
rotation's format choice before `prepare` runs, which is a real refactor,
not a flag. Until then, a `card` post can fail on a video dependency.

### Local rendering lies about fonts

`cards.py` prefers DejaVu and falls back to Arial. CI has DejaVu; macOS
does not. **DejaVu is wider**, so copy that fits locally can overflow on
the runner.

The card-overflow test therefore **skips** when DejaVu is absent rather
than passing against the wrong font — a visible skip beats a false green.
It shipped a broken card twice before that skip existed.

**Card layout is confirmed by CI, not by your laptop.** Install DejaVu
locally if you want the check to mean something here.

### A screenshot post shows the topic's own feature card

Not a crop of the marketing site. `capture_topic()` grabs the element the
live site tags `data-social-shot="<topic-id>"` (added in pursuit-ai#2146)
and composes it onto the brand gradient: a 16:9 spotlight for X — headline,
stat and price beside the card — and a 4:5 fill for Instagram, which gains
a headline above the card only when the card does not already fill the
frame. ~8s per topic.

It got here the long way, and the wrong turn is worth knowing. Screenshot
posts originally took a viewport crop of whatever generic section a cursor
landed on, and **every screenshot post for two months used the identical
hero image** — the selection loop broke on the first section that existed,
and the site root always exists. Rotating the sections fixed the repetition
and made relevance *worse*: an 8(a) post then showed Opportunity Discovery,
Grants and AI Fit Scoring. A different generic image is still generic.

Two things the old approach taught, both still live:

* **The page animates.** Sections fade in on scroll and numbers count up, so
  a capture races all of them. One caught a counter mid-count reading 0
  where it should have read 97. Captures now run with
  `reduced_motion="reduce"`.
* **Anything pinned to the top is painted OVER the element**, and an element
  screenshot takes pixels as rendered — the site nav landed inside the frame
  and clipped tall cards. `_hide_pinned_chrome` matches on *computed
  position*, not tag name: the first attempt hid `header`, the nav is a
  `<nav>`, and it silently did nothing.

**The fallback still exists and still matters.** A topic whose anchor is
missing from the live site — a new topic, or a capture against a deploy
that predates the anchors — falls back to a generic section, so it gets a
weaker post rather than no post. `pricing-plans` takes it permanently: its
anchor tags a whole *section*, 6.13 tall/wide against 0.58–1.32 for every
real card, and composed it was an illegible sliver. `SECTIONS_WITHHELD`
records the three generic sections not fit to publish, each with the defect
it shows, because an undocumented exclusion rots into superstition.

### A reel container that comes back ERROR is re-created

On 2026-08-17 a reel failed with `2207085` — a code **outside** Meta's
documented `2207001–2207057` range, so no file-shaped complaint fired
(`2207026` is "video format is not supported", `2207052` is "could not be
fetched") and nothing distinguished a bad file from a transient transcode.
Those need opposite responses, so nothing was done for ten days.

It was transient. The 2026-08-24 ad published from the same renderer and
pipeline, and a fresh container for that file transcodes clean. The answer
was in `posted.jsonl` the whole time; **nothing surfaced it because the reel
path had no CI coverage** — `validate_ig.py --reel` existed for exactly this
and was never wired in. It is now a step in the credential-validation job.

`post_reel` retries an `ERROR` verdict once. Deliberately nothing else: a
rejected *creation* is a 4xx about credentials or payload that an identical
re-send cannot fix, and a container that never *finishes* burns the full
ten-minute poll first, which twice over does not fit the publish job's
thirty-minute budget. That distinction is why `ERROR` raises its own
`ContainerProcessingError` rather than being matched on message text.

**Confirmed, not inferred.** On 2026-08-27 the exact rejected file was
re-run through a fresh container with `--reel --file
assets/video/pricing-plans_ad.mp4` and reached `transcode FINISHED`. The
file was never bad, and a second attempt on the day would very likely have
published it.

Getting there needed `--file`, because `--reel` defaults to the NEWEST
posted video — which by then was a later, healthy ad. A run had already come
back green against that file and said nothing about the one in question, so
the output now names its target and marks whether `--file` chose it. A green
reel check that tested something else looks identical to one that did not.

### Instagram accepts JPEG only

Meta's reference: *"JPEG is the only image format supported."* Everything
renders as PNG, so the Instagram variant is converted at **prepare** time —
prepare is what syncs to the bucket, so a file created during publish is
never uploaded for Instagram to fetch.

### A conflicting PR is not a failing PR

GitHub cannot build a merge commit for a conflicting PR, so **it runs no
checks at all**. No red X — just silence that looks identical to "still
queuing."

---

## Runbook

### Post to LinkedIn by hand (fallback)

The daily run posts to the Pursuit AI Page through the API after the
`social-publish` approval. The 60-day token re-auth and the expiry warning
are unchanged — see [LINKEDIN_ACCESS.md](LINKEDIN_ACCESS.md). Use the
preview when that path is down, or for a one-off you intend to paste
yourself:

```bash
.venv/bin/python scripts/preview.py --linkedin              # next card
.venv/bin/python scripts/preview.py --linkedin --format ad  # animated spot
.venv/bin/python scripts/preview.py --posted <topic-id> --channel linkedin
```

Nothing is marked posted until that last command, so re-running gives you
the same topic back. An animated spot needs the voice model + ffmpeg and
takes 2–3 min per ratio.

### Re-post one channel after a single-channel failure

The topic is consumed once *any* channel reaches an audience, so a naive
re-run duplicates on the healthy channel. Instead:

```
Actions → Daily social post → Run workflow
  format = <same>   topic = <same>   skip = x        (or skip = ig)
```

`--topic` is **out-of-band**: the rotation does not advance, so the
correction cannot consume whatever was genuinely due next.

### Verify Instagram credentials before trusting them

```bash
export IG_USER_ID=... IG_ACCESS_TOKEN=... MEDIA_BASE_URL=...
.venv/bin/python scripts/validate_ig.py --container   # image path
.venv/bin/python scripts/validate_ig.py --reel        # video path
```

Publishes nothing. Containers expire in 24h. **It fails deliberately on a
token expiring within 7 days** — a chain can be perfect and still not
survive a daily cron.

You usually do not need local secrets for this: both paths now run in CI —
Actions → *Tests & credential validation* → Run workflow, with
`validate_credentials` ticked. That is also the only way to exercise them
with the same credentials production publishes with. NB `--reel` builds a
real REELS container each run, so it is no longer a free check.

### Replace a bad post

Neither platform can swap media on a live post. Delete it by hand, then
re-post out-of-band with `skip` set to the healthy channel. **Deleting an X
post does not delete its threaded reply** — that has to go separately or it
is left orphaned.

---

## Claims discipline

Every publishable claim is traced to executing code, a primary regulatory
source, or a dated operator measurement. `verification` on each topic in
`content/calendar.json` records the evidence — and, where a previous pass
got it wrong, what it missed.

**The lesson worth carrying:** an independent audit overturned 5 of 22
claims that had been marked VERIFIED. In every case the `source_ref` proved
the *easy half* of the sentence — the 30-occupation constant but not the
feed list; the accepted file types but not the schema's fields. A ref that
proves part of a claim reads exactly like one that proves the claim.

`source_type` values: `code`, `external`, `external+code`, and
`code+operator` — the last for a figure code *cannot* confirm (a production
row count), which must record what was measured and when.

---

## What the gates do and do not check

Compliance, pronunciation, freshness, card-overflow and the claims schema
all check whether a post is **permitted**. None check whether it is
**good**.

All four of these passed every automated gate and were caught by a human
looking at the result:

- a video that shipped **silent**, with text pulsing in and out
- a screenshot with its **headline sliced in half**
- a screenshot that was perfectly rendered and **about the wrong feature** —
  8(a) copy over a picture of Opportunity Discovery, Grants and AI Fit
  Scoring
- six days of **no posts at all**, while three monitors reported healthy

The third is the instructive one. Nothing was broken: the image was sharp,
correctly cropped, on-brand, and every check passed. It was simply not about
the thing the post was about, and no gate has an opinion on that. Relevance
is not a property any of these tests can see.

The fourth is a different lesson from the first three: the gate is not only
something to pass, it is something that can **stick**. An approval nobody
gives is indistinguishable from a quiet week unless something is watching
the output rather than the machinery.

That is the work the approval gate exists to make possible. Look at the
post, not just the checkmark — and if there is no post to look at, find out
why before assuming there was nothing to say.

---

## Open threads

- **Customer win detection** — spec handed to the main-app session:
  detect when a *customer* wins via `contract_awards.recipient_uei →
  company_profiles.uei`, with explicit opt-in before naming anyone.
- **Cron timing** — the third data point arrived and changed the question:
  2026-08-27 was not a delay but a **drop**. Moving the cron earlier does
  nothing for a drop, so this is now about whether ~2h late is worth
  correcting on its own. Probably not.
- **LinkedIn Page posting** — live, after the `social-publish` gate. The
  60-day token re-auth, the expiry warning, and the manual preview fallback
  are in [LINKEDIN_ACCESS.md](LINKEDIN_ACCESS.md). Earlier refusals and the
  in-review application notes in that file are historical.
- **Hero animation** — was: a looping animation drifting across the headline
  in captures. Largely moot now that captures run with
  `reduced_motion="reduce"` and target an element rather than a viewport.
  Still live for the generic-section fallback, which is why
  `how-it-works`, `pipeline-board` and `why` remain withheld.

---

## Where the rest lives

| | |
|---|---|
| How it works | [README.md](../README.md) |
| Credentials | [SECRETS.md](../SECRETS.md) |
| LinkedIn Page API, and the historical access record | [LINKEDIN_ACCESS.md](LINKEDIN_ACCESS.md) |
| Why each claim is trusted | `verification` blocks in `content/calendar.json` |
| Why a change was made | the PR that made it — they record reasoning, not just diffs |
| Gotchas | test docstrings, which name the incident they came from |
