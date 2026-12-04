# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure, clock-independent fixtures. No network or telescope implementation."""

from datetime import datetime, timedelta, timezone

SCENARIOS = {
    "idle": "Idle",
    "imaging": "Imaging",
    "stale": "Stale telemetry",
    "disconnected": "Disconnected",
    "low-battery": "Low battery",
    "unsupported-camera": "Unsupported camera",
}
EPOCH = datetime(2026, 11, 6, 22, 30, tzinfo=timezone.utc)


def timestamp(seconds):
    return (EPOCH + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def snapshot(scenario="idle", tick=0):
    """Same scenario/tick always yields the same payload; tick is virtual seconds."""
    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")
    if type(tick) is not int or not 0 <= tick <= 86400:
        raise ValueError("tick must be an integer between 0 and 86400")
    disconnected = scenario == "disconnected"
    stale = scenario == "stale" or disconnected
    imaging = scenario in ("imaging", "low-battery", "stale")
    camera = scenario != "unsupported-camera"
    sampled = 0 if stale else tick
    # An intentionally older frame demonstrates independent preview freshness.
    frame = 0 if stale or not imaging else tick // 10 * 10
    telemetry_age = tick + 120 if stale else 0
    preview_age = tick + 150 if stale or not imaging else tick - frame
    elapsed = 720 + sampled if imaging else 0
    return {
        "schema_version": 1,
        "source": "simulated",
        "scenario": scenario,
        "tick": tick,
        "clock": timestamp(tick),
        "device": {"name": "Demo Observatory", "model": "S30 Pro · simulated", "backend": "OpenSeestar fixture engine"},
        "connection": "disconnected" if disconnected else "connected",
        "telemetry": {
            "freshness": "stale" if stale else "fresh",
            "sampled_at": timestamp(-120 if stale else sampled),
            "age_seconds": telemetry_age,
            "battery_percent": 12 if scenario == "low-battery" else 84,
            "temperature_c": 18.4,
            "storage_free_gb": 42.8,
            "tracking": imaging,
            "ra_hours": 0.712,
            "dec_degrees": 41.269,
            "coordinate_frame": "ICRS / J2000",
        },
        "capabilities": {"preview": camera, "battery": True, "temperature": True, "storage": True, "pointing": True, "tracking": True, "physical_control": False},
        "preview": {
            "available": camera,
            "reason": None if camera else "This fixture does not support a camera preview.",
            "kind": "Synthetic stacked preview",
            "camera": "Demo telephoto",
            "width": 1200,
            "height": 800,
            "captured_at": timestamp(-150 if stale or not imaging else frame) if camera else None,
            "age_seconds": preview_age if camera else None,
            "freshness": ("stale" if stale or not imaging else "fresh") if camera else "unavailable",
            "url": "/synthetic.svg" if camera else None,
        },
        "session": {
            "phase": "unknown" if disconnected else "imaging" if imaging else "idle",
            "target": "M31 · Andromeda Galaxy" if imaging else None,
            "elapsed_seconds": elapsed,
            "planned_seconds": 3600,
            "exposure_seconds": 10 if imaging else None,
            "frames": elapsed // 10 if imaging else 0,
        },
        "events": [
            {"at": timestamp(0), "message": f"Loaded {SCENARIOS[scenario].lower()} fixture."},
            {"at": timestamp(-10), "message": "Simulation isolated. No telescope connection."},
        ],
    }
