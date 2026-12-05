"""Validate workspace theme colors before exposing them to the client."""
import json
import re
from pathlib import Path
FIELDS={'bg','panel','panel2','ink','dim','faint','accent','ok','warn','bad'}


def read_theme(path):
    path=Path(path)
    if not path.exists():
        return {'version':1,'colors':{}}
    raw=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw,dict) or raw.get('version',1)!=1 or not isinstance(raw.get('colors'),dict):
        raise ValueError('theme.json requires version 1 and a colors object')
    if set(raw['colors'])-FIELDS:
        raise ValueError('theme.json contains unknown color fields')
    for key,value in raw['colors'].items():
        if not isinstance(value,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',value):
            raise ValueError('invalid theme color: '+key)
    return {'version':1,'colors':raw['colors']}
