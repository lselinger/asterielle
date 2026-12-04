# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ephemeral transport contact metadata. No scans, DNS lookups or Wi-Fi inference."""
from datetime import datetime,timezone
from threading import Lock
import time

class Contacts:
    def __init__(self):self.lock=Lock();self.items={}
    def record(self,endpoint,started,received,fixture):
        now=datetime.now(timezone.utc).isoformat()
        with self.lock:
            key=(endpoint.host,endpoint.port)
            if key not in self.items and len(self.items)>=64:self.items.pop(next(iter(self.items)))
            item=self.items.setdefault(key,{})
            item.update(last_attempt_at=now,latency_ms=round((time.monotonic()-started)*1000,2),
                        last_transport_outcome='response_received' if received else 'request_failed',
                        source='synthetic_fixture' if fixture else 'native_alpaca_transport')
            item['last_contact_at' if received else 'last_failed_at']=now
    def forget(self,record):
        if record.get('source')!='alpaca':return
        with self.lock:self.items.pop((record['ip'],record['port']),None)
    def view(self,record,current=None):
        with self.lock:item=dict(self.items.get((record['ip'],record['port']),{}))
        stamp=item.get('last_contact_at')
        age=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds()) if stamp else None
        return dict(host=record['ip'],port=record['port'],transport='Native Alpaca / HTTP',hostname=None,
                    endpoint_source='verified_management_profile',discovery_method=(current or {}).get('discovery_method','not_recorded'),
                    last_contact_at=stamp,last_failed_at=item.get('last_failed_at'),last_attempt_at=item.get('last_attempt_at'),
                    latency_ms=item.get('latency_ms'),age_seconds=round(age,1) if age is not None else None,
                    freshness='fresh' if age is not None and age<30 else 'stale' if age is not None else 'not_checked_this_run',
                    source=item.get('source','not_observed'),last_transport_outcome=item.get('last_transport_outcome'),
                    wifi_mode=None,ssid=None,signal_strength=None,device_network_addresses=None,
                    wifi_availability='not_exposed_by_supported_alpaca_interfaces')
