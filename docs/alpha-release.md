# Asterielle v0.1.0-alpha.1.1

This maintenance release makes everyday connections and observations more resilient. Start with the [illustrated Quick Start](quick-start.md).

## What changed

- Asterielle sends one Alpaca device request at a time. Stop and Abort take priority over queued requests, and an uncertain movement command is checked against current evidence before any corrective action.
- Observe, Workbench and Pocket share current equipment and ownership state. Disconnect the controlling observatory before connecting from another one. Recovery compares live readings with the owned session and keeps controls guarded if it cannot verify the equipment state.
- Remote Control includes Open and Close Arm, a speed-limited joystick, position readback and Stop on the supported Alt/Az setup. Steering and arm movements are restricted to their qualified operating conditions.
- Session status distinguishes exposure, preservation and recovery. Asterielle retains completed exposures when a connection is interrupted and keeps unverified or incomplete results visible.

## Equipment and qualification

| Capability | Scope |
| --- | --- |
| Standard local operation | Seestar S30 Pro, firmware 9.75 (2975), onboard driver 1.3.1-1, in upright Alt/Az. Linux x86-64 and Raspberry Pi ARM64. Uses the onboard Alpaca service. Factory activation and enabling Alpaca may require the Seestar app once. |
| Indoor hardware evidence | Connection and handover, arm deployment and stow, bounded manual motion and release, camera acquisition and Abort, manual focus and filter selection. Prior indoor tests also exercised encoder-based GoTo and firmware tracking initiation. |
| Outdoor observing | Optical GoTo accuracy, stellar centring, stellar autofocus and astronomical tracking accuracy still need real-sky qualification. Preserve prepared EQ alignment. Guided polar alignment and independent EQ imaging remain outside the qualified workflow. |
| Stop and recovery limits | Standard Alpaca steering uses a 1°/s azimuth and 2°/s altitude ceiling. GoTo, tracking and arm operations have separate safeguards. When the telescope's shared mount service or motor controller is unavailable, software Stop may be unavailable. Attend movement and verify closure. |

An earlier indoor endurance run on a physical Raspberry Pi used `540f32096a40` for the 9-hour 3-minute stationary campaign and `b916e7856d5b` for about 40 minutes of separate encoder-tracked acquisition. It preserved 780 stationary and 60 tracked exposures. This evidence covers those tested builds and conditions. The maintenance candidate received separate regression and targeted hardware checks.


Asterielle is independent of ZWO. Report device, firmware, operating mode and observable behavior when filing a support issue. Keep credentials and private observatory settings out of reports.
