"""Generátor syntetických ukázkových dat (topografie + vrty) pro vyzkoušení pluginu.

Spuštění:  python make_sample_data.py [výstupní_složka]
Vznikne topo.csv, collar.csv, survey.csv, geology.csv, assay.csv.
V QGIS je načtěte přes  Vrstva > Přidat vrstvu > Přidat vrstvu z odděleného textu
(Geometry definition = "No geometry (attribute only table)", zapnuto "Detect field types").
"""
import csv
import math
import os
import random
import sys

UNITS = ["ALLUV", "SAND", "SHALE", "BASALT", "GRANITE"]  # od nejmladší


def topo_z(x, y):
    return 100 + 12 * math.sin(x / 140.0) + 8 * math.cos(y / 110.0) + 0.02 * x


def base_of(k, x, y):
    """Spodní hranice jednotky k (k=0..3) jako hloubka pod topografií."""
    depth = [8, 45, 95, 150][k]
    return depth + 6 * math.sin(x / 90.0 + k) + 5 * math.cos(y / 70.0 - k) + 0.04 * (x - 200) * (k + 1) / 4


def unit_at(x, y, depth):
    for k in range(4):
        if depth < base_of(k, x, y):
            return UNITS[k]
    return UNITS[4]


def main(out="."):
    rnd = random.Random(7)  # noqa: S311 – syntetická data, nejde o kryptografii
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "topo.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["X", "Y", "Z"])
        for i in range(0, 41):
            for j in range(0, 41):
                x, y = 500000 + i * 10.0, 5500000 + j * 10.0
                w.writerow([x, y, round(topo_z(x - 500000, y - 5500000) + rnd.uniform(-0.3, 0.3), 2)])
    collar, survey, geology, assay = [], [], [], []
    n = 0
    for i in range(6):
        for j in range(6):
            n += 1
            hid = "DH%03d" % n
            x = 500000 + 40 + i * 62 + rnd.uniform(-8, 8)
            y = 5500000 + 40 + j * 62 + rnd.uniform(-8, 8)
            z = topo_z(x - 500000, y - 5500000)
            collar.append([hid, round(x, 2), round(y, 2), round(z, 2)])
            dip, az = -90 + rnd.uniform(0, 12), rnd.uniform(0, 360)
            total = 190.0
            for d in range(0, int(total) + 1, 25):
                survey.append([hid, d, round(dip + 0.01 * d, 2), round(az + 0.02 * d, 2)])
            d, prev, last_from = 0.0, None, 0.0
            lx, ly = x - 500000, y - 5500000
            step = 1.0
            while d <= total:
                u = unit_at(lx, ly, d)
                if prev is None:
                    prev, last_from = u, 0.0
                if u != prev:
                    geology.append([hid, round(last_from, 2), round(d, 2), prev])
                    prev, last_from = u, d
                d += step
            geology.append([hid, round(last_from, 2), total, prev])
            for k in range(0, int(total), 2):
                u = unit_at(lx, ly, k + 1)
                base_g = {"ALLUV": 0.05, "SAND": 0.1, "SHALE": 0.6, "BASALT": 1.8, "GRANITE": 0.03}[u]
                assay.append([hid, k, k + 2, round(base_g * math.exp(rnd.gauss(0, 0.9)), 3)])
    for name, header, rows in (
            ("collar", ["HoleID", "X", "Y", "Z"], collar),
            ("survey", ["HoleID", "Depth", "Dip", "Azimuth"], survey),
            ("geology", ["HoleID", "From", "To", "Lithology"], geology),
            ("assay", ["HoleID", "From", "To", "Gold"], assay)):
        with open(os.path.join(out, name + ".csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
    print("Hotovo:", os.path.abspath(out), "(%d vrtů)" % n)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
