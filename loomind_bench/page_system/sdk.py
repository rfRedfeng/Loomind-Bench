"""Small HTTP SDK. Producers own collection; the server owns validation and CAS."""
from __future__ import annotations
import json
from urllib.request import Request, urlopen
from urllib.parse import quote


class PageClient:
    def __init__(self, base_url, token='', timeout=20):
        self.base_url=base_url.rstrip('/')
        self.token=token
        self.timeout=timeout

    def _request(self, page_id, suffix='', payload=None):
        headers={'Accept':'application/json'}
        if self.token:
            headers['Authorization']='Bearer '+self.token
        body=None if payload is None else json.dumps(payload).encode()
        if body is not None:
            headers['Content-Type']='application/json'
        request=Request(self.base_url+'/api/v1/pages/'+quote(page_id,safe='')+suffix,data=body,headers=headers,method='GET' if payload is None else 'PUT')
        with urlopen(request,timeout=self.timeout) as response:
            return json.load(response)

    def read(self,page_id):
        return self._request(page_id)

    def write(self,page_id,data,revision):
        return self._request(page_id,'/data',dict(data=data,revision=revision))

    def read_layout(self,page_id):
        return self._request(page_id,'/layout')

    def save_layout(self,page_id,layout,revision):
        return self._request(page_id,'/layout',dict(layout=layout,revision=revision))
