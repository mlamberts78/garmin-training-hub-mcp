# Performance audit

## Current dashboard follow-up

The fixed twelve-week view replaces the selectable Dashboard periods in the original audit below. This separate comparison used revision `a2170b3` as the baseline, 1,092 synthetic activities over 156 weeks, and the same local handler and SQLite fixture on Windows. The System page counters recorded 24 requests per URL after six warm-ups. Times exclude browser rendering and network traffic.

| Request | Median ms | P95 ms | Median SQL reads | HTML bytes |
| --- | ---: | ---: | ---: | ---: |
| `/` | 29.8 → 28.2 | 36.6 → 37.4 | 46 → 45 | 22,634 → 17,025 |
| `/?period=all&date=2026-12-13` | 38.6 → 26.8 | 44.0 → 35.9 | 46 → 45 | 21,658 → 17,165 |

The default view served less HTML with a slightly higher P95 in this sample. The old all-history bookmark now performs the same bounded trend query as the default view. Open [the offline canvas test](../tests/weekly_charts.html) locally in a browser to check the zero baseline, measurement points, axis scales, ISO week rollover and keyboard selection.

## Original method

The reference is commit `0ba1489`. Both versions used the same local SQLite fixture and clock, with 785 runs, 628 other activities, and 6,400 health cache entries spanning three years. The fixture contains synthetic recordings, workouts and health data. The usual week or list view was measured along with rolling 30-day, 90-day, 12-month and three-year windows. Each server result uses 13 measured HTML requests after one warm-up, without network time. SQL counts are SQLite read statements such as SELECT and WITH, excluding PRAGMAs and transaction setup. Server P95 uses nearest rank, which is the slowest sample in this small batch.

The Edge browser run used a 390 × 844 touch viewport at device pixel ratio 2. Each row has three cold navigations with the HTTP cache cleared and three warm navigations. Browser timings include local HTTP and frontend startup. External map tiles were blocked. Edge provided the mobile emulation on this Windows workstation. WebKit, a physical phone, the production proxy and live Garmin were outside the measurement environment. The browser run preceded removal of the unsuccessful fitness SQL projection. Its JavaScript, CSS and asset URLs match the final version.

## Server results

All values are before → after. Sizes are uncompressed UTF-8 HTML bytes.

| Page | Median ms | P95 ms | Median SQL reads | HTML bytes |
| --- | ---: | ---: | ---: | ---: |
| Dashboard | 87.8 → 79.1 | 124.1 → 106.1 | 44 → 44 | 37,987 → 38,067 |
| Activities | 69.2 → 59.7 | 77.0 → 67.0 | 14 → 4 | 14,110 → 14,190 |
| Activity | 23.3 → 19.9 | 25.5 → 25.2 | 8 → 8 | 39,485 → 39,625 |
| Calendar | 38.2 → 33.0 | 68.0 → 54.9 | 28 → 28 | 16,358 → 16,438 |
| Dashboard · 30 days | 97.5 → 85.7 | 118.2 → 105.7 | 44 → 44 | 37,470 → 37,550 |
| Dashboard · 90 days | 127.7 → 114.7 | 153.5 → 138.7 | 44 → 44 | 37,474 → 37,554 |
| Dashboard · 1 year | 129.0 → 122.4 | 154.1 → 170.6 | 33 → 33 | 37,040 → 37,120 |
| Dashboard · 3 years | 142.2 → 123.7 | 172.4 → 127.6 | 33 → 33 | 37,050 → 37,130 |
| Training · 30 days | 88.5 → 79.5 | 94.9 → 97.4 | 11 → 11 | 45,444 → 45,524 |
| Training · 90 days | 107.3 → 96.5 | 113.1 → 120.8 | 10 → 10 | 59,209 → 59,289 |
| Training · 1 year | 207.5 → 176.0 | 232.2 → 192.0 | 10 → 10 | 99,140 → 99,220 |
| Training · 3 years | 389.8 → 299.3 | 423.5 → 328.9 | 10 → 10 | 82,120 → 82,200 |
| Performance · 30 days | 103.4 → 73.2 | 120.9 → 84.4 | 11 → 12 | 36,205 → 36,285 |
| Performance · 90 days | 117.5 → 80.8 | 140.0 → 105.2 | 11 → 12 | 55,069 → 55,149 |
| Performance · 1 year | 216.8 → 115.7 | 295.7 → 126.0 | 11 → 12 | 138,006 → 138,086 |
| Performance · 3 years | 382.4 → 200.0 | 446.1 → 243.2 | 11 → 12 | 91,779 → 91,859 |
| Health · 30 days | 33.5 → 38.8 | 64.0 → 47.2 | 8 → 8 | 62,027 → 62,107 |
| Health · 90 days | 56.9 → 52.8 | 83.9 → 58.6 | 7 → 7 | 111,077 → 111,157 |
| Health · 1 year | 197.3 → 134.4 | 234.1 → 162.1 | 7 → 7 | 333,037 → 333,117 |
| Health · 3 years | 256.4 → 186.4 | 316.3 → 215.6 | 7 → 7 | 197,107 → 197,187 |

The 20 page responses matched byte-for-byte after normalizing asset paths and per-process CSRF tokens. The extra bytes in the updated responses are the fingerprinted asset URLs. Layout, values, units and period results matched for these fixtures. The focused cache regression also checks that changing workout analysis invalidates its cached observation.

Activities now reads the initialization flag without loading System status. Training scans the two marker prefixes once and formats only the activities actually shown in the table. The dashboard reads health summaries without intraday series. Health history aggregates only the displayed table columns while retaining its original measurement coverage and arithmetic.

## SQLite and analysis

Representative isolated queries were measured nine times per version after one warm-up. The new queries request running rows for the running report and cycling alternatives for the cycling report. All-time records continue to include the full history for the selected sport.

| Query | Rows before → after | Median ms before → after |
| --- | ---: | ---: |
| `fitness_health()` | 915 → 915 | 4.8 → 4.9 |
| `fitness_activities()` | 314 → 314 | 17.5 → 18.1 |
| `record_rows()` | 1,413 → 785 | 41.1 → 24.2 |
| `activities_between()` | 1,412 → 784 | 45.8 → 23.8 |
| `aerobic_runs()` | 784 → 784 | 34.7 → 31.7 |
| `aerobic_activities()` | 628 → 314 | 31.5 → 21.2 |
| `read_health_cache()` | 6,394 → 6,394 | 72.9 → 83.2 |

SQLite used the existing activity start indexes for date ranges and the health cache primary key for timezone and date. No indexes or tables were added. The isolated fitness queries and running-series fetch showed no meaningful improvement. A projection of the health rows used by the fitness report was slower in the trial and was removed. Dated fitness observations and all-time source precedence still require reading eligible historical measurements.

The running Performance profile spent about 321 ms under aerobic analysis before the change. The dashboard and MCP now reuse up to 1,536 per-activity observations in each process. An observation key includes the complete source row and timezone. Large rows bypass this cache. Median comparisons, exclusions, trends and other period calculations still run for each requested period. SQLite payload extraction, all-time record calculation and the HTML translation pass remain significant costs on long views.

## Browser results

Navigation timing is median DOMContentLoaded in milliseconds. Asset bytes are the median transfer size of script and link resources on the warm visits. The 828 residual bytes after optimization were transferred during revalidation. The browser reused cached scripts and styles.

| Page | Cold navigation ms | Warm navigation ms | Warm asset bytes |
| --- | ---: | ---: | ---: |
| Dashboard | 271 → 190 | 217 → 223 | 137,909 → 828 |
| Activities | 134 → 132 | 124 → 139 | 137,909 → 828 |
| Activity | 89 → 234 | 117 → 215 | 304,370 → 828 |
| Calendar | 93 → 184 | 98 → 201 | 137,909 → 828 |
| Dashboard · 3 years | 242 → 444 | 284 → 225 | 137,909 → 828 |
| Training · 3 years | 479 → 435 | 521 → 526 | 137,909 → 828 |
| Performance · 3 years | 498 → 339 | 586 → 339 | 137,909 → 828 |
| Health · 3 years | 473 → 404 | 336 → 423 | 137,909 → 828 |
| Composition | 141 → 207 | 143 → 240 | 137,909 → 828 |

Local browser navigation times varied by page. Activity and Calendar rendered later in these samples. Three samples per cache state give an indication of the workload.

Each chart interaction used 75 frames with three synthetic touch-pointer moves per frame. The times are P95 synchronous handler time per burst and P95 elapsed frame interval. Canvas allocations are assignments to timeline or linked-chart backing-buffer widths during the gesture.

| Chart | Handler ms | Frame interval ms | Canvas width assignments |
| --- | ---: | ---: | ---: |
| Activity timeline | 2.2 → 0.1 | 22.8 → 18.3 | 117 → 0 |
| Linked body composition | 5.0 → 0.5 | 17.8 → 19.5 | 114 → 0 |

Both chart types now keep the rendered plot and update the cursor separately. Charts outside the viewport defer drawing, and pointer updates share one animation-frame callback. Tests exercised selection, keyboard readings and the expanded chart dialog. The body composition frame interval was slightly longer after the change even though the pointer handlers did less work. This run does not demonstrate a higher frame rate.

## Historical route work

Seven paired samples held the existing worker lock during a mock FIT download with at least 150 ms of wait time, then parsed a synthetic activity. Values are median milliseconds.

| Operation | Before | After |
| --- | ---: | ---: |
| Activities · idle | 66.08 | 63.63 |
| Activities · during route work | 64.75 | 63.41 |
| Stored MCP run · idle | 8.14 | 8.78 |
| Stored MCP run · during route work | 7.72 | 8.31 |
| Live MCP request returning the stored fallback | 9.06 | 10.06 |
| Second worker receiving lock-busy | 0.21 | 0.21 |
| Complete mock route step | 364.43 | 359.22 |

The read-only page and stored MCP report remained available during the route download. The live MCP request returned the cached activity with the worker-lock warning. A second worker still had to wait for the lock. The route backfill schedule, Garmin retry handling and lazy map loading remain as before. The mock wait does not estimate Garmin network latency in production.

## Dashboard activity and layout comparison

The baseline was commit `07b7a8f`. Both versions used the same Windows Python environment and local HTTP handler with a fixed clock on 13 December 2026. Each run seeded 1,092 synthetic activities over 156 weeks, 42 days of health summaries, four linked runs this week, a future workout, two saved updates and a mocked Garmin event snapshot. The calendar feed was disabled. Each language had eight warm-up requests followed by 60 measured requests. The existing System monitor recorded server time, SQL reads and HTML size. P95 is the 57th ordered sample.

| Language | Version | Median (ms) | P95 (ms) | Median reads | Median HTML (bytes) |
| --- | --- | ---: | ---: | ---: | ---: |
| Dutch | Before | 31.06 | 36.18 | 63 | 23,532 |
| Dutch | After | 26.95 | 30.70 | 49 | 24,029 |
| English | Before | 36.03 | 39.36 | 63 | 23,467 |
| English | After | 31.24 | 36.33 | 49 | 24,004 |

Today reuses weekly workout matches and the activities loaded for the charts. Saved analysis links use one lookup for all displayed activity IDs. The new response includes an upcoming workout and slightly more HTML. These timings describe the offline fixture and exclude network latency and browser rendering.
