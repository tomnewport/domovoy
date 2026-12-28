# Frontend guide

The `domovoy_app/` directory is the user-facing single-page app. It is a
mobile-first PWA built with **Vite + Vue 3** (Composition API), **Vuetify 4**
for UI, **Pinia** for state, and **vue-router**. This describes the app **as it
is today**.

## Running it

```sh
cd domovoy_app
nvm use                    # Node 26, from .nvmrc
npm install
npm run domovoy-types      # regenerate the typed API client (no server needed)
npm run dev                # Vite dev server
```

Other scripts: `npm run build` (type-check + production build), `npm run lint`
(ESLint --fix), `npm run format` (Prettier), `npm run preview` (preview a build).

## How it talks to the backend

The API layer lives in `src/services/domovoy/`:

- **`schema.d.ts`** — **generated** from the backend's OpenAPI document by
  `npm run domovoy-types`, which exports the schema straight from Django
  (`scripts/generate-api-types.sh`; CI runs it too and fails if it's stale).
  Do not edit by hand; regenerate after any backend API change.
- **`index.ts`** — creates an [`openapi-fetch`](https://openapi-ts.dev/) `client`
  typed against `schema.d.ts`, choosing the API root from the current hostname
  (`localhost:8000` in dev, same-origin in prod).
- **`base.ts`** — `getHeaders()` attaches the `X-Session-Key` header from
  `localStorage`; `apiFetch()` is a lower-level fetch wrapper that can also set
  the `X-Hashcash` header.
- **`usersV1.ts` / `homesV1.ts`** — typed, per-domain call wrappers.

> The session key is held in `localStorage` and sent on every request — this and
> the hashcash flow change under the hosted-auth migration (issue #17).

## State (Pinia stores — `src/stores/`)

| Store | Responsibility |
| --- | --- |
| `session.ts` | Current session/user; `setSessionId`, `reloadSession`, `clearSession`. Persists the key to `localStorage`. |
| `homes.ts` | The user's homes and memberships. |
| `user-settings.ts` | Your capacity settings (timezone, slot times, normal capacity); `load`, `ensureLoaded`, `save`. |
| `regular-job.ts` | Job definitions, instances, claim/snooze actions. |
| `capacity.ts` | The capacity planner: whose capacity you can see (`people`), one person's `load` over the weeks fetched so far (`fetchWeeks` adds more, or fetches them again after a change), the `homes` you can add commitments to, the milestones to review (`reviews`, `review`), tag names (`fetchTags`), and several people's shared `free` time (`fetchFree`). The load can be narrowed to one tag. |
| `hashcash-config.ts` | Caches the server's hashcash config for the PoW solver. |
| `manager.ts` | Shared loading/error helper (`useLoadingState`). |

`src/utils/hashcash.ts` is the client-side proof-of-work solver mirroring the
backend's `security/hashcash.py` (both retired under issue #17).

Per-device settings (such as the task list layout) go through
`src/utils/preferences.ts`, which, unlike the cache, survives logging out.

The stats maths lives in `src/utils/` too: `progress.ts` (a member's points,
jobs, on-time rate and streak per period, and a home's standings), `upkeep.ts`
(upkeep ratio and status, a home's job and on-time counts per period, and its
overdue jobs) and `tiles.ts` (comparisons with the period before, for
`StatTiles`).

## Routing (`src/router/index.ts`)

History-mode routes. Each carries `meta.nav`: the navigation entry it belongs
to (`tasks`, `homes`, `profile`), or `false` for pages shown without
navigation. `src/router/meta.d.ts` types it.

| Path | View | Purpose |
| --- | --- | --- |
| `/`, `/tasks` | `TasksView` | The user's task list (home) |
| `/tasks/:jobId/edit` | `TasksView` | Edit a task inline |
| `/homes` | `HomesView` | Your homes, each with this week's upkeep, overdue count and points |
| `/homes/:homeId` | `HomeDetailView` | A home's stats, activity and settings (tabs; `?tab=activity` / `?tab=settings`) |
| `/homes/:homeId/jobs` | `HomeJobsView` | Jobs in a home |
| `/homes/:homeId/jobs/:jobId` | `HomeJobsView` | A single job |
| `/capacity` | `CapacityView` | The capacity planner: whose capacity, as a calendar or a list of weeks. In the navigation once one of your homes has the planner on |
| `/profile` | `ProfileView` | Your own progress, activity, holidays and settings (tabs; `?tab=activity` / `?tab=holidays` / `?tab=settings`) |
| `/join/:token` | `JoinHomeView` | Join a home with an invite link. Opened logged out, the invite is remembered (`utils/pendingInvite.ts`) and an email-link login returns to it |
| `/register` | `RegisterView` | Sign up |
| `/auth_link/:emailB64/:emailCode` | `AuthLinkLogin` | Magic-link landing page |
| `/auth_link/error` | `AuthLinkError` | Magic-link failure page |

## Components (`src/components/`)

Grouped by domain:

- **`auth/`** — `Login`, `Register`, `Logout`, `SendEmailLink`, `AuthWall`
  (gates authenticated content).
- **`homes/`** — how a home is doing, and its settings. `HomesList` shows a
  `HomeSummaryCard` per home; a home's page has `HomeOverview` (`HomeUpkeep`:
  points done against the home's ideal, per period and per week; job, on-time
  and overdue tiles; `HomeStandings`: who did what, with the points race) and
  `HomeSettings` (name, description, members and their access, invites via
  `HomeInvites`, the capacity planner switch, what you share, leaving; link
  to the jobs). Also
  `UpkeepMeter` (the upkeep bar, split into each person's points in their
  member colour, with a legend; `upkeepSegments` in `utils/upkeep.ts`),
  `CreateHome`, and `HomeJobList` (the home's regular jobs, each with how
  well it keeps to its schedule, "25% of schedule · done 13 of 52 times in
  the past year", from `GET /pace` via `utils/pace.ts`, least kept up first
  by default, and `DoneCounts`, the times done in the last month, 90 days,
  year and ever, also in each job's History; then deactivated jobs of both
  kinds with Reactivate).
- **`activity/`** — `ActivityFeed`: completed jobs, newest first, for one
  person (Profile) or one home (with a chip per member to narrow it).
- **`regular-jobs/`** — the largest group: `TodoList`, with search pinned
  under the toolbar and two layouts chosen per device in its options menu:
  Classic (`TodoItemClassic`, grouped by how pressing each job is) and
  Simple (`TodoItem`: Yours, Up for grabs, then folded Coming up and Not
  scheduled; each row a name, when and whose, and its points). Tapping a
  job opens its `CompleteJobCard`. `DeactivateJob` (in the job editor and
  the one-off form) takes a job out of use after a confirmation, with Undo. In "What to do now" order, overdue jobs
  are ranked by how many of their cycles late they are (`cyclesLate` /
  `byPriority` in `regular-jobs/utils.ts`: a weekly job a week late counts
  the same as a yearly job a year late), and the rest by due date. The toolbar's + opens `OneOffJobForm`, the
  short form for a one-off job (also used to edit one, from its card); one-off
  jobs wear `ONE_OFF_ICON` in both layouts (`regular-jobs/utils.ts`, which
  also classifies them: coming up while waiting or before their start date).
  `JobEditor` / `CreateRegularJob`, `RulesEditor` (+ `RuleDelayEditor`,
  `RuleCalendarEditor`), `CompleteJobCard`, `CongratulateCard` (mounted in
  `App.vue`), `JobAssignerResult`, `InstanceViewer`,
  `RegularJobDefinitionList`.
- **`profile/`** — your own contribution: `ProgressTiles`, `HomeContributions`
  (your share of each home's points), `TopJobs`, and the holiday planner
  (`HolidayPlanner`, `HolidayCalendar`, `HolidayForm`, with the data logic in
  `holidays.ts`). `CapacitySettings` sets your timezone, when your morning,
  afternoon and evening are, and your normal week.
- **`capacity/`** — the capacity planner. `CapacityCalendar` shows week rows
  (Monday first), each day split into its three slots coloured by
  utilisation, tentative load hatched; zoomed in, commitments are bars in
  lanes, lighter for preparation and wrap-up. It asks for more weeks as it
  nears either end and keeps the view where it was (`onBeforeUpdate` /
  `onUpdated`), and opens with today about 10% down. A day's card shows its
  slots and commitments on hover, focus or tap. `CapacityWeeks` lists the
  weekly figures (the default on phones). `utilisation.ts` holds the
  thresholds, the status colours and the words for each level.
  `CommitmentEditor` (beside the calendar; full screen on phones) edits a
  commitment as a draft (`draft.ts`), previews it as you type and passes the
  result up, which the calendar shows as a `ghost`: dashed bars, and days the
  change pushes over capacity outlined. A save the API answers with questions
  opens `VariationPrompt`. `OccurrenceDialog` moves, shortens or cancels one
  occurrence. `SlotLoadInput` sets a phase's load per slot. The editor also
  sets the commitment's milestones ("7 days before it starts").
  `MilestoneReviews` lists milestones to review (overdue, then the next two
  weeks) beside the calendar, or above the weeks on phones; *needs change*
  takes a note and can open the editor at the part. Milestones are flagged on
  the calendar's days, with their status in the day card. `CapacityTotals`
  is the third view: hours by tag and phase per week, month, quarter or year
  over the weeks loaded. A tag picker narrows the calendar, weeks and totals
  to one type of work (for people who share more than their load). The
  overlap and union modes show several people's shared free time on the
  calendar (`free`): a one-hue blue ramp, lighter for more free, kept apart
  from the status colours.
- **`charts/`** — `PointsRaceChart` (several members on one pair of axes, with
  legend, crosshair tooltip and table view) and `Sparkline`. Member colours come
  from `utils/memberColors.ts`: a fixed categorical palette, assigned by user id
  so a person keeps their colour.
- **`common/`** — reusable display widgets registered globally in `main.ts`:
  `UserDisplay` (`DUserDisplay`), `DateDisplay` (`DDateDisplay`),
  `HomeDisplay` (`DHomeDisplay`), `EditableItem` (`DEditableItem`); and
  `StatTiles`, the grid of headline numbers on Profile and a home's overview.
- **`layout/`** — the navigation. `destinations.ts` lists the entries and
  `useDestinations` returns those to show; `BottomMenu` shows them as a bar
  at the bottom on phones, `SideRail` as a rail down the left from tablet
  width (Vuetify's `md` breakpoint). `App.vue` picks between them.

## Theming & app shell

`src/main.ts` registers Vuetify with a custom light/dark theme (purple primary,
cyan secondary; **dark by default**), registers the global `common/` display
components, and mounts `App.vue`. The app ships a web manifest and icons under
`public/` (installable as a PWA).
