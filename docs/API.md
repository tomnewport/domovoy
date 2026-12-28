# API reference

The backend exposes a single [django-ninja](https://django-ninja.dev/) API
mounted at **`/api/`**, composed of three versioned routers. This document
describes the API **as it is today**. Interactive, always-up-to-date docs are
served at **`/api/docs`** (Swagger UI) and the raw schema at
**`/api/openapi.json`** — the frontend's typed client is generated from the
latter.

> Some endpoints have known quirks/bugs; these are noted inline and linked to
> their tracking issues so this document reflects the **actual** behaviour.

## Conventions

- **Base path:** all routes below are relative to `/api/`.
- **Content type:** `application/json` for request and response bodies.
- **Errors:** failures raise `HttpError` and return
  `{"detail": "<message>"}` with the relevant 4xx status.

## Authentication

Three auth modes are used across the endpoints (implemented as django-ninja
security classes in `domovoy/domovoy/security/`):

| Mode | Header | Used for |
| --- | --- | --- |
| **Session key** | `x-session-key: <key>` | All authenticated endpoints. The key is returned by `POST /users/v1/session`. Resolves to a verified `DmvUser`; 401 otherwise. |
| **Hashcash** | `X-Hashcash: <header>` | The two public, abuse-prone endpoints (`POST /users/v1/email_code`, `POST /users/v1/new`). A proof-of-work header solved by the client; see [ARCHITECTURE.md](ARCHITECTURE.md#authentication--abuse-protection). |
| **None** | — | `GET /users/v1/hashcash` only. |

> The session-key + hashcash scheme is slated for replacement by a hosted OAuth2
> provider — see issues #17 (provider) and the hashcash-removal checklist.

---

## Users — `/api/users/v1/`

### `GET /session` — current session
**Auth:** session key. Returns the logged-in user and session expiry.

`200` → `ActiveSessionResponse`
```jsonc
{
  "id": 1, "email": "h@example.com", "username": "HBerherbo",
  "name_full": "Herberto Berherbo", "name_short": "Herb",
  "session_expires": "2026-01-01T00:00:00Z"
}
```

### `POST /session` — log in (create session)
**Auth:** none. Verifies one or more authentication factors and starts a session.

Body — `CreateSessionRequest`:
```jsonc
{
  "email": "h@example.com",
  "factors": [
    { "factor_type": "password", "password": "…" }
    // or { "factor_type": "email_code", "email_code": "<uuid from email link>" }
  ]
}
```
At least **one** factor must verify and the user's email must be verified.
`200` → the session key (string), also returned in the `x-session-key`
response header.

### `DELETE /session` — log out
**Auth:** session key. Deletes the server-side session. `200` → empty.

### `POST /email_code` — request a login link
**Auth:** hashcash. Query param `email`. The hashcash subject **must** equal the
requested email. Emails a one-time magic link (30-min expiry, 1-min resend
backoff). `200` → empty.

> Currently the email is **printed to stdout**, not sent (see issue #12).

### `POST /new` — register
**Auth:** hashcash (subject must equal `body.email`).

Body — `UserRegistrationRequest`: `name_short`, `name_full`, `email`,
`username`, `password`. Creates the user and sends an email-verification link.
`200` → empty.

> The "email already in use" branch currently returns a malformed response
> instead of a 400 — see issue #13.

### `GET /settings` — your capacity settings
Session key. `200` → `UserSettingsSchema`: `timezone` (IANA name), `slot_times`
(`{morning, afternoon, evening}`, each `{start, end}`), `normal_capacity` (seven
days, Monday first, each `{morning, afternoon, evening}` in %).

### `PATCH /settings` — change them
Session key. Body — any of the three. `422` for an unknown timezone, slots that
are out of order or overlap, or a week that isn't seven days of 0–100%.

### `GET /hashcash` — proof-of-work config
**Auth:** none. `200` → `HashcashConfig` (`version`, `nonces`, `difficulty`,
`time`). The client uses this to solve the `X-Hashcash` header.

---

## Homes — `/api/homes/v1/`

All endpoints require a **session key**. Users only ever see homes they are a
member of. Changing a home, its jobs or its members' access needs **edit
access** (`home_access: "edit"`); members with view access get `403`.

### `GET /homes` — list my homes
`200` → `list[HomeSchema]` (each with `id`, `name`, `description`,
`capacity_enabled`, and `memberships` → `[{ score, home_access, job_assignment, capacity_sharing, user }]`).

### `POST /homes` — create a home
Body — `CreateHomeRequest` (`name` 3–100 chars, `description` ≤ 1000). The
creator becomes the first member. Limited to **5 memberships per user** (403
beyond). `409` if you already have a home with that name (ignoring case).
Other users' home names are never checked, so they can't be discovered.

### `PATCH /homes/{home_id}` — update a home
Body — `UpdateHomeRequest` (optional `name`, `description`,
`capacity_enabled`, which switches the capacity planner on for the home's
members). `403` if not a member or without edit access; `409` if you have another home with the new name.

### `PATCH /homes/{home_id}/members/{user_id}` — change a member's settings
Body — `UpdateMembershipRequest`, all optional: `home_access` (`view`/`edit`),
`job_assignment` (bool), `capacity_sharing` (`load`/`read`/`write`).
- `home_access` and `job_assignment` need edit access. A home always keeps one
  member with edit access (`400` otherwise).
- `capacity_sharing` can only be changed by the member themselves (`403` for
  anyone else).
- Turning `job_assignment` off assigns the member's current jobs in the home to
  someone else.

`200` → `MembershipSchema`. `404` if either of you isn't a member.

### `DELETE /homes/{home_id}/members/{user_id}` — leave, or remove a member
Your own user id leaves the home; anyone else's needs edit access. `400` if it
would leave the home empty, or without a member with edit access. Their current
jobs in the home are given to someone else, and their holidays in it deleted.

### `POST /homes/{home_id}/invites` — make an invite link
Needs edit access. Body — `CreateInviteRequest`: the new membership's
`home_access` (default `view`), `job_assignment` (default true), the most
`capacity_sharing` to ask for (default `load`), and `days_valid` (1–30,
default 7). `200` → `CreatedInviteSchema`, including the `token` for the link
`/join/{token}`. Only a SHA-256 of the token is stored, so it's never shown
again.

### `GET /homes/{home_id}/invites` — invites not used yet
Needs edit access. Unused, unexpired, not withdrawn; newest first.

### `DELETE /homes/{home_id}/invites/{invite_id}` — withdraw an invite

### `GET /invites/{token}` — what an invite offers
For the logged-in user: `InvitePreviewSchema` (home, who invited them, the
settings, `already_member`). `404` once it has expired, been used or been
withdrawn.

### `POST /invites/{token}/accept` — join with an invite
Body — `{ capacity_sharing }`: no more than the invite asks (`400`). Works once.
`409` if already a member; `403` beyond 5 homes. `200` → the home.

### `GET /holidays` — list my holidays
Those that haven't ended yet (a holiday runs to the end of its last day),
earliest first; `?include_past=true` returns all of them.
`200` → `list[HolidaySchema]` (includes the nested membership + home).

### `POST /holidays/` — create a holiday
Body — `CreateHolidaySchema` (`home_id`, `from_date`, `to_date`, `note`).
Validates `from_date ≤ to_date` and that it ends in the future. `200` → empty.

### `PATCH /holidays/{holiday_id}` — edit a holiday
Body — `UpdateHolidaySchema` (`from_date`, `to_date`, `note`). Same validation
as creating one. Only the owning user's holidays; `404` otherwise.
`200` → `HolidaySchema`.

### `DELETE /holidays/{holiday_id}` — delete a holiday
Only the owning user's holidays. `404` otherwise. `200` → empty.

---

## Regular jobs — `/api/regular_jobs/v1/`

All endpoints require a **session key** and are scoped to the caller's homes.
Creating, editing, deactivating and reactivating jobs need edit access in the
job's home. With view access a member can do any job, and snooze their own.

### `GET /definitions` — list job definitions
Query params: `home_id` (optional filter), `assignee` (`"*"` for any assignee,
or a user id), `include_inactive` (default false: deactivated jobs are left out).
`200` → `list[RegularJobDefinitionSchema]` (the full job incl. `rules`,
the `next_assigned_*` scheduling fields; `cycle_days`, the usual gap between
scheduled dates; `active`; `kind`, `blocked_by`,
and `waiting_for`: the id of the one-off job this one is still waiting for, or
`null`). One-off jobs that have been done are left out.

> The `assignee` filter currently references a non-existent field and will raise
> `FieldError` — see issue #13.

### `POST /definitions` — create a job definition
Query param `home_id`. Body — `CreateRegularJobDefinitionRequest` (`name` 5–100,
`description` ≤ 1000, `value_min`/`value_max`/`value_default`). Limited to **500
jobs per home**. The first assignment is computed via `adjust()`. `200` (no body).

### `PATCH /definitions/{definition_id}` — edit a job definition
Body — `RegularJobDefinitionEditSchema` (all fields optional: `name`,
`description`, `open_for_days`, `criticality`, `rules`, value fields). If `rules`
change, the assignment is recomputed. `200` → `RegularJobDefinitionSchema`.
`400` for a one-off job (edit those with `PATCH /one_off_jobs/{id}`).

### `POST /one_off_jobs` — set up a one-off job
A job done once, by anyone in the home. Query param `home_id` (`404` if it isn't
yours). Body — `OneOffJobRequest`:
- `name` (1–128), `description` (≤ 1000, default empty);
- `value`: points, 0–1000, default **60** (stored as min = max = default);
- `priority`: `L`/`M`/`H`, default **`M`** (stored as `criticality`);
- `start_date`, `due_date` (optional dates, in the home's time: from 00:00 on
  the start date, due by 23:59 on the deadline; a deadline before the start is
  `422`);
- `blocked_by` (optional): another one-off job in the same home, not yet done,
  that has to be done first; `400` otherwise.

It has no rules or assignee, and is never rescheduled.
Limited to 500 jobs per home with the regular ones. `200` →
`RegularJobDefinitionSchema`.

### `PATCH /one_off_jobs/{job_id}` — change a one-off job
Same body as creating it (every field, replacing the old values). `blocked_by`
can't make jobs wait for each other in a circle (`400`); a link to a job that's
since been done can be kept. `409` once the job has been done, `400` if it isn't a
one-off job. `200` → `RegularJobDefinitionSchema`.

### `GET /definitions/{definition_id}/instances` — completion history
`200` → `list[RegularJobInstanceSchema]` (each completion: who, value, and the
assigned/start/due/completed timestamps).

### `POST /definitions/{definition_id}/instances` — claim / complete a job
Body — `CreateRegularJobInstanceRequest`:
- `value` (optional): clamped to the job's min/max.
- `assigned_at` (optional, but the app always sends it): the job's
  `next_assigned_date` as the client last saw it, naming the occurrence being
  completed. Every claim, snooze or reassignment sets a new one, so if it no
  longer matches, that occurrence was already dealt with and the claim is
  refused with **`409`** and nothing changes. This is what stops a double tap or
  a retry from counting twice. (The due date can't do this: a daily job done
  early is due "tomorrow" again.) The job row is locked while this is checked.

Awards the job's points (the same whoever does it and however late),
re-normalises scores, records the instance, and re-assigns the next
occurrence. A one-off job is then finished: claiming it again is `409`, and
while it's waiting for another one-off job, `400` (with that job's name).
`200` → `ClaimResponse`:
```jsonc
{
  "value": 12,                 // points awarded
  "statistics": { … },         // HomeStatistics (per-member daily scores, 30d)
  "result": { … },             // RuleComputeResult for the new assignment
  "definition": { … }          // the job now: next assignee and dates
}
```

### `GET /definitions/{definition_id}/snooze` — snooze options
`200` → `list[SnoozeOption]` (`{ label, date }`) — suggested later dates.


### `POST /definitions/{definition_id}/snooze` — snooze to a date
Query params `new_date`, and optionally `assigned_at` (as for claims: `409` if
that occurrence has since been completed or moved). Reschedules the current
assignment's due/start dates. `200` → `RegularJobDefinitionSchema`, the job now.
`400` for a one-off job (change its deadline instead).

### `GET /pace` — how often each job was done, against its schedule
Query param `home_id` (`404` if you aren't a member). For every active regular
job:
- `done_30`, `done_90`, `done_365`: times done in the last 30, 90 and 365 days
  (whole days in the home's time, today included); `done_all`: ever.
- Over the last year (or four of its cycles, if longer; or since it was first
  done): `intended`, the times its rules scheduled it, simulated over that
  period so a seasonal job is only expected in season; `done`, the times it was
  done; `ratio`, intended / done (1 on schedule, 2 done half as often, 0.5 twice
  as often, `null` if not done at all); and `since`, the period's start. All four
  are `null` for a job without rules or never done.

`200` → `list[JobPaceSchema]`.

### `POST /definitions/{definition_id}/deactivate` — take a job out of use
Instead of deleting it: it's no longer listed (unless `include_inactive`) or
assigned, and leaves the upkeep ideal. Its completions, and the points they
earned, stay in every total and feed. Claiming or snoozing it is `400`, and one-off
jobs waiting for it no longer wait. `200` → `RegularJobDefinitionSchema`.

### `POST /definitions/{definition_id}/reactivate` — put it back in use
A regular job is assigned afresh from today; a one-off keeps its dates. `200` →
`RegularJobDefinitionSchema`.

### `GET /statistics` — points per member per day, for one home
Query params `home_id` and `days` (1–365, default 30). `404` if you aren't a
member. `200` → `HomeStatistics`: `dates` (one per day, oldest first) and, per
member, `id`, `name`, `name_short`, `relative_score` (the fairness balance) and
`daily_scores` (points earned each day).

### `GET /instances` — recent completions across your homes
Newest first. Optional query params: `home_id`, `user_id`, `since` (datetime),
`before` (datetime; pass the last item's `completed_at` for the next page) and
`limit` (1–100, default 30). `200` → `list[JobCompletionSchema]`: `id`,
`job_id`, `job_name`, `home_id`, `value` (points),
`completed_by_id`, `completed_at`, `due_at`, and `on_time` (completed by the end
of its due date; `null` if it had none).

### `GET /upkeep` — how well a home is keeping up
Query params `home_id` and `days` (7–365, default 56). `404` if you aren't a
member. `200` → `HomeUpkeep`:
- `ideal_per_week`: the points a week of every job done on schedule would earn.
  Each job's rules are simulated over two years to get its average occurrences
  per week (from the average gap between scheduled dates), times its
  `value_default`. Jobs without rules count for nothing.
- `dates` / `daily_points`: points actually earned each day from regular jobs,
  oldest first.
- `daily_jobs` / `daily_on_time` / `daily_late`: jobs completed each day, and
  how many of those met or missed their due date (by the same test as
  `on_time` in `GET /instances`; jobs with no due date are in neither).
- `jobs`: each job's `per_week`, `value` and `points_per_week`, largest first
  (active regular jobs only).
- `contributors`: who earned `daily_points`, as `{ user_id, name, daily_points }`
  aligned with `dates`: every current member (even with no points), then anyone
  else who did a job in the period, by user id.

The ideal uses today's jobs and rules, so older weeks are compared against the
current schedule. One-off jobs are left out of both sides: they aren't part of
the schedule (they still count as points in `GET /statistics`).

---

## Capacity — `/api/capacity/v1/`

The capacity planner ([CAPACITY.md](CAPACITY.md)). All endpoints require a
**session key**. What you see of other people follows their sharing level;
`capacity/access.py` (`Viewer`) holds the rules.

You can see your own capacity, and that of the members of your homes that have
the planner on (`capacity_enabled`). Someone's sharing level towards you is the
highest `capacity_sharing` of their memberships of the homes you share. With
`load` you see their load, not their commitments; with `read` or `write`, all
their commitments in all their homes. Commitments in your own homes are always
shown in full.

### `GET /people` — whose capacity you can see
`200` → `list[PersonSchema]`: `user`, `me`, `detail` (`full` or `load`),
`sharing` (theirs towards you; `null` for yourself) and `home_ids` (the homes
you share).

### `GET /load` — load per day and slot
Query params `start`, `end` (dates; widened to whole weeks, at most 3 years),
`people` (repeatable user ids; default yourself) and `tag` (only work with
that tag, whatever the case; `403` for anyone who shares their load only).
`404` for anyone you can't see. `200` → `LoadSchema`:
- `people[]`: `user_id`, `detail`, `normal_capacity` (Monday first),
  `days` (only days with load: `confirmed` and `tentative` % per slot,
  added up over every commitment in every home the person belongs to, whether
  or not the planner is on there, so over 100 is possible), `weeks` and
  `commitment_ids` (theirs in the range that you can see).
- `weeks[]`: `start` (Monday); `confirmed` and `with_tentative`, the week's
  load as % of its normal capacity (`null` if it has none); `busiest_day` and
  its two figures; `out_of_hours` (load in a slot with no normal capacity) and
  `at_risk` (within capacity on confirmed work, over it with tentative work).
- `commitments[]`: `id`, `home_id`, `home_name`, `name`, `status`, `tags`, for
  the commitments in the range you may see in full.
- `bars[]`: each phase (`preparation`, `main`, `wrap_up`) of each occurrence
  of those commitments in the range: `commitment_id`, `part_id`,
  `occurrence_index`, `first`, `last`.
- `milestones[]`: those due in the range, of the commitments you can see in
  full that involve the people (as in `GET /milestones`).

### `GET /commitments` — commitments you can see in full
Optional query params `home_id`, `person`. `200` → `list[CommitmentSchema]`:
`id`, `home_id`, `home_name`, `name`, `description`, `status` (`confirmed` or
`tentative`), `tags`, `parts`, `created_by_name`, `updated_by_name`,
`created_at`, `updated_at`, `can_change` and `milestones` (definitions: `id`,
`name`, `anchor`, `offset_days`, `date`, `part_id`, `per_occurrence`). Each
part has `id`, `name`,
`start_date`, `main`, `preparation`, `wrap_up` (each a `Phase`: `days`,
`weekdays` (0 = Monday), `load` per slot) and `repeat` (`{every, unit: day |
week, until | count}`, or `null` for once), and its `occurrences` (`index`,
`nominal_date`, `offset_days`, `length_override`, `cancelled`, `start`).

### `GET /commitments/{id}` — one commitment
`404` if you can't see it in full.

### `POST /commitments` — add a commitment
Body — `CreateCommitmentRequest`: `home_id`, `name`, `description`, `status`,
`tags` (names; matched per home, ignoring case), `parts` (1–50, without
`id`) and `milestones` (definitions: `name`, `anchor` (`date`,
`preparation_start`, `occurrence_start`, `occurrence_end` or `wrap_up_end`),
`offset_days`, `date` for the `date` anchor, otherwise `part` (its position in
`parts`), and `per_occurrence`). Allowed in homes you can edit, and in the single-person homes of anyone
sharing `write` with you; `403` otherwise (`404` for homes you can't see).
`400` if the planner is off in that home. A pattern must end, within 2 years
and 500 occurrences (`422` otherwise).

### `PATCH /commitments/{id}` — change a commitment
Body — `UpdateCommitmentRequest`: any of `name`, `description`, `status`,
`tags`, `parts`, `decisions`, `milestones`. `parts` and `milestones` are each
the whole list: give an `id` to change one, leave it out to add one; those not
listed are deleted (without `parts`, a milestone's `part` is a position in the
commitment's parts). Milestones follow their occurrences, reviews included.
Allowed where you could add one; `403` if you can only see it.

A changed part is planned first (`capacity/plans.py`; [CAPACITY.md](CAPACITY.md),
"Editing patterns"). Occurrences you never changed one by one follow the new
pattern. Those you did, if the new pattern moves or removes them, are
questions: answer each with a `decisions` entry (`part_id`, `index`, `choice`:
`keep_variation`, `keep_date`, `follow_pattern`, `date` (with `date`), or
`remove` for one that drops off the end). If a repeating part has occurrences
before today (in your timezone) and its pattern changes, the past ones stay in
it and the change goes to a new part from the first future occurrence.

Query param `dry_run` (default `false`) only plans. `200` →
`CommitmentEditSchema`: `applied`, `plans[]` (per part: `part_id`, `name`,
`split`, `kept`, `moved`, `added`, `removed` and `questions[]`, each with
`part_id`, `part_name`, `index`, `start`, the variation, `removed`, where each
choice would put it and `answered`), `deleted_parts` and `commitment` (`null`
unless applied). `409` with the same body when a question has no decision;
nothing is saved.

### `PATCH /parts/{part_id}/occurrences/{index}` — change one occurrence
Body — `OccurrenceChangeRequest`: any of `start` (moves it; kept as days from
where the pattern puts it), `length_override` (`null` clears it) and
`cancelled`. The pattern is unchanged. `404` if you can't see it in full,
`403` if you can't change it. `200` → `CommitmentSchema`.

### `DELETE /commitments/{id}` — delete a commitment
As for `PATCH`.

### `GET /milestones` — milestones to review
Query params `person` (default yourself; `404` if you can't see them) and
`due_before` (default two weeks from today, in your timezone). `200` →
`list[MilestoneSchema]`, soonest first: overdue milestones not yet reviewed,
then all those due from today to `due_before`, of the commitments you can see
in full that involve the person. Each has `id`, `commitment_id`,
`commitment_name`, `home_name`, `part_id`, `part_name`, `occurrence_index`,
`name`, `due_date`, `review`, `review_notes`, `reviewed_by_name`,
`reviewed_at` and `can_review`.

### `POST /milestones/{id}/review` — review a milestone
Body — `ReviewRequest`: `review` (`on_track`, `needs_change`, or `pending` to
take a review back) and `notes`. Anyone who can change the commitment can
review it: `403` otherwise, `404` if you can't see it. `200` → `MilestoneSchema`.

### `GET /totals` — hours by tag and phase
Query params `start`, `end` (widened to whole periods, at most 3 years),
`person` (default yourself), `group` (`week`, `month` (default), `quarter` or
`year`) and `tag`. `403` for someone who shares their load only. `200` →
`TotalsSchema`: `start`, `end`, `group`, `periods` (the first day of each),
`rows[]` (`tag`, `null` for untagged work; `phase`; `confirmed` and
`tentative` hours per period) and `confirmed` and `tentative` for all work.

Hours are each slot's load times its length, from the person's slot times,
over all their homes. Tags with the same name are one tag across homes. A
commitment with several tags counts under each, so the rows can add up to
more than all work, which counts it once.

### `GET /tags` — tag names
Query param `person` (default yourself). The tags in their homes, one
spelling each, by name. `403` for someone who shares their load only.

### `GET /free` — shared free time
Query params `start`, `end` (widened to whole weeks, at most 3 years),
`people` (repeatable, required; `404` for anyone you can't see) and `mode`:
`overlap` (default; when all of them are free) or `union` (their free time
added up). A person's free capacity in a slot is their normal capacity less
their load, never below 0. `200` → `FreeSchema`: `start`, `end`, `mode`,
`people` and, for every day, `days[]` with per slot, in % of a slot:
`normal` (overlap: the least; union: the sum), `free` (tentative work counted
as busy), `maybe` (more if it doesn't happen) and `count` (how many have some
free); `weeks[]` with `free` and `maybe` in slots. Built from load per slot
only, so it works at every sharing level and names no commitments.

### `GET /homes` — homes you can add commitments to
`200` → `list[HomeChoiceSchema]`: `id`, `name`, `member_ids`, for the homes
with the planner on where you could add one.

### `POST /preview` — what a change would do, without saving it
Body — `PreviewRequest`: either `commitment_id` (a change to it) or `home_id`
(a new one), with `status`, `parts`, `decisions` (as for `PATCH`), `start`
and `end` (as for `GET /load`). `403` where you couldn't save it. `200` →
`PreviewSchema`: `plans` (as for `PATCH`), `bars` (the draft's; ids `0` for
what isn't saved yet) and `people[]`, one per member of its home whose
capacity you can see: `user_id`, `detail`, `before` and `after` (days, as in
`GET /load`), `weeks_before` and `weeks_after`.

---

## Admin

The Django admin is mounted at **`/krimba/`** (not `/admin/`). All models
(`DmvUser`, `Home`, `Membership`, `Holiday`, `RegularJobDefinition`,
`RegularJobInstance`, and the capacity planner's `Commitment`, `Part` and
`Tag`) are registered. It requires a staff/superuser account
(`manage.py createsuperuser`).
