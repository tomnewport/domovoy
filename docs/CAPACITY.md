# Capacity planning (design)

> **Status: built** ([#71](https://github.com/tomnewport/domovoy/pull/71)).
> This is the design, kept for its reasoning; [API.md](API.md),
> [DATA_MODEL.md](DATA_MODEL.md) and [ARCHITECTURE.md](ARCHITECTURE.md)
> describe the app as it is, and win where they differ. Tracking issue:
> [#58](https://github.com/tomnewport/domovoy/issues/58). Decisions were
> agreed in December 2026; the [open points](#open-points) were built as
> proposed.

## Purpose

Big-picture capacity management, mainly for planning a self-employed working
year: see the weeks where too much is scheduled, ideally before agreeing to more.

It is **stand-alone**. Commitments are not jobs: they don't affect job
assignment, scores or holidays. Linking them may come later
([below](#relationship-to-existing-features)).

## Concepts

- **Slots.** Each day has three: **morning**, **afternoon** and **evening**.
  They default to 08:00–13:00, 13:00–18:00 and 18:00–23:00 in the person's own
  timezone, and each person can change them. A **full day** means all three.
  Precise times (08:00–10:00 London time) may come later. Until then, only
  slots are stored.
- **Load.** How much of a person's capacity a commitment uses in a slot, from
  0% to 100%. Loads from different commitments **add up across all the
  person's homes**, so a slot can reach more than 100%.
- **Normal capacity.** A weekly template per person saying how much of each
  slot they normally have available. For example: weekday mornings and
  afternoons 100%, weekday evenings 50%, weekends 0%. Without it, evenings and
  weekends would look free.
- **Commitment.** Belongs to a home and involves **all** of that home's
  members. Personal commitments live in a home where you are the only member.
  A person's commitments are those of every home they belong to, added
  together. It has a name, a description, tags, and a status: **confirmed** or
  **tentative** (pencilled in).
- **Part.** A commitment has one or more parts. A part is either a single
  block (a week at 50%) or a repeating pattern (one evening every two weeks for
  three months). A part can have a **preparation** phase before each occurrence
  and a **wrap-up** phase after it.
- **Occurrence.** One instance of a part. A single block has one; a pattern
  has one per repetition. An occurrence can vary from its pattern: moved by
  some days, lengthened, or cancelled.
- **Milestone.** A date to review a commitment, usually to check that
  preparation is on track. A review can lead to moving or extending parts.
- **Tag.** A type of work, used to total up time separately ("legal",
  "theatre").

### The examples, modelled

| Example | Parts |
| --- | --- |
| **Two-week trial** | *Trial*: once, 14 days, weekdays only; morning 100%, afternoon 100%, evening 50%. Preparation: 14 days, all days, all slots 50%. Wrap-up: 2 days, all slots 75%. Milestones: preparation start + 7 days; preparation end. |
| **Theatre production** | *Rehearsals*: weekly for 8 weeks, 1 day, evening 100%. Preparation: 2 days, all slots 50%. Milestone: 1 day before each rehearsal. *Performances*: once, the length of the run, evening 100%. |
| **Holiday** | *Away*: once, 7 days, all slots 100%. Preparation: 1 day, all slots 50% (packing). Wrap-up: 1 day, all slots 50% (unpacking). |

Each slot has its own load, so the trial can be one part rather than separate
day and evening parts.

## Data model

A new Django app, `capacity`. Phases (main, preparation, wrap-up) are stored as
JSON validated by Pydantic, as the job `rules` are.

### `capacity.Commitment`

| Field | Type | Notes |
| --- | --- | --- |
| `home` | FK → Home | |
| `name` | char(128) | |
| `description` | text | |
| `status` | `confirmed` \| `tentative` | |
| `tags` | M2M → Tag | |
| `created_by`, `updated_by` | FK → DmvUser | Others can edit your commitments, so record who did. |
| `created_at`, `updated_at` | datetime | |

### `capacity.Part`

| Field | Type | Notes |
| --- | --- | --- |
| `commitment` | FK → Commitment | |
| `name` | char(128) | "Trial", "Rehearsals" |
| `start_date` | date | Start of the first occurrence |
| `main` | JSON `Phase` | Length, weekdays and slot loads of each occurrence |
| `preparation` | JSON `Phase`, nullable | Days immediately before each occurrence |
| `wrap_up` | JSON `Phase`, nullable | Days immediately after each occurrence |
| `repeat` | JSON, nullable | `{every: n, unit: day \| week, until: date \| count: n}`. Null means once. A pattern must end. |

`Phase` is `{days, weekdays, load: {morning, afternoon, evening}}`. `weekdays`
is the set of weekdays inside the phase that count; the trial's main phase
counts Monday to Friday only. Expansion uses `dateutil.rrule`, which is already
a dependency. The chores rules engine (`regular_job/rules.py`) answers "when is
this next due", not "list every occurrence", so it isn't reused.

### `capacity.Occurrence`

Materialised for every occurrence of a part. Patterns must end, and are capped
(for example at 2 years or 500 occurrences).

| Field | Type | Notes |
| --- | --- | --- |
| `part` | FK → Part | |
| `index` | int | Position in the series, from 0; unique per part |
| `nominal_date` | date | Where the pattern puts it |
| `offset_days` | int, default 0 | A variation: the occurrence starts at `nominal_date + offset_days` |
| `length_override` | int, nullable | Lengthens or shortens this occurrence only |
| `cancelled` | bool | |

### `capacity.MilestoneDefinition` and `capacity.Milestone`

A definition says where milestones go. The milestone rows are the dated
instances that get reviewed: the theatre production's single definition makes
8 milestones, one per rehearsal.

| `MilestoneDefinition` field | Notes |
| --- | --- |
| `commitment`, `part` (nullable) | |
| `name` | |
| `anchor` | `date`, `preparation_start`, `occurrence_start`, `occurrence_end` or `wrap_up_end` |
| `offset_days` | Relative to the anchor |
| `date` | Only for `anchor = date` |
| `per_occurrence` | One milestone for each occurrence, or one for the first |

| `Milestone` field | Notes |
| --- | --- |
| `definition`, `occurrence` (nullable) | |
| `due_date` | Recomputed whenever its part or occurrence moves |
| `review` | `pending`, `on_track` or `needs_change` |
| `review_notes`, `reviewed_by`, `reviewed_at` | |

### `capacity.Tag`

Free-text labels stored per home. A person's totals merge tags with the same
name (ignoring case) across their homes.

### Changes to existing models

| Model | Field | Notes |
| --- | --- | --- |
| `Home` | `capacity_enabled` | bool, default false |
| `Membership` | `home_access` | `view` (default) or `edit`. A home's creator gets `edit`. Existing memberships migrate to `edit`, so nothing changes for current users. |
| `Membership` | `job_assignment` | bool, default true. False means `assign()` never picks them. |
| `Membership` | `capacity_sharing` | `load` (load only, the default), `read` or `write`. Only the member can change it. |
| `DmvUser` | `timezone` | IANA name, default `Europe/London` |
| `DmvUser` | `slot_times` | JSON; the slot defaults above |
| `DmvUser` | `normal_capacity` | JSON; 7 days × 3 slots of % |

## Calculating load

All of this runs on the server, in one module (`capacity/load.py`, alongside
the job app's `stats.py`), so the permission rules are applied in one place.

1. **Expand** each part into occurrences. For each occurrence, add the load of
   its preparation days (immediately before its start), its main days and its
   wrap-up days. Only the phase's `weekdays` count. Every member of the home
   gets the same load.
2. **Sum** per person, date and slot, across every commitment in every home
   they belong to. Homes with capacity switched off still count: the time is
   spent either way.
3. **Utilisation** = load ÷ normal capacity. For a week:
   sum of load ÷ sum of normal capacity, plus that week's busiest day. A single
   200% day would otherwise disappear in a weekly average.
4. Confirmed and tentative load are kept apart, so each figure is given as
   *confirmed* and *confirmed + tentative*.

Colours (proposed): up to 80% green, 80–100% amber, over 100% red. Any load in
a slot whose normal capacity is 0% is **out of hours** and always flagged.

**Risk of overcommitment** is a week that is within capacity when only confirmed
work counts, but over it with tentative work included.

## Permissions and sharing

Viewer V and member X share a home H, and X's membership of H has
`capacity_sharing` set to L.

| | V sees | V can change |
| --- | --- | --- |
| Commitments in homes V belongs to | All of them, in full (any `home_access`) | With `edit` access in that home |
| X's other commitments, L = `load` | **Load only**: like Outlook's free/busy, but as percentages. For every slot, how busy X is (0% to over 100%, confirmed and tentative separately) and X's normal capacity, so how free X is follows. No names, descriptions, tags, milestones or home names. | Nothing |
| L = `read` | All of X's commitments in all X's homes, in full, including those homes' names | Nothing |
| L = `write` | As `read` | Commitments in X's single-person homes, and creating new ones there |

- Commitments in X's other shared homes stay read-only to V, even with
  `write`. They involve that home's other members, so changing them would
  change the calendars of people V has no access to.
- If V shares several homes with X, the highest level applies.
- An invite can propose a sharing level. The joining member sees it, can lower
  it, and is the only person who can change it later.
- The capacity view is available to anyone who belongs to at least one home
  with `capacity_enabled`. It shows the members of those homes. New commitments
  can only be created in homes with it enabled.

## Shared free time

Per slot, a person's **free** capacity = max(0, normal capacity − load).

- **Overlap** (time for a team project) = the smallest free capacity among the
  selected members.
- **Union** (time someone could work, largely asynchronously) = the sum of their
  free capacity, with how many of them are free.

Both use only each member's load per slot, which every sharing level includes, so they work at slot
level for every member.

## Editing patterns

The aim: a pattern stays a pattern, but single occurrences can differ, and
editing the pattern asks only about the ones that differ.

Variations are stored as a **day offset from the pattern**, against the
occurrence's position in the series, not as an absolute date. Calendar
standards key them by the original date, so changing the rule leaves them
behind; this way they survive it.

When a part's pattern changes (weekday, interval, start, end):

1. Work out the new nominal dates.
2. Match old occurrences to new ones: by `index` if the start is unchanged,
   otherwise by nearest nominal date. Each old occurrence is matched at most
   once.
3. Occurrences that never varied follow the pattern silently.
4. Varied occurrences need a decision:

   | Choice | Effect | Wednesday → Tuesday, one occurrence on Thursday |
   | --- | --- | --- |
   | Keep the variation (default) | keep `offset_days` | Wednesday (+1 day) |
   | Keep the date | offset = old date − new nominal | Thursday |
   | Follow the pattern | offset = 0 | Tuesday |
   | Something else | any date | |

5. Occurrences that drop off the end are listed for removal. Varied ones need
   confirmation. New occurrences start unvaried.
6. Past occurrences don't move. If a repeating part already has occurrences
   before today, the part is split there: the old part ends, and a new part
   with the new pattern carries on. A change to the name alone doesn't split. Its milestones and their reviews move
   with their occurrences.

In the API, a part edit with `dry_run` returns this plan, and lists the
occurrences that need a decision. Saving without a decision for each of them
returns 409 with the same list.

## Interface

Desktop-first. This needs a desktop layout: a navigation rail on wide screens,
with the bottom navigation kept on phones (`App.vue`, `layout/BottomMenu.vue`).
On phones, the capacity page shows the milestone review list and a list of the
coming weeks.

- **Calendar.** Scrolls vertically. Each row is a week (Monday first) and each
  column a weekday. On opening, today's row sits about 10% down the page, with
  the past above and at least 12 months ahead below. Each day shows three
  stripes, one per slot, coloured by utilisation.
- **Commitments on it.** Commitments are drawn as bars across their days, the
  way `profile/HolidayCalendar.vue` draws holidays. Preparation and wrap-up are
  lighter, and tentative commitments are hatched. A member shared as load only
  shows the coloured slots only, without bars or names.
- **Zoom.** Zoomed out shows colour only, with the whole year on screen. Zoomed
  in, rows are taller, with commitment names.
- **Whose capacity.** Me, any member of a home I share with them, their
  overlap, or their union. A tag filter narrows it to one type of work.
- **Milestones for review.** Always visible beside the calendar: overdue first,
  then the next 14 days. Reviewing *needs change* opens the editor at that part.
- **Totals.** Hours by tag and by phase (main, preparation, wrap-up), per week,
  month, quarter and year, for the range in view. Hours come from the slot
  lengths, so totals keep their meaning once precise times exist.
- **Editor.** A side panel. As dates and loads change, the calendar shows the
  draft as a ghost layer. Cells that the draft pushes over 100%, or into out of
  hours, are outlined. Changes go to a preview endpoint after a short pause. The
  draft is never saved by previewing. Saving a pattern edit asks about
  variations, as above.

Rendering a year is 52 rows × 7 days × 3 slots, about 1,100 cells; plain DOM is
fine. Virtualise only if several years scroll at once.

## API sketch (provisional; see [API.md](API.md) for the API as built)

Under `/api/capacity/v1/`:

- `GET load?from=&to=&people=` returns per person and slot the confirmed and
  tentative load and the normal capacity. Commitment ids are included only
  where the viewer may see details.
- `GET|POST|PATCH|DELETE commitments`, with their parts and milestone
  definitions.
- `PATCH parts/{id}?dry_run=true` returns the variation plan described above.
- `POST preview` takes a draft commitment, or edits to one, and a range. It
  returns each member's load before and after.
- `GET milestones?due_before=`, `POST milestones/{id}/review`.
- `GET totals?from=&to=&group=week|month`.

## Relationship to existing features

- **Holidays and job assignment.** Not connected. Holidays will be entered
  twice until they are. Later, a 100% commitment could mark a member as
  unavailable to `assign()`. See also #50 (home-wide away periods).
- **Timezones.** Slots use the person's timezone, because one person's
  capacity spans homes. #33 (a timezone per home, for job deadlines) is
  separate.
- **Joining homes.** Joining a home adds all its commitments to your load,
  including ones planned before you joined. Leaving removes them. Invites are
  links (#61), because email isn't sent (#12).

## Open points

- **Zoomed-out layout.** Proposed: the same week rows, compressed, so today's
  position and the scroll work the same at both zooms. The alternative is a wall
  planner, with months as rows and dates as columns.
- **Monthly patterns.** By day of month, or by weekday ("second Tuesday")?
  Daily and weekly patterns come first.
- **Colour thresholds** (80% / 100%) and whether a person can change them.
- **Cap of 5 homes per person.** Personal homes count towards it. It may be
  too tight.

## Delivery

In order. The first five are useful on their own.

| # | Issue |
| --- | --- |
| [#59](https://github.com/tomnewport/domovoy/issues/59) | Home names are unique across all users (prerequisite) |
| [#60](https://github.com/tomnewport/domovoy/issues/60) | Membership permissions: home access, job assignment and capacity sharing |
| [#61](https://github.com/tomnewport/domovoy/issues/61) | Invite links to join a home, and leaving a home |
| [#62](https://github.com/tomnewport/domovoy/issues/62) | Personal timezone, day slots and normal capacity |
| [#63](https://github.com/tomnewport/domovoy/issues/63) | Desktop layout with side navigation |
| [#64](https://github.com/tomnewport/domovoy/issues/64) | Commitments, load calculation and API |
| [#65](https://github.com/tomnewport/domovoy/issues/65) | Year calendar |
| [#66](https://github.com/tomnewport/domovoy/issues/66) | Commitment editor with preview and pattern variations |
| [#67](https://github.com/tomnewport/domovoy/issues/67) | Milestones and review list |
| [#68](https://github.com/tomnewport/domovoy/issues/68) | Tags and hour totals |
| [#69](https://github.com/tomnewport/domovoy/issues/69) | Shared free time (overlap and union) |
