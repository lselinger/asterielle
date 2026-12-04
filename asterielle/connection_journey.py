# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded product journey over existing discovery, profiles and interface owners."""
from copy import deepcopy
from threading import Thread
from .alpaca_setup import identity

ACTIONS={'find_observatory':{'action'},'cancel_observatory_search':{'action'},
         'verify_observatory':{'action','ip','port'},
         'connect_discovered':{'action','candidate_id'},'observe_discovered':{'action','candidate_id'},'connect_observatory':{'action','id'},
         'continue_observatory':{'action','id','after_restart'},'availability_observatory':{'action','id'}}

class ConnectionJourney:
    def __init__(self,service):
        self.service=service;self.state='idle';self.search_id=None;self.candidates=[];self.error=None;self.thread=None;self.stopped=False;self.availability={}
    def reset(self):self.state='idle';self.search_id=None;self.candidates=[];self.error=None;self.availability={}
    def view(self):
        job=self.service._setup.job
        running=self.state in ('searching','cancelling')
        messages={'idle':'Find your telescope to begin.','searching':'Searching for your telescope…',
                  'cancelling':'Stopping the search…','found':f"{self.candidates[0]['name']} found." if self.candidates else 'Telescope found.',
                  'choose':'Choose your Seestar.','not_found':"Couldn't find a telescope — here's what to try.",'failed':"Couldn't finish the search — here's what to try."}
        if self.error=='identity_unconfirmed':messages['not_found']='The management service responded, but a supported Seestar Telescope 0 identity was not established. No connection was changed.'
        return dict(state=self.state,message=messages[self.state],candidates=deepcopy(self.candidates),error=self.error,availability=deepcopy(self.availability),
                    requests=job.get('requests',0) if running and job and job['id']==self.search_id else 0)
    def action(self,value):
        action=value['action']
        if action not in ACTIONS or set(value)!=ACTIONS[action]:raise ValueError('Exact connection journey action required')
        with self.service.lock:
            if self.stopped or self.service._stopped or self.service._resetting:raise RuntimeError('Connection journey unavailable')
            if action=='availability_observatory':return self._availability(value['id'])
            if self.service._session.busy():raise RuntimeError('Connecting telescope… wait for the current action')
            if action in ('find_observatory','verify_observatory'):
                records=[r for r in self.service._store['devices'] if r['source']=='alpaca']
                if any(self.service._session.owned(r) for r in records):
                    raise PermissionError('Disconnect your current session before finding another telescope')
                self.service._setup.action(dict(action='verify_alpaca',ip=value['ip'],port=value['port']) if action=='verify_observatory' else dict(action='find_alpaca'))
                self.state='searching';self.error=None;self.candidates=[];self.search_id=self.service._setup.job['id']
                self.thread=Thread(target=self._finish,args=(self.search_id,self.service._setup.thread),daemon=True);self.thread.start()
            elif action=='cancel_observatory_search':
                if self.state in ('searching','cancelling'):
                    self.service._setup.action(dict(action='cancel_discovery',job_id=self.search_id));self.state='cancelling'
            else:
                if action in ('connect_discovered','observe_discovered'):
                    job=self.service._setup.job
                    if self.state not in ('found','choose') or not job or job['id']!=self.search_id:raise ValueError('Find your telescope again before connecting')
                    candidate=next((c for c in self.candidates if c['candidate_id']==value['candidate_id']),None)
                    if not candidate:raise ValueError('Choose a verified discovered Seestar')
                    target=next((r for r in self.service._store['devices'] if r['source']=='alpaca' and (r['ip'],r['port'])==(candidate['ip'],candidate['port'])),None)
                    target_id=(target or {}).get('id')
                    active_elsewhere=self.service._session.active and self.service._session.profile_id!=target_id
                    owned_elsewhere=any(self.service._session.owned(r) for r in self.service._store['devices'] if r['source']=='alpaca' and r['id']!=target_id)
                    if active_elsewhere or owned_elsewhere:
                        raise PermissionError('End the current observation or owned session before selecting another telescope')
                    self.service._setup.action(dict(action='remember_alpaca',candidate_id=candidate['candidate_id'],name=candidate['name']))
                    key=self.service._store['selected_id'];self.state='idle';self.candidates=[];self.search_id=None
                else:key=value['id']
                request=dict(action='session_read_state' if action=='observe_discovered' else 'session_guided_connect' if action!='continue_observatory' else 'session_guided_continue',id=key)
                if action=='continue_observatory':request['after_restart']=value['after_restart']
                self.service._session.action(request)
            return self.service.snapshot()
    def _availability(self,key):
        from .settings import SettingsStore
        config,_=SettingsStore(self.service.directory).read()
        if not config['completed'] or not config['check_availability'] or config['welcome_mode']!='live' or self.service._store['selected_id']!=key:
            raise PermissionError('Background availability checks have not been selected')
        record=self.service._record(key)
        if record['source']!='alpaca':raise ValueError('Saved native telescope required')
        if key in self.availability:return self.service.snapshot()
        if self.service._session.owned(record) or self.service._session.active or self.service._session.busy() or self.service._hardware_lease is not None or self.service._setup.job and self.service._setup.job['state'] in ('running','cancelling'):
            return self.service.snapshot()
        self.service._setup.action(dict(action='reverify_alpaca',id=key))
        self.availability[key]=dict(state='checking',checked_at=None)
        Thread(target=self._availability_finished,args=(key,self.service._setup.thread),daemon=True).start()
        return self.service.snapshot()
    def _availability_finished(self,key,worker):
        from .alpaca_setup import utc
        worker.join(24)
        with self.service.lock:
            if self.stopped or key not in self.availability:return
            record=next((r for r in self.service._store['devices'] if r['id']==key),None)
            current=self.service._setup.current_for(record['ip'],record['port']) if record else None
            self.availability[key]=dict(state='available' if not worker.is_alive() and current and current['management_verified'] else 'unavailable',checked_at=utc())
    def _finish(self,search_id,worker):
        worker.join(37)
        with self.service.lock:
            if self.stopped or self.search_id!=search_id:return
            job=self.service._setup.job
            if worker.is_alive() or not job or job['id']!=search_id:
                self.state='failed';self.error='search_unavailable';return
            if job['state']=='cancelled' or self.state=='cancelling':self.state='not_found';self.error='cancelled';return
            for r in job['results']:
                if r['management_verified'] and identity(r['interfaces']) and any(d['device_type']=='telescope' and d['number']==0 for d in r['interfaces']):
                    self.candidates.append(dict(candidate_id=r['candidate_id'],name=r['model'],interfaces=deepcopy(r['interfaces']),
                                                source=r['source'],ip=r['ip'],port=r['port']))
            self.state='found' if len(self.candidates)==1 else 'choose' if self.candidates else 'not_found'
            self.error=(job['error'] or ('identity_unconfirmed' if any(r['management_verified'] for r in job['results']) else None)) if not self.candidates else None
    def forget(self,key):
        self.availability.pop(key,None)
        # Candidates are managed/removed by the existing setup cache on Forget.
        job=self.service._setup.job
        if self.search_id and (not job or job['id']!=self.search_id):self.reset()
    def shutdown(self):self.stopped=True
