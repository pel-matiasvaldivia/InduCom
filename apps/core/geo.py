"""Ubicaciones y distancias.

La distancia se estima con la línea recta y un recargo por el trazado de los caminos. Si se
carga el kilometraje por ruta, se usa ése. Las localidades se ubican con Georef, el servicio
público del Estado argentino: sólo se le envían localidad y provincia.
"""

import json
import logging
import math
import re
import urllib.error
import urllib.parse
import urllib.request

from django.core.cache import cache

log = logging.getLogger(__name__)
GEOREF = "https://apis.datos.gob.ar/georef/api/localidades"
SHORT_HOSTS = {"maps.app.goo.gl", "goo.gl"}
ROAD_FACTOR = 1.2
NUMBER = r"(-?\d{1,3}\.\d+)"
PATTERNS = [re.compile(p) for p in (
    rf"!3d{NUMBER}!4d{NUMBER}",  # el punto exacto del lugar
    rf"[?&](?:q|query|ll|destination|daddr)=(?:loc:)?{NUMBER},\s*\+?{NUMBER}",
    rf"/(?:search|place|dir/)/?{NUMBER},\s*\+?{NUMBER}",
    rf"@{NUMBER},{NUMBER}",  # el centro del mapa
    rf"^\s*\(?{NUMBER}\s*[,; ]\s*{NUMBER}\)?\s*$",
)]

PLACE_ID = re.compile(r"!1s0x([0-9a-f]{16}):0x[0-9a-f]+", re.I)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _expand(url):
    """Destino de un enlace corto de Google Maps. Sólo lee la redirección: no visita el destino."""
    try:
        urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(url, method="GET"), timeout=5).close()
    except urllib.error.HTTPError as exc:
        return exc.headers.get("Location", "") if exc.code in (301, 302, 303, 307, 308) else ""
    except (OSError, ValueError) as exc:
        log.warning("No se pudo abrir el enlace de mapa: %s", exc)
    return ""


def _cell_point(cell):
    """Centro de una celda S2: así codifica Google la posición en el identificador de cada lugar."""
    lookup = ((0, 0), (0, 1), (1, 1), (1, 0)), ((0, 0), (1, 0), (1, 1), (0, 1)), ((1, 1), (1, 0), (0, 0), (0, 1)), ((1, 1), (0, 1), (0, 0), (1, 0))
    face, i, j = cell >> 61, 0, 0
    turn = face & 1
    for level in range(30):
        step = (cell >> (59 - 2 * level)) & 3
        di, dj = lookup[turn][step]
        i, j = i << 1 | di, j << 1 | dj
        turn ^= (1, 0, 0, 3)[step]
    u, v = (
        (4 * t * t - 1) / 3 if t >= 0.5 else (1 - 4 * (1 - t) ** 2) / 3
        for t in ((i + 0.5) / 2**30, (j + 0.5) / 2**30)
    )
    x, y, z = ((1, u, v), (-u, 1, v), (-u, -v, 1), (-1, -v, -u), (v, -1, -u), (v, u, -1))[face]
    return round(math.degrees(math.atan2(z, math.hypot(x, y))), 6), round(math.degrees(math.atan2(y, x)), 6)


def parse_point(text):
    """(latitud, longitud) de unas coordenadas o de un enlace de Google Maps, o None."""
    text = (text or "").strip()
    parts = urllib.parse.urlsplit(text)
    if parts.scheme == "https" and parts.hostname in SHORT_HOSTS:
        text = _expand(text)
    text = urllib.parse.unquote(text)
    for pattern in PATTERNS:
        if match := pattern.search(text):
            lat, lon = map(float, match.groups())
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return lat, lon
    # Los enlaces compartidos desde el teléfono sólo traen el identificador del lugar. Su posición
    # es aproximada (hasta unos 3 km): alcanza para estimar un flete, no para marcar el sitio exacto
    if (match := PLACE_ID.search(text)) and int(match[1], 16) >> 61 < 6:
        return _cell_point(int(match[1], 16))
    return None


def locate_city(city, province=""):
    """Centro de una localidad argentina, o None. Las respuestas quedan guardadas."""
    city, province = city.strip(), province.strip()
    if not city:
        return None
    key = "geo:" + urllib.parse.quote(f"{city}|{province}".lower())[:200]
    saved = cache.get(key)
    if saved is not None:
        return tuple(saved) or None
    params = {"nombre": city, "max": 1, **({"provincia": province} if province else {})}
    try:
        with urllib.request.urlopen(f"{GEOREF}?{urllib.parse.urlencode(params)}", timeout=4) as response:
            found = json.load(response)["localidades"]
        point = (float(found[0]["centroide"]["lat"]), float(found[0]["centroide"]["lon"])) if found else ()
        cache.set(key, point, 30 * 86400 if point else 86400)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("Georef no respondió: %s", exc)
        cache.set(key, (), 900)
        point = ()
    return point or None


def straight_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))
