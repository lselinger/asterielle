# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from asterielle.project_coverage import Coverage
from asterielle.projects_http import widget
import test_project_coverage as coverage_fixtures
import test_projects as project_fixtures


class WorkbenchProjectTest(TestCase):
    def fixture(self, cls):
        state=cls()
        self.addCleanup(state.doCleanups)
        state.setUp()
        return state

    def test_keeps_selected_project_when_another_project_owns_session(self):
        state=self.fixture(project_fixtures.ProjectTests)
        chosen=state.create(mode='physical')
        unconfirmed,_=state.prepare(confirm=False)
        unlinked,_=state.pin(unconfirmed['visits'][0])
        self.assertIsNone(widget(state.projects,dict(session=unlinked['session']))['active'])
        batch,_=state.prepare((1,))
        link,target=state.pin(batch['visits'][0])
        result=widget(state.projects,dict(id=chosen,session=link['session']))
        self.assertEqual(result['selected']['id'],chosen)
        self.assertEqual(result['active']['id'],state.project)
        self.assertEqual(result['active']['filter'],link['filter'])
        self.assertIsNone(result['selected']['coverage'])
        state.report(link,target,8,2)
        state.projects.index(link['session'])
        simulated=widget(state.projects,dict(id=state.project))['selected']
        self.assertEqual(simulated['goals'][1]['simulated'],80)
        self.assertEqual(simulated['goals'][0]['simulated'],0)
        self.assertEqual(simulated['root'],state.record['field_id'])
        self.assertNotIn('sessions',simulated)
        self.assertEqual(state.detail()['goals'][1]['simulated'],simulated['goals'][1]['simulated'])

    def test_archived_and_missing_projects_leave_other_choices_available(self):
        state=self.fixture(project_fixtures.ProjectTests)
        another=state.create()
        state.write('archive',dict(project=state.project,version=1,archived=True))
        archived=widget(state.projects,dict(id=state.project))
        self.assertEqual(archived['selected']['archived'],1)
        self.assertEqual(archived['selected']['root'],state.record['field_id'])
        self.assertEqual(archived['projects'][0]['id'],another)
        missing=widget(state.projects,dict(id=uuid4().hex))
        self.assertIsNone(missing['selected'])
        self.assertEqual(missing['projects'],archived['projects'])
        with self.assertRaises(ValueError):
            widget(state.projects,dict(id='invalid'))

    def test_historical_coverage_summary_reuses_existing_products_and_no_credit(self):
        state=self.fixture(coverage_fixtures.CoveragePersistenceTests)
        e=state.env
        e.save(e.stage())
        goal=e.record['mosaic']['panels'][0]
        p=goal['centre']
        e.hdu.header.update(coverage_fixtures.header(
            p['ra_hours']*15,p['dec_degrees'],goal['pa_deg'],width=16,height=16,scale=.31))
        e.hdu.writeto(e.exports/'renamed.fits',overwrite=True,checksum=True)
        e.save(e.stage('exports',['renamed.fits']))
        state.scan()
        with patch.object(Coverage,'read_source',side_effect=AssertionError('Widget reread FITS')):
            row=widget(e.projects,dict(id=e.project))['selected']
        self.assertEqual(row['coverage']['filters']['ircut']['sources'],1)
        self.assertIsNone(row['coverage']['filters']['lp']['acquired'])
        self.assertNotIn('layers',row['coverage']['filters']['ircut'])
        self.assertNotIn('measurements',row['coverage'])
        self.assertEqual(row['goals'][0]['remaining'],60)
        self.assertEqual(row['goals'][0]['simulated'],0)
        historical=row['historical_exposures'][row['goals'][0]['id']]
        self.assertEqual((historical['accepted'],historical['accepted_unknown_time'],historical['accepted_us']),(1,1,0))
