# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional Open-Meteo forecast. Explicit site consent, fixed host, no credentials."""
from datetime import datetime,timezone
import http.client
import json
import math
from threading import Lock,Timer
import socket
import time
from urllib.parse import urlencode

FIELDS={'temperature_2m':('°C',-100,70),'relative_humidity_2m':('%',0,100),
 'cloud_cover':('%',0,100),'surface_pressure':('hPa',300,1200),'wind_speed_10m':('km/h',0,500),
 'wind_gusts_10m':('km/h',0,500),'dew_point_2m':('°C',-100,70)}
HOURLY_FIELDS={k:v for k,v in FIELDS.items() if k!='surface_pressure'}
HOURLY_FIELDS['precipitation_probability']=('%',0,100)

def fetch_forecast(site):
 query=urlencode(dict(latitude=round(site['latitude'],3),longitude=round(site['longitude'],3),current=','.join(FIELDS),hourly=','.join(HOURLY_FIELDS),forecast_hours=12,timezone='UTC'))
 connection=http.client.HTTPSConnection('api.open-meteo.com',timeout=5)
 deadline=time.monotonic()+8
 def abort():
  sock=connection.sock
  if sock:
   try:sock.shutdown(socket.SHUT_RDWR)
   except OSError:pass
  connection.close()
 timer=Timer(8,abort);timer.daemon=True;timer.start()
 try:
  connection.request('GET','/v1/forecast?'+query,headers={'Accept':'application/json','User-Agent':'OpenSeestar/alpha (optional personal-use weather)'})
  if connection.sock:connection.sock.settimeout(max(.001,deadline-time.monotonic()))
  response=connection.getresponse()
  if response.status!=200 or 'application/json' not in response.getheader('Content-Type',''):raise ValueError('weather_unavailable')
  if connection.sock:connection.sock.settimeout(max(.001,deadline-time.monotonic()))
  body=response.read(65537)
  if len(body)>65536:raise ValueError('weather_response_limit')
  return json.loads(body)
 finally:timer.cancel();connection.close()

class Environment:
 def __init__(self,fetcher=fetch_forecast):self.fetcher=fetcher;self.cache={};self.pending=set();self.lock=Lock();self.generation=0
 def reset(self):
  with self.lock:self.generation+=1;self.cache.clear();self.pending.clear()
 def weather(self,site,consent):
  if consent is not True:raise PermissionError('Confirm sharing this observing site with Open-Meteo')
  key=(site['id'],site['latitude'],site['longitude'])
  with self.lock:
   cached=self.cache.get(key)
   # A failed provider request must not lock out the user's explicit retry for
   # twenty minutes. Successful/stale samples retain their original timestamps.
   if cached and cached[1]['state'] in ('available','stale') and time.monotonic()-cached[0]<(120 if cached[1].get('provider_unavailable') else 1200):
    result=dict(cached[1],cached=True)
    if result['state']=='available' and (datetime.now(timezone.utc)-datetime.fromisoformat(result['forecast_at'])).total_seconds()>=3600:
     result.update(state='stale',values={k:dict(v,availability='stale') for k,v in result['values'].items()})
    return result
   generation=self.generation;pending_key=(generation,key)
   if pending_key in self.pending:return dict(state='checking',source='Open-Meteo',site_id=site['id'],values={})
   self.pending.add(pending_key)
  result=dict(state='unavailable',source='Synthetic weather fixture' if getattr(self.fetcher,'fixture_only',False) else 'Open-Meteo',source_url='https://open-meteo.com/',licence='CC BY 4.0',site_id=site['id'],values={},series=[],received_at=datetime.now(timezone.utc).isoformat(),forecast_at=None)
  try:
   raw=self.fetcher(site);current=raw['current'];units=raw['current_units']
   stamp=datetime.fromisoformat(current['time']).replace(tzinfo=timezone.utc)
   age=(datetime.now(timezone.utc)-stamp).total_seconds()
   if age< -900 or age>10800:raise ValueError('weather_time_outside_window')
   for name,(unit,low,high) in FIELDS.items():
    value=current.get(name)
    if type(value) in (int,float) and math.isfinite(value) and low<=value<=high and units.get(name)==unit:
     result['values'][name]=dict(value=value,unit=unit,source='Open-Meteo forecast model',availability='available' if age<3600 else 'stale')
   result.update(state='available' if age<3600 and result['values'] else 'stale',forecast_at=stamp.isoformat())
   hourly=raw.get('hourly',{});hourly_units=raw.get('hourly_units',{});previous=None
   for index,timestamp in enumerate(hourly.get('time',[])[:12]):
    try:moment=datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc)
    except (ValueError,TypeError):continue
    if abs((moment-stamp).total_seconds())>=86400 or previous and moment<=previous:continue
    row=dict(at=moment.isoformat())
    for name,(unit,low,high) in HOURLY_FIELDS.items():
     values=hourly.get(name,[])
     if not isinstance(values,list) or index>=len(values):continue
     value=values[index]
     if type(value) in (int,float) and math.isfinite(value) and low<=value<=high and hourly_units.get(name)==unit:
      row['temperature' if name=='temperature_2m' else name]=value
    if len(row)>1:result['series'].append(row);previous=moment
  except Exception:  # Never log the private coordinates or provider response.
   if cached and cached[1].get('forecast_at'):
    previous=cached[1]
    result=dict(previous,state='stale',provider_unavailable=True,
                values={name:dict(item,availability='stale') for name,item in previous['values'].items()})
   else:
    result['provider_unavailable']=True
  finally:
   with self.lock:
    self.pending.discard(pending_key)
    if generation==self.generation:
     if len(self.cache)>=32:self.cache.pop(next(iter(self.cache)))
     self.cache[key]=(time.monotonic(),result)
    else:result.update(state='unavailable',values={},series=[])
  return result
