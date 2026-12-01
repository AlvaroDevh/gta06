#!/usr/bin/env python3
"""
Revisão AUTOMÁTICA do rascunho da legenda (no lugar da revisão do Claude), para o fluxo 100% automático.

  legenda_auto.py <bruto.json> <editado.json>

Medi nos 69 cortes que o Claude revisou: ele mexe em só 1,3% das palavras (apaga) e 2,1% (troca), mas reduz as vozes de
2,9 para 1,8 por corte e junta ~20% dos blocos. É isso que este script faz sozinho:
  1. no máximo 2 vozes (a que mais fala = normal; a segunda só se falar o bastante, em itálico com travessão);
  2. apaga fragmento minúsculo de baixa confiança (ruído, "tt", "jay");
  3. junta bloco muito curto com o vizinho do mesmo falante (ninguém fica menos de ~0,6 s na tela);
  4. não deixa a posição da legenda "pular" por um bloco só.
As palavras ficam como o Whisper ouviu (o Claude as corrigia à mão em ~2% dos casos).
"""
import json, sys


def revisar(bruto):
    blocos = [dict(b) for b in bruto.get("blocos", [])]
    pal = bruto.get("palavras", [])
    if not blocos:
        return {"blocos": []}

    def conf(b):
        ws = [w for w in pal if w["s"] >= b["de"] - 0.05 and w["e"] <= b["ate"] + 0.05]
        return (sum(w.get("p", 1.0) for w in ws) / len(ws)) if ws else 1.0

    # 1) no máximo 2 vozes
    cont = {}
    for b in blocos:
        cont[b["f"]] = cont.get(b["f"], 0) + len(b["texto"].split())
    total = sum(cont.values()) or 1
    ordem = sorted(cont, key=lambda k: -cont[k])
    principal = ordem[0]
    segunda = ordem[1] if len(ordem) > 1 and cont[ordem[1]] / total >= 0.15 else None
    ultimo = principal
    for b in blocos:
        if b["f"] == principal:
            novo = 1
        elif segunda is not None and b["f"] == segunda:
            novo = 2
        else:  # voz rara: assume a do bloco anterior (conversa em andamento)
            novo = ultimo
        b["f"] = novo
        ultimo = novo
    # 2) tira fragmentos pequenos de baixa confiança
    blocos = [b for b in blocos if not (len(b["texto"].split()) <= 2 and conf(b) < 0.45)
              and conf(b) >= 0.30]
    # 3) junta blocos curtíssimos com o vizinho do mesmo falante
    i = 0
    while i < len(blocos):
        b = blocos[i]
        curto = (b["ate"] - b["de"] < 0.6) or len(b["texto"]) < 7
        if curto:
            for j in (i + 1, i - 1):
                if 0 <= j < len(blocos) and blocos[j]["f"] == b["f"]:
                    v = blocos[j]
                    a, c = (b, v) if j > i else (v, b)
                    junto = a["texto"] + " " + c["texto"]
                    gap = c["de"] - a["ate"]
                    if len(junto) <= 28 and 0 <= gap <= 0.8:
                        a["texto"], a["ate"] = junto, c["ate"]
                        a.setdefault("pos", c.get("pos"))
                        del blocos[max(i, j)]
                        i = max(min(i, j) - 1, 0)
                        break
            else:
                i += 1
                continue
            continue
        i += 1
    # 4) posição estável: um bloco isolado com posição diferente dos dois vizinhos iguais acompanha os vizinhos
    for i in range(1, len(blocos) - 1):
        a, b, c = blocos[i - 1], blocos[i], blocos[i + 1]
        if a.get("pos") is not None and a.get("pos") == c.get("pos") != b.get("pos"):
            b["pos"] = a["pos"]
    saida = []
    for b in blocos:
        o = {"f": b["f"], "texto": b["texto"]}
        if b.get("pos") is not None:
            o["pos"] = b["pos"]
        saida.append(o)
    return {"blocos": saida}


if __name__ == "__main__":
    bruto = json.load(open(sys.argv[1], encoding="utf-8"))
    ed = revisar(bruto)
    json.dump(ed, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"AUTO_REVISADO {len(bruto.get('blocos', []))} -> {len(ed['blocos'])} blocos, "
          f"{len({b['f'] for b in ed['blocos']})} voz(es)")
