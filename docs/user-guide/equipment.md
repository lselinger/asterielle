# Equipment and connection state

[Knowledge Base](../index.md) · [Alpha.7 release notes](../reference/alpha-7-release.md)

## Supported equipment

Asterielle's supervised telescope path uses the owner-enabled onboard Seestar Alpaca service on an S30 Pro in upright Alt/Az. Enable the service in the manufacturer's app, close other controllers, check the site and mount mode, and remain with the instrument. [Connect and observe](../independent-observing.md) · [First Light field playbook](../field-guides/first-light.md).

The project's reported baseline for the next physical qualification is Seestar application **3.6.0-Beta1**, S30 Pro firmware **10.26**, and native Telephoto and Wide Angle hot-pixel correction completed on December 28, 2026. The telescope, both cameras, both focusers and filter wheel reported driver **1.3.4**. The switch reported **0.4**. After a Telephoto connection timeout, some instrument reads stalled while management still answered. Camera operation on this baseline remains unverified. Earlier field results retain their original version attribution.

## Inspect what the equipment reports

In Workbench, open **Equipment**. **Technical equipment details → Inspect equipment** reads the available properties; individual values show their source and observation time when available. **Unsupported**, **Not exposed**, **Stale** and **Connection uncertain** describe different results. A capability can legitimately be false or unavailable. An earlier timestamped value is a historical observation and does not establish the current connection or grant command authority.

Read-only checks can report an already-connected interface without taking control. Asterielle's equipment actions use its own current connection authority; a connection opened independently is not treated as Asterielle's to release. If a readback reports disconnection or authority is uncertain, inspect the equipment and follow the available recovery guidance before further commands. A lost reply is not proof that a command was never executed.

## Point, acquire and put away

Review the actual observing site, clearance and current equipment status. An optical solution must still apply to the current pose before a corrective movement. A mount arrival report alone does not establish that the desired field is centred. For broader identification, prepare the optional [offline pointing indexes](../offline-pointing.md) in advance.

When an exposure or download is uncertain, inspect the camera state and saved result rather than automatically repeating the operation. A completed verified image can be preserved even when control authority later changes. For interrupted sessions, [recover eligible retained exposures](workbench.md#recover-retained-exposures) without capturing again.

Use **Stow & disconnect** only while attending the equipment and with its path clear. Wait for reported completion and personally verify closure before moving or powering down the telescope. If readings or ownership remain uncertain, leave the equipment safe and use [recovery guidance](../troubleshooting/recovery.md).

## Qualification boundaries

Prior supervised First Light demonstrated optically centred fields, tracked Iris exposures, physical stow and interface release on its recorded experimental baseline. Repeatable setup and observing, stellar autofocus, real-device slow-transfer recovery, optical dither and settling, and Wide Angle focus still need physical qualification. Independent EQ observing and unattended operation are not qualified. Some driver readbacks, including measured exposure timing on a previously tested driver, may be unavailable. Requested duration is not measured shutter duration.
