"""Opt-in MusicBrainz core metadata. No stream resolution or downloaded audio."""
from __future__ import annotations
from collections import OrderedDict
import copy
import json
import os
import re
import threading
import time
import uuid
from urllib import error, parse, request

MB = "https://musicbrainz.org"
ENDPOINTS = {"recording": "recordings", "artist": "artists", "release-group": "release-groups", "release": "releases"}
MAX_BODY = 2 * 1024 * 1024
_lock = threading.Lock()
_cache = OrderedDict()  # bounded, private to this process
_next_request = 0.0
_blocked_until = 0.0


class ProviderError(ValueError):
    def __init__(self, message, status=400, code="invalid_request"):
        super().__init__(message)
        self.status, self.code = status, code


def _contact():
    value = os.getenv("MUSICHUB_MUSICBRAINZ_CONTACT", "").strip()
    if not (3 <= len(value) <= 180 and value.isascii() and all(32 < ord(c) < 127 for c in value)):
        return ""
    if not (re.fullmatch(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value) or re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_./~-]*)?", value)):
        return ""
    return value


def sources():
    enabled = bool(_contact())
    return {"items": [
        {"id":"local", "name":"Моя медиатека", "enabled":True, "search":True, "purpose":"local"},
        {"id":"musicbrainz","name":"MusicBrainz","enabled":enabled,"search":enabled,
         "reason":None if enabled else "Задайте MUSICHUB_MUSICBRAINZ_CONTACT на сервере и перезапустите Hub.",
         "purposes":["search","display","link_out"], "official_player":False,"audio":False,
         "license":"CC0-1.0 (selected core fields)", "terms_url":MB+"/doc/About/Data_License",
         "api_url":MB+"/doc/MusicBrainz_API", "rate_limit_url":MB+"/doc/MusicBrainz_API/Rate_Limiting"},
    ]}


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url, contact):
    """Fixed HTTPS origin, independent headers, timeout/size bound; rejects redirects."""
    req = request.Request(url, headers={"Accept":"application/json","User-Agent":f"MusicHub/0.1 ({contact})"})
    client = request.build_opener(_NoRedirect)
    try:
        with client.open(req, timeout=5) as reply:
            if reply.status != 200 or reply.headers.get_content_type() != "application/json":
                raise ProviderError("Неожиданный ответ справочника.", 502, "upstream_response")
            raw = reply.read(MAX_BODY + 1)
    except error.HTTPError as ex:
        if ex.code in (429, 503):
            try: delay = min(3600, max(5, int(ex.headers.get("Retry-After", "30"))))
            except (TypeError, ValueError): delay = 30
            problem = ProviderError("Справочник временно ограничил запросы. Попробуйте позже.", 503, "upstream_busy")
            problem.wait = delay
            raise problem from None
        raise ProviderError("Справочник отклонил запрос.", 502, "upstream_failed") from None
    except (OSError, TimeoutError, error.URLError):
        raise ProviderError("Справочник недоступен. Локальная библиотека продолжает работать.", 503, "upstream_unavailable") from None
    if len(raw) > MAX_BODY:
        raise ProviderError("Ответ справочника слишком велик.", 502, "upstream_response")
    try:
        return json.loads(raw)
    except (UnicodeError, ValueError):
        raise ProviderError("Неверный формат ответа справочника.", 502, "upstream_response") from None


def _tidy(value, cap=400):
    return " ".join(value.split())[:cap] if isinstance(value, str) else ""


def _mbid(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _credits(row):
    parts = []
    credits = row.get("artist-credit")
    if isinstance(credits, list):
        for item in credits[:40]:
            if isinstance(item, dict):
                artist = item.get("artist")
                name = item.get("name") or (artist.get("name") if isinstance(artist, dict) else "")
                parts.extend([_tidy(name), str(item.get("joinphrase") or "")[:20]])
    return _tidy("".join(parts))


def _normalize(payload, entity, count, offset):
    if not isinstance(payload, dict) or not isinstance(payload.get(ENDPOINTS[entity]), list):
        raise ProviderError("Справочник вернул неподдерживаемый результат.", 502, "upstream_response")
    raw = payload[ENDPOINTS[entity]]
    hits = []
    for row in raw[:count]:
        if not isinstance(row, dict):
            continue
        mbid = _mbid(row.get("id")); title = _tidy(row.get("name" if entity == "artist" else "title"))
        if not mbid or not title:
            continue
        date = _tidy(row.get("first-release-date") or row.get("date"))
        releases = row.get("releases") if isinstance(row.get("releases"), list) else []
        # An MB recording may appear on many different releases. A display hint is not a match.
        releases = [r for r in releases if isinstance(r,dict) and _tidy(r.get("title"))]
        album = title if entity in ("release","release-group") else (_tidy(releases[0].get("title")) if releases else "")
        hits.append({"id":f"mb:{entity}:{mbid}", "mbid":mbid, "entity":entity,"title":title,
                     "artist":title if entity == "artist" else _credits(row), "album":album,
                     "year":int(date[:4]) if date[:4].isascii() and date[:4].isdigit() and len(date)>=4 else None,
                     "version":_tidy(row.get("disambiguation")), "source":"musicbrainz",
                     "status":"EXTERNAL_LINK", "audio_available":None,"attribution":"MusicBrainz",
                     "official_url": f"{MB}/{entity}/{mbid}"})
    try: total = int(payload.get("count", len(raw)))
    except (TypeError, ValueError): total = len(raw)
    return {"source":"musicbrainz","items":hits,"next_cursor":str(offset+len(raw)) if raw and offset+len(raw)<total else None,"total":total}


def discover(query, source="musicbrainz", limit=10, *, entity="recording", cursor=0):
    """Called on an explicit search action only; the fixed query is the only private input sent."""
    global _next_request, _blocked_until
    if source != "musicbrainz" or entity not in ENDPOINTS:
        raise ProviderError("Источник или тип сущности не разрешён.")
    if not isinstance(query,str) or not 1 <= len(query.strip()) <= 200:
        raise ProviderError("Введите от 1 до 200 символов.")
    query = _tidy(query, 200)
    try: limit, offset = int(limit), int(cursor or 0)
    except (ValueError,TypeError): raise ProviderError("Неверная страница поиска.") from None
    if not 1 <= limit <= 50 or not 0 <= offset <= 10000:
        raise ProviderError("Неверная страница поиска.")
    contact = _contact()
    if not contact:
        raise ProviderError("Внешний поиск выключен: нужен контакт владельца для MusicBrainz.", 503, "source_disabled")
    key = (query.casefold(), entity, limit, offset)
    url = f"{MB}/ws/2/{entity}/?" + parse.urlencode({"fmt":"json","query":query,"dismax":"true","limit":limit,"offset":offset})
    # One shared limiter per Hub process. Don't create queues of sleeping HTTP threads.
    with _lock:
        now = time.monotonic()
        old = _cache.get(key)
        if old is not None and old[0] > now:
            _cache.move_to_end(key)
            return copy.deepcopy(old[1])
        if now < max(_next_request, _blocked_until):
            raise ProviderError("Подождите немного перед следующим запросом.", 429, "rate_limited")
        _next_request = now + 1.1
    try:
        result = _normalize(_fetch(url, contact), entity, limit, offset)
    except ProviderError as ex:
        if hasattr(ex, "wait"):
            with _lock: _blocked_until = max(_blocked_until, time.monotonic() + ex.wait)
        raise
    with _lock:
        _cache[key] = (time.monotonic()+300, result)
        _cache.move_to_end(key)
        while len(_cache)>128: _cache.popitem(last=False)
    return copy.deepcopy(result)


def album_candidates(year):
    # Release year and primary type are core fields. No local names, ratings,
    # history or user-supplied Lucene expressions are sent for this feature.
    year = min(9997,max(3,int(year)))
    return discover(f'primarytype:album AND firstreleasedate:[{year-2}-01-01 TO {year+2}-12-31]',
                    limit=30,entity='release-group')['items']
