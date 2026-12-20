# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from asterielle import wish
from asterielle.environment import DEFAULT_LIMITS


START = datetime(2026, 12, 17, 2, tzinfo=timezone.utc)


def at(minutes):
    return (START+timedelta(minutes=minutes)).isoformat()


def interval(a,b,**values):
    return dict(start={'utc':at(a)},end={'utc':at(b)},**values)


def forecast(state, a, b, *reasons):
    return dict(start=at(a),end=at(b),state=state,reasons=list(reasons))


def target(name, peak=60, opportunity=((0,30),(45,90)), **extra):
    return dict(status='calculated',id=name,intervals=[interval(0,90)], opportunity=dict(
        clearance='survey',intervals=[interval(*pair) for pair in opportunity]), samples=[
        dict(utc=at(i),altitude_degrees=peak,moon_altitude_degrees=20,moon_separation_degrees=70,
             moon_illumination_fraction=.5) for i in range(15,90,15)], **extra)


def intent(name='NGC0224', **overrides):
    return dict(id=str(uuid4()),kind='target',target=name,minutes=30,priority=2,filter='lp',seconds=30) | overrides


def configured(**overrides):
    return dict(site=['example-site',50.45,-104.62,'America/Regina',0], selection='default',
                horizon=None,minimum_altitude=30,sectors=['N','E'],limits=dict(DEFAULT_LIMITS),
                policy='strict',moon=True,window=dict(date='2026-12-16',time='20:00',end_time='04:00',end_next_day=True),
                nights=3,wishes=[intent()]) | overrides


class IntentTests(TestCase):
    def test_limits_duplicate_goals_and_absence_of_physical_actions(self):
        valid=configured()
        wish.configure(valid)
        for bad in (dict(nights=4),dict(site=['only-id']),dict(policy='authorize'),
                    dict(sectors=['N','N']),dict(wishes=[intent(minutes=0)]),
                    dict(wishes=[intent(),intent()]),dict(wishes=[intent()]*13)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                wish.configure(valid | bad)
        wish.configure(valid | dict(wishes=[intent(),intent(filter='ircut')]))

    def test_project_panels_keep_exact_geometry_and_only_project_service_credit(self):
        key, first, second = (uuid4().hex for _ in range(3))
        field1, field2 = 'FIELD:'+uuid4().hex, 'FIELD:'+uuid4().hex
        project = dict(name='Rosette mosaic',mode='simulator',digest='fixture',version=2,generation=4,archived=0,
                       number=1,composition_name='Rosette R1',goals=[
                           dict(id=first,panel=1,field=field1,filter='ircut',seconds=10,
                                requested=120,simulated=60,remaining=60),
                           dict(id=second,panel=2,field=field2,filter='lp',seconds=30,
                                requested=300,simulated=0,remaining=300)])
        rows=[dict(id=str(uuid4()),kind='project',priority=3,project=key,goal=g) for g in (first,second)]
        lib=SimpleNamespace(lookup=lambda ids:[dict(id=k,name=k,ra_hours=1+i,dec_degrees=30,
                                                frame='ICRS',composition_revision=1) for i,k in enumerate(ids)])
        projects=SimpleNamespace(detail=lambda _:project)
        found,_,basis=wish.resolve_objectives(rows,projects,lib,'simulator')
        self.assertEqual([(r['target'],r['panel'],r['remaining'],r['accepted'],r['seconds']) for r in found],
                         [(field1,1,60,60,10),(field2,2,300,0,30)])
        self.assertEqual(basis['fields'][field2][1:4],[2,30,'ICRS'])
        self.assertEqual(basis['projects'][key][:3],[2,4,'fixture'])
        other,_,_=wish.resolve_objectives(rows,projects,lib,'physical')
        self.assertTrue(all(r['problem']=='mode_mismatch' for r in other))
        project['goals'].pop()
        changed,_,_=wish.resolve_objectives(rows,projects,lib,'simulator')
        self.assertEqual(changed[1]['problem'],'objective_changed')


class OpportunityTests(TestCase):
    def test_disjoint_survey_weather_and_unknown_observing_time(self):
        obj=dict(problem=None,remaining=7200)
        sky=target('field',obstruction=dict(intervals=[interval(30,44,state='obstructed'),
                                                        interval(44,45,state='unknown')]))
        weather={'slots':[forecast('favourable',0,20),forecast('unfavourable',20,60,'cloud'),
                          forecast('conflicting',60,65,'conflicting_hours'),forecast('favourable',65,75)]}
        option=wish.opportunity(sky,obj,START,START+timedelta(minutes=90),[interval(0,90)],weather,True,True)
        self.assertEqual(option['intervals'],[[at(0),at(20)],[at(65),at(75)]])
        self.assertEqual((option['geometry_seconds'],option['favourable_seconds'],option['adverse_seconds'],
                          option['uncertain_seconds'],option['blocked_seconds'],option['unknown_clearance_seconds']),
                         (4500,1800,1500,1200,840,60))
        self.assertIn('conflicting_hours',option['weather_reasons'])
        self.assertEqual(option['suggested_minutes'],20)
        no_data={'slots':[]}
        closed=wish.opportunity(sky,obj,START,START+timedelta(minutes=90),[interval(0,90)],no_data,True,True)
        advisory=wish.opportunity(sky,obj,START,START+timedelta(minutes=90),[interval(0,90)],no_data,False,True)
        self.assertEqual(closed['problem'],'no_favourable_forecast')
        self.assertEqual(advisory['intervals'],[[at(0),at(30)],[at(45),at(90)]])
        self.assertEqual(advisory['uncertain_seconds'],4500)
        self.assertIsNotNone(advisory['moon_separation'])

    def test_darkness_and_elapsed_time_independently_exclude_opportunities(self):
        sky=target('field')
        obj=dict(problem=None,remaining=1800)
        self.assertEqual(wish.opportunity(sky,obj,START,START+timedelta(minutes=1),[],
                                         {'slots':[]},False,True)['problem'],'no_astronomical_darkness')
        self.assertEqual(wish.opportunity(sky,obj,START,START,[],{'slots':[]},False,True)['problem'],'night_elapsed')
        self.assertEqual(wish.opportunity(sky,obj,START,START+timedelta(minutes=90),[interval(31,42)],
                                         {'slots':[]},False,True)['problem'],'obstruction_limits')

    def test_priority_scarcity_and_adverse_weather_explain_deferral(self):
        def row(key,priority,usable,forecast_good):
            return dict(id=key,name=key,priority=priority,problem=None,remaining=3600,peak_altitude=45,
                confirmed_clearance=True,longest_seconds=usable*60,favourable_longest_seconds=forecast_good*60,
                favourable_seconds=forecast_good*60,uncertain_seconds=0,lunar_preference=.25,suggested_minutes=usable)
        a,b,c,d = row('Sparse',3,15,15),row('Flexible',3,60,60),row('Late',2,45,0),row('Easy',1,60,60)
        nights=[dict(window={'date':'2026-12-16'},rows=[d,b,c,a]),
                dict(window={'date':'2026-12-17'},rows=[row('Flexible',3,60,60),row('Late',2,45,45),row('Easy',1,60,60)])]
        wish.rank(nights,[a,b,c,d],True)
        self.assertEqual([r['id'] for r in nights[0]['rows']],['Sparse','Flexible','Late','Easy'])
        self.assertEqual(a['later_nights'],0)
        self.assertEqual(b['later_nights'],1)
        self.assertEqual(c['best_night'],'2026-12-17')
        self.assertFalse(c['recommended_night'])
        self.assertEqual(d['best_night'],'2026-12-16')


class GuardTests(TestCase):
    def exercise(self, basis, payload, current=START):
        raw=json.dumps(payload).encode()
        replies=[]
        handler=SimpleNamespace(post_authorized=lambda:True,rfile=BytesIO(raw),
            headers={'Content-Type':'application/json','Content-Length':str(len(raw))},
            reply=lambda status,value:replies.append((status,value)))
        with patch.object(wish,'inputs',return_value=(None,None,None,None,None,None,basis)),patch.object(wish,'now',return_value=current):
            wish.post(handler,None,None)
        return replies[0]

    def test_current_revision_and_stale_forecast_survey_site_objective_or_preferences(self):
        basis=dict(projects={'project':[1,3]},site=['demo',50.4],survey=1,weather=['forecast','available'])
        request=configured()
        payload=dict(action='verify',request=request,revision=wish.token(request,basis,START),assessed_at=at(0),valid_before=at(60))
        self.assertEqual(self.exercise(basis,payload)[0],200)
        for key,value in [('projects',{'project':[1,4]}),('site',['demo',50.5]),('survey',2),
                          ('weather',['forecast','stale']),('weather',['new','available'])]:
            self.assertEqual(self.exercise(basis|{key:value},payload)[0],409)
        revised=deepcopy(payload)
        revised['request']['moon']=False
        self.assertEqual(self.exercise(basis,revised)[0],409)
        self.assertEqual(self.exercise(basis,payload,current=START+wish.AGE)[0],409)
        self.assertEqual(self.exercise(basis,payload|{'valid_before':at(.5)})[0],409)
