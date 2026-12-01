#!/usr/bin/env python3
"""
Filtro "family friendly" para títulos, descrições, hashtags, thumbnails e falas da dublagem.

As plataformas (YouTube, TikTok, Instagram) limitam o alcance e a monetização de conteúdo com drogas, palavrão pesado,
sexo explícito, automutilação, ódio e violência gráfica. A IA recebe essa regra no pedido, mas pode esquecer: este módulo é
a REDE DE SEGURANÇA que troca os termos por versões discretas, em código, depois que a IA responde.

  cocaína -> pó branco | drogas -> mercadoria proibida | traficante -> contrabandista | matar -> eliminar
  morreu -> foi eliminado | caralho -> caramba | ...

Níveis:  familia (padrão, mais cuidadoso) | padrao (só o essencial: drogas, palavrão pesado, sexo) | off
Termos CRÍTICOS (automutilação, abuso, pornografia) não têm troca possível: a fala é removida e o log avisa.

  python scripts/seguro.py "A cocaína da cidade mata muita gente"
"""
import re, sys, unicodedata

NIVEIS = ("familia", "padrao", "off")

F2M = {"a": "o", "as": "os", "da": "do", "das": "dos", "na": "no", "nas": "nos", "pela": "pelo", "pelas": "pelos",
       "essa": "esse", "essas": "esses", "esta": "este", "estas": "estes", "aquela": "aquele", "aquelas": "aqueles",
       "uma": "um", "umas": "uns", "dessa": "desse", "dessas": "desses", "nessa": "nesse", "nessas": "nesses",
       "daquela": "daquele", "à": "ao", "às": "aos", "minha": "meu", "minhas": "meus", "sua": "seu", "suas": "seus",
       "toda": "todo", "todas": "todos", "outra": "outro", "outras": "outros", "mesma": "mesmo", "mesmas": "mesmos",
       "nenhuma": "nenhum", "dela": "dele", "delas": "deles"}
M2F = {v: k for k, v in F2M.items() if k != "a" or True}
M2F.update({"o": "a", "os": "as", "ao": "à", "aos": "às"})
ARTIGOS = "|".join(sorted(set(F2M) | set(M2F), key=len, reverse=True))
ADJ_F2M = {"pura": "puro", "puras": "puros", "barata": "barato", "baratas": "baratos", "boa": "bom", "boas": "bons",
           "nova": "novo", "novas": "novos", "rara": "raro", "raras": "raros", "pesada": "pesado", "pesadas": "pesados",
           "limpa": "limpo", "limpas": "limpos", "cara": "caro", "caras": "caros", "infinita": "infinito", "infinitas": "infinitos",
           "ilegal": "ilegal", "famosa": "famoso", "famosas": "famosos", "melhor": "melhor", "última": "último", "últimas": "últimos",
           "primeira": "primeiro", "primeiras": "primeiros", "perigosa": "perigoso", "perigosas": "perigosos",
           "valiosa": "valioso", "valiosas": "valiosos", "proibida": "proibido", "proibidas": "proibidos",
           "grátis": "grátis", "especial": "especial", "secreta": "secreto", "secretas": "secretos"}
ADJ_M2F = {v: k for k, v in ADJ_F2M.items() if v != k}
ADJETIVOS = "|".join(sorted(set(ADJ_F2M) | set(ADJ_M2F), key=len, reverse=True))

# (regex do termo, gênero de origem, singular, plural, gênero do substituto, nível)   nível 1 = sempre, 2 = só no modo familia
# gênero None = verbo/adjetivo/interjeição (sem concordância de artigo)
REGRAS_PT = [
    # ---- drogas (sempre)
    (r"coca[ií]nas?", "f", "pó branco", "pós brancos", "m", 1),
    (r"crack", "m", "pedra proibida", "pedras proibidas", "f", 1),
    (r"hero[ií]nas?", "f", "pó proibido", "pós proibidos", "m", 1),
    (r"maconhas?", "f", "plantinha", "plantinhas", "f", 1),
    (r"(?:metanfetaminas?|anfetaminas?|lsd|ecstasy|[eê]xtase)", "f", "substância proibida", "substâncias proibidas", "f", 1),
    (r"narcotr[aá]fico|tr[aá]fico de drogas|tr[aá]fico", "m", "contrabando", "contrabandos", "m", 1),
    (r"drogas?", "f", "mercadoria proibida", "mercadorias proibidas", "f", 1),
    (r"traficantes?", "m", "contrabandista", "contrabandistas", "m", 1),
    (r"traficar|traficando|traficou", None, "contrabandear", "contrabandear", None, 1),
    (r"overdoses?", "f", "mal súbito", "males súbitos", "m", 1),
    (r"narcos?", "m", "contrabandista", "contrabandistas", "m", 1),
    # ---- palavrão pesado (sempre)
    (r"puta que (?:me )?pariu", None, "nossa senhora", "nossa senhora", None, 1),
    (r"foda-?se|fodase", None, "deixa pra lá", "deixa pra lá", None, 1),
    (r"filho da puta|fdp", "m", "sem-vergonha", "sem-vergonhas", "m", 1),
    (r"caralho|carai", None, "caramba", "caramba", None, 1),
    (r"que porra", None, "que coisa", "que coisa", None, 1),
    (r"porra nenhuma", None, "nada", "nada", None, 1),
    (r"porra", None, "poxa", "poxa", None, 1),
    (r"pqp", None, "nossa", "nossa", None, 1),
    (r"merdas?|bostas?", "f", "porcaria", "porcarias", "f", 1),
    (r"fodid[oa]s?", None, "complicado", "complicados", None, 1),
    (r"fodeu", None, "deu ruim", "deu ruim", None, 1),
    (r"foda", None, "demais", "demais", None, 1),
    (r"puta(?!s? (?:que|merda)\b)s?", None, "baita", "baita", None, 1),
    (r"prostitutas?", "f", "personagem da noite", "personagens da noite", "f", 1),
    (r"pelad[oa]s?", None, "sem roupa", "sem roupa", None, 1),
    (r"nudez", "f", "cena adulta", "cenas adultas", "f", 1),
    (r"sexo", "m", "romance", "romances", "m", 1),
    # ---- violência e álcool (só no modo familia)
    (r"mat(?:ar|a|ou|am|aram|aria|ariam|ei|ando|ado|em)\b", None, "@MATAR", "@MATAR", None, 2),
    (r"assassin(?:ar|ou|ando)", None, "eliminar", "eliminar", None, 2),
    (r"assassin(?:o|a)s?", "m", "perseguidor", "perseguidores", "m", 2),
    (r"assassinatos?", "m", "eliminação", "eliminações", "f", 2),
    (r"mortes?", "f", "eliminação", "eliminações", "f", 2),
    (r"morr(?:er|e|em|eu|eram|i|endo)\b(?! de (?:rir|rindo|vergonha|medo|fome|saudade|curiosidade|inveja|cansa[cç]o))",
     None, "@MORRER", "@MORRER", None, 2),
    (r"sangues?|sangrando|sangrento", None, "machucado", "machucados", None, 2),
    (r"suic[ií]dio", "m", "@CRITICO", "@CRITICO", None, 9),
    (r"terroristas?", "m", "vilão", "vilões", "m", 2),
    (r"b[eê]bad[oa]s?", None, "tonto", "tontos", None, 2),
    (r"cervejas?|vodkas?|u[ií]sques?|whisky|cacha[cç]as?", "f", "bebida", "bebidas", "f", 2),
]
VERBOS = {"@MATAR": {"matar": "eliminar", "mata": "elimina", "matou": "eliminou", "matam": "eliminam", "matei": "eliminei",
                     "matando": "eliminando", "matado": "eliminado", "matem": "eliminem", "mataram": "eliminaram",
                     "mataria": "eliminaria", "mataria": "eliminaria", "matariam": "eliminariam"},
          "@MORRER": {"morrer": "ser eliminado", "morre": "é eliminado", "morrem": "são eliminados", "morreu": "foi eliminado",
                      "morreram": "foram eliminados", "morri": "fui eliminado", "morrendo": "sendo eliminado"}}

# sem troca possível: a fala some e o log avisa
CRITICOS_PT = re.compile(r"(suic[ií]d\w*|se (?:matar|enforcar|cortar)|automutila\w*|estupr\w*|pedofil\w*|porn[oô]\w*|"
                         r"buceta|xota|piroca|nazist\w*|hitler|n[ií]gg?[ae]r?s?)", re.I)
CRITICOS_EN = re.compile(r"(suicid\w*|kill (?:him|her|them)self|self[- ]harm|rape\w*|pedophil\w*|porn\w*|nigg\w*)", re.I)

REGRAS_EN = [
    (r"cocaine", "white powder", 1), (r"heroin", "illegal powder", 1), (r"marijuana|weed", "green stuff", 1),
    (r"meth(?:amphetamine)?|ecstasy|lsd", "illegal substance", 1), (r"drug dealers?", "smuggler", 1),
    (r"drugs?", "illegal goods", 1), (r"fuck(?:ing|ed|er)?", "freaking", 1), (r"shit(?:ty)?", "crap", 1),
    (r"bitch(?:es)?", "jerk", 1), (r"kill(?:s|ed|ing)?\b", "@KILL", 2), (r"blood(?:y)?", "mess", 2),
    (r"terrorists?", "villain", 2), (r"drunk", "dizzy", 2),
]
KILL = {"kill": "take out", "kills": "takes out", "killed": "took out", "killing": "taking out"}


def _caso(orig, novo):
    if orig.isupper() and len(orig) > 1:
        return novo.upper()
    if orig[:1].isupper():
        return novo[:1].upper() + novo[1:]
    return novo


def _troca_artigo(art, g_orig, g_dest):
    if not art or g_orig is None or g_dest is None or g_orig == g_dest:
        return art
    tab = F2M if g_orig == "f" else M2F
    novo = tab.get(art.lower())
    return _caso(art, novo) if novo else art


def _nivel_ok(n, modo):
    return (n == 1) or (n == 2 and modo == "familia")


def suavizar(texto, modo="familia", idioma="pt"):
    """-> (texto novo, [(original, novo), ...])"""
    if not texto or modo == "off":
        return texto, []
    trocas = []
    if idioma == "en":
        for pad, novo, nivel in REGRAS_EN:
            if not _nivel_ok(nivel, modo):
                continue

            def f(m, novo=novo):
                t = m.group(0)
                nv = KILL.get(t.lower(), "take out") if novo == "@KILL" else novo
                trocas.append((t, nv))
                return _caso(t, nv)
            texto = re.sub(r"\b(?:" + pad + r")\b", f, texto, flags=re.I)
        return texto, trocas
    for pad, g_o, sing, plur, g_d, nivel in REGRAS_PT:
        if nivel == 9 or not _nivel_ok(nivel, modo):
            continue
        rx = re.compile(r"(?:\b(" + ARTIGOS + r")\s+)?\b(" + pad + r")\b(?:\s+(" + ADJETIVOS + r")\b)?", re.I)

        aceita_plural = bool(re.search(r"s\?\)?$", pad))

        def f(m, sing=sing, plur=plur, g_o=g_o, g_d=g_d, aceita_plural=aceita_plural):
            art, t, adj = m.group(1), m.group(2), m.group(3)
            if sing.startswith("@"):
                novo = VERBOS[sing].get(t.lower(), t)
            else:
                novo = plur if (aceita_plural and t.lower().endswith("s") and plur != sing) else sing
            novo = _caso(t, novo)
            art2 = _troca_artigo(art, g_o, g_d)
            adj2 = adj
            if adj and g_o and g_d and g_o != g_d:
                adj2 = _caso(adj, (ADJ_F2M if g_o == "f" else ADJ_M2F).get(adj.lower(), adj.lower()))
            orig = ((art + " ") if art else "") + t + ((" " + adj) if adj else "")
            novo_t = ((art2 + " ") if art2 else "") + novo + ((" " + adj2) if adj2 else "")
            trocas.append((orig, novo_t))
            return novo_t
        texto = rx.sub(f, texto)
    return texto, trocas


def criticos(texto, idioma="pt"):
    rx = CRITICOS_EN if idioma == "en" else CRITICOS_PT
    return sorted({m.group(0).lower() for m in rx.finditer(texto or "")})


RAIZES_1 = ("cocain", "heroin", "maconh", "crack", "droga", "trafic", "narco", "overdose", "anfetamin", "metanfet", "ecstasy",
            "suicid", "porn", "estupr", "pedofil", "buceta", "caralh", "porra", "marijuana", "drug", "nigg")
RAIZES_2 = ("matar", "assassin", "sangue", "sangrent", "terroris", "bebad", "cerveja", "vodka", "whisky", "cachaca", "blood")


def _plano(t):
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def hashtag_ok(h, modo="familia"):
    """hashtags e palavras-chave: busca pela RAIZ da palavra em qualquer lugar (inclui '#cocainagta', 'cocaina gta')."""
    t = _plano(h)
    raizes = RAIZES_1 + (RAIZES_2 if modo == "familia" else ())
    return not any(r in t for r in raizes)


def aplicar_roteiro(rot, modo="familia"):
    """Limpa o roteiro INTEIRO no lugar. Devolve (total de trocas, [(onde, original, novo)], [avisos])."""
    if modo == "off":
        return 0, [], []
    registro, avisos = [], []

    def lim(txt, onde, idioma="pt"):
        if not isinstance(txt, str):
            return txt
        c = criticos(txt, idioma)
        if c:
            avisos.append(f"{onde}: termo crítico {c}")
        novo, tr = suavizar(txt, modo, idioma)
        registro.extend((onde, a, b) for a, b in tr)
        return novo

    rot["titulo_serie"] = lim(rot.get("titulo_serie"), "título da série")
    if rot.get("titulo_original"):  # vai no crédito da descrição: também não pode ter o termo
        rot["titulo_original"] = lim(lim(rot["titulo_original"], "título original", "en"), "título original")
    rot["hashtags_gerais"] = [h for h in rot.get("hashtags_gerais") or [] if hashtag_ok(h, modo)]
    for p in rot.get("partes", []):
        pid = p.get("id", "?")
        for k, idi in (("titulo", "pt"), ("descricao", "pt"), ("gancho_tela", "pt"), ("comentario_fixado", "pt"),
                       ("gancho", "pt"), ("titulo_en", "en"), ("descricao_en", "en")):
            if k in p:
                p[k] = lim(p[k], f"parte {pid} {k}", idi)
        p["titulos_alternativos"] = [lim(t, f"parte {pid} título alternativo") for t in p.get("titulos_alternativos") or []]
        p["palavras_chave"] = [k for k in (p.get("palavras_chave") or []) if hashtag_ok(k, modo)]
        p["hashtags"] = [h for h in p.get("hashtags") or [] if hashtag_ok(h, modo)]
        th = p.get("thumb")
        if isinstance(th, dict):
            for k in ("texto", "destaque", "elemento", "seta", "emocao"):
                if k in th:
                    th[k] = lim(th[k], f"parte {pid} thumb {k}")
            th["alternativas"] = [lim(t, f"parte {pid} thumb alternativa") for t in th.get("alternativas") or []]
            if "prompt_en" in th:
                th["prompt_en"] = lim(th["prompt_en"], f"parte {pid} thumb prompt", "en")
        mantidas = []
        for i, f in enumerate(p.get("falas", []), 1):
            if criticos(f.get("texto", "")) or criticos(f.get("en", ""), "en"):
                avisos.append(f"parte {pid} fala {i} REMOVIDA (termo crítico): {f.get('texto', '')[:60]}")
                continue
            f["texto"] = lim(f.get("texto"), f"parte {pid} fala {i}")
            if "en" in f:
                f["en"] = lim(f["en"], f"parte {pid} fala {i} (en)", "en")
            mantidas.append(f)
        if p.get("falas"):
            p["falas"] = mantidas
    return len(registro), registro, avisos


if __name__ == "__main__":
    t = " ".join(sys.argv[1:]) or "A cocaína da cidade mata muita gente e a polícia morreu de rir"
    print(suavizar(t))
