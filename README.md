# Garmin Training Hub

Garmin Training Hub is a self-hosted Garmin MCP server and training dashboard for one athlete. It brings activities, health and recovery, performance trends, race goals, and workouts into one place. Use it alongside Garmin Connect to compare training over time, understand a session in the context of your recovery, and review what you planned against what you did.

![Dashboard with recorded and planned training, recovery, weekly trends, fitness, upcoming workouts and saved updates](docs/screenshots/dashboard-en.png)

*Dashboard with synthetic activity and health data. The interface is available in English and Dutch.*

The **web dashboard** works on its own. The **MCP server** lets a compatible AI assistant retrieve the same data and use tools for tasks such as analyzing a run, saving feedback, or scheduling a workout. The hub supplies data, calculations, and tools. You choose the client that provides coaching and interpretation.

## What you can do

| Area | Features |
| --- | --- |
| Activities and training | Sync Garmin activities across sports, inspect laps and recording charts, compare volume, training load and effects, and review recorded time in heart-rate zones. |
| Performance and records | Review [dated Garmin running threshold estimates](docs/running-thresholds.md), VO₂ max, FTP, aerobic efficiency and personal records. |
| Health and recovery | Review sleep, HRV, resting heart rate, stress, Body Battery, body composition, and other available Garmin metrics. Compare periods, open the measurements behind each chart, and revisit saved weekly health updates. |
| Calendar and workouts | Track Garmin events and race goals, set training preferences and ambition, reuse structured workouts, and compare the plan with completed activities. The optional Garmin Connect integration publishes running and cycling workouts. Other supported sports can be planned locally. |
| AI-assisted coaching | Ask a compatible client about an activity or training block, use recovery and race context to plan the next week, or ask it to assess and save the completed week's health and recovery trends. |

[Dashboard and workflows](docs/user-guide.md) · [Workout management](docs/workouts.md) · [MCP tools and examples](docs/mcp.md)

## How it works

```mermaid
flowchart LR
    Personal["Garmin Personal API"] -->|Activities, FIT and health| Worker["Synchronization worker"]
    Connect["Garmin Connect"] -->|Events and personal records| Worker
    Worker --> Data[("Private local data")]
    Data <--> Web["Web dashboard"]
    Data <--> MCP["Garmin MCP server"]
    Personal -->|On-demand run and health data| MCP
    Client["Compatible MCP client"] <-->|Tools and results| MCP
    Web -->|Workout requests| Workouts["Optional workout integration"]
    MCP -->|Workout requests| Workouts
    Workouts <-->|Workout library and schedule| Connect
```

The official **Garmin Personal API** is the read path for activities, FIT recordings, and health. Garmin workout publication, event synchronization, and Garmin personal records use a separate, optional Garmin Connect session. The worker, dashboard, and MCP server share a private `data/` directory on your host. A remote MCP client needs a secure route to the MCP server. [Garmin access and data sources](docs/garmin-api.md)

## Quick start

You need a Linux host with Git, Docker Engine, and Docker Compose, plus a Garmin Connect account that can create a **Personal API key**. Check the key page first. A regular Garmin Connect login alone does not provide API access. A compatible AI client, remote connection, and Garmin Connect workout session are optional. [Prerequisites and key setup](docs/runbook.md#prerequisites)

1. [Clone the repository and prepare the local Compose file and data directory](docs/runbook.md#first-start).
2. [Enter your Personal API key, validate Compose, and start the worker and dashboard](docs/runbook.md#first-start).
3. [Open the dashboard on port 2000 and verify the first sync](docs/runbook.md#verify-the-first-sync). The first successful listing imports 42 days of activity summaries by default. You can [queue a deeper historical import](docs/runbook.md#historical-sync-and-enrichment) from the dashboard.
4. If you want coaching through an AI assistant, [start the MCP service and connect a compatible client](docs/mcp.md#connect-a-client). Guides cover [OpenAI and ChatGPT](docs/chatgpt.md), [Claude](docs/claude.md), and clients that support Streamable HTTP and the hub's access-token header.
5. To publish workouts and sync Garmin events and records, [enable and verify the optional Garmin Connect session](docs/workouts.md#enable-and-authenticate).

Keep the dashboard on a trusted network or behind an authenticated proxy. It has no built-in sign-in. [Network access and privacy](docs/runbook.md#private-dashboard)

## Documentation

| I want to | Read |
| --- | --- |
| Install, update, back up, or troubleshoot | [Installation and operations](docs/runbook.md) · [Configuration reference](docs/configuration.md) |
| Use the dashboard and manage workouts | [User guide](docs/user-guide.md) · [Workout management](docs/workouts.md) |
| Connect an assistant and discover available tools | [MCP connection and tools](docs/mcp.md) · [OpenAI and ChatGPT](docs/chatgpt.md) · [Claude](docs/claude.md) |
| Understand data sources, calculations, or the payload | [Garmin integration](docs/garmin-api.md) · [Architecture](docs/architecture.md) · [Report schema](docs/payload.schema.json) · [Synthetic run report](docs/examples/run.json) |
| Verify a change | [Development checks](docs/verification.md) · [Changelog](CHANGELOG.md) |

## Screenshots

All examples use synthetic data. Select an image to open it at full size.

### Desktop

| Training calendar | Performance |
| --- | --- |
| [![Weekly calendar with running, cycling, rowing, and a coaching update](docs/screenshots/calendar-en.png)](docs/screenshots/calendar-en.png) | [![Performance view with range shortcuts, current fitness, and a three-year VO₂ max chart](docs/screenshots/performance-en.png)](docs/screenshots/performance-en.png) |
| See the training plan beside completed sessions. | Review current fitness and its development over months or years. |

| Activity details | Health and recovery |
| --- | --- |
| [![Cycling activity with speed, heart rate, power, and cadence over the recording](docs/screenshots/cycling-activity-en.png)](docs/screenshots/cycling-activity-en.png) | [![30-day health overview with current recovery, body composition, and period averages](docs/screenshots/health-en.png)](docs/screenshots/health-en.png) |
| Inspect sport-specific measurements and recording coverage. | Open a measurement to review its history and recorded days. |

[View a structured workout with its planned profile, step targets and estimated distance](docs/screenshots/workout-en.png).

[View an outdoor cycling activity with a GPS route preview](docs/screenshots/activity-route-desktop-en.png).

### Small screens

On phones, the bottom navigation provides quick access to the Dashboard, Calendar, Activities, and Health. Open **More** for the other pages and the language. Dashboard shows the current week and twelve weeks of training trends. Select any recently recorded sport to see its trends and filter by activity type. Running, cycling and rowing also show sport-specific fitness when available. On **Training**, **Performance** and **Health**, use a period shortcut or open **More** for longer periods, the calendar and custom dates. Slide a finger across a chart to read individual values; linked charts show the selected date once. The button at the top right switches between light and dark mode.

The back button in the header returns to the previous Training Hub page with its filters, dates, and pagination. The browser also restores the scroll position where supported.

[View a run and its GPS route on a phone](docs/screenshots/activity-route-mobile-en.png). [View a cycling workout profile with a tapped block on a phone](docs/screenshots/workout-mobile-en.png). Both route screenshots use synthetic tracks and show the fallback when map tiles are unavailable.

| Dashboard | Calendar |
| --- | --- |
| [![Mobile dashboard with actual results and planned targets in Today, recovery and weekly training progress](docs/screenshots/dashboard-mobile-en.png)](docs/screenshots/dashboard-mobile-en.png) | [![Mobile calendar with a tappable strip of weekdays, activity summaries, and completion marks](docs/screenshots/calendar-mobile-en.png)](docs/screenshots/calendar-mobile-en.png) |

| Performance | Health in light mode |
| --- | --- |
| [![Segmented mobile period control, sport filters, and the current VO₂ max dial with threshold readings](docs/screenshots/performance-mobile-en.png)](docs/screenshots/performance-mobile-en.png) | [![Mobile body composition charts with a shared reading for weight, body fat, and muscle mass](docs/screenshots/health-mobile-en.png)](docs/screenshots/health-mobile-en.png) |

## Limitations and license

This independent project is designed for private, single-user use. Data availability depends on your device, Garmin synchronization, and the endpoints Garmin provides. Features using the unofficial Garmin Connect session may change when Garmin changes its web service. MCP clients differ in supported transports, authentication, and tool permissions. Data returned to an external client is handled under that provider's policies.

Garmin Training Hub is unaffiliated with Garmin and AI providers. Recovery and performance displays are training information. The repository currently has no declared software license.
