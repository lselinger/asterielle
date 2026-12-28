# Alpha.7

**Experimental corrective prerelease for supervised evaluation on Linux x86-64 and ARM64.** This update addresses equipment connection and camera recovery. Planning, Holodeck and Recorded Sky remain available without a telescope.

## What changed

- In Alpha.6 a connection could appear uncertain before the request ever reached the telescope. Observe and Equipment now send the guarded connection request through the normal network path. A lost reply still calls for verification.
- A telescope can report **Connected** while tracking or camera readings have stopped arriving. Check **Equipment** for interrupted readings. A fresh check can restore control when the same connections remain valid.
- A failed image download can leave a completed exposure on the camera. During supervised recovery Asterielle checks the recorded connection and attempts to save a readable image before releasing it. If the image cannot be saved, check storage and communication before trying again. An uncertain image is kept without assumed exposure time or observing credit.
- Existing accepted exposures remain eligible for **Refine retained exposures** in **Sessions & Images**. Review the recovered result before scheduling further captures.

## Known equipment limitation

On one S30 Pro with firmware 10.26 and camera driver 1.3.4, a Telephoto connection attempt timed out. Instrument readings then stopped responding even though management and connection flags remained available. The cause is under investigation. Successful camera connection and transfer on this configuration remain unverified. Avoid repeated connection attempts, service resets and power cycling while instrument state or image custody is uncertain.

Use the [equipment guide](../user-guide/equipment.md) and [recovery guidance](../troubleshooting/recovery.md). Stay with the telescope in upright Alt/Az and verify clearance and actual motion. Earlier supervised First Light used a different build and setup. Repeatable field setup, stellar autofocus, dither and settling, physical transfer recovery, matched photographs and supervised programme continuation still need field evidence. Independent EQ and unattended observing remain unqualified.

See the [Alpha.6 notes](alpha-6-release.md) for the planning and photographic changes carried forward.
