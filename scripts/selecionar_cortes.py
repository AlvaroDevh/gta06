#!/usr/bin/env python3
"""
Escolhe SOZINHO os melhores cortes de uma live (no lugar do Claude escrevendo o cortes.json à mão).

  selecionar_cortes.py --job J [--quantidade auto|N] [--min-s 25] [--max-s 90] [--nota-minima 6.5]
                       [--llm auto|github|gemini] [--sem-llm] [--legenda auto|rascunho|nenhuma]

Como funciona:
  1. scripts/momentos.py ranqueia a live inteira (chat, voz, risada, exclamações) e separa os candidatos;
  2. uma IA gratuita (Gemini ou GitHub Models) lê o trecho de cada candidato e decide: serve ou não? onde começa e
     termina? que título? (as mesmas regras do SKILL.md: gancho, clímax, entende-se sozinho, no máximo 90 s);
  3. os limites são ajustados para não cortar no meio da fala, cortes que se sobrepõem são descartados e sobram os
     N melhores acima da nota mínima (se a live não tem N bons momentos, entrega menos, de propósito).
Sem IA disponível (cota acabou, sem chave) usa só o ranking, com títulos genéricos.

Lê   jobs/J/transcricao.json, picos.txt, chat.jsonl (se houver), meta.json
Grava jobs/J/cortes.json, publicacao.md, selecao.md (nota, motivo e sinais de cada momento, inclusive os descartados)
"""
import argparse, collections, json, math, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import momentos as M  # noqa: E402
import seguro  # noqa: E402

SISTEMA = ("Você é editor de cortes virais de lives de games para TikTok, Shorts e Reels, e conhece bem o humor e as "
           "gírias do público brasileiro. Responda SEMPRE e SOMENTE com JSON válido.")


def hms(t):
    t = int(round(t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def ms(t):
    t = int(t)
    return f"{t // 60:02d}:{t % 60:02d}" if t < 3600 else hms(t)


# ------------------------------------------------------------------ contexto de cada candidato
def compactar_msg(m):
    """'alanzLUL alanzLUL alanzLUL' -> 'alanzLUL x3'"""
    toks = m.split()
    if len(toks) > 1:
        c = collections.Counter(toks)
        palavra, n = c.most_common(1)[0]
        if n >= max(3, len(toks) * 0.6):
            return f"{palavra} x{n}"
    return m[:50]


def resumo_chat(d, t0, t1, media_por_s):
    msgs = [m for m in d["chat"] if t0 <= m["t"] <= t1]
    if not msgs:
        return None
    cont = collections.Counter(compactar_msg(m["m"]) for m in msgs)
    reac = sum(1 for m in msgs if M.RISO.search(m["m"]) or M.HYPE.search(m["m"]) or M.TRISTE.search(m["m"]))
    vezes = (len(msgs) / max(t1 - t0, 1)) / max(media_por_s, 1e-6)
    top = "; ".join(f"{t}" for t, _ in cont.most_common(6))
    return f"chat {vezes:.1f}x o normal ({len(msgs)} msgs, {reac} de reação). Mais comuns: {top}"


def contexto(d, t, antes=50, depois=65, limite=3200):
    t0, t1 = max(0.0, t - antes), min(d["dur"], t + depois)
    linhas = []
    for s in d["segs"]:
        if s["end"] >= t0 and s["start"] <= t1:
            marca = "!! " if float(s.get("energia", 0)) >= 0.85 else ""
            linhas.append(f"[{ms(s['start'])}|{s['start']:.0f}s] {marca}{s['text']}")
    txt = "\n".join(linhas)
    return t0, t1, (txt[:limite] + " ...") if len(txt) > limite else txt


# ------------------------------------------------------------------ IA
def julgar_lote(llm, meta, lote, d, media_chat):
    partes = []
    for c in lote:
        t0, t1, txt = contexto(d, c["t"])
        c["janela"] = (t0, t1)
        chat = resumo_chat(d, t0, t1, media_chat) if d["chat"] else None
        partes.append(f"### {c['cid']}  (janela de {t0:.0f} a {t1:.0f} segundos do vídeo; ranking automático pede atenção "
                      f"perto de {c['t']} s)\n{('Sinais: ' + chat) if chat else 'Sem chat disponível.'}\n"
                      f"Transcrição (formato [mm:ss|segundos], !! = voz muito alta):\n{txt or '(sem fala reconhecida)'}")
    prompt = f"""Live de {meta.get('canal', '')}: "{meta.get('titulo', '')}".
Abaixo, {len(lote)} trechos candidatos a corte vertical (TikTok/Shorts/Reels). O ranking automático os destacou por chat,
volume de voz e risada, mas ele erra: confira o CONTEÚDO.

COMO AVALIAR (nota de 0 a 10):
- Vale muito: reação forte do streamer (susto, grito, gargalhada, raiva) junto com o chat explodindo; fail ou jogada absurda;
  plot twist; resenha engraçada; interação com chat ou convidado; história curta com começo, meio e fim.
- O corte tem que se ENTENDER SOZINHO por quem nunca viu a live. Começa 1 a 3 segundos antes do gancho, com o mínimo de contexto,
  e termina logo depois do clímax. Nunca no meio de uma frase.
- Duração de {int(ARGS.min_s)} a {int(ARGS.max_s)} segundos. Se o melhor momento cabe em 30 s, fique com 30 s; não estique com enrolação.
- Nota baixa (menos de 5): loading, espera, jogador calado, publi, leitura de doação sem graça, música de fundo tocando
  (direitos autorais), conteúdo sexual explícito, ofensa pesada, trecho que depende de contexto que o espectador não tem.
- "inicio" e "fim" são SEGUNDOS do vídeo (números), dentro da janela mostrada do candidato.

Para cada candidato responda: id, nota, inicio, fim, titulo (CAIXA ALTA, até 35 caracteres, sem emoji, sobre o que acontece),
titulo_post (até 70 caracteres, com gancho que gera curiosidade sem mentir; 1 emoji no máximo),
descricao (1 frase curta do que acontece), hashtags (3 a 4, específicas, sem #cortes), tipo (engraçado, fail, reação, história,
interação, conquista, outro) e motivo (por que é bom ou ruim, em uma frase). Se não presta: nota abaixo de 5 e motivo.

Responda: {{"avaliacoes":[{{"id":"c01","nota":8,"inicio":0,"fim":0,"titulo":"","titulo_post":"","descricao":"","hashtags":["#"],"tipo":"","motivo":""}}]}}

CANDIDATOS:
{chr(10).join(partes)}"""
    r = llm.json(prompt, 3500)
    return {str(a.get("id")): a for a in r.get("avaliacoes", []) if isinstance(a, dict)}


def vocabulario(llm, meta, d, escolhidos):
    amostra = []
    for c in escolhidos[:8]:
        _, _, txt = contexto(d, c["inicio"], 0, c["fim"] - c["inicio"], 900)
        amostra.append(txt)
    prompt = f"""Live de {meta.get('canal', '')}: "{meta.get('titulo', '')}".
Trechos transcritos automaticamente (podem ter erros):
{chr(10).join(amostra)}

Liste, em uma linha separada por vírgulas, até 14 termos que ajudam um transcritor a acertar: nome do canal e do streamer,
nome do jogo, nomes de personagens, lugares, gírias e palavras específicas que aparecem. Só o que realmente aparece.
Responda: {{"vocabulario":"termo, termo, termo"}}"""
    try:
        return str(llm.json(prompt, 400).get("vocabulario", "")).strip()
    except Exception as e:
        print(f"   vocabulário pela IA falhou ({str(e)[:80]})", flush=True)
        return ""


# ------------------------------------------------------------------ limites do corte
def ajustar(d, ini, fim, janela, min_s, max_s):
    """encaixa início/fim nas bordas das falas, respeita mínimo/máximo. Devolve (ini, fim) ou None."""
    segs = d["segs"]
    w0, w1 = janela
    ini = min(max(ini, w0 - 2), w1)
    fim = min(max(fim, ini + 5), w1 + 4)
    # início: começo da fala que contém (ou vem logo antes de) `ini`, menos 0,8 s
    ant = [s for s in segs if s["start"] <= ini + 0.7 and s["end"] >= ini - 4]
    if ant:
        ini = max(ant, key=lambda s: s["start"])["start"]
    ini = max(0.0, ini - 0.8)
    # fim: fim da fala que contém (ou vem logo depois de) `fim`, mais 0,7 s
    dep = [s for s in segs if s["end"] >= fim - 0.7 and s["start"] <= fim + 4]
    if dep:
        fim = min(dep, key=lambda s: s["end"])["end"]
    fim = min(fim + 0.7, d["dur"])
    if fim - ini > max_s:  # grande demais: tira o começo, mantém o clímax
        depois = [s for s in segs if s["start"] >= fim - max_s]
        ini = max(0.0, (depois[0]["start"] if depois else fim - max_s) - 0.8)
        if fim - ini > max_s:
            ini = fim - max_s
    if fim - ini < min_s:  # curto demais: estica o final (e o começo se preciso)
        fim = min(d["dur"], ini + min_s)
        if fim - ini < min_s:
            ini = max(0.0, fim - min_s)
    return (ini, fim) if fim - ini >= min_s * 0.8 else None


def sobrepoe(a, b, folga=15.0):  # 15 s: não entrega dois cortes da mesma cena
    return a[0] < b[1] + folga and b[0] < a[1] + folga


# ------------------------------------------------------------------ principal
def tema_hashtags(meta, extra):
    canal = re.sub(r"\W+", "", (meta.get("canal") or "").lower())
    base = ([f"#{canal}"] if canal else []) + [h if h.startswith("#") else "#" + h for h in (extra or [])]
    for h in ("#cortesdelive", "#shorts"):
        if h not in base:
            base.append(h)
    out = []
    for h in base:
        if h.lower() not in [x.lower() for x in out]:
            out.append(h)
    return out[:6]


def link_canal(meta):
    canal, plat = meta.get("canal") or "", meta.get("plataforma") or ""
    if plat == "twitch" and canal:
        return f"https://www.twitch.tv/{canal}"
    if plat == "kick" and canal:
        return f"https://kick.com/{canal}"
    return meta.get("url_original") or meta.get("url") or ""


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--quantidade", default="auto", help="auto (1 a cada ~8 min de live, entre 3 e 25) ou um número")
    ap.add_argument("--min-s", type=float, default=25.0)
    ap.add_argument("--max-s", type=float, default=90.0)
    ap.add_argument("--nota-minima", type=float, default=6.5)
    ap.add_argument("--llm", default="auto", choices=["auto", "github", "gemini"])
    ap.add_argument("--modelo-llm", default="")
    ap.add_argument("--sem-llm", action="store_true", help="só o ranking automático (sem IA)")
    ap.add_argument("--seguranca", default="familia", choices=list(seguro.NIVEIS),
                    help="filtro family friendly nos títulos, descrições e hashtags (familia | padrao | off)")
    ap.add_argument("--legenda", default="auto", choices=["auto", "rascunho", "nenhuma"],
                    help="auto = legenda automática (sem revisão); rascunho = espera a revisão do Claude; nenhuma")
    ARGS = ap.parse_args()
    a = ARGS
    pasta = os.path.join("jobs", a.job)
    d = M.carregar(pasta)
    meta = d["meta"]
    dur_min = d["dur"] / 60
    n = int(a.quantidade) if str(a.quantidade).isdigit() else max(3, min(25, round(dur_min / 8)))
    S = M.sinais(d)
    K = min(max(3 * n, 10), 60)
    cands = M.candidatos(d, S, K)
    for i, c in enumerate(cands, 1):
        c["cid"] = f"c{i:02d}"
    media_chat = (len(d["chat"]) / max(d["dur"], 1)) if d["chat"] else 0
    print(f"live de {dur_min:.0f} min | chat: {'sim (' + str(len(d['chat'])) + ' msgs)' if d['chat'] else 'não'} | "
          f"quero {n} cortes de {K} candidatos", flush=True)

    aval, llm = {}, None
    if not a.sem_llm:
        try:
            llm = __import__("llm_gratis").LLM(a.llm, a.modelo_llm, SISTEMA)
            lote_n = 10 if llm.provedor == "gemini" else 5
            for i in range(0, len(cands), lote_n):
                lote = cands[i:i + lote_n]
                print(f"   IA julgando candidatos {lote[0]['cid']} a {lote[-1]['cid']}", flush=True)
                aval.update(julgar_lote(llm, meta, lote, d, media_chat))
        except (SystemExit, Exception) as e:
            print(f"   AVISO a IA não funcionou ({str(e)[:160]}). Seguindo só com o ranking automático.", flush=True)
            aval, llm = {}, None
    usa_ia = bool(aval)

    # ---- monta a lista de cortes possíveis
    possiveis = []
    for c in cands:
        t0, t1 = c.get("janela") or (max(0.0, c["t"] - 50), min(d["dur"], c["t"] + 65))
        av = aval.get(c["cid"])
        if usa_ia:
            if not av:
                continue
            try:
                nota, ini, fim = float(av["nota"]), float(av["inicio"]), float(av["fim"])
            except (KeyError, TypeError, ValueError):
                continue
        else:  # sem IA: 35 s antes e 25 s depois do pico, nota vem do ranking
            nota, ini, fim, av = 5 + 5 * c["nota"], c["t"] - 35, c["t"] + 25, {}
        lim = ajustar(d, ini, fim, (t0, t1), a.min_s, a.max_s)
        possiveis.append({"cid": c["cid"], "t": c["t"], "rank": c["nota"], "nota": nota, "lim": lim, "av": av})

    # ---- seleção: melhores notas, sem sobreposição
    aceitos, descartados = [], []
    for p in sorted(possiveis, key=lambda p: (-p["nota"], -p["rank"])):
        if len(aceitos) >= n:
            p["motivo_desc"] = "além da quantidade pedida"
        elif usa_ia and p["nota"] < a.nota_minima:
            p["motivo_desc"] = f"nota {p['nota']:.1f} abaixo do mínimo ({a.nota_minima})"
        elif p["lim"] is None:
            p["motivo_desc"] = "não coube em %d-%d s" % (a.min_s, a.max_s)
        elif any(sobrepoe(p["lim"], q["lim"]) for q in aceitos):
            p["motivo_desc"] = "sobrepõe um corte melhor"
        else:
            aceitos.append(p)
            continue
        descartados.append(p)
    print(f"{len(aceitos)} cortes escolhidos ({'com IA' if usa_ia else 'só ranking'})", flush=True)

    cortes, pub = [], []
    canal, link = meta.get("canal") or "", link_canal(meta)
    for i, p in enumerate(aceitos, 1):
        av, (ini, fim) = p["av"], p["lim"]
        cid = f"{i:02d}"
        titulo = (av.get("titulo") or f"MOMENTO {ms(ini)}").upper()
        if len(titulo) > 40:  # corta na palavra, não no meio dela
            titulo = titulo[:40].rsplit(" ", 1)[0]
        cortes.append({"id": cid, "inicio": hms(ini), "fim": hms(fim), "titulo": titulo, "nota": round(p["nota"], 1)})
        post = (av.get("titulo_post") or titulo.capitalize())[:80]
        desc = (av.get("descricao") or "").strip()
        # filtro family friendly (as plataformas limitam alcance de conteúdo com drogas, palavrão pesado etc.)
        if a.seguranca != "off":
            if any(seguro.criticos(x) for x in (titulo, post, desc)):
                titulo, post, desc = f"MOMENTO {ms(ini)}", f"Momento da live de {canal}", ""
            titulo, post, desc = (seguro.suavizar(x, a.seguranca)[0] for x in (titulo, post, desc))
            av = {**av, "hashtags": [h for h in (av.get("hashtags") or []) if seguro.hashtag_ok(h, a.seguranca)]}
            cortes[-1]["titulo"] = titulo
        tags = " ".join(tema_hashtags(meta, av.get("hashtags")))
        cred = f"Créditos: {canal} – {link}".strip(" –")
        pub.append(f"## {cid}: {titulo.capitalize()}\n- **Título:** {post}\n- **Descrição:** {desc} {cred}\n"
                   f"- **Hashtags:** {tags}\n- **Na live:** {ms(ini)} a {ms(fim)} ({int(fim - ini)} s)\n")

    voc = vocabulario(llm, meta, d, [{"inicio": p["lim"][0], "fim": p["lim"][1]} for p in aceitos]) if (llm and aceitos) else ""
    if not voc:
        voc = ", ".join(x for x in [canal, meta.get("titulo")] if x)
    plano = {"formato": "vertical", "layout": "auto", "legenda": False, "titulo_no_video": False,
             "vocabulario": voc, "cortes": cortes}
    if a.legenda == "nenhuma":
        plano["legenda_inteligente"] = False
    elif a.legenda == "auto":
        plano["legenda_modo"] = "auto"
    json.dump(plano, open(os.path.join(pasta, "cortes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    cab = f"# Cortes: {canal}, \"{meta.get('titulo', '')}\"\n\n"
    open(os.path.join(pasta, "publicacao.md"), "w", encoding="utf-8").write(cab + "\n".join(pub))

    L = [f"# Seleção automática: {a.job}\n", f"Live de {dur_min:.0f} min. {'Escolha feita com IA' if usa_ia else 'Escolha só pelo ranking (sem IA)'}; "
         f"pedidos: {n}; escolhidos: {len(aceitos)}.\n", "## Escolhidos\n", "| id | na live | nota | tipo | por quê |", "|---|---|---|---|---|"]
    for c, p in zip(cortes, aceitos):
        L.append(f"| {c['id']} | {c['inicio']} a {c['fim']} | {p['nota']:.1f} | {p['av'].get('tipo', '')} | {p['av'].get('motivo', '')} |")
    L += ["\n## Descartados (para você conferir se a IA errou)\n", "| na live | nota | motivo do descarte | o que a IA viu |", "|---|---|---|---|"]
    for p in descartados:
        L.append(f"| ~{ms(p['t'])} | {p['nota']:.1f} | {p['motivo_desc']} | {p['av'].get('motivo', '')} |")
    open(os.path.join(pasta, "selecao.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    for c, p in zip(cortes, aceitos):
        print(f"CORTE {c['id']}: {c['inicio']}-{c['fim']} nota {p['nota']:.1f} {c['titulo']}", flush=True)
    if not aceitos:
        print("SEM_CORTES nenhum momento passou da nota mínima: a live não teve bons momentos nesse trecho", flush=True)


ARGS = None

if __name__ == "__main__":
    main()
