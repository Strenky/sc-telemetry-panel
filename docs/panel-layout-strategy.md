# Panel Layout Strategy — Customizable Sections, Profiles, Stateful Buttons

*Research + design proposal for the next iteration of the SC Telemetry Panel.
Phase 1 (§4) was built on 2026-12-19, to Kevin's five settled decisions
in §6 — read those first; where the implementation had to extend the
model, §6 records how.*

Kevin's asks, in his words: research the setups/configs people commonly use for
ship telemetry panels; let him **move buttons around, add and remove them, and
have sections**; put **settings and ship choice on a slide-over** ("slicer") so
the main view is **full screen**; buttons must **show whether they are
activated**; sections should look like a **button panel (grid), not a list**;
and the current **heading takes up too much real estate**.

---

## 1. What the research found

### GameGlass (the commercial benchmark for SC tablet panels)

- GameGlass organises controls into **Shards** — one panel per activity
  (flight, combat, mining, salvage, ground, emotes), not one giant list. Each
  shard is a fixed grid of labelled tiles grouped into named zones (OPS,
  Master Modes, Systems, Power…). Community shard suites (e.g. CDYN's) keep a
  common "Main" shard and swap only the centre section per role — mining keeps
  flight essentials and adds laser controls in the middle. Lesson: **role-based
  sections with a stable core**, and swipe/switch between role panels rather
  than scrolling one long page.
  ([RSI Comm-Link](https://robertsspaceindustries.com/en/comm-link/transmission/18372-GameGlass-Touchscreen-Controls-For-Star-Citizen),
  [CDYN shard guide](https://www.caliberdynamics.org/dispatch/cdyn-gameglass-shards-guide/))
- Their **Forge editor** is where customisation lives: rebind any button, edit
  every label, recolour to match a ship manufacturer's HUD, and (in their newer
  design) move buttons/panels around and compose custom shards from the same
  components as the official ones. Editing happens in a **separate editor**,
  never on the live panel — the panel itself is play-only.
  ([Google Play listing](https://play.google.com/store/apps/details?id=com.gameglass&hl=en_IN),
  [GameGlass UI case study](https://www.craigsartor.com/case-studies/star-citizen-ui))
- Buttons are presented as physical-panel controls — toggles that visibly stay
  on/off, slide-to-jump for quantum — i.e. **state is part of the tile's look**,
  not a side readout.

### Sokren / sc-telemetry-deck (our proto's upstream, same telemetry API)

- Ships **Tabs** (built-in screens: Instrument panel, Character, Quick
  Commands, Emotes…) plus user **Views**: a view is a user-composed grid of
  items (buttons, gauges, readouts) that can start from a **template**
  (Instrument panel, RPG sheet, Quick commands). The Grid tab was removed in
  favour of views — composition beats a raw action dump.
- **🔁 Auto**: a view can switch automatically by situation — on foot, EVA,
  pilot, mining, salvage — i.e. context-driven profile switching is a proven
  pattern on this exact API (the stream carries `ActorOperatorMode`).
- Has a **full-screen button** in the top bar for tablets (hidden where the
  browser forbids it) and keeps all settings behind a single ⚙ Options area.
- Keys/buttons **show the real ship state on the key** (e.g. gear state,
  switch states read from the game: speed limiter, gravity compensation,
  gimbals, staggered fire…) — state feedback is the headline feature, and
  "dangerous" actions (jettison, eject) get hold/slide-to-confirm treatment.
  ([Repo](https://github.com/Sokren/sc-telemetry-deck),
  [v0.4.0-beta.1 release notes](https://github.com/Sokren/sc-telemetry-deck/releases/tag/v0.4.0-beta.1))

### VERSE Atlas Cockpit (another SC 5.0 telemetry panel)

- One widget set, **multiple layouts per form factor** (touch strip, second
  monitor grid, tablet). On tablet: pair once, then **Add to Home Screen for a
  full-screen panel** — the standard iPad route, since a web page can't force
  fullscreen itself.
  ([verse.mintmotive.com.au/cockpit](https://verse.mintmotive.com.au/cockpit))

### Touch Portal (touch deck, phone/tablet)

- A button is an object with an explicit **state (ON/OFF)**, its own **ID**,
  and separate visuals per state; other buttons/logic can set a button's state
  by ID (that's how radio-button groups are built). State changes can fire
  events. Lesson: give every tile a stable identity and a first-class state,
  and let state be *set from outside* (for us: from the telemetry stream).
  ([Toggle tutorial](https://www.touch-portal.com/blog/post/2019_12_27/touch_portal_tutorial_simple_toggle_button.php),
  [Button State docs](https://www.touch-portal.com/docs/state_button/))
- Editing is done in the desktop app while the device is the "leading"
  surface; page edits pushed to the live page appear in real time. Two-way
  sync matters: the deck reflects the app, not just vice versa.
  ([v1.8 release notes](https://touch-portal.com/blog/post/2019_06_14/New_in_release_version_1_8.php))

### Elgato Stream Deck (the profile model everyone knows)

- **Profiles** = saved key layouts per context; **folders** nest groups behind
  one key; **pages** give a profile extra screens. **Smart Profiles**
  auto-activate a profile when its app comes to the foreground — the direct
  analogue of auto-switching by ship. Toggle keys have **two states with
  distinct icons** (inactive = toned-down version of active).
  ([Corsair/Elgato profiles guide](https://www.corsair.com/us/en/explorer/gamer/keyboards/galleon-100-sd-create-custom-stream-deck-profiles-with-icons-icon-packs-and-smart-profiles/),
  [Stream Deck Neo manual](https://www.elgato.com/us/en/s/user-manual/stream-deck-neo),
  [streamer.guide](https://streamer.guide/guides/how-to-use-stream-deck))

### Old-iPad constraints (these shape everything below)

- **HTML5 drag-and-drop does not work from touch** in iOS Safari — it was
  built for mouse; iOS 15+ only fires it after a ~500 ms long-press and it
  fights the system's own long-press behaviour. Pointer Events are the modern
  fix but only exist on **iOS 13+**; an older iPad may not have them. Raw
  **Touch Events** (`touchstart/move/end`) work on every iOS version.
  ([websgeek](https://websgeek.com/drag-and-drop-javascript-touch),
  [htmlpath](https://htmlpath.com/10-html5-apis-part1/chapter-47/mobile-touch-dnd.html),
  [MUI PR #22279](https://github.com/mui/mui-x/pull/22279))
- **Fullscreen on iPad** can't be forced by the page (no Fullscreen API for
  web pages in iPad Safari). The proven route is **Add to Home Screen** with
  the `apple-mobile-web-app-capable` meta tags (chromeless standalone window),
  optionally locked in place with **Guided Access**.
  ([Sensa kiosk guide](https://www.sensahq.com/guides/ipad-kiosk-mode),
  [travelerips kiosk guide](https://travelerips.com/learn/running-a-survey-kiosk))

---

## 2. Where our panel stands today (grounding)

From `panel/index.html` and `bridge/server.py` as they are now:

- The page stacks, top to bottom: H1 + subtitle + badge (~50 px), mock ship
  switcher row (~50 px), the whole settings box (~120 px), a 7-stat status
  strip (~70 px), then groups, then a log line. **Roughly 300 px of chrome
  before the first button** — exactly Kevin's complaint.
- Buttons already render as a float-based tile grid (`.btn`, 3-across,
  min-height 64 px) under group titles — the "grid, not list" look is half
  there; what's missing is that groups/order/membership are hard-coded by
  whatever `/api/actions` returns.
- `/api/actions` returns `{mock, live, groups: {category: [{id, label}]}}`.
  Live groups come straight from the game's `category` on each of the ~191
  actions; the bridge also captures each action's **`holdable`** flag but
  currently drops it from the API response.
- Button feedback today is only a 900 ms green flash after a trigger ack
  (`.btn.fired`). **No persistent state** — because the bridge's `_convert()`
  flattens each frame into 8 display fields (ship, speed, quantum string,
  fuel %, shield %, crimestat, fps, ping) and **discards the rich vehicle
  state** the proto carries. The data for stateful buttons exists in the
  stream; we just don't forward it yet.
- Persistence pattern to reuse: `ConnectionSettings` writes
  `connection.json` atomically (tmp + `os.replace`) next to the bridge, and
  the panel already does GET/POST settings over XHR in ES5. A layout store
  can copy this pattern exactly.
- The live SSE payload's `ship` field is the vehicle's **`class_name`**
  (falling back to `name`) — a stable per-ship key we can match profiles
  against. Mock mode uses `ship_key` (`galaxy`/`mole`).

---

## 3. Proposed design

### 3.1 Layout config model (`layout.json`)

One JSON document, stored server-side next to `connection.json`, edited as a
whole from the panel:

```json
{
  "version": 1,
  "activeProfile": "galaxy",
  "autoFollowShip": true,
  "showStatusStrip": false,
  "profiles": [
    {
      "id": "all",
      "name": "All Ships",
      "matchClassNames": [],
      "sections": [
        {
          "id": "sec-flight",
          "title": "Flight",
          "columns": 3,
          "buttons": [
            { "action": "v_gear",   "label": "Landing Gear",
              "state": "vehicle.flight.gear", "stateValue": "DEPLOYED" },
            { "action": "v_lights", "label": "Lights",
              "state": "vehicle.lights_enabled" },
            { "action": "v_quantum_spool", "label": "Spool Quantum" }
          ]
        }
      ]
    },
    {
      "id": "galaxy",
      "name": "RSI Galaxy",
      "matchClassNames": ["RSI_Galaxy"],
      "sections": [ "..." ]
    },
    {
      "id": "mole",
      "name": "Argo MOLE — Mining",
      "matchClassNames": ["ARGO_MOLE"],
      "sections": [ "..." ]
    }
  ]
}
```

Rules:

- A **button is just a reference**: a game `action` id, an optional label
  override, an optional **state binding** (§3.4), and an optional
  `stateValue` for enum/radio bindings. Nothing else — no coordinates.
  Position = order in the array; the grid flows tiles in order, exactly like
  today's float layout. Reorder = array move. This keeps the model tiny,
  diff-able, and impossible to corrupt into overlapping tiles.
- A **section** has a title and a column count (2–4). Sections render as a
  titled tile grid — a panel, not a list.
- A **profile** is an ordered set of sections. `matchClassNames` ties it to
  ship `class_name`s from the stream. The **`all` profile is the fallback**:
  used when no profile matches the current ship, and the one new ships land
  on. (Stream Deck's "Default Profile" + Smart Profiles, Touch Portal's
  pages, Sokren's views — same shape.)
- If a referenced action disappears after a game patch: in Use mode the tile
  is skipped; in Edit mode it shows greyed as "missing" so Kevin can delete
  or rebind it. The layout never breaks because the game changed.
- **First run**: if no `layout.json` exists, the bridge generates one from
  `/api/actions` groups (one section per game category) as the `all`
  profile — the panel looks like today, but is now editable. On top of that
  we ship **curated starter profiles** for the Galaxy and the MOLE, modelled
  on the commonly used shard layouts from the research (stable Flight /
  Systems / Power core; Galaxy adds Cargo & Doors; MOLE swaps the centre to
  Mining, CDYN-style). Kevin prunes from a good starting point instead of a
  raw 191-action dump.
- Persistence: a `LayoutStore` class mirroring `ConnectionSettings`
  (same directory, same atomic write), new env var `BRIDGE_LAYOUT_FILE`,
  endpoints **`GET /api/layout`** and **`POST /api/layout`** (whole-document
  save, basic validation: known keys, size caps, string lengths). The panel
  saves on every edit — no Save button to forget.

### 3.2 Screen layout — slim bar + slide-over drawer

Replace the ~300 px header stack with:

- **One slim top bar (~40 px)**: LIVE/MOCK dot, current ship name (already
  in the stream), profile name, FPS/ping in small type, and two buttons on
  the right: **✎ Edit** and **⚙** (drawer). Everything else leaves the main
  view.
- **Slide-over drawer** (Kevin's "slicer") from the right, ~300 px wide,
  `position: fixed` over a dimmed scrim; tap scrim or ✕ to close. Pure CSS
  transform slide — transforms are fine on old Safari; no framework needed.
  The drawer holds, in order:
  1. **Profile picker** — the ship choice lives here now: list of profiles,
     tap to switch; an "Auto-follow ship" toggle (when on, the profile
     follows the ship in the pilot seat, Stream Deck Smart-Profile style,
     with manual tap acting as an override until the ship changes).
  2. **Connection settings** — the existing host/port/passphrase/Connect UI,
     moved verbatim out of the main view.
  3. **Display** — status-strip on/off (the 7-stat strip becomes optional;
     default off, since ship/speed/fuel already read on the tiles and the
     slim bar carries FPS/ping), and a link-style "Add to Home Screen" hint.
- **Main view = sections only**, full screen under the slim bar. The log
  line shrinks to a transient toast at the bottom that fades (it currently
  sits permanently under the grid).
- **Fullscreen**: add the `apple-mobile-web-app-capable` /
  `apple-mobile-web-app-status-bar-style` meta tags so Add to Home Screen
  launches the panel chromeless; document Guided Access as the optional
  lock-in step. (The page cannot request fullscreen on iPad Safari — this is
  the route Sokren and VERSE both document.)

### 3.3 Edit mode vs Use mode

A hard separation, like GameGlass's Forge-vs-panel split, but on-device:

- **Use mode** (default): tiles only fire actions. No drag, no delete —
  nothing can be rearranged mid-flight by a stray palm.
- **Enter Edit mode**: tap ✎ in the slim bar (a long-press on the bar works
  too). Tiles get dashed outlines and **stop firing** (`onclick` checks the
  mode flag). An edit bar appears: "Editing — changes save automatically ✓"
  and **Done**.
- In Edit mode, per tile: **◀ ▶ step arrows** to move it within its section
  (and a section-picker in the tile editor to move it across sections),
  **✕** to remove. Tap a tile to open a small editor: rename label, pick a
  state binding from a short list of known bindings (or "none"), delete.
- Per section: rename title, column count (2/3/4), ↑ ↓ to reorder sections,
  delete section. **"+ Add button"** at the end of each section opens a
  picker listing every action from `/api/actions` not already in the
  profile, grouped by game category, tap to append. **"+ Add section"**
  below the last section. **"+ Add profile"** in the drawer duplicates the
  current profile as a starting point.
- **Why arrows first, not drag**: HTML5 drag events don't fire from touch on
  iOS Safari, and Pointer Events may not exist on Kevin's iPad (pre-iOS 13).
  Step-arrows are deterministic, testable, and work with gloves-on fumbling.
  Free drag *is* feasible later using raw Touch Events (ghost element +
  `document.elementFromPoint` hit-testing, the standard pre-Pointer-Events
  technique) — it's a Phase 2 nicety, not a Phase 1 risk. See open
  question 1.

### 3.4 Stateful buttons — the telemetry binding

Bridge change: extend `_convert()` to emit a **`states`** object alongside
today's flat display fields in the SSE payload, e.g.
`"states": {"vehicle.lights_enabled": true, "vehicle.flight.gear":
"DEPLOYED", "vehicle.power.weapons": false, ...}`. The panel, on each frame,
looks up each tile's `state` binding and toggles a class. Update only on
change (frames arrive at 5 Hz; class flips are cheap).

Tile classes: **`.on`** (lit — filled background + bright border, the
Stream Deck "active icon" idea), **`.off`** (dim), **`.transition`** (amber,
pulsing via `-webkit-animation` — for DEPLOYING/RETRACTING-style in-between
states), **`.unavailable`** (greyed, binding's `enabled` is false — the ship
doesn't have that system right now), plus today's `.fired` ack flash on top.

The proto (`types.proto`) already carries everything needed — the
`Availability` message is literally `{enabled, active}`, made for this:

| Button (typical action) | Proto source | Display |
|---|---|---|
| Lights | `VehicleState.lights_enabled` (bool) | on/off |
| Landing gear | `VehicleFlightState.gear` (deployment enum) | DEPLOYED = on; RETRACTED = off; DEPLOYING/RETRACTING = transition |
| VTOL | `VehicleFlightState.vtol` (same enum) | same |
| Doors open / lock | `VehicleDoorState.open_state`, `lock_state` | on/off each |
| Power: engines, weapons, shields, coolers, life support, sensors, gravity | `VehiclePowerState.*` (bools) | on/off |
| Master modes SCM / NAV / Stealth | `VehicleMasterModeState.mode` (enum) | radio group: three tiles, one binding, different `stateValue`s |
| Quantum spool / travel | `VehicleQuantumTravel.state` + `master_mode.spooled` | ALIGNING/TRAVELING = on; COOLDOWN = transition; spool/calibration ratios can drive a thin progress bar under the label |
| Boost | `VehicleThrusterBoost.engaged` (+ `reserves` gauge) | on while engaged |
| Decoupled | `VehicleFlightSettings.ifcs_coupled` (Availability) | active = on; enabled=false = unavailable |
| Speed limiter, ESP, G-safe, cruise, proximity assist, gravity/wind comp, stability, IFCS core | `VehicleFlightSettings.ifcs_*` (Availability) | same pattern |
| Weapon toggles (staggered fire, gimbals) | `WeaponsSettings.staggered_fire`, `gimbals_locked` | on/off |
| Countermeasures | `Countermeasures.amount` per type | count badge on the tile |
| Warnings | `VehicleAnnunciator.*` (NOMINAL/OFF/MINOR/MAJOR, flashing) | related tile edge glows amber/red — Phase 3 |

Two honest caveats:

- **Binding is by convention, not by the game.** The game never says "action
  `v_lights` controls `lights_enabled`". The starter profiles pre-bind the
  well-known pairs above; any tile can have its binding changed or removed
  in the tile editor. Unbound tiles behave exactly as today (fire + flash).
- **Holdable actions** (the `holdable` flag the bridge already captures)
  are momentary by nature — they get the ack flash only, never a latched
  state. The bridge should start serving `holdable` in `/api/actions` so
  the editor can warn "this action is hold-to-run; state binding won't
  apply".

Mock mode: `MockState` grows a small fake `states` dict (gear/lights/power
toggles flip when the matching mock actions fire) so the whole feature is
testable at the kitchen table without the game running.

### 3.5 What stays the same

- ES5 only, XHR + EventSource, float-based grids, no build step, no
  libraries — the page keeps running on the old iPad's Safari.
- `connection.json` and its endpoints are untouched; layout is a separate
  file/endpoints.
- `/api/trigger`, `/api/ship`, `/api/connection` unchanged. `/api/actions`
  gains `holdable` per action (additive).

---

## 4. Phased build plan

**Phase 1 — the layout release (do first)**
1. Bridge: `LayoutStore` + `GET/POST /api/layout` + default-layout
   generation from `/api/actions`; serve `holdable`.
2. Bridge: `states` dict in the SSE payload (live converter + mock).
3. Panel: slim top bar; drawer with profile picker, connection settings
   (moved), display toggles; toast replaces the log line.
4. Panel: render from layout config (sections → tile grids, per-section
   columns); profile switching (manual + auto-follow by `class_name`).
5. Panel: Edit mode with step-arrows, add-button picker, add/delete/rename
   sections, tile editor (label, state binding), auto-save.
6. Panel: state classes (`.on/.off/.transition/.unavailable`) driven by the
   `states` dict; curated Galaxy + MOLE starter profiles with pre-bound
   states; Add-to-Home-Screen meta tags.

**Phase 2 — polish**
- Touch-Events drag-to-reorder in Edit mode (ghost + `elementFromPoint`),
  arrows kept as fallback.
- Role profiles that auto-follow `ActorState.operator_mode` (mining layout
  when the game says you're mining — Sokren's 🔁 Auto pattern).
- Button size option (standard/large tiles), collapsible sections,
  countermeasure count badges.

**Deferred (Phase 3 / maybe never)**
- Per-manufacturer colour themes (GameGlass-style), custom icons/glyphs per
  tile, annunciator warning glows, layout export/import/share as JSON
  files, hold-and-slide confirm for dangerous actions (jettison/eject —
  worth revisiting once stateful tiles land).

---

## 5. Open decisions for Kevin

*All five were answered on 2026-12-19 — see §6 for the settled answers.*

1. **Reorder method**: start with tap-arrows in Edit mode (works on any
   iPad, zero gesture risk), add finger-drag in Phase 2 — or is drag a
   must-have for v1?
2. **Profile switching**: auto-follow the ship you're sitting in (with
   manual override in the drawer), or manual-only?
3. **Status strip**: keep it as an optional toggle (default off), or drop
   it entirely now that the slim bar shows ship/FPS/ping?
4. **Starter layouts**: Merlin curates Galaxy (hauling/cargo) and MOLE
   (mining) profiles from the research patterns for you to prune — or
   generate purely from the game's categories and let you build up?
5. **Which iPad / iOS version** is the target? If it's on iOS 13+, drag
   gets easier (Pointer Events); the plan above assumes the worst case
   (Touch Events only) and works either way.

---

## 6. Kevin's decisions — settled 2026-12-19 (Phase 1 built to these)

1. **Reorder**: step-arrows are fine, but **only inside an explicit
   Edit/Reorder mode** — arrows and all editing controls are hidden and
   inert in Use mode so nothing can be rearranged accidentally. Entering
   Edit mode is a deliberate tap (the ✎ button); tiles never fire in
   Edit mode. *(Built exactly so: Edit controls are only rendered in
   Edit mode, and the click handler routes Edit-mode taps to the editor,
   never to /api/trigger.)*
2. **Profiles**: **auto-follow** — the active profile follows the ship
   in the live stream, with a manual override in the drawer that pins
   the chosen profile until he switches back to Auto. *(Built:
   `pinnedProfile` in the layout doc; pin wins, else auto-follow by
   class_name, else `activeProfile`.)*
3. **Status strip**: **keep it, behind a display toggle in the drawer,
   default off.** *(Built: `showStatusStrip`, default false.)*
4. **Starter profiles**: **complete set for the whole hangar**, built
   from the fleet Merlin knows: RSI Galaxy, Argo MOLE, C8 Pisces, Ursa
   Medivac, RSI Salvation, Drake Golem, MOTH, Aegis Gladius, F7C-M
   Super Hornet Mk II, Argo RAFT, Anvil Arrow, Mirai Fury, plus the
   "All Ships" fallback. Stable Flight / Master Modes / Power / Systems
   core, role section swapped per ship. *(Built and seeded on first
   run; see implementation notes below.)*
5. **Target device**: don't optimise for the iPad yet — Kevin tests
   first in the **PC browser**; iPad later. Modern-browser behaviour is
   the priority, keeping the ES5/no-build-step single-file approach so
   the old iPad still works when it gets there. *(Built so.)*

### Implementation notes (extensions to §3, made during the build)

- **Matching is tolerant.** The exact `class_name` strings the 5.0
  stream reports per ship are not all known, so profiles carry both
  `matchClassNames` (plausible exact strings, unverified) and
  **`matchKeys`** — normalised substrings (lowercase, non-alphanumerics
  stripped) matched against the stream's `class_name`, e.g. `galaxy`,
  `mole`, `hornet`/`f7c`, `pisces`/`c8`. The SSE payload now also
  carries the raw `class_name` (mock mode reports `RSI_Galaxy` /
  `ARGO_MOLE`).
- **Buttons gained an optional `mockAction` alias.** Starter buttons
  reference live `v_*` action ids; in mock mode the panel resolves the
  alias (e.g. `flight.gear`) so the same profiles are fully testable
  against the mock action list. Unresolvable buttons degrade exactly as
  §3.1 says: skipped in Use mode, "missing" in Edit mode. Live action
  ids beyond the confirmed `v_lights*` family are best-effort from the
  `v_*` naming convention — expect a few to need rebinding from the
  Edit-mode picker once seen against the real 191-action list.
- **`all` is a curated superset, not a raw category dump.** §3.1
  proposed generating `all` from `/api/actions` at first run; whichever
  mode was live at seed time would have baked the wrong id family into
  it. Instead `all` ships the same curated sections as the ship
  profiles (Flight, Master Modes, Cargo & Doors, Mining, Combat,
  Power, Systems) with live ids + mock aliases, so it works in both
  modes. (If `/api/layout` is ever unreachable, the panel still falls
  back to rendering the raw action groups, as before.)
- **Buttons gained an optional `invert` flag** (e.g. the Decoupled tile
  binds `vehicle.ifcs.coupled` inverted: lit when coupled is *off*).
- **Mock mode grew a fake `states` dict** with the same keys as the
  live converter, and mock triggers flip it (gear deploys/retracts via
  a brief DEPLOYING/RETRACTING transition, lights/power/doors/master
  modes toggle), so stateful tiles are testable without the game.
- The bridge now serves **`holdable`** per action in `/api/actions`;
  the tile editor warns on hold-to-run actions.
- Layout persistence is `BRIDGE_LAYOUT_FILE` (default `layout.json`
  next to the bridge; `/data/layout.json` in Docker, same volume as
  `connection.json`).
