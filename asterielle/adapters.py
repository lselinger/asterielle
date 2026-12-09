# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Internal read-only simulator adapter. No transport or physical operations exist.

Profiles are immutable; SimulationState belongs to one explicit device/request.
No server-global selected device or mutable browser session is used.
"""

from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType

from .simulator import snapshot

DEFAULT_DEVICE_ID = "sim:2e76ca38-7688-5efb-9a10-80db38f32001"
SECOND_DEVICE_ID = "sim:2e76ca38-7688-5efb-9a10-80db38f32002"
MODEL_IDS = {
    's30-pro': DEFAULT_DEVICE_ID, 's50': SECOND_DEVICE_ID,
    's30': 'sim:2e76ca38-7688-5efb-9a10-80db38f32003',
    's30-plus': 'sim:2e76ca38-7688-5efb-9a10-80db38f32004',
    's50-pro': 'sim:2e76ca38-7688-5efb-9a10-80db38f32005',
}


@dataclass(frozen=True)
class SimulationState:
    device_id: str
    scenario: str = "idle"
    tick: int = 0


@dataclass(frozen=True)
class DeviceProfile:
    device_id: str
    name: str
    model: str
    wide_support: str
    temperature_support: str = "verified"
    storage_support: str = "verified"


def capability(support="verified", availability="available", reason=None):
    if support != "verified":
        availability = "unavailable"
        reason = reason or ("Not described by this simulation profile." if support == "unknown"
                            else "Not supported by this simulation profile.")
    return {"support": support, "availability": availability, "reason": reason}


@dataclass(frozen=True)
class DeviceObservation:
    """A request-owned observation with independent legacy and rich projections."""

    profile: DeviceProfile
    payload: dict

    def to_v1(self):
        return deepcopy(self.payload)

    def to_v2(self):
        result = self.to_v1()
        result["schema_version"] = 2
        result["device"]["device_id"] = self.profile.device_id
        availability = ("disconnected" if result["connection"] == "disconnected" else
                        "stale" if result["telemetry"]["freshness"] == "stale" else "available")
        result["capabilities"] = {
            key: capability("verified" if value else "unsupported", availability)
            for key, value in result["capabilities"].items()
        }
        for key in ("temperature", "storage"):
            result["capabilities"][key] = capability(getattr(self.profile, f"{key}_support"), availability)
        result["capabilities"]["preview"] = capability(
            "verified" if result["preview"]["available"] else "unsupported",
            "disconnected" if result["connection"] == "disconnected" else
            "stale" if result["preview"]["freshness"] == "stale" else "available",
            result["preview"]["reason"],
        )
        result["cameras"] = cameras(self.profile)
        result["cameras"][0]["capabilities"]["preview"] = deepcopy(result["capabilities"]["preview"])
        result["preview"]["camera_id"] = result["cameras"][0]["camera_id"]
        return result


def cameras(profile):
    return [
        {"camera_id": f"{profile.device_id}/tele", "name": "Demo telephoto",
         "capabilities": {"preview": capability()}},
        {"camera_id": f"{profile.device_id}/wide", "name": "Wide camera",
         "capabilities": {"preview": capability(profile.wide_support)}},
    ]


@dataclass(frozen=True)
class SimulatorAdapter:
    profile: DeviceProfile

    def describe(self):
        return {"device_id": self.profile.device_id, "name": self.profile.name,
                "model": self.profile.model, "source": "simulated", "cameras": cameras(self.profile)}

    def observe(self, state):
        if state.device_id != self.profile.device_id:
            raise ValueError("Simulation state belongs to a different device")
        result = snapshot(state.scenario, state.tick)
        result["device"].update(name=self.profile.name, model=self.profile.model)
        if self.profile.device_id == SECOND_DEVICE_ID:
            t, session = result["telemetry"], result["session"]
            t.update(battery_percent=12 if state.scenario == "low-battery" else 67,
                     temperature_c=None, storage_free_gb=None, ra_hours=5.588, dec_degrees=-5.391)
            result["capabilities"].update(temperature=False, storage=False)
            if session["target"] is not None:
                elapsed = 240 + (0 if state.scenario == "stale" else state.tick)
                session.update(target="M42 · Orion Nebula", elapsed_seconds=elapsed,
                               planned_seconds=1800, exposure_seconds=5, frames=elapsed // 5)
            result["preview"]["camera"] = "Demo S50 telephoto"
            result["events"][0]["message"] += " Garden Observatory profile."
        return DeviceObservation(self.profile, result)


def create_registry():
    profiles = (
        DeviceProfile(DEFAULT_DEVICE_ID, "Demo Observatory", "S30 Pro · simulated", "unknown"),
        DeviceProfile(SECOND_DEVICE_ID, "Garden Observatory", "S50 · simulated", "unsupported",
                      temperature_support="unknown", storage_support="unsupported"),
    )
    from .telescope_models import MODELS

    additional = tuple(DeviceProfile(MODEL_IDS[key], MODELS[key]['name'],
                                     MODELS[key]['name'].removeprefix('Seestar ')+' · simulated', 'unknown')
                       for key in ('s30','s30-plus','s50-pro'))
    return MappingProxyType({profile.device_id: SimulatorAdapter(profile) for profile in (*profiles, *additional)})


DEVICES = create_registry()


def device_snapshot(device_id, scenario="idle", tick=0):
    # Strict allowlist lookup, never interpret an ID as an endpoint or fallback device.
    return DEVICES[device_id].observe(SimulationState(device_id, scenario, tick)).to_v2()


def legacy_snapshot(scenario="idle", tick=0):
    return DEVICES[DEFAULT_DEVICE_ID].observe(
        SimulationState(DEFAULT_DEVICE_ID, scenario, tick)
    ).to_v1()
