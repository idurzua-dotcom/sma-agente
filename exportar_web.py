#!/usr/bin/env python3
"""Exporta el índice local (snifa.db) al JSON compacto que usa el buscador web.

    python3 exportar_web.py [ruta_salida.json]
"""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

db = Path(__file__).with_name("snifa.db")
salida = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("web") / "snifa-datos.json")
con = sqlite3.connect(db)

exp_rows = con.execute(
    "SELECT id, expediente, fecha_inicio, fecha_termino, estado, titular, unidad_fiscalizable, "
    "categoria, region, multa_total FROM expedientes ORDER BY fecha_inicio DESC, expediente").fetchall()
idx = {r[0]: i for i, r in enumerate(exp_rows)}

tablas = {"inf": [], "ins": [], "san": []}
pos = {k: {} for k in tablas}


def ref(tabla, valor):
    valor = valor or ""
    if valor not in pos[tabla]:
        pos[tabla][valor] = len(tablas[tabla])
        tablas[tabla].append(valor)
    return pos[tabla][valor]


CLAS = {"Leves": 0, "Graves": 1, "Gravísimas": 2}
hechos = []
for eid, n, hecho, ins, inf, cl, san, multa in con.execute(
        "SELECT expediente_id, n, hecho, instrumento, infraccion, clasificacion, sancion, multa_uta "
        "FROM hechos ORDER BY expediente_id, CAST(n AS INTEGER)"):
    hechos.append([idx[eid], n, hecho, ref("ins", ins), ref("inf", inf), CLAS.get(cl, -1),
                   ref("san", san), multa])

salida.parent.mkdir(parents=True, exist_ok=True)
with open(salida, "w", encoding="utf-8") as f:
    f.write('{"generado":%s,\n' % json.dumps(datetime.now().strftime("%Y-%m-%d")))
    for k, v in tablas.items():
        f.write('"%s":%s,\n' % (k, json.dumps(v, ensure_ascii=False)))
    f.write('"exp":[\n' + ",\n".join(json.dumps(list(r), ensure_ascii=False) for r in exp_rows) + "],\n")
    f.write('"h":[\n' + ",\n".join(json.dumps(r, ensure_ascii=False) for r in hechos) + "]}\n")
print(f"{salida}: {len(exp_rows)} expedientes, {len(hechos)} hechos, {salida.stat().st_size / 1e6:.1f} MB")
