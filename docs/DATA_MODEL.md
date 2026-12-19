# Data model reference

The backend has thirteen models across four apps. All persistence is via the Django
ORM (SQLite today). This describes the schema **as it is today**; see
[ARCHITECTURE.md](ARCHITECTURE.md) for how the behaviour around these models
works.

## Entity overview

```
DmvUser ──< Membership >── Home ──< RegularJobDefinition ──< RegularJobInstance
   │            │                          │
   │            └──< Holiday               └─ next_assigned_to ──> DmvUser
   └─ (completed_by) ──< RegularJobInstance
```

- A **User** belongs to many **Homes** through **Membership** (which carries
  their score).
- A **Membership** can have many **Holidays**.
- A **Home** has many **Regular Job Definitions**, and **Home Invites**.
- Each completion of a job is a **Regular Job Instance**.
- A **Home** also has **Commitments** for the capacity planner, each with
  **Parts** (a block or a pattern) and their **Occurrences**, **Tags**, and
  **Milestone Definitions** that make the **Milestones** to review.

---

## `dmv_user.DmvUser`

Extends Django's `AbstractUser` (so it inherits `username`, `password`, `email`,
`is_staff`, `is_active`, `date_joined`, …). Set as `AUTH_USER_MODEL`.

| Field | Type | Notes |
| --- | --- | --- |
| `name_short` | char(16), nullable | Display first-name/nickname |
| `name_full` | char(128), nullable | Full display name |
| `email_verified` | bool | Set true once an email link is verified |
| `email_link_hash` | char(256), nullable | Hashed one-time login code |
| `email_link_sent` | datetime, nullable | When the last link was issued (drives expiry + backoff) |
| `timezone` | char(64), default `Europe/London` | IANA name. The capacity planner's slots are in it. |
| `slot_times` | JSON | When the person's morning, afternoon and evening are: `{morning: {start, end}, …}`. Default 08:00–13:00, 13:00–18:00, 18:00–23:00. Validated by `day_slots.SlotTimes` (in order, not overlapping). |
| `normal_capacity` | JSON | Seven days, Monday first, each `{morning, afternoon, evening}` in %: how much of each part of the day is normally available. Default weekdays 100/100/50, weekends 0. |

Key methods: `send_email_code()` (issue + email a magic link, 1-min backoff),
`verify_email_code(code)` (validate, 30-min expiry, marks `email_verified`).

> The magic-link fields/methods become redundant under the hosted-auth migration
> (issue #17).

---

## `dmv_home.Home`

A household. Also holds the gamification configuration.

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `name` | char(128) | | Not unique: the API keeps it unique among one person's own homes |
| `description` | text, nullable | | |
| `members` | M2M → DmvUser (through `Membership`) | | |
| `base_score` | uint | 0 | Absorbs the offset from score re-normalisation |
| `d6_cost` | uint16 | 60 | Score (≈ minutes) needed to earn one extra die |
| `d6_min` | uint16 | 1 | Minimum dice every member rolls |
| `d6_max` | uint16 | 6 | Maximum dice a member can roll |
| `capacity_enabled` | bool | false | The capacity planner is on: members see each other's capacity and can add commitments |

## `dmv_home.Membership`

A user's place in a home and their running score.

| Field | Type | Notes |
| --- | --- | --- |
| `user` | FK → DmvUser (CASCADE) | `related_name="memberships"` |
| `home` | FK → Home (CASCADE) | `related_name="memberships"` |
| `score` | uint | Relative standing; periodically re-normalised so the lowest member is 0 |
| `home_access` | `view` \| `edit`, default `view` | `edit`: change the home, its jobs and its members. A home's creator gets `edit`; members from before access levels were given `edit` by migration `0005`. |
| `job_assignment` | bool, default true | False: never picked by `assign()`, and left out of finding the lowest score when normalising (they stop at 0). They can still do jobs. |
| `capacity_sharing` | `load` \| `read` \| `write`, default `load` | What the home's other members see of this member's capacity (see [CAPACITY.md](CAPACITY.md)). Only the member can change it. |

Method: `filter_available_dates(candidates)` — yields only candidate dates that
don't fall inside one of the member's holidays.

## `dmv_home.HomeInvite`

A link to join a home, usable once until it expires or is withdrawn.

| Field | Type | Notes |
| --- | --- | --- |
| `home`, `created_by` | FK | |
| `token_hash` | char(64), unique | SHA-256 of the token. The token itself is only returned when the invite is made. |
| `home_access`, `job_assignment` | as on `Membership` | The new membership's settings |
| `capacity_sharing` | as on `Membership` | The most the new member is asked to share; they can choose less |
| `created_at`, `expires_at` | datetime | |
| `used_by`, `used_at` | FK, datetime, nullable | Set when someone joins with it |
| `revoked_at` | datetime, nullable | Set when withdrawn |

## `dmv_home.Holiday`

A date range a member is unavailable.

| Field | Type | Notes |
| --- | --- | --- |
| `membership` | FK → Membership (CASCADE) | |
| `note` | char(256) | |
| `from_date` | datetime | |
| `to_date` | datetime | |

---

## `regular_job.RegularJobDefinition`

A chore and its *currently scheduled* occurrence. Most are **regular**: they
repeat by their rules, and the assignment engine picks who and when. A
**one-off** job (`kind="one_off"`) is done once, by anyone: it has no rules or
assignee, its start date and deadline are set by hand, and once it has a
completion it's finished (and left out of `GET /definitions`).

| Field | Type | Notes |
| --- | --- | --- |
| `home` | FK → Home (CASCADE) | `related_name="regular_jobs"` |
| `kind` | char(8): `regular`/`one_off` (def `regular`) | See above |
| `active` | bool (def true) | False once deactivated: taken out of use without deleting it or its history. Not listed by default, not assigned (a regular job's assignment is dropped; a one-off keeps its dates), not in the upkeep ideal, can't be claimed or snoozed, and not waited for as a prerequisite. `deactivate()` / `reactivate()` (which assigns a regular job afresh) |
| `blocked_by` | FK → self (SET_NULL, nullable) | One-off only: another one-off job in the same home that has to be done first. `related_name="unblocks"` |
| `name` | char(128) | |
| `description` | text, nullable | |
| `value_min` / `value_max` / `value_default` | uint16 | Point range awarded on completion |
| `open_for_days` | uint16 (def 0) | How early before the due date it can be started |
| `criticality` | char(1): `H`/`M`/`L` (def `L`) | Deadline strictness (see ARCHITECTURE) |
| `rules` | JSON (def `{}`) | A serialised `Ruleset` (list of `delay:v1` / `calendar:v1` rules) |
| `cycle_days` | float, nullable | The usual gap in days between the dates the rules schedule, while in season (`cycle.py`): a weekly job that stops for the winter is still 7. Null without rules. `save()` works it out again whenever `rules` change; filled for existing jobs by migration `0006` |
| `assignment_notes` | JSON, nullable | Serialised `RuleComputeResult` explaining the current assignment |
| `next_assigned_to` | FK → DmvUser (SET_NULL, nullable) | Who currently holds the job |
| `next_assigned_date` | datetime, nullable | When it was assigned |
| `next_assigned_start_date` | datetime, nullable | Earliest the assignee can start |
| `next_assigned_due_date` | datetime, nullable | Deadline |

Computed properties: `is_one_off`, `is_finished` (a one-off job with a completion), `waiting_for`
(the unfinished prerequisite, if any). `adjust()` leaves one-off jobs alone.
Key methods:
`assign()` (compute the next assignee/date — the dice lottery), `claim(user,
value)` (record completion, re-normalise scores, re-assign), `adjust()`
(recompute the current assignment, e.g. after a rules edit), `snooze_options()`,
`validate_value()`.

## `regular_job.RegularJobInstance`

An immutable record of one completion.

| Field | Type | Notes |
| --- | --- | --- |
| `job` | FK → RegularJobDefinition (CASCADE) | `related_name="instances"` |
| `value` | uint16 | Points awarded. Overdue bonuses, recorded separately from migration `0002` (and estimated before it), were taken back out by `0004` and the field dropped in `0005` |
| `completed_by` | FK → DmvUser (PROTECT) | `related_name="regular_jobs"` |
| `assigned_at` / `can_start_at` / `due_at` / `completed_at` | datetime, nullable | Snapshot of the assignment at completion time |

## `capacity.Commitment`

Something that fills the time of every member of its home, for the capacity
planner ([CAPACITY.md](CAPACITY.md)).

| Field | Type | Notes |
| --- | --- | --- |
| `home` | FK → Home (CASCADE) | `related_name="commitments"` |
| `name` | char(128) | |
| `description` | text | |
| `status` | `confirmed` \| `tentative` | |
| `tags` | M2M → Tag | |
| `created_by`, `updated_by` | FK → DmvUser (SET_NULL), nullable | |
| `created_at`, `updated_at` | datetime | |

## `capacity.Part`

A single block, or a repeating pattern, of a commitment.

| Field | Type | Notes |
| --- | --- | --- |
| `commitment` | FK → Commitment (CASCADE) | `related_name="parts"` |
| `name` | char(128) | |
| `start_date` | date | Start of the first occurrence |
| `main` | JSON `Phase` | `{days, weekdays, load: {morning, afternoon, evening}}`; `weekdays` (0 = Monday) are the days in the phase that count |
| `preparation`, `wrap_up` | JSON `Phase`, nullable | The days just before and after each occurrence |
| `repeat` | JSON, nullable | `{every, unit: day \| week, until \| count}`; null means once. At most 500 occurrences over 2 years |

`shapes.py` validates the JSON; `patterns.py` lists the occurrences' dates
(with `dateutil.rrule`). `plans.py` works out what a change to a part does to
its stored occurrences, and writes it.

## `capacity.Occurrence`

One instance of a part, stored so it can vary.

| Field | Type | Notes |
| --- | --- | --- |
| `part` | FK → Part (CASCADE) | `related_name="occurrences"` |
| `index` | uint | Position in the series, from 0; unique per part |
| `nominal_date` | date | Where the pattern puts it |
| `offset_days` | int, default 0 | It starts at `nominal_date + offset_days` |
| `length_override` | uint16, nullable | Its main phase's length, if not the part's |
| `cancelled` | bool | |

## `capacity.Tag`

A type of work, per home (`home`, `name`). Names are unique per home, ignoring
case.

## `capacity.MilestoneDefinition`

Where a commitment's milestones go.

| Field | Type | Notes |
| --- | --- | --- |
| `commitment` | FK → Commitment (CASCADE) | `related_name="milestone_definitions"` |
| `part` | FK → Part (CASCADE), nullable | For every anchor but `date` |
| `name` | char(128) | |
| `anchor` | choice | `date`, `preparation_start`, `occurrence_start`, `occurrence_end` or `wrap_up_end` |
| `offset_days` | int, default 0 | Days from the anchor |
| `date` | date, nullable | For the `date` anchor |
| `per_occurrence` | bool | One milestone per occurrence, or one for the first |

## `capacity.Milestone`

A dated milestone to review. `capacity/milestones.py` creates, moves and
deletes them to match their definition and occurrences after every change, so
a review stays with its occurrence.

| Field | Type | Notes |
| --- | --- | --- |
| `definition` | FK → MilestoneDefinition (CASCADE) | `related_name="milestones"` |
| `occurrence` | FK → Occurrence (CASCADE), nullable | Null for the `date` anchor |
| `due_date` | date | Indexed |
| `review` | choice | `pending` (default), `on_track` or `needs_change` |
| `review_notes` | text | |
| `reviewed_by` | FK → DmvUser (SET_NULL), nullable | |
| `reviewed_at` | datetime, nullable | |

---

## Migrations & importer

- Migrations live under each app's `migrations/` directory; apply with
  `manage.py migrate`.
- `dmv_home/management/commands/migrate_from_glg.py` is a one-off importer that
  ingests data from an earlier app ("glg") — historical context for the rewrite,
  not part of normal operation.
