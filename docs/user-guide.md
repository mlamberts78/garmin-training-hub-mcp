# Use the dashboard

[See desktop and small-screen screenshots.](../README.md#screenshots)

Open the dashboard from your trusted network. Use **ENG** or **NLD** in the top-right menu to switch languages. The sidebar holds the main navigation; on a phone, the tab bar at the bottom opens **Dashboard**, **Calendar**, **Activities**, and **Health**, and **More** shows the remaining pages and the language choice. The dashboard opens in the dark theme; the sun and moon button in the top-right corner switches between dark and light and remembers the choice on this device. On iPhone, choose **Share** › **Add to Home Screen** in Safari to open the hub as a full-screen app with its own icon. The labels here use the English interface. On **Calendar** and **Compare periods**, select a calendar day, week, month, or year, or a rolling 7-, 30-, or 90-day range. Use **Previous**, **Today**, **Next**, or the date picker to move through history. On a phone, the Calendar offers the week and month views with the previous and next arrows.

**Dashboard**, **Training**, **Performance**, and **Health** share the **Selected period** panel. Its shortcuts select the last 7, 30, or 90 days (**7 d**, **30 d**, **90 d**), 6 months (**6 m**), 1, 2, or 3 years (**1 y**, **2 y**, **3 y**), **All** stored history, or **Custom**. The **Calendar** row selects a day, week, month, or year and adds **Previous**, **Next**, and **Today**. Enter **From** and **Through** and select **Show** to view exactly that inclusive range; on a phone, the panel shows **7 d**, **30 d**, **90 d**, and **1 y** directly, **More** reveals the other periods, the calendar row, and the date fields, and sport and environment apply as soon as you select them; changing the start date turns a shortcut into a custom range. Below the dates, the panel shows the range and its number of days. A calendar year runs from 1 January; the last 12 months end on the selected date. Rolling month periods follow the calendar, so a range ending on 29 February starts on 1 March. **All history** starts with the first stored observation of the page, sport, or metric, so it can differ between pages. When a period starts before the stored history, the selector shows the first stored date. The selected period and range travel with the main navigation. The Calendar and **Compare periods** keep their short periods.

Charts show daily values for periods up to about a year, weekly values up to about three years, and monthly or yearly values for longer periods. Distances, durations, and activity counts are totals per week, month, or year for one sport. Running intensity is weighted by recorded time. Health metrics, weight, and body composition show the average of the measured days, and the tooltip shows the number of readings. VO₂ max and threshold charts show the last Garmin reading in each bucket, and **Dated changes** lists the exact threshold change dates. Days without a reading stay empty and are never counted as zero. Hover over a chart, or slide a finger across it on a phone, to read the values at each point; tap a point again to open its detail, and use the expand button for a larger chart. Activity, threshold-reference, and race tables show the newest entries for long periods while the totals include every activity. Training load is only compared with earlier periods, and bulk zone refreshes are only offered, for periods of up to a year. A longer period never starts a Garmin backfill; use **Import History** on **System** for that.

## Review today's training

Start on **Dashboard** for today's scheduled and completed training, the latest activity across sports, upcoming events, recovery, current fitness, body composition and the latest coaching and health updates. These current cards do not change with the selected period. Below the period picker, **Progress** compares the selected period with its plan. Compare required sessions with optional or additional sessions separately. The coaching card can link to the applicable week or month when an assistant has saved an update.

Where enough comparable measurements exist, recovery and body composition cards show the change of the median of the last 14 days against 14 days four weeks earlier. Body fat changes use percentage points. VO₂ max shows the difference with an estimate at least four weeks older and its date. These changes are not rated as good or bad.

In **Progress**, the **Volume** bar compares all recorded volume, including additional activities, with the required planned distance or duration. It only appears when that plan amount is known, and stays full with the actual percentage when you exceed the plan. The **Workouts** bar counts only linked required workouts. Distances of different sports are never added together.

If your latest workout is missing, sync the device with Garmin Connect and choose **Activities → Sync now**. **System → Garmin imports** shows discovery, detail and analysis queues. The worker can import the summary before Garmin's FIT recording is available. [Historical sync and retries](runbook.md#historical-sync-and-enrichment)

## Review a completed activity

Use **Activities** to filter by sport and data quality. Open a session for recorded laps, time-series charts, training effects, zone time, and, where available, a comparison with structured workout steps. Running charts can show pace and running dynamics. Cycling uses speed and cadence in rpm. Rowing uses pace per 500 m and stroke rate. Heart rate, power, and elevation appear where recorded and relevant.

On a phone, the activity opens with the key measurements in two columns. If a ChatGPT analysis was saved, select **Read full analysis** below the preview. In **Kilometre splits** or **Recorded laps**, longer bars represent faster recorded splits. The fastest split fills the bar. The detailed FIT laps remain available in **Laps**.

Charts use distance when the imported FIT recording contains a reliable cumulative distance series. Recordings without that series, including older imports and indoor sessions without measured distance, use elapsed time. The pace chart puts faster values higher. Tap or use the arrow keys to inspect a point, or enlarge an individual chart. **Show elevation on charts** adds the measured elevation profile where available on its own vertical scale. Zone bars show the share of recorded zone time. Open the zone details for the thresholds and data coverage.

The analysis distinguishes recorded samples, derived values, and incomplete coverage. A lap's average within its target range tells you about the average, while time in range needs a recording with the appropriate samples. FIT laps without a matching step index may be excluded from a planned-versus-recorded comparison.

## Compare training and performance

**Current Fitness** on the dashboard shows the latest available indicators for your primary sport. On **Performance**, use the sport selector to see that sport's latest saved readings and the dates Garmin reported them. The period picker controls the fitness charts below the current card. Fitness readings span environments. The environment selector applies to aerobic efficiency and personal records.

Select **Lactate threshold pace** under **Current Fitness** to jump to its Garmin history. The link opens a period that includes the latest recorded value. Each threshold metric shows its own measurement date. The card shows the latest successful Garmin threshold sync when available. Use the period picker on **Performance** to inspect other dates. [Garmin threshold readings](running-thresholds.md)

The VO₂ max gauge compares running and cycling estimates with Garmin's age and sex reference ranges. If the gauge is missing, choose **Enter date of birth and sex** beneath the estimate. Save the profile to see the zones without resyncing Garmin. You can edit it from the same card. Rowing and readings outside Garmin's reference ranges show the number and date. Garmin zone profile values show the last check. Recorded activity values show the activity date. W/kg next to threshold power uses a Garmin ratio of the same date or a saved weigh-in on the local date of the power reading. A Garmin W/kg estimate from another date appears as a separate value with its own date. [Garmin data sources](garmin-api.md#current-fitness-indicators)

The fitness history on **Performance** draws a chart from three readings in the selected period. A single reading appears as a dated value, and two readings show the observed difference without a trend line.

- **Training** totals duration, distance, load, Garmin's aerobic and anaerobic training effects, and heart-rate zone time. Select a sport and period to review the applicable measurements. Load ratings compare recorded activity scores against your own history. View the coverage before interpreting comparisons. For running, the zone view identifies the Friel calculation and the recorded Garmin profiles.
- **Compare periods**, available from Training or Health, shows up to six adjacent periods. Use it to compare volume, activity counts, sleep totals, HRV, and body composition. The current calendar period is marked as ongoing. Health aggregates show the number of contributing dates.
- **Performance** shows separate running, cycling, and rowing analysis by environment. The aerobic endurance reference summarizes observed pace, heart rate, and power from comparable steady runs. Read the observation and exclusion counts before interpreting the trend. The same page includes best efforts calculated from eligible activity data, Garmin personal records when the optional session has synchronized them, and recorded cycling FTP when available. [How performance and records are calculated](architecture.md#aerobic-efficiency)

Sparse or missing recordings can leave charts empty. The locally derived weekly running distance range compares earlier usable weeks and is separate from Garmin Running Tolerance. [Training analysis settings](configuration.md#training-analysis-defaults)

## Health and recovery

Use **Health** to inspect sleep, HRV, resting heart rate, stress, Body Battery, steps, and other available measurements. The recovery card shows the latest readings around the selected date. Under **Selected period**, the measurements are grouped by body composition, HRV, resting heart rate, Body Battery and stress, sleep, and daily activity. Secondary values and Garmin reference ranges are under **More details and reference values**. Trend charts need at least two readings in the period. Historic views show measured-day counts. A dash means the metric is unavailable, while today's totals can still change. **Update now** requests recent health. Open a date and choose **Fetch daily details** where offered for additional intraday data. The sync status distinguishes saved, empty, queued, unchecked, and failed datasets.

Open a metric to see its measurement history. Hover, slide a finger, or use the keyboard to read a chart point, then open its date for detail. The body composition view aligns weight, body fat, and muscle mass on one date axis. It uses the latest valid daily observation for each metric, which can come from different weigh-ins. **Archive** links to saved months beyond the recent ranges.

Step summaries show a total and an average per recorded day for periods such as a week, month or year. Recorded zeroes contribute to the average and dates without readings are omitted. The average for an ongoing period can change as new steps arrive.

Ask a compatible MCP assistant to assess the latest completed week's health and save a short update. **Health Update** appears next to the coaching update on the dashboard when an assessment is saved. Its link opens the evaluated week in **Health**. In **Health**, a period that includes today shows the latest saved weekly update with its own week dates. A past week shows the update for that week. A past month or longer range only shows an update for a week that lies completely within it. Choose **Week** and use the period navigation to read previous assessments. [Weekly health update workflow](mcp.md#weekly-health-updates)

[Available Garmin health data](garmin-api.md#health-availability) · [Troubleshoot missing measurements](runbook.md#troubleshooting)

## Use the calendar, preferences, and events

Enable the optional [Garmin Connect integration](workouts.md#enable-and-authenticate) to use the planner, structured events, and the workout library.

1. In **Calendar → Training preferences**, define your usual training days, rest, availability, preferred sports and targets, and temporary exceptions. Choose **Training ambition** from Relaxed to Performance-oriented. The default is **3, Balanced**. The assistant uses it as guidance alongside training history and recovery.
2. In **Calendar → Events**, check the next and primary Garmin events and any recorded goal time. Use Garmin Connect to edit event dates and goals. Use **Update events** to request a fresh check when needed.
3. Use the calendar or workout library to build, preview, or reuse a structured workout. A compatible assistant can also create a requested schedule through MCP. Ask it to use your current fitness, recovery, availability and upcoming Garmin objectives. Review the scheduled entries and publication results before relying on them.
4. Calendar entries show their sport and workout type as text, and use a colored edge per type: recovery, easy endurance, long run, tempo, threshold, intervals and race. Status labels and marks identify completed (✓), optional (○, dashed edge), local-only (◇) workouts and additional activities without a linked workout.
5. Open a calendar entry for its step targets, linked activity or execution comparison, and available actions. To remove an eligible entry, use **Remove from calendar** in its detail view. The reusable workout remains in the library.

The separate [Garmin calendar feed](garmin-api.md#optional-calendar-feed) can show published workout dates and titles even without a workout-management session. Structured planning and Garmin publication use the optional session.

## Saved analyses and coaching

After an assistant analyzes an imported activity and saves the result, the activity and its calendar **Analysis** link open the saved feedback. It can be replaced by a new analysis or removed from the activity. The hub stores the assistant's text in SQLite and displays supported Markdown formatting.

For schedule-level feedback, navigate the calendar to the week or month of interest. **Coach Update** appears when a relevant message was saved. The dashboard links to the current or most applicable period rather than simply showing whichever update was edited last. The Events page can link to the same update for an assessment of race goals. [Save analyses and coaching through MCP](mcp.md#saved-activity-analyses)
