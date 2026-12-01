#!/usr/bin/env python3
"""
Mede se o ranking automático de momentos (scripts/momentos.py) acha os cortes que já foram escolhidos
(à mão ou pelo Claude) nos trabalhos antigos em jobs/*/cortes.json.

  python scripts/avaliar_momentos.py [jobs_dir]

Acerto = o momento candidato cai dentro do corte (com folga de 10 s antes e 5 s depois).
Mostra quantos cortes de referência aparecem entre os K primeiros candidatos (K = 3, 5, 8, 12).
"""
import glob, json, os, sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import momentos as M


def seg(t):
    p = [int(x) for x in str(t).split(":")]
    while len(p) < 3:
        p.insert(0, 0)
    return p[0] * 3600 + p[1] * 60 + p[2]


def baseline_energia(d, k):
    """o que já existia: os trechos com '!!' (energia mais alta), um por minuto no máximo"""
    segs = sorted(d["segs"], key=lambda s: -float(s.get("energia", 0)))
    esc = []
    for s in segs:
        t = int(s["start"])
        if all(abs(t - e) >= 60 for e in esc):
            esc.append(t)
        if len(esc) >= k:
            break
    return esc


def main(raiz):
    Ks = (3, 5, 8, 12)
    res = {"novo": {k: 0 for k in Ks}, "energia(antigo)": {k: 0 for k in Ks}, "so chat": {k: 0 for k in Ks}}
    total = jobs = 0
    for pasta in sorted(glob.glob(os.path.join(raiz, "*/"))):
        cj, tj = os.path.join(pasta, "cortes.json"), os.path.join(pasta, "transcricao.json")
        if not (os.path.isfile(cj) and os.path.isfile(tj)):
            continue
        ref = json.load(open(cj, encoding="utf-8")).get("cortes", [])
        if not ref:
            continue
        d = M.carregar(pasta)
        if d["dur"] > 3 * 3600 and not d["chat"]:
            continue  # lives longas sem chat: avaliadas à parte
        S = M.sinais(d)
        cand = [c["t"] for c in M.candidatos(d, S, max(Ks))]
        base = baseline_energia(d, max(Ks))
        so_chat = []
        if S["tem_chat"]:
            sc = M._suave(S["chat"], 15)
            for i in np.argsort(-sc):
                if all(abs(i - e) >= 60 for e in so_chat):
                    so_chat.append(int(i))
                if len(so_chat) >= max(Ks):
                    break
        jobs += 1
        for c in ref:
            a, b = seg(c["inicio"]), seg(c["fim"])
            total += 1
            for k in Ks:
                dentro = lambda lst: any(a - 10 <= t <= b + 5 for t in lst[:k])
                res["novo"][k] += dentro(cand)
                res["energia(antigo)"][k] += dentro(base)
                res["so chat"][k] += dentro(so_chat) if so_chat else 0
    print(f"{jobs} trechos avaliados, {total} cortes de referência\n")
    print(f"{'método':18s}" + "".join(f"top{k:<6d}" for k in Ks))
    for nome, r in res.items():
        print(f"{nome:18s}" + "".join(f"{r[k] / total:6.0%}  " for k in Ks))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "jobs")
