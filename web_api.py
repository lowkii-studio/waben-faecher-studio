# SPDX-License-Identifier: GPL-3.0-or-later
"""Ruft die Routen von halftone_studio.py ohne Server auf (fuer Pyodide im Browser)."""
import io
import json

import halftone_studio as hs


class _Request(hs.StudioHandler):
    def __init__(self, path, body):  # bewusst ohne Socket-Initialisierung
        self.path, self.rfile = path, io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body))}
        self.out = None

    def send_json(self, obj, code=200):
        self.out = (code, "application/json", json.dumps(obj, ensure_ascii=False).encode())

    def send_bytes(self, data, ctype, filename=None, code=200):
        self.out = (code, ctype, data)


def call(method, path, body=""):
    req = _Request(path, body.encode())
    getattr(req, "do_" + method)()
    return req.out


if __name__ == "__main__":  # Selbsttest: alle Routen, die die Oberflaeche braucht
    import base64

    for p in ("/api/geometry", "/api/samples", "/api/style-info"):
        assert call("GET", p)[0] == 200, p
    img = base64.b64encode(call("GET", "/api/sample-image/van-gogh")[2]).decode()
    code, _, raw = call("POST", "/api/export-3mf", json.dumps({"imageDataUrl": "data:image/jpeg;base64," + img}))
    res = json.loads(raw)
    assert code == 200 and res["ok"], res
    assert call("GET", res["plates"][0]["url"])[2][:2] == b"PK"
    print("ok:", res["total_holes"], "Waben,", len(res["plates"]), "Platten")
