# Verwendete Bibliotheken

Im Repository wird nichts mitgeliefert, die Pakete werden über `requirements.txt` installiert (Web-Fassung: siehe unten). Alle Lizenzen sind mit GPL-3.0 vereinbar.

| Paket | Lizenz |
| :--- | :--- |
| NumPy | BSD-3-Clause |
| SciPy | BSD-3-Clause |
| OpenCV (`opencv-python-headless`) | Apache-2.0 |
| Shapely | BSD-3-Clause |
| Numba | BSD-2-Clause |
| Pillow | MIT-CMU (HPND) |
| Phosphor Icons (lokale Inline-SVGs in `studio/index.html`) | MIT |

Nicht verwendet und nicht enthalten: das Fächermodell „Anaxa Folding Fan" (MakerWorld, eigene Lizenz) und `rembg`/`u2net` (nur getestet, nicht eingebaut).

## In der Web-Fassung mitgeliefert (Ordner `pyodide/` der veröffentlichten Seite)

| Bestandteil | Lizenz | Lizenztext / Quellcode |
| :--- | :--- | :--- |
| Pyodide 314.0.0 | MPL-2.0 | `licenses/MPL-2.0.txt`, https://github.com/pyodide/pyodide |
| CPython (inkl. `python_stdlib.zip`) | PSF-2.0 | `licenses/PYTHON-PSF.txt`, https://github.com/python/cpython |
| Emscripten-Laufzeit | MIT / NCSA | https://github.com/emscripten-core/emscripten/blob/main/LICENSE |
| NumPy 2.4.3 | BSD-3-Clause | im Wheel enthalten, https://github.com/numpy/numpy |
| SciPy 1.17.1 (mit OpenBLAS, BSD-3-Clause) | BSD-3-Clause | im Wheel enthalten, https://github.com/scipy/scipy |
| Shapely 2.1.2 | BSD-3-Clause | im Wheel enthalten, https://github.com/shapely/shapely |
| GEOS (in Shapely) | LGPL-2.1 | `licenses/GEOS-LGPL-2.1.txt`, https://github.com/libgeos/geos |
| OpenCV 4.11.0 | Apache-2.0 | im Wheel enthalten (inkl. `LICENSE-3RD-PARTY.txt`), https://github.com/opencv/opencv |

Die Bibliotheken werden unverändert weitergegeben, so wie von Pyodide gebaut.

## Phosphor Icons (MIT)

Copyright (c) 2020 Phosphor Icons

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
