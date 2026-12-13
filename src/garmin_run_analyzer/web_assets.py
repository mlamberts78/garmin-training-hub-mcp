from __future__ import annotations

import json
from hashlib import sha256
from importlib.resources import files

CONTENT_TYPES = {
    "dashboard.css": "text/css; charset=utf-8",
    "dashboard.js": "text/javascript; charset=utf-8",
    "route-map.js": "text/javascript; charset=utf-8",
    "vendor/leaflet/leaflet.css": "text/css; charset=utf-8",
    "vendor/leaflet/leaflet.js": "text/javascript; charset=utf-8",
    **{
        f"vendor/leaflet/images/{name}.png": "image/png"
        for name in ("layers", "layers-2x", "marker-icon", "marker-icon-2x", "marker-shadow")
    },
    "manifest.webmanifest": "application/manifest+json",
    "icon.svg": "image/svg+xml",
    "apple-touch-icon.png": "image/png",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}

_package = files("garmin_run_analyzer")
_contents = {name: _package.joinpath(name).read_bytes() for name in CONTENT_TYPES}
# One bundle fingerprint also versions URLs relative to Leaflet's stylesheet.
_bundle = sha256(b"".join(sha256(data).digest() for data in _contents.values())).hexdigest()[:12]


def asset_url(name: str) -> str:
    return f"/static/{_bundle}/{name}"


_manifest = json.loads(_contents["manifest.webmanifest"])
for _icon in _manifest["icons"]:
    _icon["src"] = asset_url(_icon["src"].removeprefix("/"))
_contents["manifest.webmanifest"] = json.dumps(
    _manifest, separators=(",", ":"), ensure_ascii=False
).encode()

ASSETS = {}
for _name, _body in _contents.items():
    _etag = f'"{sha256(_body).hexdigest()}"'
    ASSETS[f"/{_name}"] = (_body, CONTENT_TYPES[_name], _etag, "no-cache")
    if _name != "manifest.webmanifest":
        ASSETS[asset_url(_name)] = (
            _body,
            CONTENT_TYPES[_name],
            _etag,
            "public, max-age=31536000, immutable",
        )
