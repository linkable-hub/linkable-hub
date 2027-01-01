# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The map service behind the satellite view of the network map: which ones there are, and what the user may type instead.

Nothing here asks a service. The user's browser does, from a frame that may reach the chosen host and nothing else (FRAME). The add-on only keeps the choice.
A source is {"preset": name} or {"url": address, "credit": text}. An address has {z}, {x} and {y}, or {bbox} and {size} (Web Mercator, EPSG:3857).
"""
import base64
import hashlib
import ipaddress
import re
import urllib.parse

LEVELS = 22                      # the page never zooms in further (satellite.js)
ADDRESS_MAX, CREDIT_MAX = 600, 200
AREAS = "?bbox={bbox}&bboxSR=3857&imageSR=3857&size={size},{size}&format=jpg&f=image"       # one picture for any area, from an ArcGIS server
# Only services whose own pages say that their pictures are free to use. addon/DOCS.md, "Satellite map", has the sources. Esri and Google are left out: they ask for a contract.
# layers: address, first and last zoom level of its own pictures. The page enlarges the last ones beyond that. boxes: west, south, east, north; nothing is asked for outside.
PRESETS = {
    "usgs": {"name": "U.S. Geological Survey", "about": "United States. Sharp enough for houses and large trees.",
             "credit": "Map services and data available from U.S. Geological Survey, National Geospatial Program.",
             "layers": [["https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}", 0, 16],
                        ["https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/exportImage" + AREAS, 17, 18]],
             "boxes": [[-180, 15, -64, 72], [144, 13, 147, 21], [-171.5, -15, -168, -10.5]]},
    # Its rules (operations.osmfoundation.org/policies/tiles): this address, the credit with its link, and no hidden Referer. So "named" lets the browser send where the page is, without a path.
    "osm": {"name": "OpenStreetMap", "about": "The whole world. A drawn map, no photos: streets, and in many places the houses.", "drawn": True, "named": True,
            "credit": "\u00a9 OpenStreetMap contributors", "terms": "https://www.openstreetmap.org/copyright",
            "layers": [["https://tile.openstreetmap.org/{z}/{x}/{y}.png", 0, 19]], "boxes": None},
}
OSM = {"tile.openstreetmap.org", "a.tile.openstreetmap.org", "b.tile.openstreetmap.org", "c.tile.openstreetmap.org"}
OURS = {"localhost", "supervisor", "hassio", "homeassistant", "homeassistant.local"}
SUPERVISOR = ipaddress.IPv4Network("172.30.32.2/23", strict=False)
HOST = re.compile(r"(?=.{1,253}(:|$))[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*(:[0-9]{1,5})?")
SAFE = re.compile(r"[A-Za-z0-9\-._~:/?@!$&()*+,;=%{}]+")          # no quotes, spaces, < > # or \

SCRIPT = """
const MOST = 8000000;        // bytes of one picture
onmessage = ({data, ports, source}) => {
  const [port] = ports, running = new Map();
  if (source !== parent || data !== "pictures" || !port) return;
  onmessage = null;
  port.onmessage = async ({data: {id, url, named}}) => {
    if (!url) { running.get(id)?.abort(); return; }
    const ends = new AbortController(), timer = setTimeout(() => ends.abort(), 40000);
    running.set(id, ends);
    let picture = null, status = 0;
    try {
      const answer = await fetch(url, {credentials: "omit", referrerPolicy: named ? "strict-origin" : "no-referrer", signal: ends.signal});
      status = answer.status;
      if (answer.ok && /^image[/]/i.test(answer.headers.get("Content-Type") || "") && !(answer.headers.get("Content-Length") > MOST)) picture = await answer.blob();
      if (picture?.size > MOST) picture = null;
    } catch { picture = null; status = 0; }
    clearTimeout(timer);
    running.delete(id);
    port.postMessage({id, status, picture});
  };
  port.postMessage({ready: true});
};
"""
FRAME = f'<!DOCTYPE html><meta charset="utf-8"><title>Map pictures</title><script>{SCRIPT}</script>'
INLINE = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()


class BadSource(ValueError):
    """The text is shown to the user."""


def _host(address):
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != "https":
        raise BadSource("The address has to start with https://.")
    if not HOST.fullmatch(parts.netloc) or parts.port == 0:             # also no user name and no password
        raise BadSource("The name of the server in this address is not right.")
    name = parts.hostname
    if name in OURS or name.endswith((".localhost", ".local.hass.io")):
        raise BadSource("This is not a map service, but this computer or Home Assistant.")
    if re.fullmatch(r"[0-9]+|0x[0-9a-f]*", name.rsplit(".", 1)[-1]):          # browsers read these as a number address, in many spellings. Only the usual one is taken
        try:
            ip = ipaddress.IPv4Address(name)
        except ValueError:
            raise BadSource("The name of the server in this address is not right.") from None
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved or ip in SUPERVISOR:
            raise BadSource("This is not a map service, but this computer or Home Assistant.")
    return parts.netloc


def _near(host):
    """Whether this is a server in the user's own network."""
    name = host.split(":")[0]
    try:
        return ipaddress.IPv4Address(name).is_private
    except ValueError:
        return "." not in name or name.endswith((".local", ".lan", ".home.arpa", ".internal"))


def custom(address, credit):
    """The source for what the user typed: a map address with {z}, {x} and {y}, or a WMS address with its layers."""
    if type(address) is not str or type(credit) is not str:
        raise BadSource("Unexpected fields.")
    address, credit = address.strip(), " ".join(credit.split())
    if not credit or len(credit) > CREDIT_MAX or not credit.isprintable():
        raise BadSource(f"Write whose pictures these are, with at most {CREDIT_MAX} characters. Most services tell the exact words.")
    if len(address) > ADDRESS_MAX or not SAFE.fullmatch(address):
        raise BadSource("This is not an address that the map can use.")
    names = re.findall(r"\{([^{}]*)\}", address)
    if "s" in names:
        raise BadSource("Put a letter in place of {s}, for example a.")
    try:
        parts = urllib.parse.urlsplit(address)
        address = parts._replace(scheme=parts.scheme.lower(), netloc=parts.netloc.lower()).geturl()
        _host(address)
        if (parts := urllib.parse.urlsplit(address)).hostname in OSM and parts.port in (None, 443):
            return {"preset": "osm"}                    # typed by hand it would come without what its rules ask for, and be blocked
    except ValueError as err:
        raise err if isinstance(err, BadSource) else BadSource("This is not an address that the map can use.") from None
    if sorted(names) == ["x", "y", "z"]:
        if re.search(r"[{}]", re.sub(r"\{[xyz]\}", "", address)):
            raise BadSource("This is not an address that the map can use.")
        return {"url": address, "credit": credit}
    if re.search(r"[{}]", address):
        raise BadSource("The address needs {z}, {x} and {y}, each once, and nothing else in braces.")
    given = urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query, keep_blank_values=True)
    if not any(k.lower() == "layers" and v for k, v in given):
        raise BadSource("The address needs {z}, {x} and {y}. A WMS address needs layers=, with the name of the layer.")
    ours = {"service": "WMS", "request": "GetMap", "version": "1.1.1", "srs": "EPSG:3857", "styles": "", "format": "image/jpeg"}
    ours.update({k.lower(): v for k, v in given if k.lower() in ("styles", "format")})
    rest = [(k, v) for k, v in given if k.lower() not in (*ours, "crs", "bbox", "width", "height")]
    query = urllib.parse.urlencode([*rest, *ours.items()], quote_via=urllib.parse.quote)
    return {"url": urllib.parse.urlsplit(address)._replace(query="").geturl() + f"?{query}&width={{size}}&height={{size}}&bbox={{bbox}}", "credit": credit}


def good_source(value):
    """Whether a saved source is one that this module made."""
    if type(value) is not dict:
        return False
    if set(value) == {"preset"}:
        return type(value["preset"]) is str and value["preset"] in PRESETS
    if set(value) != {"url", "credit"} or type(value["url"]) is not str or type(value["credit"]) is not str:
        return False
    try:
        bare = re.sub(r"\{(bbox|size)\}", "0", value["url"])
        return custom(bare, value["credit"]) == value
    except BadSource:
        return False


def view(source):
    """For the page. None if there is none."""
    if not source:
        return None
    if "preset" in source:
        return {"id": source["preset"], "near": False, **{k: v for k, v in PRESETS[source["preset"]].items() if k != "about"}}
    return {"id": "own", "near": _near(_host(source["url"])), "name": _host(source["url"]), "credit": source["credit"], "layers": [[source["url"], 0, 19]], "boxes": None}


def hosts(source):
    """The servers that the page asks with this source."""
    return sorted({_host(url) for url, *_ in view(source)["layers"]}) if source else []


def choices():
    return [{"id": i, "name": p["name"], "about": p["about"], "named": p.get("named", False), "hosts": sorted(OSM) if i == "osm" else []} for i, p in PRESETS.items()]


def frame_policy(source):
    """The Content-Security-Policy of the frame, which may ask the hosts of this source and nobody else.

    It has no origin, so nothing in it can touch the add-on's page. But browsers send no Referer from there. So the frame keeps its origin for a service that needs one ("named"): only for our own
    presets, never for an address that the user typed. Its script is still ours alone, and it still reaches this one service."""
    about = view(source)
    return f"default-src 'none'; script-src 'sha256-{INLINE}'; connect-src {' '.join(f'https://{h}' for h in hosts(source))}; base-uri 'none'; form-action 'none'; frame-ancestors 'self'{'' if about.get('named') else '; sandbox allow-scripts'}"
