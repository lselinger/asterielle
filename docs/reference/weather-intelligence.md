# Weather outlook

Weather outlook estimates where atmospheric conditions may leave useful photographic time. It combines with Mission Control's calculated darkness, target altitude and Clear Horizon clearance. Keep the telescope's own safety checks and the actual conditions at the site in view.

## Review an observing night

1. In **Settings → Observing sites**, save the place where you plan to observe and select it as the default. In **Mission Control → Site & skyline**, use that configured site or an exact copy of it. A site edited only in the browser can still be used for geometry. To fetch its forecast, save it in Settings first.
2. In **Mission Control → Observing window**, set the date, local start and end. Choose **Weather outlook**. Select **Read cached forecast** to reuse a forecast already on this observatory. If one is unavailable or old, confirm **Share this approximate site with Open-Meteo for this request**, then choose **Fetch site forecast**.
3. Review the current model conditions, receipt time and forecast intervals. Expand **Forecast hours and reasons** for cloud layers, precipitation, wind, model visibility where supplied, and dew-point margin. The time labels include the local UTC offset. You can inspect the same forecast for later nights by changing the observing window.
4. Expand **Weather preferences** to adjust the cloud, precipitation probability, gust and dew-margin limits. The defaults are photographic planning preferences. **Use only favourable forecast hours for allocation** applies them to the current planner window. Close Weather outlook and choose **SMART Optimize**. Review the proposed allocations and remaining objectives before choosing **Apply Optimization** and **Save schedule**.
5. If the forecast changed or expired, reopen **Weather outlook**, read or fetch the latest forecast, and run SMART again. To continue when offline or when forecasts are missing, turn off the forecast constraint explicitly. The plan can then use geometry alone. Existing target requests, compositions and project integration balances stay associated with their original records.

A favourable site forecast can overlap different time ranges for different targets and mosaic panels. Review the overlap to see which visit has an opportunity now and which may fit another night. Allocation is proposed wall time. Accepted photographic integration comes from eligible acquisition evidence.

**Mission Control → Site & skyline → Open Sky Dome** shows a separate site-wide forecast caption at the selected time. The plotted obstruction regions remain angular survey measurements. **Pocket → Site weather** displays a compact cached model summary when the observatory has one for its configured real site. Pocket makes no external forecast request.

## What the forecast means

- Current conditions are Open-Meteo model estimates valid at their displayed time. Current precipitation is modelled. Compare against actual conditions at the telescope before observing.
- Hourly cloud, gust and dew risk use the more restrictive of the two bounding samples. Hourly precipitation and probability apply to the preceding hour, so the closing sample belongs to the interval just shown. Any forecast precipitation amount greater than zero makes that interval unfavourable. An air temperature near the dew point is a simple condensation indicator. Equipment surface temperature also depends on radiative cooling and local conditions.
- **Unavailable** means there is insufficient information. **Conflicting** means duplicate provider readings for the hour disagree. **Stale** means the snapshot expired or the provider has become unavailable. With the forecast constraint on, SMART uses only favourable hours. Geometry and survey calculations remain available on their own.
- Receipt time is when Asterielle obtained the data. The selected multi-model forecast does not provide a single issue time. Surface visibility is a model field. Astronomical seeing and transparency require separate observations.
- Cloud and weather apply across the sampled site. They supply no directional map, physical motion clearance, safety authorization or guarantee of successful frames. The proposal stays local to the planning workspace. Check current conditions again before acquisition.

[Open-Meteo forecast documentation](https://open-meteo.com/en/docs) · [Open-Meteo terms](https://open-meteo.com/en/terms)

## Site privacy and availability

Forecast access is optional. Asterielle sends latitude and longitude rounded to two decimal places after consent. The request uses UTC and excludes your site name, account identity, exact coordinates and settings. Open-Meteo's free hosted access is for personal or other non-commercial use. The data uses CC BY 4.0. The service has rate limits and an availability policy.

Asterielle keeps up to 32 site entries in memory. It reuses successful responses for 20 minutes, is conservative after provider failure, and expires scheduling use after one hour. A restart clears the cache. Weather preferences saved for the configured site also supply Pulse thresholds. The allocation toggle applies to the active planning window. Holodeck's separate modelled display remains available for rehearsal. Ordinary local observing, projects and planning are usable offline.

## Integration contract

The authenticated same-origin `/api/environment/v1` API accepts `plan_forecast` with consent or the read-only `outlook` and `verify` actions. Each uses the configured site identity and exact local site binding plus weather preferences. The response supplies UTC model validity and receipt times, an opaque revision, expiry, source, modelled current conditions, and time-scoped suitability slots. Missing evidence outside those slots stays unavailable. The `verify` action checks the current server cache and reports a conflict when the supplied revision has changed or expired. It performs no external request.

WISH and Night Choreographer can intersect favourable UTC slots with target-specific Clear Horizon and darkness intervals and consider linked project objectives using the existing goal ledger. The forecast interface supplies no acquisition authorization. Observed sky, local precipitation and independently observed cloud interference can become additional evidence sources with their own site, time, method and validity. Asterielle's recorded registration and attenuation metrics are candidates for that later work. They currently support photographic diagnosis, rather than a qualified live sky-weather classifier.

## Pulse weather outlook

Pulse shows a compact categorical outlook for the configured real observatory site using the most recent cached Weather Intelligence forecast. The gauge uses the saved Weather outlook preferences for that site. When no preferences have been saved, it uses the default limits. It does not fetch a forecast or send the site to a provider. Use **Weather details** to review the underlying hourly evidence, change planning limits or request a forecast with site-sharing consent.

The look-ahead slider selects an hour ahead of the current time. Each position uses the existing hourly suitability interval without interpolating between forecasts. **Now** returns to the current time. Unavailable, stale or conflicting forecasts remain labelled and do not receive a favourable needle position. Forecast suitability does not establish physical conditions or authorize acquisition. Holodeck does not display a real-site forecast as simulated weather.

![Pulse forecast gauge in a phone-width browser](../images/showcase/alpha4-pulse.png)

*Pulse with a synthetic weather fixture. The gauge is an outlook, not a physical safety check.*
