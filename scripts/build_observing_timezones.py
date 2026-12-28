#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package versioned TZif rules and their browser projection from one IANA tree."""
import argparse
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import struct
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from zoneinfo import ZoneInfo


UTC = timezone.utc
FIRST = int(datetime(1800, 1, 1, tzinfo=UTC).timestamp())
LAST = int(datetime(2201, 1, 1, tzinfo=UTC).timestamp())


def tzif_transitions(blob):
    # RFC 9636 section 3. Version 2+ includes a second, 64-bit block.
    counts = struct.unpack_from('>6I', blob, 20)
    if blob[4:5] == b'\0':
        return struct.unpack_from(f'>{counts[3]}i', blob, 44)
    ut, std, leaps, times, types, text = counts
    second = 44 + 5 * times + 6 * types + text + 8 * leaps + std + ut
    count = struct.unpack_from('>I', blob, second + 32)[0]
    return struct.unpack_from(f'>{count}q', blob, second + 44)


def projected(blob):
    zone = ZoneInfo.from_file(BytesIO(blob))
    offset = lambda epoch: int(datetime.fromtimestamp(epoch, UTC).astimezone(zone).utcoffset().total_seconds())
    explicit = [epoch for epoch in tzif_transitions(blob) if FIRST < epoch < LAST]
    history = [offset(FIRST)]
    for epoch in explicit:
        value = offset(epoch)
        if value != history[-1]:
            history += [epoch, value]
    # Python reads the recurring rule in the TZif footer. Derive the future
    # transitions from that same ZoneInfo, then locate each change to the second.
    _, footer, _ = blob.rsplit(b'\n', 2)
    if b',' not in footer:
        return history
    previous = max(FIRST, explicit[-1] if explicit else FIRST)
    value = offset(previous)
    for epoch in range(previous + 86400, LAST + 86400, 86400):
        next_value = offset(epoch)
        if next_value != value:
            low, high = epoch - 86400, epoch
            while high - low > 1:
                middle = (high + low) // 2
                if offset(middle) == value:
                    low = middle
                else:
                    high = middle
            if high < LAST:
                history += [high, next_value]
            value = next_value
    return history


def build(source, repo):
    version = (source/'tzdata.zi').open().readline().split()[2]
    rules, groups, names = {}, [], {}
    destination = repo/'data'/'observing-tzdata.zip'
    with ZipFile(destination, 'w') as archive:
        archive.writestr(ZipInfo('version'), version)
        for path in sorted(source.rglob('*')):
            key = path.relative_to(source).as_posix()
            if key.split('/')[0] in ('right', 'posix') or key in ('localtime', 'posixrules') or not path.is_file():
                continue
            blob = path.read_bytes()
            if not blob.startswith(b'TZif'):
                continue
            entry = ZipInfo(key)
            archive.writestr(entry, blob, compress_type=ZIP_DEFLATED)
            if blob not in rules:
                result = projected(blob)
                try:
                    rules[blob] = groups.index(result)
                except ValueError:
                    rules[blob] = len(groups)
                    groups.append(result)
            names[key] = rules[blob]
    script = repo/'web'/'observing-time-data.js'
    with script.open('w') as output:
        output.write('// Generated from IANA tzdb by scripts/build_observing_timezones.py.\n')
        output.write(f'export const rulesVersion = {json.dumps(version)};\n')
        output.write(f'export const epochRange = [{FIRST}, {LAST}];\n')
        output.write('export const transitions = [\n')
        for group in groups:
            output.write('  ' + json.dumps(group, separators=(',', ':')) + ',\n')
        output.write('];\nexport const zoneIndex = {\n')
        for key, index in names.items():
            output.write(f'  {json.dumps(key)}: {index},\n')
        output.write('};\n')
    print(f'IANA {version}: {len(names)} zone names, {len(groups)} distinct browser histories')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[1])
    options = parser.parse_args()
    build(options.source, options.repo)
