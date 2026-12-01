#!/usr/bin/env python3
"""
Junta as partes analisadas em paralelo (jobs/J-p1, J-p2...) num único job jobs/J, pronto para selecionar e renderizar.

  juntar_partes.py --job J

transcricao.json (tempos já em horário do vídeo todo), picos.txt e transcricao.txt são concatenados em ordem;
meta.json vem da primeira parte, com offset 0 (o renderizar usa o horário absoluto do VOD).
"""
import argparse, glob, json, os, re


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    a = ap.parse_args()
    partes = sorted(glob.glob(os.path.join("jobs", f"{a.job}-p[0-9]*")), key=lambda p: int(re.search(r"-p(\d+)$", p).group(1)))
    if not partes:
        print("sem partes para juntar (análise numa parte só)")
        return
    destino = os.path.join("jobs", a.job)
    os.makedirs(destino, exist_ok=True)
    segs, picos, txt, meta, fim = [], [], [], None, 0.0
    for p in partes:
        tj = os.path.join(p, "transcricao.json")
        if os.path.isfile(tj):
            segs += json.load(open(tj, encoding="utf-8"))
        for nome, lista in (("picos.txt", picos), ("transcricao.txt", txt)):
            f = os.path.join(p, nome)
            if os.path.isfile(f):
                lista += open(f, encoding="utf-8").read().splitlines()
        mj = os.path.join(p, "meta.json")
        if os.path.isfile(mj):
            m = json.load(open(mj, encoding="utf-8"))
            meta = meta or m
            fim = max(fim, float(m.get("duracao") or 0))
    segs.sort(key=lambda s: s["start"])
    json.dump(segs, open(os.path.join(destino, "transcricao.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    open(os.path.join(destino, "picos.txt"), "w", encoding="utf-8").write("\n".join(picos) + "\n")
    open(os.path.join(destino, "transcricao.txt"), "w", encoding="utf-8").write("\n".join(txt) + "\n")
    meta = dict(meta or {})
    meta["offset"] = 0.0
    meta["duracao"] = fim or (segs[-1]["end"] if segs else 0)
    meta["partes"] = [os.path.basename(p) for p in partes]
    json.dump(meta, open(os.path.join(destino, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"JUNTADO {len(partes)} partes: {len(segs)} falas -> {destino}")


if __name__ == "__main__":
    main()
