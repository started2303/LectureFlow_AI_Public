"""Untrusted source metadata validation. No server-side URL fetching."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit,parse_qsl
from fastapi import HTTPException
from pydantic import BaseModel, Field


def page_url(value):
    try:
        u=urlsplit(value)
        if (len(value)>2048 or u.scheme not in {'http','https'} or not u.hostname or u.username or u.password
            or u.fragment or '/..' in u.path or any(re.search(r'token|signature|auth|key|credential|expires',k,re.I) for k,v in parse_qsl(u.query))):
            raise ValueError()
        _=u.port
    except ValueError: raise HTTPException(422,'Invalid source URL')
    return value


class Attribution(BaseModel):
    title:str=Field('',max_length=1000)
    creator:str=Field('',max_length=2000)
    license:str=Field('',max_length=200)
    license_url:str=Field('',max_length=2048)
    source:str=Field('',max_length=2048)


class ResourceRequest(BaseModel):
    page:str=Field(max_length=2048)
    resource:str=Field(max_length=2048)
    basis:str=Field(pattern='^(explicit-download|captions|commons-license)$')


def validate_resource(value):
    page=urlsplit(page_url(value.page)); resource=urlsplit(page_url(value.resource))
    same=(page.scheme,page.hostname,page.port)==(resource.scheme,resource.hostname,resource.port)
    commons=(page.hostname=='commons.wikimedia.org' and resource.hostname=='upload.wikimedia.org' and resource.scheme=='https' and value.basis=='commons-license')
    if not (same or commons): raise HTTPException(422,'Resource origin is not authorized by this source')
    if not re.search(r'\.(mp4|webm|vtt|srt)$',resource.path,re.I):raise HTTPException(422,'Unsupported resource type')
    if resource.hostname in {'localhost','127.0.0.1','::1'}:
        if not same:raise HTTPException(422,'Private resource forbidden')
    else:
        try:
            addresses=socket.getaddrinfo(resource.hostname,resource.port or 443,type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):raise ValueError()
        except (OSError,ValueError):raise HTTPException(422,'Non-public resource host')
    return {'allowed':True}


def validate_media(upload,kind):
    import av
    try:
        upload.file.seek(0)
        with av.open(upload.file,mode='r') as c:
            if not any(x in c.format.name for x in ('webm','matroska','mp4','mov')):raise ValueError()
            types={s.type for s in c.streams}
            if not ({'audio'} if kind=='tab_audio' else {'audio','video'}) <= types:raise ValueError()
    except Exception as exc:raise HTTPException(422,'Unsupported or invalid media content') from exc
    finally:upload.file.seek(0)
