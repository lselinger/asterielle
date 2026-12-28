# Observing time-zone data

The application carries IANA time-zone data release **2026f**. The compiled TZif files were sourced from Ubuntu tzdata **2026f-0ubuntu0.26.04.1**. The IANA data is in the public domain. These files describe civil time, including historical and scheduled changes. [IANA releases](https://www.iana.org/time-zones/releases) · [IANA source and licensing](https://www.iana.org/time-zones)

The packaged Python application reads `data/observing-tzdata.zip`. `web/observing-time-data.js` projects those same rules for browser display from 1800 through 2200. It uses browser locale formatting with an explicit UTC calendar after the projection supplies the offset. Beyond that span, display times fall back to labeled UTC. Saved visits retain their stored UTC endpoints and site.

Regenerate both artifacts together using `python3 scripts/build_observing_timezones.py /path/to/verified/compiled/zoneinfo`. Verify the release in `tzdata.zi`, keep the data attribution current and rerun the observing-window and time-zone parity tests. Ordinary installation uses the pinned data independently of the host or browser time-zone database.
