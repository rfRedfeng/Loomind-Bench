"""Installable JSON theme packages, shared schema, validation and CAS persistence."""
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path

import jsonschema

from .theme import read_theme

THEMES_DIR=Path(__file__).parent/'themes'
SCHEMA=json.loads((THEMES_DIR/'theme.schema.json').read_text(encoding='utf-8'))


def builtins():
    return [json.loads((THEMES_DIR/(name+'.json')).read_text(encoding='utf-8')) for name in ('warm','studio','graphite','botanical')]


def _luminance(value):
    rgb=[int(value[i:i+2],16)/255 for i in (1,3,5)]
    return sum((v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4)*weight for v,weight in zip(rgb,[.2126,.7152,.0722]))


def _contrast(a,b):
    x,y=_luminance(a),_luminance(b)
    return (max(x,y)+.05)/(min(x,y)+.05)


def validate_package(package):
    jsonschema.validate(package,SCHEMA)
    for name,scheme in package['schemes'].items():
        colors=scheme['colors']
        for text in ('ink','dim','faint'):
            for surface in ('bg','panel','panel2'):
                if _contrast(colors[text],colors[surface])<4.5:
                    raise ValueError('%s 中 %s/%s 对比度不足 4.5' % (name,text,surface))
        if _contrast(colors['onAccent'],colors['accent'])<4.5:
            raise ValueError('%s 中按钮文字对比度不足 4.5' % name)
    return package


def _token(raw):
    return hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:20]


def _read(path):
    raw=json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
    themes=builtins()
    if raw is None:
        result={'version':2,'active':'warm','mode':'system','packages':themes}
    elif raw.get('version')==2:
        result=dict(raw)
    else:
        # Preserve previous workspace colors as a separate installed legacy package.
        previous=read_theme(path)['colors']
        legacy=copy.deepcopy(themes[0]);legacy.update(id='legacy',name='原有主题',description='由旧版配色迁移，可随时切换至新主题。')
        tone='dark' if previous.get('bg') and _luminance(previous['bg'])<.18 else 'light'
        legacy['schemes']={tone:legacy['schemes'][tone]}
        for scheme in legacy['schemes'].values():
            scheme['colors'].update(previous)
            if previous.get('accent'):
                scheme['colors']['accent2']=previous['accent']
                scheme['colors']['onAccent']='#000000' if _luminance(previous['accent'])>.179 else '#ffffff'
        result={'version':2,'active':'legacy' if previous else 'warm','mode':'system','packages':themes+([legacy] if previous else [])}
    if raw and raw.get('version')==2:
        for package in result.get('packages',[]):
            validate_package(package)
    result['revision']=_token(raw)
    return result


def read_appearance(path):
    return _read(Path(path))


def save_appearance(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if not isinstance(value,dict) or value.get('version')!=2 or value.get('mode') not in ('system','light','dark'):
        raise ValueError('外观配置需要 version 2、active、mode 和 packages')
    packages=value.get('packages')
    if not isinstance(packages,list) or not 1<=len(packages)<=30:
        raise ValueError('主题库需要 1–30 个主题包')
    for package in packages:
        validate_package(package)
    ids=[package['id'] for package in packages]
    if len(set(ids))!=len(ids) or value.get('active') not in ids:
        raise ValueError('主题 ID 重复或启用的主题不存在')
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        current=_read(path)
        if value.get('revision')!=current['revision']:
            raise FileExistsError('主题版本冲突：请重新读取后再保存')
        payload={key:value[key] for key in ('version','active','mode','packages')}
        temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        os.replace(temp,path)
    return _read(path)
