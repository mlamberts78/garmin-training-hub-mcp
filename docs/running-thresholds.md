# Running threshold estimates

The Dashboard, Performance page, and MCP show the running threshold values Garmin supplies, including heart rate, pace, power, and W/kg when available. They retain Garmin measurement dates and sync timestamps. Garmin zone profile settings and athlete overrides remain separate.

## Garmin Connect LT2

The analyzer uses the existing Garmin Connect session when workout management is enabled and authenticated. It checks at most once per day during its normal cycle. The first history request covers up to 365 days. Later requests overlap the last successful history date by two weeks, up to 365 days. Observations merge by date and metric. Empty and failed responses preserve previous readings. The official Personal API still provides any activity-level threshold references. [Garmin integration](garmin-api.md#current-fitness-indicators)

The pinned python-garminconnect 0.3.21 range call uses the daily heart rate, speed and running functional threshold power series. It invokes `get_functional_threshold_power_range` for running internally. Daily change rows use Garmin's `from` date, with `updatedDate` as a fallback. The latest call also supplies Garmin's running power-to-weight result where available. It uses the FTP creation time for the latest power snapshot. The library's latest response combines heart rate and speed under the speed reading's date, so heart rate history uses the independently dated range series. The measured date can predate the last sync. Historical W/kg can also be calculated with a Garmin weigh-in on the power reading's local date. [Observed Garmin history response schema](https://github.com/tareqayz/Obsidian-Garmin-Connect/blob/main/api/schema/lactate-threshold-stats-heart-rate-range.json)

Use the Garmin estimates as training references alongside recorded workout execution, recovery, training load and Garmin race objectives. The Performance page also shows the observed pace, heart rate and available power of comparable steady runs under Aerobic Efficiency. [Aerobic efficiency](architecture.md#aerobic-efficiency)
