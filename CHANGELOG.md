# Changelog

## Unreleased

### Dashboard and activities

- Present Garmin Training Hub in English and Dutch, with a shared day, week, month, year, and rolling-period picker. Show today's plan, completed activities, upcoming events, and the applicable coaching update on the dashboard.
- Import Garmin activities across sports and automatically enrich recent and historical summaries with available FIT data. Show sport-specific charts, laps, training effects, zone time, and data coverage. Add on-demand sync and retry controls with import status.
- Compare volume, time, load, and health across periods. Keep running variants and other sports filterable, and show planned and completed training alongside optional sessions.
- Select the last 6 or 12 months, the last 2 or 3 years, all stored history, or a custom inclusive date range on Dashboard, Training, Performance, and Health, through compact shortcuts, a calendar row, and start and end dates. Carry the range between these pages, aggregate long-term charts per week, month, or year with reading counts, and show where stored history begins.
- Draw charts with a shaded area, dashed grid, and a pointer line with highlighted points. Read values by sliding a finger across a chart on a phone, also in the enlarged view.
- Keep the period picker, tabs, and measurements compact on phones, and show the custom date fields there only for a custom range.
- Refine the phone layout for iPhone: one page title in a compact top bar, grouped rows in the **More** sheet with the language choice, the native system font, a segmented period control with **More** for the other periods and dates, filters that apply on selection, an agenda-style calendar, tappable activity rows, grouped health readings, subordinate units, shorter update previews, and collapsed long-term history. Touch targets are at least 44 pixels, linked charts name the selected date once, and phone text uses the 17-pixel iOS body size with a readable minimum for notes and chart labels. Phones use borderless cards and segmented controls with a raised selection. Page menus show every choice in a grid instead of a sideways scrolling row, the calendar opens with the agenda below a compact picker with arrow buttons and only the week and month views, followed by a coaching update that opens with **Read** (also on desktop) and compact progress, and a range within one month names that month once.
- Use the same theme colors at every screen size, with a black canvas in the default dark theme, a light gray canvas in the light theme, and green accents. The button in the top-right corner switches themes. Navigate with a sidebar on desktop and a bottom tab bar with a navigation sheet on phones. Add a home-screen icon and web app manifest for iOS.
- Group current coaching and health updates with the other current dashboard cards, align adjacent cards, and add progress bars that separate recorded volume from completed required workouts.
- Complete missing Friel zone time for earlier complete runs across the full history, reusing saved heart rate data, and show its progress in **System**. Mark weekly easy running shares based on partial zone coverage and show the runs and coverage behind them.
- Show the dashboard training week per sport: running distance, cycling and rowing duration and total training time against the fully known required plan, with workout counts kept apart. Scale planned workout profiles only across comparable targets, mark approximated heights and open durations, and show block details on tap.

### Performance and recovery

- Show current fitness and selected-period development on the dashboard and Performance page. Include Garmin VO₂ max ratings when profile data supports them, dated threshold and FTP readings, and matching data in the existing MCP tools.
- Explain missing VO₂ max zones and let the athlete set or edit the classification profile from the fitness card.
- Link running lactate threshold pace to its history. Include daily step averages and coverage in health summaries and period comparisons.
- Show dated Garmin Connect running threshold estimates, their history and sync freshness. Use Garmin's change dates and preserve observations across incomplete syncs.
- Remove independent running threshold estimation and its cache. Show an observed endurance reference from the existing aerobic efficiency data.
- Compare training load with personal history and calculate a running distance range from prior weeks. Use threshold-based running zones and report the coverage behind intensity comparisons.
- Show running, cycling, and rowing efficiency by environment, with observation counts and trend limitations. Include recorded cycling FTP, Garmin personal records through the optional Garmin Connect session, and best efforts calculated from stored activity data.
- Browse daily and historical Garmin health data, including HRV, sleep, resting heart rate, stress, Body Battery, and body composition where available. Align weight, body fat, and muscle mass charts by date. Show which data was saved, missing, queued, or unavailable.
- Include Garmin BMI, fat mass calculated from the same weigh-in, and recorded training volume and load by sport in MCP health history.
- Show median-based changes for body composition, HRV and resting heart rate, and dated VO₂ max changes. Show sparse fitness history as dated values instead of single-point charts, and keep W/kg tied to the threshold power of the same date.
- Group health measurements by HRV, resting heart rate, sleep, Body Battery and body composition, and show the applicable weekly health update for current and historical periods.

### Workouts and calendar

- Add a multisport planner, reusable workout library, Garmin events and race goals, and an optional published calendar feed. Publish structured running and cycling workouts via the optional Garmin Connect session and retain local plans for other supported sports.
- Save weekly routines, availability exceptions, preferred workout targets, and a five-level training ambition with Balanced as the default. Reuse equivalent managed workouts and send a complete distance estimate when the steps and targets support one.
- Remove specific agenda occurrences from their detail pages, including optional local workouts and alternatives. Delete managed definitions individually or in bulk after confirmation. Active or unresolved occurrences block library deletion. Completed activities, analyses, and publication history remain accessible.

### MCP and coaching

- Replace SMTP delivery and the dashboard prompt editor with an authenticated Streamable HTTP MCP server. Compatible clients can request a live check for the latest run, retrieve cached data with freshness indicators, and review activity, performance, health, and recovery context.
- Let a connected assistant save an analysis on an imported activity and a coaching update for a calendar week or month. The optional workout tools support publishing and adjusting explicitly requested schedules. Permanent library deletion requires explicit confirmation.
- Store one independent health update per week through MCP. Show the latest assessment near dashboard recovery and earlier assessments in the Health week view.
- Support an optional OpenAI Secure MCP Tunnel and document direct Streamable HTTP connections, including Claude Code. Client and authentication requirements are covered in the individual guides.

### Installation and verification

- Keep the private Compose file and persistent `data/` bind mount in the checkout. Bootstrap activity summaries automatically and offer a resumable import of available activity and health data for up to three years. Document dashboard-only installation, backups, and migration from the old named volume.
- Use private network access or an authenticated reverse proxy for the dashboard. Preserve origin and CSRF validation for form submissions. Keep MCP ports unpublished in the example deployment.
- Update the offline CI smoke test to require the exact MCP tool set and report missing and unexpected tools.

## 1.0.0

- Added Garmin Personal API running discovery, explicit summary bootstrap, and overlapping reconciliation.
- Added FIT analysis, strict JSON exports, SQLite state and retryable opt-in SMTP delivery.
- Added the operational CLI, hardened Linux Compose service, offline tests, and operator and coaching documentation.
