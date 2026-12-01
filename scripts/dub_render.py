#!/usr/bin/env python3
"""
Renderiza o vídeo resumido e dublado em português, parte por parte (9:16, 1080x1920).

  dub_render.py --job J --video fonte.mp4 [--so 01,02] [--tts edge|fake]

Lê  jobs/J/roteiro.json  (feito por dub_roteiro.py, ou escrito/editado à mão pelo Claude) e gera
saida/J/parte_01.mp4 ... + saida/J/publicacao.md.

Como cada parte é montada (a locução manda no tempo):
  1. cada fala vira áudio em português (edge-tts; reserva gTTS; "fake" só para teste);
  2. para cada fala, pega o trecho do vídeo original que ela resume, na velocidade certa para durar
     o mesmo que a voz (sem áudio original: ele está em inglês);
  3. fundo = o próprio vídeo ampliado e borrado; vídeo nítido 16:9 no meio;
  4. legenda palavra por palavra, em caixa alta, com a palavra falada em caixa roxa;
  5. voz normalizada (+ música de fundo baixinha, se houver arquivo em musicas/).
"""
import argparse, asyncio, glob, hashlib, json, math, os, re, shutil, subprocess, sys, textwrap, wave

import numpy as np
import dub_sfx
import seguro
from PIL import Image, ImageDraw, ImageFilter, ImageFont

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.join(AQUI, "..")
W, H, FPS, SR = 1080, 1920, 30, 44100

PADRAO = {
    "voz": "pt-BR-AntonioNeural",
    "ritmo": "+8%",            # velocidade da voz (edge-tts)
    "tom": "+0Hz",             # tom da voz (ex.: "-4Hz" mais grave, "+4Hz" mais agudo)
    "gancho": True,            # (roteiros antigos) abre com a frase "gancho" do roteiro
    "gancho_tela": True,       # texto grande do gancho nos primeiros 3 s, na parte de cima
    "rotulo_parte": False,     # "PARTE 1/8" no topo
    "cor_destaque": "#6D3EF2", # caixa roxa da palavra falada
    "painel_centro": 0.541,    # centro do vídeo nítido (fração da altura)
    "legenda_centro": 0.807,   # centro da legenda (fração da altura)
    "pausa": 0.22,             # silêncio entre falas (s)
    "min_parte": 61.0,         # duração mínima de cada vídeo (s). TikTok Creator Rewards exige mais de 60 s
    "sfx": "medio",            # efeitos sonoros: off | leve | medio | forte
    "musica": "",              # arquivo opcional (ex.: musicas/fundo.mp3), só se for livre de direitos
    "vol_musica": 0.07,
    "marca": {                 # marca d'água
        "arquivo": "marca/marca.png",   # logo PNG (fundo transparente). Se existir, é usado
        "texto": "",                    # alternativa: só texto, ex.: "@seucanal"
        "posicao": "painel_dir",        # painel_dir | painel_esq | painel_centro | topo_centro | centro (meio do vídeo)
        "opacidade": None,              # vazio = 0.8 no canto e 0.28 no centro (quase transparente)
        "largura": None,                # só para logo PNG. vazio = 260 no canto e 420 no centro
    },
}


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def probe(arq, campo):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", f"stream={campo}",
                        "-of", "csv=p=0", arq], capture_output=True, text=True, check=True)
    return r.stdout.strip().split(",")[0]


def duracao_arquivo(arq):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", arq],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


# ------------------------------------------------------------------ fonte
_FONTE_CACHE = {}


_ARQ_FONTE = []


def arquivo_fonte():
    if not _ARQ_FONTE:
        _ARQ_FONTE.append(_achar_fonte())
    return _ARQ_FONTE[0]


def _achar_fonte():
    """Montserrat Black: converte o woff2 do repositório (precisa de brotli); reservas: sistema, Poppins."""
    tmp = os.path.join(RAIZ, "tmp")
    os.makedirs(tmp, exist_ok=True)
    ttf = os.path.join(tmp, "montserrat-black.ttf")
    if os.path.isfile(ttf):
        return ttf, None
    woff = os.path.join(RAIZ, "fontes_legenda", "montserrat-latin-900-normal.woff2")
    try:
        from fontTools.ttLib import TTFont
        f = TTFont(woff)
        f.flavor = None
        f.save(ttf)
        return ttf, None
    except Exception as e:
        print("   aviso: woff2 não convertido (", str(e)[:80], ") - tentando fonte do sistema", flush=True)
    for p in shutil.which("fc-list") and subprocess.run(["fc-list", ":family=Montserrat", "file"], capture_output=True,
                                                        text=True).stdout.splitlines() or []:
        p = p.split(":")[0].strip()
        if p.endswith(".ttf") and "Italic" not in p:
            return p, "Black"
    return os.path.join(RAIZ, "fonts", "Poppins-Bold.ttf"), None


def fonte(tam):
    if tam not in _FONTE_CACHE:
        arq, var = arquivo_fonte()
        f = ImageFont.truetype(arq, tam)
        if var:
            try:
                f.set_variation_by_name(var)
            except Exception:
                pass
        _FONTE_CACHE[tam] = f
    return _FONTE_CACHE[tam]


# ------------------------------------------------------------------ voz
def normaliza(s):
    return re.sub(r"\W+", "", s.lower())


def tempos_proporcionais(palavras, dur):
    pesos = []
    for w in palavras:
        p = len(w) + (4 if w[-1:] in ",;:" else 7 if w[-1:] in ".!?…" else 0)
        pesos.append(max(p, 2))
    tot = sum(pesos)
    t, out = 0.0, []
    for w, p in zip(palavras, pesos):
        d = dur * p / tot
        out.append((t, t + d * (0.86 if p > len(w) else 1.0)))
        t += d
    return out


def alinhar(palavras, bounds, dur):
    """Casa as palavras do texto com os marcadores da voz. Devolve [(t0,t1)] ou None."""
    n = len(palavras)
    if not bounds:
        return None
    if len(bounds) == n:
        return [(b[0], b[1]) for b in bounds]
    res, j = [None] * n, 0
    for i, w in enumerate(palavras):
        nw = normaliza(w)
        for k in range(j, len(bounds)):
            if nw and normaliza(bounds[k][2]) == nw:
                res[i] = (bounds[k][0], bounds[k][1])
                j = k + 1
                break
    if sum(r is not None for r in res) < 0.7 * n:
        return None
    i = 0
    while i < n:  # interpola as que faltaram entre vizinhas conhecidas
        if res[i] is None:
            a = i
            while i < n and res[i] is None:
                i += 1
            ini = res[a - 1][1] if a > 0 else 0.0
            fim = res[i][0] if i < n else dur
            seg = tempos_proporcionais(palavras[a:i], max(fim - ini, 0.05 * (i - a)))
            for k, (x, y) in enumerate(seg):
                res[a + k] = (ini + x, ini + y)
        else:
            i += 1
    return res


def ler_wav(arq):
    with wave.open(arq) as w:
        dados = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return dados


def aparar(x):
    """Tira silêncio do começo/fim. Devolve (amostras, segundos tirados do começo)."""
    forte = np.where(np.abs(x.astype(np.int32)) > 300)[0]
    if len(forte) == 0:
        return x, 0.0
    a = max(0, forte[0] - int(0.04 * SR))
    b = min(len(x), forte[-1] + int(0.10 * SR))
    return x[a:b], a / SR


async def _edge(texto, voz, ritmo, tom, saida_mp3):
    import edge_tts
    kw = {"rate": ritmo}
    if tom and tom != "+0Hz":
        kw["pitch"] = tom
    try:
        com = edge_tts.Communicate(texto, voz, boundary="WordBoundary", **kw)
    except TypeError:  # versão antiga: já manda palavra por palavra
        com = edge_tts.Communicate(texto, voz, **kw)
    audio, marcas = bytearray(), []
    async for ch in com.stream():
        if ch["type"] == "audio":
            audio += ch["data"]
        elif ch["type"] == "WordBoundary":
            marcas.append((ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7, ch["text"]))
    if not audio:
        raise RuntimeError("edge-tts não devolveu áudio")
    with open(saida_mp3, "wb") as f:
        f.write(audio)
    return marcas


def _gtts(texto, saida_mp3):
    from gtts import gTTS
    gTTS(texto, lang="pt", tld="com.br").save(saida_mp3)


def _fake(texto):
    """Voz de mentira (tom que oscila) só para testar a montagem sem internet."""
    n = len(texto.split())
    dur = max(0.6, n / 2.7)
    t = np.arange(int(dur * SR)) / SR
    env = 0.5 * (1 + np.sin(2 * math.pi * 2.7 * t)) ** 0.5
    x = (0.25 * env * np.sin(2 * math.pi * 170 * t) * 32767).astype(np.int16)
    return x


def sintetizar(texto, cfg, cache, modo):
    """-> (amostras int16 mono 44,1 kHz, [(t0,t1)] por palavra)"""
    palavras = texto.split()
    tom = cfg.get("tom", "+0Hz")
    chave = hashlib.sha1(f"{modo}|{cfg['voz']}|{cfg['ritmo']}|{tom}|{texto}".encode()).hexdigest()[:16]
    wav, js = os.path.join(cache, chave + ".wav"), os.path.join(cache, chave + ".json")
    if os.path.isfile(wav) and os.path.isfile(js):
        return ler_wav(wav), [tuple(p) for p in json.load(open(js))]
    marcas = []
    if modo == "fake":
        x = _fake(texto)
    else:
        mp3 = os.path.join(cache, chave + ".mp3")
        vozes = [cfg["voz"], cfg["voz"], "pt-BR-AntonioNeural"]  # 3ª tentativa: voz padrão, se a escolhida falhar
        ok = False
        for tent, voz in enumerate(vozes):
            try:
                marcas = asyncio.run(_edge(texto, voz, cfg["ritmo"], tom, mp3))
                if voz != cfg["voz"]:
                    print(f"   AVISO: a voz {cfg['voz']} falhou; usando {voz} nesta fala", flush=True)
                ok = True
                break
            except Exception as e:
                print(f"   edge-tts falhou ({str(e)[:90]}), tentativa {tent + 1}/3", flush=True)
                import time as _t; _t.sleep(2 * (tent + 1))
        if not ok:
            print("   usando gTTS (voz mais simples) como reserva", flush=True)
            _gtts(texto, mp3)
            marcas = []
        tmpw = os.path.join(cache, chave + "_raw.wav")
        sh(["ffmpeg", "-y", "-v", "error", "-i", mp3, "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", tmpw])
        x = ler_wav(tmpw)
        os.remove(tmpw)
    x, lead = aparar(x)
    dur = len(x) / SR
    marcas = [(a - lead, b - lead, t) for a, b, t in marcas]
    tempos = alinhar(palavras, marcas, dur) or tempos_proporcionais(palavras, dur)
    tempos = [(float(max(0.0, min(a, dur))), float(max(0.0, min(b, dur)))) for a, b in tempos]
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(x.tobytes())
    json.dump(tempos, open(js, "w"))
    return x, tempos


# ------------------------------------------------------------------ legenda
def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def frases(palavras):
    """palavras: [(txt,t0,t1)] -> grupos de até 3 palavras, quebrando em pontuação."""
    grupos, atual = [], []
    for w in palavras:
        atual.append(w)
        chars = sum(len(x[0]) for x in atual) + len(atual) - 1
        fim = w[0][-1:] in ".!?…"
        meio = w[0][-1:] in ",;:"
        if len(atual) >= 3 or chars >= 18 or fim or (meio and len(atual) >= 2):
            grupos.append(atual)
            atual = []
    if atual:
        grupos.append(atual)
    out = []
    for g in grupos:  # palavra solta (sem fim de frase) gruda na próxima
        if out and len(out[-1]) == 1 and out[-1][0][0][-1:] not in ".!?…" and len(out[-1]) + len(g) <= 4:
            out[-1] = out[-1] + g
        else:
            out.append(g)
    return out


def desenhar_estado(txt_palavras, ativa, cor, caminho):
    """Imagem RGBA 1080x300: palavras brancas com contorno; a ativa em caixa colorida."""
    tam = 84
    while True:
        f = fonte(tam)
        esp = tam * 0.30 + 28
        larg = [f.getlength(p) for p in txt_palavras]
        total = sum(larg) + esp * (len(larg) - 1)
        if total <= 980 or tam <= 56:
            break
        tam -= 2
    linhas = [list(range(len(txt_palavras)))]
    if total > 980 and len(txt_palavras) > 1:  # ainda não coube: duas linhas
        m = (len(txt_palavras) + 1) // 2
        linhas = [list(range(m)), list(range(m, len(txt_palavras)))]
    alt_linha = int(tam * 1.32)
    img = Image.new("RGBA", (W, 300), (0, 0, 0, 0))
    sombra = Image.new("RGBA", (W, 300), (0, 0, 0, 0))
    caixa = Image.new("RGBA", (W, 300), (0, 0, 0, 0))
    ds, dc, dt = ImageDraw.Draw(sombra), ImageDraw.Draw(caixa), ImageDraw.Draw(img)
    cap = -f.getbbox("H", anchor="ls")[1]
    y0 = 150 - (len(linhas) - 1) * alt_linha / 2 + cap / 2
    for li, idxs in enumerate(linhas):
        tot = sum(larg[i] for i in idxs) + esp * (len(idxs) - 1)
        x = (W - tot) / 2
        base = y0 + li * alt_linha
        for i in idxs:
            p = txt_palavras[i]
            if i == ativa:
                dc.rounded_rectangle((x - 16, base - cap - 16, x + larg[i] + 16, base + 18), radius=16,
                                     fill=hex_rgb(cor) + (255,))
                dt.text((x, base), p, font=f, fill=(255, 255, 255, 255), anchor="ls")
                ds.text((x, base + 6), p, font=f, fill=(0, 0, 0, 120), anchor="ls")
            else:
                ds.text((x, base + 6), p, font=f, fill=(0, 0, 0, 170), anchor="ls", stroke_width=7)
                dt.text((x, base), p, font=f, fill=(255, 255, 255, 255), anchor="ls",
                        stroke_width=7, stroke_fill=(0, 0, 0, 255))
            x += larg[i] + esp
    sombra = sombra.filter(ImageFilter.GaussianBlur(5))
    out = Image.alpha_composite(Image.alpha_composite(sombra, caixa), img)
    out.save(caminho)


def montar_legenda(palavras_abs, total, pasta, cor):
    """-> caminho do arquivo de lista (concat) com os quadros de legenda ao longo da parte."""
    os.makedirs(pasta, exist_ok=True)
    branco = os.path.join(pasta, "vazio.png")
    Image.new("RGBA", (W, 300), (0, 0, 0, 0)).save(branco)
    linhas, t = [], 0.0
    grupos = frases(palavras_abs)
    for gi, g in enumerate(grupos):
        ini = g[0][1]
        prox = grupos[gi + 1][0][1] if gi + 1 < len(grupos) else total
        fim_grupo = min(prox, g[-1][2] + 0.35, total)
        if ini > t + 0.02:
            linhas.append((branco, ini - t)); t = ini
        textos = [x[0].upper() for x in g]
        for wi, w in enumerate(g):
            a = max(w[1], t)
            b = g[wi + 1][1] if wi + 1 < len(g) else fim_grupo
            if b - a < 0.04:
                continue
            chave = hashlib.sha1(("|".join(textos) + f"#{wi}").encode()).hexdigest()[:12]
            png = os.path.join(pasta, f"{chave}.png")
            if not os.path.isfile(png):
                desenhar_estado(textos, wi, cor, png)
            if a > t + 0.02:
                linhas.append((branco, a - t))
            linhas.append((png, b - a)); t = b
    if total > t:
        linhas.append((branco, total - t))
    lista = os.path.join(pasta, "legenda.txt")
    with open(lista, "w") as f:
        for p, d in linhas:
            f.write(f"file '{os.path.abspath(p)}'\nduration {max(d, 0.001):.3f}\n")
        f.write(f"file '{os.path.abspath(linhas[-1][0])}'\n")
    return lista


def rotulo_png(texto, caminho):
    img = Image.new("RGBA", (W, 160), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = fonte(44)
    tw = f.getlength(texto)
    d.rounded_rectangle(((W - tw) / 2 - 30, 30, (W + tw) / 2 + 30, 110), radius=40, fill=(0, 0, 0, 120))
    d.text((W / 2, 70), texto, font=f, fill=(255, 255, 255, 255), anchor="mm")
    img.save(caminho)


# ------------------------------------------------------------------ extras visuais
def ajustar_ritmo(r, delta):
    m = re.fullmatch(r"\s*([+-]?\d+)%\s*", r or "")
    v = max(-30, min(40, (int(m.group(1)) if m else 0) + delta))
    return f"{v:+d}%"


def gancho_tela_png(texto, caminho):
    """Texto grande do gancho (até 2 linhas, caixa alta, contorno preto). Devolve (largura, altura)."""
    palavras = texto.upper().split()
    tam = 92
    while True:
        f = fonte(tam)
        linhas = [" ".join(palavras)]
        if f.getlength(linhas[0]) > 940 and len(palavras) > 1:
            m = (len(palavras) + 1) // 2
            linhas = [" ".join(palavras[:m]), " ".join(palavras[m:])]
        if max(f.getlength(l) for l in linhas) <= 960 or tam <= 56:
            break
        tam -= 4
    alt = int(tam * 1.35)
    img = Image.new("RGBA", (W, alt * len(linhas) + 60), (0, 0, 0, 0))
    sombra = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(img), ImageDraw.Draw(sombra)
    for i, l in enumerate(linhas):
        y = 30 + alt * i + alt / 2
        ds.text((W / 2, y + 6), l, font=f, fill=(0, 0, 0, 190), anchor="mm", stroke_width=9)
        d.text((W / 2, y), l, font=f, fill=(255, 255, 255, 255), anchor="mm", stroke_width=9, stroke_fill=(0, 0, 0, 255))
    out = Image.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(5)), img)
    out.save(caminho)
    return out.size


POSICOES = {
    "painel_dir": "painel_dir", "direita": "painel_dir", "dir": "painel_dir", "canto": "painel_dir",
    "painel_esq": "painel_esq", "esquerda": "painel_esq", "esq": "painel_esq",
    "painel_centro": "painel_centro", "acima_centro": "painel_centro",
    "topo_centro": "topo_centro", "topo": "topo_centro",
    "centro": "centro_painel", "meio": "centro_painel", "centro_painel": "centro_painel", "centro_video": "centro_painel",
    "centro_do_video": "centro_painel", "meio_video": "centro_painel", "meio_do_video": "centro_painel", "video": "centro_painel",
    "centro_tela": "centro_tela", "meio_tela": "centro_tela", "tela": "centro_tela",
}
CENTRAIS = ("centro_painel", "centro_tela")


def lista_posicoes(valor):
    """'centro', 'meio do vídeo', 'painel_dir+centro' -> lista de posições válidas (avisa se não entender)."""
    import unicodedata
    out = []
    for parte in re.split(r"[,+;]", str(valor or "painel_dir")):
        k = "".join(c for c in unicodedata.normalize("NFD", parte.strip().lower()) if unicodedata.category(c) != "Mn")
        k = re.sub(r"[\s\-]+", "_", k)
        if not k:
            continue
        if k in POSICOES:
            out.append(POSICOES[k])
        else:
            print(f"   AVISO: posição da marca d'água '{parte.strip()}' não existe; usando painel_dir. "
                  f"Válidas: painel_dir, painel_esq, painel_centro, topo_centro, centro (meio do vídeo), centro_tela", flush=True)
            out.append("painel_dir")
    return out or ["painel_dir"]


def marca_png(cfg, caminho, pos="painel_dir"):
    """Prepara a marca d'água (logo PNG ou texto). Devolve (largura, altura) ou None se não houver.
    No centro do vídeo ela fica maior e QUASE TRANSPARENTE; no canto, menor e mais visível."""
    m = {**PADRAO["marca"], **(cfg.get("marca") or {})}
    central = pos in CENTRAIS
    op = m.get("opacidade")
    op = float(op) if op not in (None, "") else (0.28 if central else 0.8)
    arq = m.get("arquivo") or ""
    cand = arq if os.path.isabs(arq) else os.path.join(RAIZ, arq)
    if arq and os.path.isfile(cand):
        im = Image.open(cand).convert("RGBA")
        larg = int(m.get("largura") or (420 if central else 260))
        im = im.resize((larg, max(1, int(im.height * larg / im.width))), Image.LANCZOS)
    elif m.get("texto"):
        f = fonte(78 if central else 46)
        tw = int(f.getlength(m["texto"])) + 60
        alt = 130 if central else 90
        im = Image.new("RGBA", (tw, alt), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        sombra = int(200 * min(1.0, op + 0.2))
        d.text((tw / 2, alt / 2 + 3), m["texto"], font=f, fill=(0, 0, 0, sombra), anchor="mm",
               stroke_width=6 if central else 5, stroke_fill=(0, 0, 0, sombra))
        d.text((tw / 2, alt / 2), m["texto"], font=f, fill=(255, 255, 255, 255), anchor="mm")
    else:
        return None
    alfa = im.getchannel("A").point(lambda v: int(v * op))
    im.putalpha(alfa)
    im.save(caminho)
    return im.size


def posicao_marca(pos, w, h, py, ph=0):
    if pos == "painel_esq":
        return 40, py - h - 24
    if pos == "painel_centro":
        return (W - w) // 2, py - h - 24
    if pos == "topo_centro":
        return (W - w) // 2, 170
    if pos == "centro_painel":  # no meio do vídeo nítido
        return (W - w) // 2, py + (ph - h) // 2
    if pos == "centro_tela":    # no meio da tela inteira
        return (W - w) // 2, (H - h) // 2
    return W - w - 40, py - h - 24  # painel_dir (padrão): acima do vídeo, longe dos botões do app


# ------------------------------------------------------------------ montagem
def clamp(v, a, b):
    return max(a, min(b, v))


def renderizar_parte(parte, idx, total_partes, video, vdur, pw, ph, cfg, trab, saida, modo):
    pid = parte["id"]
    pasta = os.path.join(trab, f"p{pid}")
    shutil.rmtree(pasta, ignore_errors=True)
    os.makedirs(pasta)
    cache = os.path.join(trab, "tts")
    os.makedirs(cache, exist_ok=True)

    falas = list(parte["falas"])
    if cfg["gancho"] and parte.get("gancho") and falas:  # roteiros antigos: gancho separado
        falas.insert(0, {"texto": parte["gancho"], "src_inicio": falas[0]["src_inicio"],
                         "src_fim": falas[0]["src_fim"], "gancho": True})

    # 1) voz. Se o vídeo ficar com menos que o mínimo, a voz desacelera um pouco e as pausas aumentam
    ritmo, pausa = cfg["ritmo"], cfg["pausa"]
    for tent in range(3):
        c = {**cfg, "ritmo": ritmo}
        itens = [sintetizar(fa["texto"], c, cache, modo) for fa in falas]
        quadros = [math.ceil((len(x) / SR + pausa) * FPS) for x, _ in itens]
        total = sum(quadros) / FPS
        if total >= cfg["min_parte"] or tent == 2:
            break
        print(f"   parte {pid} com {total:.0f}s (mínimo {cfg['min_parte']:.0f}s): desacelerando a voz", flush=True)
        ritmo, pausa = ajustar_ritmo(ritmo, -7), min(0.45, pausa + 0.07)
    falta = cfg["min_parte"] + 0.3 - total
    if falta > 0:
        if falta <= 6:  # pequena folga: estica o fim (a última imagem continua rolando)
            quadros[-1] += math.ceil(falta * FPS)
            total = sum(quadros) / FPS
        else:
            print(f"   AVISO parte {pid} ficou com {total:.0f}s, abaixo do mínimo de {cfg['min_parte']:.0f}s: "
                  "acrescente falas no roteiro.json", flush=True)

    # 2) linha do tempo (tudo em quadros inteiros: áudio e vídeo nunca se afastam)
    audio, palavras_abs, clipes, inicios, t = [], [], [], [], 0.0
    cursor_ini = cursor_fim = -1.0
    cues = []
    for n, fa in enumerate(falas):
        x, tempos = itens[n]
        L = quadros[n] / FPS
        inicios.append(t)
        ini_pa = len(palavras_abs)
        for w, (a, b) in zip(fa["texto"].split(), tempos):
            palavras_abs.append((w, t + a, t + b))
        if palavras_abs[ini_pa:]:
            cues += cues_da_fala(palavras_abs[ini_pa:], fa["texto"], fa.get("en", ""))
        audio.append(np.concatenate([x, np.zeros(max(0, int(round(L * SR)) - len(x)), dtype=np.int16)]))
        a, b = float(fa["src_inicio"]), float(fa["src_fim"])
        span = max(b - a, 0.5)
        vel = clamp(span / L, 0.9, 1.6)
        ini = a
        if cursor_ini <= ini < cursor_fim:  # não repete o que acabou de passar
            ini = cursor_fim
        gasto = L * vel
        ini = clamp(ini, 0.0, max(0.0, vdur - gasto - 0.1))
        cursor_ini, cursor_fim = ini, ini + gasto
        clipes.append((ini, gasto, vel, L))
        t += L
    total = t
    wav_total = os.path.join(pasta, "locucao.wav")
    with wave.open(wav_total, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(np.concatenate(audio).tobytes())

    # 3) clipes do vídeo original, já no tamanho do painel
    lista = os.path.join(pasta, "clipes.txt")
    with open(lista, "w") as f:
        for k, (ini, gasto, vel, L) in enumerate(clipes):
            c = os.path.join(pasta, f"c{k:02d}.mp4")
            sh(["ffmpeg", "-y", "-v", "error", "-ss", f"{ini:.3f}", "-t", f"{gasto + 0.2:.3f}", "-i", video,
                "-an", "-vf", f"setpts=PTS/{vel:.4f},scale={pw}:{ph}:flags=lanczos,fps={FPS},setsar=1",
                "-frames:v", str(round(L * FPS)), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                "-pix_fmt", "yuv420p", c])
            f.write(f"file '{os.path.abspath(c)}'\n")
    painel = os.path.join(pasta, "painel.mp4")
    sh(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lista, "-c", "copy", painel])

    # 4) legenda, efeitos, marca d'água
    leg = montar_legenda(palavras_abs, total, os.path.join(pasta, "leg"), cfg["cor_destaque"])
    py = int(cfg["painel_centro"] * H - ph / 2)
    cy = int(cfg["legenda_centro"] * H - 150)
    ent = ["-i", painel, "-i", wav_total, "-f", "concat", "-safe", "0", "-i", leg]
    n_in = 3
    filtro = [
        "[0:v]split=2[p][b]",
        "[b]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=6,"
        "scale=1080:1920:flags=bicubic,eq=brightness=-0.16:saturation=1.15[bg]",
        f"[bg][p]overlay=(W-w)/2:{py}:shortest=1[v1]",
        f"[2:v]fps={FPS},format=rgba[c]",
        f"[v1][c]overlay=0:{cy}:format=auto:eof_action=pass[v2]",
    ]
    ultimo = "v2"

    def sobrepor(png, x, y, enable=""):
        nonlocal ent, n_in, ultimo
        ent += ["-loop", "1", "-framerate", str(FPS), "-i", png]
        novo = f"v{n_in}"
        extra = f":enable='{enable}'" if enable else ""
        filtro.append(f"[{ultimo}][{n_in}:v]overlay={x}:{y}:format=auto{extra}[{novo}]")
        ultimo = novo
        n_in += 1

    if cfg.get("gancho_tela") and parte.get("gancho_tela"):
        gp = os.path.join(pasta, "gancho.png")
        gw, gh = gancho_tela_png(parte["gancho_tela"], gp)
        sobrepor(gp, 0, max(py - gh - 30, 120), "lt(t,3.4)")
    if cfg["rotulo_parte"]:
        rp = os.path.join(pasta, "rotulo.png")
        rotulo_png(f"PARTE {idx}/{total_partes}", rp)
        sobrepor(rp, 0, max(py - 230, 60))
    for k, pos in enumerate(lista_posicoes((cfg.get("marca") or {}).get("posicao", "painel_dir"))):
        mp = os.path.join(pasta, f"marca{k}.png")
        dim = marca_png(cfg, mp, pos)
        if dim:
            mx, my = posicao_marca(pos, dim[0], dim[1], py, ph)
            sobrepor(mp, mx, my)
    filtro.append(f"[{ultimo}]format=yuv420p[vf]")

    mix = ["[n]"]
    filtro.append("[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100[n]")
    if cfg.get("sfx", "off") != "off":
        efeitos = dub_sfx.carregar_efeitos()
        ev = dub_sfx.planejar(inicios, falas, palavras_abs, total, cfg["sfx"])
        sfx_wav = dub_sfx.mixar(ev, efeitos, total, os.path.join(pasta, "sfx.wav"))
        ent += ["-i", sfx_wav]
        mix.append(f"[{n_in}:a]")
        n_in += 1
        print(f"   efeitos: {len(ev)} ({', '.join(sorted({e[1] for e in ev}))})", flush=True)
    if cfg.get("musica") and os.path.isfile(cfg["musica"]):
        ent += ["-stream_loop", "-1", "-i", cfg["musica"]]
        filtro.append(f"[{n_in}:a]volume={cfg['vol_musica']}[m]")
        mix.append("[m]")
        n_in += 1
    if len(mix) > 1:
        filtro.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0,alimiter=limit=0.95[af]")
    else:
        filtro[-1] = filtro[-1].replace("[n]", "[af]")

    saida_arq = os.path.join(saida, f"parte_{pid}.mp4")
    sh(["ffmpeg", "-y", "-v", "error", *ent, "-filter_complex", ";".join(filtro), "-map", "[vf]", "-map", "[af]",
        "-t", f"{total:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", saida_arq])
    print(f"RENDERIZADO parte {pid}: {total:.1f}s, {len(falas)} falas, {len(palavras_abs)} palavras", flush=True)
    if total > 175:
        print(f"   AVISO parte {pid} passou de 3 min: não conta como Short. Divida no roteiro.json", flush=True)
    # legendas para subir no YouTube (SRT) em português e inglês
    n_pt = escrever_srt(cues, "pt", os.path.join(saida, f"parte_{pid}.pt-BR.srt"))
    com_en = sum(1 for f in falas if f.get("en"))
    if com_en >= 0.8 * len(falas):
        escrever_srt(cues, "en", os.path.join(saida, f"parte_{pid}.en.srt"))
    else:
        print(f"   AVISO parte {pid}: só {com_en}/{len(falas)} falas têm inglês; sem o .en.srt "
              "(rode scripts/dub_traduzir.py ou o workflow com etapa=renderizar de novo)", flush=True)
    print(f"   legendas SRT: {n_pt} (pt-BR){' + en' if com_en >= 0.8 * len(falas) else ''}", flush=True)
    return {"total": total, "falas": [(f["texto"], f.get("en", "")) for f in falas], "primeira": falas[0]}


# ------------------------------------------------------------------ legendas SRT (português e inglês)
def srt_t(t):
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _melhor_corte(words, alvo):
    """índice de corte perto de `alvo`: prefere depois de pontuação e nunca separa 'GTA' de '6' nem deixa número/sigla abrindo a legenda."""
    n = len(words)
    cand = range(max(1, alvo - 3), min(n - 1, alvo + 3) + 1)
    if not len(cand):
        return max(1, min(n - 1, alvo))

    def custo(i):
        c = abs(i - alvo) * 0.3
        c += 0 if words[i - 1][-1:] in ",;:.!?" else 1
        w = words[i].strip(".,;:!?")
        if w.isdigit() or (w.isupper() and 1 < len(w) <= 5):
            c += 2.5
        return c
    return min(cand, key=custo)


def cues_da_fala(ws, texto_pt, texto_en):
    """Uma fala vira 1 ou 2 legendas de até ~84 caracteres (2 linhas de 42). O inglês é dividido na mesma proporção."""
    pt_w = [w[0] for w in ws]
    if len(texto_pt) <= 84 or len(ws) < 6:
        pedacos = [(0, len(ws))]
    else:
        corte = _melhor_corte(pt_w, len(ws) // 2)
        pedacos = [(0, corte), (corte, len(ws))]
    en_w = (texto_en or "").split()
    total_ch = sum(len(w) + 1 for w in pt_w) or 1
    out, pos_en = [], 0
    for k, (a, b) in enumerate(pedacos):
        en = ""
        if en_w:
            if k == len(pedacos) - 1:
                en = " ".join(en_w[pos_en:])
            else:
                frac = sum(len(w) + 1 for w in pt_w[:b]) / total_ch
                corte_en = _melhor_corte(en_w, max(1, round(len(en_w) * frac)))
                corte_en = max(pos_en + 1, corte_en)
                en, pos_en = " ".join(en_w[pos_en:corte_en]), corte_en
        out.append({"pt": " ".join(pt_w[a:b]), "en": en, "t0": ws[a][1], "t1": ws[b - 1][2]})
    return out


def _linhas(txt, largura=42):
    """1 linha se couber; senão 2 linhas equilibradas (sem palavra solta na segunda)."""
    if len(txt) <= largura:
        return txt
    ps = txt.split()
    melhor = min(range(1, len(ps)), key=lambda i: abs(len(" ".join(ps[:i])) - len(" ".join(ps[i:]))))
    a, b = " ".join(ps[:melhor]), " ".join(ps[melhor:])
    if len(a) <= largura and len(b) <= largura:
        return a + "\n" + b
    return "\n".join(textwrap.wrap(txt, largura)[:3])


def escrever_srt(cues, chave, arq):
    """chave = 'pt' ou 'en'. Tempos ajustados: sem sobreposição, mínimo de 0,9 s na tela."""
    cues = [c for c in cues if c[chave].strip()]
    linhas = []
    for i, c in enumerate(cues):
        ini = max(0.0, c["t0"] - 0.05)
        fim = max(c["t1"] + 0.25, ini + 0.9)
        if i + 1 < len(cues):
            fim = min(fim, max(cues[i + 1]["t0"] - 0.07, ini + 0.4))
        txt = _linhas(c[chave].strip())
        linhas.append(f"{i + 1}\n{srt_t(ini)} --> {srt_t(fim)}\n{txt}\n")
    with open(arq, "w", encoding="utf-8") as f:
        f.write("\n".join(linhas))
    return len(cues)


# ------------------------------------------------------------------ thumbnails (print do melhor momento + briefing)
def _nitidez(img):
    g = np.asarray(img.convert("L").resize((480, max(1, int(480 * img.height / img.width)))), dtype=np.float32)
    return float(np.var(np.diff(g, axis=1)) + np.var(np.diff(g, axis=0))), float(g.mean()), float(g.std())


def melhores_frames(video, centro, vdur, pasta, n=2):
    """Tira 3 prints por segundo ao redor de `centro` e fica com os mais nítidos (sem tela escura/lisa), separados entre si."""
    t0 = max(0.0, centro - 3.0)
    dur = max(1.0, min(6.0, vdur - t0))
    tmp = os.path.join(pasta, "cand")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    sh(["ffmpeg", "-y", "-v", "error", "-ss", f"{t0:.2f}", "-t", f"{dur:.2f}", "-i", video, "-vf", "fps=3", "-q:v", "2",
        os.path.join(tmp, "c_%02d.jpg")])
    cands = []
    for i, f in enumerate(sorted(glob.glob(os.path.join(tmp, "c_*.jpg")))):
        img = Image.open(f)
        nit, media, desvio = _nitidez(img)
        ok = 28 < media < 225 and desvio > 14
        t = t0 + i / 3
        cands.append((nit * (1.0 if ok else 0.1) * (1 - min(abs(t - centro) / 6, 0.5) * 0.4), t, f))
    cands.sort(reverse=True)
    escolhidos = []
    for nota, t, f in cands:
        if all(abs(t - e[1]) >= 1.2 for e in escolhidos):
            escolhidos.append((nota, t, f))
        if len(escolhidos) >= n:
            break
    return escolhidos


def gerar_thumb(parte, primeira_fala, video, vdur, pasta_trab, saida):
    """-> dict com arquivos e briefing da thumbnail desta parte."""
    pid = parte["id"]
    th = dict(parte.get("thumb") or {})
    try:
        centro = float(th.get("frame_s"))
        if not (0 <= centro < vdur):
            raise ValueError
    except (TypeError, ValueError):
        centro = float(primeira_fala["src_inicio"]) + 1.5
    centro = min(max(centro, 0.0), max(vdur - 0.5, 0.0))
    arqs = []
    for k, (_, t, f) in enumerate(melhores_frames(video, centro, vdur, pasta_trab)):
        nome = f"thumb_{pid}_{'ab'[k]}.jpg"
        shutil.copy(f, os.path.join(saida, nome))
        arqs.append({"arquivo": nome, "segundo": round(t, 1)})
    if arqs:  # versão vertical 9:16 (recorte do centro) para Shorts/TikTok/Reels
        im = Image.open(os.path.join(saida, arqs[0]["arquivo"])).convert("RGB")
        lw = int(im.height * 9 / 16)
        x0 = max(0, (im.width - lw) // 2)
        im.crop((x0, 0, x0 + lw, im.height)).resize((1080, 1920), Image.LANCZOS).save(
            os.path.join(saida, f"thumb_{pid}_vertical.jpg"), quality=95)
        arqs.append({"arquivo": f"thumb_{pid}_vertical.jpg", "segundo": arqs[0]["segundo"]})
    texto = (th.get("texto") or parte.get("gancho_tela") or parte.get("titulo") or "").upper()
    destaque = (th.get("destaque") or (max(texto.split(), key=len) if texto.split() else "")).upper()
    elemento = th.get("elemento") or "o objeto, personagem ou cena principal do print"
    seta = th.get("seta") or "para o elemento principal"
    th.update({
        "texto": texto, "destaque": destaque, "elemento": elemento, "seta": seta,
        "emocao": th.get("emocao") or "curiosidade",
        "prompt_en": th.get("prompt_en") or (
            f"YouTube thumbnail, vertical 9:16, based on the attached game screenshot. Focus: {elemento}. Big bold uppercase text "
            f"'{texto}' in white with thick black outline, the word '{destaque}' in yellow. A red arrow pointing {seta}. Thin yellow "
            "border, high contrast, vibrant colors, subtle vignette, sharp subject in the center, clean background."),
        "arquivos": arqs})
    return th


def escrever_thumbnails(rot, partes_ok, thumbs, saida):
    L = ["# Thumbnails: prints e roteiro para gerar na sua IA de imagens\n",
         "Para cada vídeo: pegue um dos prints (`thumb_NN_a.jpg`, `_b.jpg` ou o `_vertical.jpg`), envie para a sua IA de imagens "
         "junto com o prompt abaixo e confira o texto. O robô NÃO coloca logos (use o do jogo/canal por conta própria, se permitido).\n",
         "**Receita do estilo de referência:** texto grande em 2 a 4 palavras, caixa alta, branco com contorno preto e **uma palavra em "
         "amarelo**; uma única imagem forte (objeto ou personagem em close); **seta vermelha** apontando para o que importa; borda "
         "amarela fina; alto contraste. O texto completa o título, não o repete. Sem palavras que firam as regras das plataformas.\n"]
    for p in partes_ok:
        th = thumbs.get(p["id"])
        if not th:
            continue
        L.append(f"## Vídeo {p['id']}: {p.get('titulo', '')}\n")
        L.append("- **Prints:** " + (", ".join(f"`{a['arquivo']}` (≈{a['segundo']} s do original)" for a in th["arquivos"]) or "não foi possível extrair"))
        L.append(f"- **Texto na thumb:** {th['texto']}  (destaque em amarelo: **{th['destaque']}**)")
        if th.get("alternativas"):
            L.append("- **Textos alternativos:** " + " · ".join(th["alternativas"]))
        L.append(f"- **Elemento principal:** {th['elemento']}")
        L.append(f"- **Seta vermelha:** aponta {th['seta']}")
        L.append(f"- **Clima/expressão:** {th['emocao']}")
        L.append(f"\n**Prompt (inglês, pronto para colar):**\n\n> {th['prompt_en']}\n")
        L.append("---\n")
    open(os.path.join(saida, "thumbnails.md"), "w", encoding="utf-8").write("\n".join(L))


def escrever_bilingue(rot, partes_ok, resultados, saida):
    L = ["# Roteiro da dublagem: português e inglês\n",
         "Para o YouTube: **Studio > Conteúdo > (vídeo) > Legendas > Adicionar idioma > Carregar arquivo > Com tempo (.srt)**. "
         "Use `parte_NN.pt-BR.srt` no idioma Português (Brasil) e `parte_NN.en.srt` em Inglês. O título e a descrição em inglês "
         "estão no `publicacao.md` (Configurações > Traduções).\n"]
    for p in partes_ok:
        r = resultados.get(p["id"])
        if not r:
            continue
        L.append(f"## Parte {p['id']}: {p.get('titulo', '')}\n")
        L.append("| # | Português | English |\n|---|---|---|")
        for i, (pt, en) in enumerate(r["falas"], 1):
            L.append(f"| {i} | {pt} | {en} |")
        L.append("\n**Texto corrido (PT):** " + " ".join(pt for pt, _ in r["falas"]))
        if any(en for _, en in r["falas"]):
            L.append("\n**Full text (EN):** " + " ".join(en for _, en in r["falas"] if en))
        L.append("\n---\n")
    open(os.path.join(saida, "roteiro_bilingue.md"), "w", encoding="utf-8").write("\n".join(L))


# ------------------------------------------------------------------ texto para publicar
def publicacao(rot, partes_ok, saida):
    cred = f"Vídeo original: {rot.get('titulo_original', '')} - {rot.get('canal', '')} - {rot.get('url', '')}".strip(" -")
    L = [f"# {rot.get('titulo_serie') or rot.get('titulo_original') or 'Resumo dublado'}\n",
         "Antes de postar: dê crédito ao vídeo original (já vai na descrição), confira os fatos do roteiro e poste "
         "nas horas de mais movimento do seu público. Responda os primeiros comentários na primeira hora.\n"]
    for p in partes_ok:
        tags = " ".join(p.get("hashtags") or rot.get("hashtags_gerais") or [])
        desc = p.get("descricao") or p.get("gancho") or ""
        L.append(f"## Parte {p['id']}: {p.get('titulo', '')}\n")
        L.append("**YouTube Shorts**")
        L.append(f"- Título: {p.get('titulo', '')}")
        for alt in p.get("titulos_alternativos") or []:
            L.append(f"- Título alternativo (teste A/B): {alt}")
        L.append(f"- Descrição:\n\n{desc}\n\n{cred}\n\n{tags}\n")
        if p.get("comentario_fixado"):
            L.append(f"- Comentário fixado: {p['comentario_fixado']}")
        if p.get("palavras_chave"):
            L.append(f"- Palavras-chave (use no título, na descrição e FALE no vídeo): {', '.join(p['palavras_chave'])}")
        if p.get("titulo_en"):
            L.append(f"\n**English** (YouTube > Configurações > Traduções):\n- Title: {p['titulo_en']}\n- Description:\n\n"
                     f"{p.get('descricao_en', '')}\n\n{cred}\n")
        L.append(f"\n**Arquivos desta parte:** `parte_{p['id']}.mp4`, legendas `parte_{p['id']}.pt-BR.srt` e `.en.srt`, "
                 f"thumbnail em `thumbnails.md` (prints `thumb_{p['id']}_*.jpg`).")
        legenda = (p.get("gancho_tela") or p.get("titulo") or "").capitalize()
        tt = " ".join((p.get("hashtags") or [])[:4] + ["#fyp"])
        L.append(f"\n**TikTok** (legenda curta; ative o conteúdo original, sem duetos):\n\n{legenda}. {p.get('comentario_fixado', '')} {tt}\n")
        L.append(f"**Instagram Reels**:\n\n{legenda}. {p.get('comentario_fixado', '')} {' '.join((p.get('hashtags') or [])[:5])}\n")
        L.append("---\n")
    open(os.path.join(saida, "publicacao.md"), "w", encoding="utf-8").write("\n".join(L))


def escolher_partes(texto, partes):
    """--so aceita '01', '1', 'parte 1', '1,3', '1-3'. Devolve o conjunto de ids ('01'...) ou vazio (= todas)."""
    ids = [p["id"] for p in partes]
    if not (texto or "").strip():
        return set()
    achados, estranhos = set(), []
    for tok in re.split(r"[,;/]+", texto):
        tok = re.sub(r"(?i)\bpartes?\b", "", tok).strip()
        if not tok:
            continue
        m = re.fullmatch(r"(\d+)\s*(?:-|a|até)\s*(\d+)", tok)
        nums = range(int(m.group(1)), int(m.group(2)) + 1) if m else ([int(x) for x in re.findall(r"\d+", tok)] or [])
        casou = False
        for n in nums:
            for i in ids:
                if i.isdigit() and int(i) == n:
                    achados.add(i)
                    casou = True
        if not casou:
            estranhos.append(tok)
    if not achados:
        sys.exit(f"ERRO_DUB o campo `so` ({texto!r}) não casa com nenhuma parte. Partes deste roteiro: {', '.join(ids) or '(nenhuma)'}. "
                 "Use os números, ex.: 01 ou 1 ou 1,3. Deixe vazio para renderizar todas.")
    if estranhos:
        print(f"   AVISO: não entendi {estranhos} no campo `so`; renderizando {sorted(achados)}", flush=True)
    return achados


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--so", default="")
    ap.add_argument("--tts", default="edge", choices=["edge", "fake"])
    ap.add_argument("--voz", default="")
    ap.add_argument("--ritmo", default="")
    ap.add_argument("--tom", default="")
    ap.add_argument("--min-parte", type=float, default=None, help="duração mínima de cada vídeo em segundos")
    ap.add_argument("--sfx", default="", choices=["", "off", "leve", "medio", "forte"])
    ap.add_argument("--marca-texto", default="")
    ap.add_argument("--marca-pos", default="", help="painel_dir | painel_esq | painel_centro | topo_centro | centro (meio do vídeo) | "
                    "centro_tela; várias com vírgula, ex.: painel_dir,centro")
    ap.add_argument("--marca-opacidade", type=float, default=None)
    ap.add_argument("--seguranca", default="", choices=["", *seguro.NIVEIS],
                    help="familia (padrão) | padrao | off: troca termos que ferem as políticas das plataformas")
    ap.add_argument("--saida", default="")
    a = ap.parse_args()

    rot = json.load(open(os.path.join("jobs", a.job, "roteiro.json"), encoding="utf-8"))
    cfg = {**PADRAO, **(rot.get("config") or {})}
    cfg["marca"] = {**PADRAO["marca"], **((rot.get("config") or {}).get("marca") or {})}
    for k, v in (("voz", a.voz), ("ritmo", a.ritmo), ("tom", a.tom), ("sfx", a.sfx)):
        if v:
            cfg[k] = v
    if a.min_parte is not None:
        cfg["min_parte"] = a.min_parte
    if a.marca_texto:
        cfg["marca"]["texto"] = a.marca_texto
    if a.marca_pos:
        cfg["marca"]["posicao"] = a.marca_pos
    if a.marca_opacidade is not None:
        cfg["marca"]["opacidade"] = a.marca_opacidade
    cfg["seguranca"] = a.seguranca or cfg.get("seguranca") or "familia"
    n_tr, registro, avisos = seguro.aplicar_roteiro(rot, cfg["seguranca"])  # rede de segurança, também para roteiros editados à mão
    if n_tr:
        print(f"SEGURANCA {n_tr} termo(s) trocado(s), ex.: " + "; ".join(sorted({f'{x} -> {y}' for _, x, y in registro})[:8]), flush=True)
    for av in avisos:
        print(f"AVISO_SEGURANCA {av}", flush=True)
    saida = a.saida or os.path.join("saida", a.job)
    os.makedirs(saida, exist_ok=True)
    trab = os.path.join("tmp", "dub", a.job)
    os.makedirs(trab, exist_ok=True)

    vw, vh = int(probe(a.video, "width")), int(probe(a.video, "height"))
    vdur = duracao_arquivo(a.video)
    if vw / vh >= 1.2:
        pw, ph = 1080, int(round(1080 * vh / vw / 2) * 2)
    else:
        ph, pw = 1100, int(round(1100 * vw / vh / 2) * 2)
    print(f"fonte {vw}x{vh} {vdur / 60:.1f} min -> painel {pw}x{ph} | voz {cfg['voz']} {cfg['ritmo']} | efeitos: {cfg['sfx']}", flush=True)

    partes = rot["partes"]
    if not partes:
        sys.exit("ERRO_DUB o roteiro.json não tem nenhuma parte (a etapa do roteiro falhou ou foi apagada). "
                 "Rode de novo com etapa=roteiro.")
    so = escolher_partes(a.so, partes)
    ok, resultados, thumbs = [], {}, {}
    for i, p in enumerate(partes, 1):
        if so and p["id"] not in so:
            continue
        try:
            res = renderizar_parte(p, i, len(partes), a.video, vdur, pw, ph, cfg, trab, saida, a.tts)
            resultados[p["id"]] = res
            ok.append(p)
        except Exception as e:
            print(f"ERRO_DUB parte {p['id']}: {e}", flush=True)
            continue
        try:
            thumbs[p["id"]] = gerar_thumb(p, res["primeira"], a.video, vdur, os.path.join(trab, f"p{p['id']}"), saida)
            print(f"   thumbnail: {len(thumbs[p['id']]['arquivos'])} arquivo(s)", flush=True)
        except Exception as e:
            print(f"   AVISO thumbnail da parte {p['id']} falhou: {str(e)[:120]}", flush=True)
    sel = [p for p in partes if not so or p["id"] in so]
    publicacao(rot, sel, saida)
    escrever_thumbnails(rot, sel, thumbs, saida)
    escrever_bilingue(rot, sel, resultados, saida)
    if not ok:
        sys.exit("ERRO_DUB nenhuma parte foi renderizada")


if __name__ == "__main__":
    main()
