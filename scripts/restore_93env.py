#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""归档照片彻底删除后：重新索引 93环境 并把备份的 Caption/Keywords/Labels 写回。"""
import json,urllib.request,urllib.parse,urllib.error,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

SKILL=Path(__file__).resolve().parents[1]
CRED=SKILL/'config'/'credentials.env'
BACKUP=Path(r'C:/Users/Administrator/WorkBuddy/2026-12-04-11-51-21/93changguan_backup.json')
vals={}
for line in CRED.read_text(encoding='utf-8').splitlines():
    if '=' in line and not line.startswith('#'):
        k,v=line.split('=',1); vals[k.strip()]=v.strip().strip('"').strip("'")
ORIGIN=vals['PP_ORIGIN'].rstrip('/'); TOK=vals['PP_API_TOKEN']
def req(path,method='GET',body=None,retries=5):
    data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
    last=None
    for i in range(retries):
        try:
            r=urllib.request.Request(ORIGIN+path,data=data,method=method,headers={'Authorization':f'Bearer {TOK}','Content-Type':'application/json','Accept':'application/json'})
            with urllib.request.urlopen(r,timeout=120) as resp:
                raw=resp.read(); return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            last=e
            if e.code in (429,500,502,503,504) and i<retries-1:
                time.sleep(1.5*(i+1)); continue
            raise
        except Exception:
            if i<retries-1: time.sleep(1.5*(i+1)); continue
            raise
# 触发索引
print('INDEX',req('/api/v1/index','POST',{'path':'93环境','rescan':True}).get('message'))
# 等待索引落库(轮询直到出现目标照片或超时)
expected=len(json.loads(BACKUP.read_text(encoding='utf-8')))
new={}
for wait in range(30):
    allp=[]
    for page in range(20):
        b=req(f'/api/v1/photos?count=1000&offset={page*1000}&order=newest')
        if not b: break
        allp+=b
        if len(b)<1000: break
    new={ (x.get('FileName') or '').replace('93环境/',''): x for x in allp if (x.get('FileName') or '').startswith('93环境/') }
    if len(new)>=expected: break
    print(f'  waiting for index: {len(new)}/{expected} ...')
    time.sleep(4)
print('NEW PHOTOS',len(new))
backup=json.loads(BACKUP.read_text(encoding='utf-8'))
def task(b):
    rel=b['file'].replace('93场馆/','')
    x=new.get(rel)
    if not x: return f'MISS {rel}'
    uid=x['UID']
    d=req(f'/api/v1/photos/{uid}')
    pid=d.get('ID')
    if not pid: return f'NOID {rel}'
    payload={'Title':d.get('Title') or '','TitleSrc':'manual','Caption':b['caption'],'CaptionSrc':'manual',
             'Details':{'PhotoID':pid,'Keywords':b['keywords'],'KeywordsSrc':'manual'}}
    req(f'/api/v1/photos/{uid}','PUT',payload)
    time.sleep(0.2)
    exist={(l.get('Label') or {}).get('Name') for l in (d.get('Labels') or [])}
    for name in b['labels']:
        if name and name not in exist:
            req(f'/api/v1/photos/{uid}/label','POST',{'Name':name,'Priority':50,'Uncertainty':0})
            time.sleep(0.1)
    return f'OK {rel}'
with ThreadPoolExecutor(max_workers=2) as pool:
    results=list(pool.map(task,backup))
print('DONE',sum(1 for r in results if r.startswith('OK')),'/',len(results))
for r in results:
    if not r.startswith('OK'): print(r)
