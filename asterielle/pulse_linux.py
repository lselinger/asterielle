# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Low-overhead Linux measurements. Counters are differenced over actual sample time."""

from pathlib import Path
import os
from time import monotonic

MIB = 1024**2


def read(path):
    try:
        with path.open() as stream:
            return stream.read(256_000)
    except (OSError, UnicodeError):
        return ''


def numbers(path):
    try:
        return [int(field) for field in read(path).split()]
    except ValueError:
        return []


def rate(before, after, elapsed):
    return (after-before)/elapsed if before is not None and after >= before and elapsed > 0 else None


def percentage(before, after):
    if before is None or any(b > a for b, a in zip(before, after)):
        return None
    total = sum(after)-sum(before)
    idle = after[3]+after[4]-before[3]-before[4]
    return round((total-idle)*100/total, 1) if total > 0 else None


class LinuxSampler:
    def __init__(self, directory, *, proc=Path('/proc'), sys=Path('/sys'), clock=monotonic):
        self.directory = directory
        self.proc, self.sys, self.clock = proc, sys, clock
        self.page_size = os.sysconf('SC_PAGE_SIZE')
        self.tick_rate = os.sysconf('SC_CLK_TCK')
        self.previous = {}
        self.slow = {}
        self.child_pids = set()
        self.slow_at = None

    def process(self, path):
        fields = read(path/'stat').rpartition(') ')[2].split()
        try:
            return int(fields[19]), int(fields[11])+int(fields[12]), max(0, int(fields[21]))*self.page_size
        except (ValueError, IndexError):
            return None

    def temperature(self):
        def sensor(path, source, critical=None):
            values = numbers(path)
            if not values or not -30000 <= values[0] <= 150000:
                return {}
            result = {'temperature_c':values[0]/1000, 'temperature_source':source}
            if critical is not None and 0 < critical <= 150000:
                result['temperature_critical_c'] = critical/1000
            return result

        # Prefer identified CPU package sensors to generic motherboard zones.
        for hwmon in sorted(self.sys.glob('class/hwmon/hwmon*'))[:32]:
            driver = read(hwmon/'name').strip()
            preferred = {'coretemp':('Package id ',), 'k10temp':('Tdie','Tctl')}
            if driver not in preferred:
                continue
            labels = sorted(hwmon.glob('temp*_label'))[:32]
            for prefix in preferred[driver]:
                for label_file in labels:
                    label = read(label_file).strip()
                    if not label.startswith(prefix):
                        continue
                    key = label_file.name.removesuffix('_label')
                    critical, *_ = numbers(hwmon/(key+'_crit')) or [None]
                    if result := sensor(hwmon/(key+'_input'), driver+' · '+label, critical):
                        return result
        for zone in sorted(self.sys.glob('class/thermal/thermal_zone*'))[:32]:
            label = read(zone/'type').strip().lower()
            if not label or not any(key in label for key in ('cpu','soc','pkg')):
                continue
            trip_points = [value for trip in sorted(zone.glob('trip_point_*_type'))[:32]
                           if read(trip).strip() == 'critical'
                           for value in numbers(zone/trip.name.replace('_type','_temp'))[:1]]
            if result := sensor(zone/'temp', label, min(trip_points, default=None)):
                return result
        return {}

    def slow_sample(self):
        result = {}
        try:
            disk = os.statvfs(self.directory)
            result['filesystem'] = {'total_bytes': disk.f_blocks*disk.f_frsize,
                                    'available_bytes': disk.f_bavail*disk.f_frsize}
        except OSError:
            pass
        result.update(self.temperature())
        cores = {}
        for counter in sorted(self.sys.glob(
                'devices/system/cpu/cpu*/thermal_throttle/core_throttle_count'))[:256]:
            cpu = counter.parent.parent
            siblings = (read(cpu/'topology/core_cpus_list') or
                        read(cpu/'topology/thread_siblings_list')).strip()
            count = numbers(counter)
            if siblings and count and count[0] >= 0:
                # The kernel may increment both SMT siblings for one core event.
                cores[siblings] = max(cores.get(siblings, 0), count[0])
        if cores:
            result['core_throttle_events'] = sum(cores.values())
        self.block_names = {path.name for path in self.sys.glob('block/*')
                            if not path.name.startswith(('loop', 'ram', 'zram', 'dm-', 'md'))}
        tasks = sorted((self.proc/'self/task').glob('*/children'))[:128]
        self.child_pids = set(pid for path in tasks for pid in numbers(path))
        return result

    def sample(self):
        now = self.clock()
        prev = self.previous
        interval = now-prev.get('at', now)
        if interval > 5:
            prev = {}
        if self.slow_at is None or now-self.slow_at >= 10:
            self.slow = self.slow_sample()
            self.slow_at = now
        host = dict(self.slow)
        app = {}
        current = {'at': now}
        cpus = {}
        for line in read(self.proc/'stat').splitlines():
            name, _, row = line.partition(' ')
            if name != 'cpu' and not (name.startswith('cpu') and name[3:].isdigit()):
                if cpus:
                    break
                continue
            try:
                ticks = [int(value) for value in row.split()[:8]]
                if len(ticks) == 8:
                    cpus[name] = ticks
            except ValueError:
                continue
            if len(cpus) >= 257:
                break
        if 'cpu' in cpus:
            value = percentage(prev.get('cpu', {}).get('cpu'), cpus['cpu'])
            if value is not None:
                host['cpu_percent'] = value
            cores = [(name[3:], percentage(prev.get('cpu', {}).get(name), ticks))
                     for name, ticks in cpus.items() if name != 'cpu']
            if any(value is not None for _, value in cores):
                host['cores'] = [[core, value] for core, value in cores if value is not None]
        current['cpu'] = cpus
        mem = {}
        for row in read(self.proc/'meminfo').splitlines():
            key, _, item = row.partition(':')
            if key in ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree'):
                try:
                    mem[key] = int(item.split()[0])*1024
                except (ValueError, IndexError):
                    pass
        if all(k in mem for k in ('MemTotal', 'MemAvailable')) and mem['MemTotal'] > 0:
            host.update(memory_bytes=mem['MemTotal'], available_bytes=mem['MemAvailable'],
                        used_bytes=max(0, mem['MemTotal']-mem['MemAvailable']))
        if 'SwapTotal' in mem and 'SwapFree' in mem:
            host.update(swap_bytes=mem['SwapTotal'], swap_used_bytes=mem['SwapTotal']-mem['SwapFree'])
        swap = {}
        for row in read(self.proc/'vmstat').splitlines():
            key, _, value = row.partition(' ')
            if key in ('pswpin', 'pswpout') and value.isdigit():
                swap[key] = int(value)*self.page_size
                amount = rate(prev.get('swap', {}).get(key), swap[key], interval)
                if amount is not None:
                    host[{'pswpin':'swap_in_bps','pswpout':'swap_out_bps'}[key]] = round(amount)
        current['swap'] = swap
        for name, filename, count in [('load', 'loadavg', 3), ('uptime_seconds', 'uptime', 1)]:
            try:
                values = [float(item) for item in read(self.proc/filename).split()[:count]]
                if len(values) == count:
                    host[name] = values if count == 3 else values[0]
            except ValueError:
                pass

        disk = {}
        for row in read(self.proc/'diskstats').splitlines():
            parts = row.split()
            if len(parts) >= 14 and parts[2] in self.block_names:
                disk[parts[2]] = tuple(int(parts[i]) for i in (5, 9, 12))
        old_disk = prev.get('disk', {})
        active_disk = [tuple(rate(old, new, interval) for old, new in zip(old_disk[name], values))
                       for name, values in disk.items() if name in old_disk]
        active_disk = [row for row in active_disk if None not in row]
        if active_disk:
            host.update(disk_read_bps=round(sum(row[0] for row in active_disk)*512),
                        disk_write_bps=round(sum(row[1] for row in active_disk)*512),
                        disk_busy_percent=round(min(100, max(row[2] for row in active_disk)/10), 1))
        current['disk'] = disk
        interfaces = []
        net = {}
        for row in read(self.proc/'net/dev').splitlines()[2:34]:
            name, _, columns = row.strip().partition(':')
            if name == 'lo' or not name or not all(c.isascii() and (c.isalnum() or c in '-_.') for c in name):
                continue
            fields = columns.split()
            if len(fields) < 16:
                continue
            net[name] = int(fields[0]), int(fields[8])
            info = {'name':name}
            state = read(self.sys/'class/net'/name/'operstate').strip()
            if state in ('up', 'down', 'dormant', 'unknown', 'lowerlayerdown', 'notpresent', 'testing'):
                info['state'] = state
            if prior := prev.get('net', {}).get(name):
                for label, before, after in zip(('rx_bps', 'tx_bps'), prior, net[name]):
                    value = rate(before, after, interval)
                    if value is not None:
                        info[label] = round(value)
            interfaces.append(info)
        if interfaces:
            host['interfaces'] = interfaces
            for key in ('rx_bps', 'tx_bps'):
                if any(key in info for info in interfaces):
                    host[key] = sum(info.get(key, 0) for info in interfaces)
        current['net'] = net

        processes = {}
        for pid in ['self', *sorted(self.child_pids)[:16]]:
            path = self.proc/str(pid)
            result = self.process(path)
            if result is None:
                continue
            started, ticks, rss = result
            processes[pid] = (started, ticks)
            old_start, old_ticks = prev.get('processes', {}).get(pid, (None, None))
            cpu = rate(old_ticks, ticks, interval) if started == old_start else None
            section = app if pid == 'self' else app.setdefault('children', {})
            if pid != 'self':
                group = 'decoder' if read(path/'comm').strip() == 'ffmpeg' else 'other'
                section = section.setdefault(group, {'count':0, 'rss_bytes':0})
                section['count'] += 1
            section['rss_bytes'] = section.get('rss_bytes', 0)+rss
            if cpu is not None:
                section['cpu_percent'] = round(section.get('cpu_percent', 0)+100*cpu/self.tick_rate, 1)
        current['processes'] = processes
        self.previous = current
        return host, app
