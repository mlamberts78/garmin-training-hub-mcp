# Running threshold estimates

The Performance page and MCP show the dated Garmin Connect LT2 estimate, the independent local LT2 estimate, and a provisional local LT1 range. Garmin zone profile settings and athlete overrides remain separate. The hub keeps the existing Friel zones and workout targets.

## Garmin Connect LT2

The analyzer uses the existing Garmin Connect session when workout management is enabled and authenticated. It checks at most once per day during its normal cycle. The first history request covers up to 365 days. Later requests overlap the last successful history date by two weeks, up to 365 days. Observations merge by date and metric. Empty and failed responses preserve previous readings. The official Personal API still provides any activity-level threshold references. [Garmin integration](garmin-api.md#current-fitness-indicators)

The pinned python-garminconnect 0.3.21 range call uses the daily heart rate, speed and running functional threshold power series. It invokes `get_functional_threshold_power_range` for running internally. The latest call also supplies Garmin's running power-to-weight result where available. Dates use the upstream calendar date for each daily series and the FTP creation time for the latest power snapshot. The library's latest response combines heart rate and speed under the speed reading's date, so heart rate history uses the independently dated range series. The measured date can predate the last sync. Historical W/kg can also be calculated with a Garmin weigh-in on the power reading's local date.

## Local LT2

The hub uses the most recent qualifying race or explicitly marked time trial in the last 90 calendar days. A 28–65 minute, uninterrupted, flat road or track effort is eligible if the FIT data shows continuous, stable speed and enough heart rate coverage. Mean speed over the effort estimates pace. Heart rate and, when available, running power use the final 20 minutes. Garmin Connect activities marked as a race can represent an intentional maximal time trial. Workout matching can corroborate an estimate using a continuous work block of at least 25 minutes or repeated blocks of at least 15 minutes. A workout alone does not establish a maximal effort. A recent agreeing effort raises confidence to moderate. Conflicting recent tests or a single qualifying test limit confidence. The observed range is the spread of supporting efforts, when available. It is not a statistical confidence interval.

The approach is informed by the 30-minute running field test. It is an estimate based on performance. Neither the wider race-duration window nor running power has been validated against blood lactate by this application. Device methods and conditions influence running power. W/kg requires a same-day saved weigh-in. [McGehee et al., 2005](https://pubmed.ncbi.nlm.nih.gov/16095403/)

## Local LT1

The hub looks for two neighboring observed intensity bands with repeatable differences across separate days in the last 90 days. Candidate efforts are uninterrupted flat runs or 40-minute blocks of a progressive run, after the first six minutes. Blocks must have stable speed, recorded elevation and at least 90% speed and heart rate coverage in every bin. The analysis uses the existing speed-to-heart-rate decoupling calculation across equal-duration halves.

Groups use 5 bpm bands. At least two days are required on either side. The lower band must repeatedly show little decoupling (within 3%) and the higher band must repeatedly show at least 5% decoupling at a higher speed. Median band heart rates must be 3–15 bpm apart. These gates select reproducible contrasts. A single drift percentage does not identify a physiological threshold. The result is a provisional range between the median intensities, with higher confidence when each band has at least three dates. Power and W/kg require separate coverage in both bands and a coherent difference. Easy runs at only one intensity, inconsistent results, missing terrain data, and interrupted workouts can leave LT1 unavailable. Temperature, hydration, accumulated fatigue and sensor behavior can alter drift. Consistent complete temperature data is unavailable for these comparisons.

## History and intensity domains

The analyzer caches the local estimates and recomputes when relevant stored activity, analysis or weigh-in data changes or the calendar window advances. Each retrospective estimate uses a 90-day window ending on the date of the evidence. Historical charts show dated changes supported with moderate confidence, not daily synthetic points. Changes below 3 bpm, 2% in pace and 5% in power do not add a point by themselves. Current estimates are based on the latest qualifying evidence. Supporting activities, evidence dates, quality limits and confidence are available through both MCP tools.

If both local estimates have moderate confidence and the LT1 heart rate range is below LT2, the hub can show an indicative low, moderate and high heart rate reference. Conflicting pace, heart rate or power estimates are flagged. The hub never moves physiological estimates to make the numbers agree, changes Garmin settings, or derives LT1 from LT2 or maximum heart rate.
