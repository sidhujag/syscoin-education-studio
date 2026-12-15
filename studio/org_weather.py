"""Current airport temperatures from NOAA. The caller must authorize public lookup first.

Only fixed NOAA URLs are requested. City matching,
language choice and unit conversion are local. No background refresh or disk cache.
See https://aviationweather.gov/data/api/#cache .
"""
import csv
from datetime import datetime
import gzip
from http.client import HTTPSConnection, HTTPException
import io
import json
import math
import re
from threading import Lock
import time
from typing import NamedTuple
import unicodedata
import zlib

from . import org_public


_EN = re.compile(
    r"(?:(?:can|could|would) you )?(?:please )?"
    r"(?:(?:(?:what is|what's|whats|check|tell me|give me|what) )?(?:the )?(?:current )?"
    r"temp(?:erature)?(?: is it)?(?: outside)?(?: right now| currently| today)? (?:in|for)|"
    r"how (?:hot|cold|warm) is it(?: right now)? in) (.+?)"
    r"(?:,? (?:right now|now|currently|today))?(?: in (?:degrees )?(celsius|fahrenheit))?(?:,? please)?")
_ES = re.compile(
    r"(?:puedes )?(?:por favor )?(?:que temperatura (?:hace|hay)|"
    r"(?:(?:cual es|dime|consulta) )?(?:la )?temperatura(?: actual)?) (?:en|para) (.+?)"
    r"(?:,? (?:ahora mismo|ahora|actualmente|hoy))?(?: en (?:grados )?(celsius|fahrenheit))?(?:,? por favor)?")
_EXCLUDE = re.compile(
    r"\b(?:my|your|our|there|here|home|office|address|private|meeting|notes?|yesterday|tomorrow|"
    r"forecast|and|then|next|mi|tu|nuestra|aqui|alli|casa|manana|ayer|pronostico|tambien)\b")


def _normalize(text):
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                            if not unicodedata.combining(c)).replace("’", "'").split())


def _request(query):
    if not isinstance(query, str) or len(query) > 180 or not query.isprintable():
        return None
    line = _normalize(query).lstrip("¿").rstrip("?! .")
    # Keep explicit temperature searches on the same no-query NOAA path.
    explicit = org_public._SEARCH.fullmatch(org_public._POLITE.sub("", line))
    if explicit:
        line = explicit[1] or explicit[2]
    for language, pattern in (("en-US", _EN), ("es-419", _ES)):
        match = pattern.fullmatch(line)
        if match:
            place, unit = match.groups()
            place = re.sub(r"\b([a-z])(?:\. ?| )([a-z])\b\.?", r"\1\2", place)
            if (not re.fullmatch(r"[^\W\d_]+(?:(?:, ?|[ '-])[^\W\d_]+)*", place)
                    or len(place.split()) > 10 or _EXCLUDE.search(place)):
                return None
            return language, place, unit == "fahrenheit"


def supports(query):
    """Pure intent check. Never fetch data while routing a question."""
    return _request(query) is not None


# Region codes come from the directory. Accept spoken qualifiers as well.
_REGIONS = {"british columbia": "bc", "columbia britanica": "bc", "ontario": "on",
            "quebec": "qc", "alberta": "ab", "washington": "wa", "california": "ca",
            "new york": "ny", "oregon": "or", "texas": "tx", "florida": "fl"}
_COUNTRIES = {"canada": "ca", "usa": "us", "united states": "us", "estados unidos": "us",
              "uk": "gb", "united kingdom": "gb", "france": "fr", "spain": "es", "espana": "es",
              "mexico": "mx", "germany": "de", "australia": "au", "japan": "jp", "colombia": "co"}
_AIRPORT = re.compile(r"(?: (?:intl|international|arpt|airport|muni|rgnl|fld|apt|airfield))+$")


class _Station(NamedTuple):
    priority: int
    code: str
    name: str
    state: str
    country: str

    def matches(self, qualifier):
        if qualifier in _COUNTRIES:
            return _COUNTRIES[qualifier] == self.country
        if qualifier in _REGIONS:
            return _REGIONS[qualifier] == self.state
        if qualifier in (self.state, self.country):
            return True
        # A caption may omit the comma between a province and country.
        for split in re.finditer(" ", qualifier):
            region, country = qualifier[:split.start()], qualifier[split.end():]
            if (_REGIONS.get(region, region) == self.state
                    and _COUNTRIES.get(country, country) == self.country):
                return True
        return False


def _stations(raw):
    cities = {}
    for row in json.loads(raw):
        if not isinstance(row, dict):
            continue
        code = row.get("icaoId") or ""
        if (not isinstance(row.get("siteType"), list) or "METAR" not in row["siteType"]
                or not isinstance(code, str) or not re.fullmatch("[A-Z][A-Z0-9]{3}", code)
                or any(row.get(k) is not None and not isinstance(row[k], str) for k in ("site", "state", "country"))):
            continue
        site = (row.get("site") or "").split("/")[0].strip().lower()
        name = _AIRPORT.sub("", site).strip()
        state = (row.get("state") or "").lower()
        country = (row.get("country") or "").lower()
        if (not re.fullmatch(r"[\w .’'\-]{1,75}", name) or not re.fullmatch("[a-z]{2}", country)
                or not re.fullmatch("[a-z0-9]{0,3}", state)):
            continue
        priority = row.get("priority")
        station = _Station(priority if isinstance(priority, int) else 9, code, name.title(), state, country)
        cities.setdefault(_normalize(name), []).append(station)
    return cities


def _matches(place, cities):
    city, *qualifiers = [part.strip() for part in place.split(",")]
    if city not in cities:
        # Captions often omit the comma before a province or country.
        for index in reversed([m.start() for m in re.finditer(" ", city)]):
            if city[:index] in cities:
                qualifiers.insert(0, city[index+1:])
                city = city[:index]
                break
    groups = {}
    for station in sorted(cities.get(city, [])):
        if all(station.matches(q) for q in qualifiers):
            groups.setdefault((station.state, station.country), []).append(station)
    return list(groups.values())


def _observations(raw):
    readings = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
        try:
            observation = datetime.fromisoformat((row["observation_time"] or "").replace("Z", "+00:00"))
            temperature = float(row["temp_c"])
            code = row["station_id"]
            if observation.tzinfo is None or not -90 <= temperature <= 60:
                continue
            stamp = observation.timestamp()
            if stamp > readings.get(code, (0,))[0]:
                readings[code] = stamp, temperature
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return readings


_FILES = {"stations": ("stations.cache.json.gz", 86400, _stations),
          "observations": ("metars.cache.csv.gz", 60, _observations)}
_CACHE = {}
_LOCK = Lock()
_UNAVAILABLE = (OSError, HTTPException, EOFError, ValueError, TypeError, KeyError, AttributeError,
                OverflowError, csv.Error, zlib.error, RecursionError)


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


def _download(filename, deadline):
    conn = HTTPSConnection("aviationweather.gov", timeout=_remaining(deadline))
    try:
        conn.request("GET", "/data/cache/" + filename, headers={"User-Agent": "Syscoin-Studio-Weather/1.0"})
        conn.sock.settimeout(_remaining(deadline))
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError("No weather data")
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Oversize weather file")
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            raw = stream.read(8_000_001)
        if len(raw) > 8_000_000:
            raise ValueError("Oversize weather data")
        return raw
    finally:
        conn.close()


def _data(kind, deadline):
    filename, ttl, parse = _FILES[kind]
    if not _LOCK.acquire(timeout=_remaining(deadline)):
        raise TimeoutError
    try:
        until, records = _CACHE.get(kind, (0, None))
        if time.monotonic() >= until:
            try:
                fresh = parse(_download(filename, deadline))
                if not fresh:
                    raise ValueError("Empty weather data")
            except _UNAVAILABLE:
                # A missed minute of reports does not invalidate an actual reading.
                # lookup still checks the observation timestamp, even on a cache hit.
                if kind == "observations" and records:
                    return records
                raise
            records = fresh
            _CACHE[kind] = time.monotonic() + ttl, records
        return records
    finally:
        _LOCK.release()


def lookup(query, *, timeout=3):
    """Return a spoken temperature or clarification, or None on a miss or stale data."""
    request = _request(query)
    if not request or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        return None
    language, place, fahrenheit = request
    spanish = language == "es-419"
    deadline = time.monotonic() + timeout
    try:
        matches = _matches(place, _data("stations", deadline))
        if not matches:
            return None
        choices = matches[0]
        # A substantially higher-priority major airport can resolve a bare name.
        # Never choose a different city just because it has a fresher report.
        rank = choices[0].priority
        if len(matches) > 1 and (rank > 2 or matches[1][0].priority - rank < 3):
            return dict(language=language, text=("¿En qué provincia, estado o país?"
                       if spanish else "Which province, state or country do you mean?"))
        readings = _data("observations", deadline)
        _remaining(deadline)
    except _UNAVAILABLE:
        return None

    for station in choices:
        code = station.code
        if code not in readings:
            continue
        stamp, degrees = readings[code]
        age = time.time() - stamp
        if not 0 <= age <= 90 * 60:
            continue
        region = station.state if station.state and station.country in {"ca", "us"} else station.country
        location = f"{station.name}, {region.upper()}"
        number = f"{(degrees * 1.8 + 32 if fahrenheit else degrees):.1f}".removesuffix(".0")
        unit = "Fahrenheit" if fahrenheit else "Celsius"
        minutes = int(age // 60)
        plural = "" if number in ("1", "-1") else "s"
        if spanish:
            when = {0: "hace menos de un minuto", 1: "hace un minuto"}.get(minutes, f"hace {minutes} minutos")
            text = f"Según NOAA, la estación {code} en {location} registró {number} grado{plural} {unit} {when}."
        else:
            when = {0: "less than a minute ago", 1: "a minute ago"}.get(minutes, f"{minutes} minutes ago")
            text = f"NOAA reported {number} degree{plural} {unit} at {location}, station {code}, {when}."
        return dict(text=text, language=language)
    return None
