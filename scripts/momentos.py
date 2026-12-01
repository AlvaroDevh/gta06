#!/usr/bin/env python3
"""
Acha e ranqueia os MOMENTOS candidatos a corte de uma live, sem IA paga.

Combina sinais que já existem em jobs/<job>/:
  - chat.jsonl / chat_live.jsonl : velocidade do chat e mensagens de reação (kkk, LUL, PogChamp...)
  - transcricao.json             : energia da voz (grito), risada e exclamações no texto, densidade de fala
  - picos.txt                    : barulho alto sem fala (explosão, risada)

Cada sinal é comparado com o NORMAL DAQUELE TRECHO (mediana móvel), não com a live inteira: assim uma live que
esquenta no final, ou um chat que cresce ao longo da noite, não "apaga" os bons momentos do começo.

  python scripts/momentos.py jobs/J            -> imprime os 15 melhores momentos
"""
import bisect, json, os, re, sys

import numpy as np

RISO = re.compile(r"(kkk|(?:k+a+){3,}|(?:a+k+){3,}|(?:k+s+){2,}|haha|hehe|rsrs|lul|kekw|omegalul|lmao|\blol\b|😂|🤣|xd\b|jaja)", re.I)
HYPE = re.compile(r"(pog|poggers|letsgo|let'?s go|vamo+|bora+|caralho|carai|mds|meu deus|absurdo|insano|brabo|monstro|"
                  r"\bclipa?\b|\bw+\b|\bgg+\b|\bez\b|🔥|😱|😮|🤯|!!+|nossa|que isso|pqp)", re.I)
TRISTE = re.compile(r"(\bf+\b|\brip\b|\bno{3,}\b|ohno|sadge|😭|💀|\bperdeu\b|\bmorreu\b)", re.I)
# fala do streamer que costuma vir junto de um bom momento
REACAO_FALA = re.compile(r"(meu deus|n[aã]o acredito|socorro|caramba|caralho|porra|que isso|n[aã]o pode|n[aã]o [eé] poss[ií]vel|"
                         r"olha (isso|s[oó])|mano[,!]|velho[,!]|gente|para[, ]|calma|c[aâ]ndido|aaa+|ahh+|uau|nossa|"
                         r"morri|morreu|ganhei|perdi|consegui|acabou|explodi|pegou|pegaram|fui preso|me mataram)", re.I)
RISADA_FALA = re.compile(r"(kkk|haha|ha ha|rs rs|hehe|\b(ah ){2,}|\b(ha ){2,})", re.I)


def _mediana_movel(x, janela_s, passo=5):
    """mediana móvel rápida: calcula a cada `passo` segundos e interpola."""
    n = len(x)
    if n == 0:
        return x
    xs = x[::passo]
    w = max(3, int(janela_s / passo) | 1)
    pad = w // 2
    p = np.pad(xs, pad, mode="edge")
    med = np.median(np.lib.stride_tricks.sliding_window_view(p, w), axis=1)
    return np.interp(np.arange(n), np.arange(0, n, passo)[: len(med)], med)


def _suave(x, k):
    k = max(1, int(k))
    return np.convolve(x, np.ones(k) / k, mode="same")


def _z(x, base_janela=300):
    """quantas 'vezes acima do normal local'. Robusto a picos: usa mediana e MAD móveis."""
    med = _mediana_movel(x, base_janela)
    dev = _mediana_movel(np.abs(x - med), base_janela)
    return (x - med) / (1.4826 * dev + 0.35 * np.maximum(med, 0) + 1e-3)


def carregar(pasta):
    tr = json.load(open(os.path.join(pasta, "transcricao.json"), encoding="utf-8"))
    meta = {}
    mp = os.path.join(pasta, "meta.json")
    if os.path.isfile(mp):
        meta = json.load(open(mp, encoding="utf-8"))
    off = float(meta.get("offset") or 0.0)
    chat = []
    cj = os.path.join(pasta, "chat.jsonl")
    if os.path.isfile(cj):
        chat = [json.loads(l) for l in open(cj, encoding="utf-8") if l.strip()]
        chat = [{"t": float(m["t"]), "m": m.get("m", "")} for m in chat]
    else:
        cl, lj = os.path.join(pasta, "chat_live.jsonl"), os.path.join(pasta, "live.json")
        if os.path.isfile(cl) and os.path.isfile(lj):
            info = json.load(open(lj, encoding="utf-8"))
            ini = info.get("inicio_live_ts") or (info.get("fim_captura_ts", 0) - (meta.get("duracao") or 0))
            for l in open(cl, encoding="utf-8"):
                if l.strip():
                    m = json.loads(l)
                    chat.append({"t": float(m["ts"]) - ini, "m": m.get("m", "")})
    picos = []
    pp = os.path.join(pasta, "picos.txt")
    if os.path.isfile(pp):
        for l in open(pp, encoding="utf-8"):
            m = re.match(r"\[(?:(\d+):)?(\d+):(\d+)-(?:(\d+):)?(\d+):(\d+)\] volume ([\d.]+)", l)
            if m:
                h1, m1, s1, h2, m2, s2, v = m.groups()
                a = int(h1 or 0) * 3600 + int(m1) * 60 + int(s1)
                b = int(h2 or 0) * 3600 + int(m2) * 60 + int(s2)
                picos.append((a, b, float(v)))
    dur = float(meta.get("duracao") or 0) or (max(s["end"] for s in tr) if tr else 0)
    dur = max(dur + off, max([s["end"] for s in tr] + [0]), max([m["t"] for m in chat] + [0]))
    return {"segs": tr, "chat": chat, "picos": picos, "dur": dur, "meta": meta, "off": off}


def _janela(x, a, b):
    """soma de x em [t-a, t+b] para cada segundo t."""
    c = np.concatenate([[0], np.cumsum(x)])
    n = len(x)
    i = np.arange(n)
    return c[np.clip(i + b, 0, n)] - c[np.clip(i - a, 0, n)]


def _rank(x):
    """posição percentual de cada valor dentro da própria live (0 a 1)."""
    return (np.argsort(np.argsort(x)) + 1) / max(len(x), 1)


# Pesos achados por regressão logística nos 66 cortes que o Claude escolheu em 22 blocos de 20 min
# (validação cruzada: 1 bloco de fora de cada vez). Ver scripts/avaliar_momentos.py.
PESOS_COM_CHAT = {"chat": 0.80, "reacao": 0.55, "riso": 0.45, "en_media": 0.15, "en_alta": 0.60, "texto": 0.35, "rfala": 0.25}
PESOS_SEM_CHAT = {"en_alta": 0.67, "en_media": 0.23, "texto": 0.43, "rfala": 0.32}


def sinais(d):
    """-> dict de arrays (1 valor por segundo) e o score final.
    Cada sinal é a SOMA bruta numa janela de ~40 s (um corte tem ~1 minuto), transformada em posição percentual
    dentro da live. (Testei normalizar pelo 'normal local' e piorou: sequências inteiras de momentos bons sumiam.)"""
    n = int(d["dur"]) + 2
    S = {}
    tem_chat = len(d["chat"]) >= 40
    if tem_chat:
        cont, reac, riso = np.zeros(n), np.zeros(n), np.zeros(n)
        for m in d["chat"]:
            i = int(m["t"])
            if 0 <= i < n:
                cont[i] += 1
                if RISO.search(m["m"]):
                    riso[i] += 1
                if RISO.search(m["m"]) or HYPE.search(m["m"]) or TRISTE.search(m["m"]):
                    reac[i] += 1
        # o chat reage alguns segundos DEPOIS do momento: olha [t-20, t+40]
        S["chat"], S["reacao"], S["riso"] = _janela(cont, 20, 40), _janela(reac, 20, 40), _janela(riso, 20, 40)
        if n > 2700:  # live longa: o chat cresce e encolhe ao longo da noite; compara com a hora em volta
            base = _mediana_movel(S["chat"], 1200) + 1e-3
            for k in ("chat", "reacao", "riso"):
                S[k] = S[k] / base
    en, alto, txt, rf = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
    for s in d["segs"]:
        a, b = max(int(s["start"]), 0), min(int(s["end"]) + 1, n)
        if a >= b:
            continue
        e = float(s.get("energia", 0))
        en[a:b] = np.maximum(en[a:b], e)
        alto[a:b] = np.maximum(alto[a:b], 1.0 if e >= 0.85 else 0.0)
        t = s["text"]
        txt[a:b] = np.maximum(txt[a:b], (2.0 if RISADA_FALA.search(t) else 0) + min(t.count("!"), 3) * 0.6)
        rf[a:b] = np.maximum(rf[a:b], 1.0 if REACAO_FALA.search(t) else 0.0)
    S["en_media"], S["en_alta"] = _janela(en, 20, 20), _janela(alto, 20, 20)
    S["texto"], S["rfala"] = _janela(txt, 20, 20), _janela(rf, 20, 20)
    W = PESOS_COM_CHAT if tem_chat else PESOS_SEM_CHAT
    # só vale o trecho que foi realmente analisado (falas): fora dele a nota é zero
    lo = max(int(min((s["start"] for s in d["segs"]), default=0)) - 5, 0)
    hi = min(int(max((s["end"] for s in d["segs"]), default=n)) + 5, n)
    score = np.zeros(n)
    for k, w in W.items():
        score[lo:hi] += _rank(S[k][lo:hi]) * w
    S["score"] = score / sum(W.values())
    S["tem_chat"] = tem_chat
    return S


def candidatos(d, S, k=12, sep=60):
    """melhores picos do score, separados por >= sep segundos. Devolve lista de dicts ordenada por nota (0-1)."""
    sc = _suave(S["score"], 15)
    esc = []
    for i in np.argsort(-sc):
        if all(abs(int(i) - e["t"]) >= sep for e in esc):
            esc.append({"t": int(i), "nota": float(sc[i])})
        if len(esc) >= k:
            break
    return esc


def fmt(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


if __name__ == "__main__":
    d = carregar(sys.argv[1])
    S = sinais(d)
    for c in candidatos(d, S, 15):
        print(f"{fmt(c['t'])}  nota {c['nota']:.2f}")
