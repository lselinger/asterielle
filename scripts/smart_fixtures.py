# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate offline Holodeck projections using the current science and catalogue."""
import json
import sys
import time
from statistics import median

from asterielle import catalogue, visibility
from asterielle.observatory_context import SIMULATOR_SITES
from asterielle.personal_targets import manual

IDS = ('NGC7023 NGC7000 NGC1976 NGC0224 IC1795 NGC7822 NGC7380 NGC1499 '
       'NGC2237 NGC2024 NGC0869 NGC6888 IC1805 NGC1952 NGC4565 NGC3031 '
       'NGC2403 NGC6960 NGC7654 NGC5139').split()


def fixture(name, ids, sectors, **options):
    site = {k: v for k, v in SIMULATOR_SITES['prairie'].items() if k != 'name'}
    session = dict(date='2026-12-10', time='18:00', duration_minutes=720,
                   minimum_altitude=15, sectors=sectors)
    session.update(options)
    rows = catalogue.lookup(ids)
    assert [r['id'] for r in rows] == ids
    if name == 'skyline':
        # A deliberately offset test centre. Not a catalogue correction.
        parent = rows[0]
        frame = manual(dict(name='Offline framing test', ra_hours=parent['ra_hours']+0.02,
                            dec_degrees=parent['dec_degrees'], frame='J2000', type=parent['type'],
                            source_note='Synthetic user framing choice, east of the published centre.'))
        frame.update(id='CUSTOM:' + '1'*32, framing_for=parent['id'], position_role='user_framing_centre')
        rows.append(frame)
    horizon = {'simulation_site': 'prairie'}

    def project(selected):
        return visibility.calculate(site, session, selected, horizon=horizon)

    start = time.perf_counter()
    data = project(rows)
    elapsed = (time.perf_counter() - start) * 1000
    assert all(r['status'] == 'calculated' for r in data['targets'])
    print(name, 'first projection ms', round(elapsed, 1), file=sys.stderr)
    print([(t['id'], [round(i['duration_seconds']/60, 1)
                      for i in t['opportunity']['intervals']]) for t in data['targets']], file=sys.stderr)
    if name == 'winter':
        for count in (1, 3, 5, 10, 20):
            timings = []
            for _ in range(5):
                start = time.perf_counter()
                warm = project(rows[:count])
                timings.append((time.perf_counter() - start)*1000)
                assert warm['targets'] == data['targets'][:count]
            print(count, 'warm projection median ms', round(median(timings), 2), file=sys.stderr)
    centres = [[t[k] for k in ('id', 'ra_hours', 'dec_degrees', 'frame')] for t in rows]
    return dict(name=name, site=site, session=session, horizon=horizon, centres=centres, data=data)


if __name__ == '__main__':
    all_sectors = list(visibility.SECTORS)
    cases = [
        fixture('winter', IDS, all_sectors),
        fixture('fragmented', IDS[:10], ['N', 'E', 'SE', 'SW', 'W', 'NW']),
        fixture('skyline', ['NGC7000','NGC1976','NGC6960','NGC0224'], all_sectors, minimum_altitude=0),
        fixture('summer', IDS[:1], all_sectors, date='2026-06-21', time='20:00', duration_minutes=480),
    ]
    json.dump(cases, sys.stdout, allow_nan=False, separators=(',', ':'))
