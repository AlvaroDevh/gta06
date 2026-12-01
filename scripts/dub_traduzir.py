#!/usr/bin/env python3
"""
Preenche o INGLÊS do roteiro (cada fala, título e descrição) quando faltar, para gerar as legendas .en.srt do YouTube.
Serve para roteiros escritos/editados à mão ou antigos. O roteiro novo já sai com o inglês.

  dub_traduzir.py --job J [--forcar] [--llm auto|github|gemini] [--modelo-llm ...]

--forcar traduz tudo de novo (use depois de editar as falas em português).
"""
import argparse, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SISTEMA = ("Você traduz roteiros de vídeos curtos de português do Brasil para inglês americano natural e falado, "
           "mantendo o sentido, o tom e nomes de jogos. Responda SEMPRE e SOMENTE com JSON válido.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--forcar", action="store_true")
    ap.add_argument("--llm", default="auto", choices=["auto", "github", "gemini"])
    ap.add_argument("--modelo-llm", default="")
    a = ap.parse_args()
    caminho = os.path.join("jobs", a.job, "roteiro.json")
    rot = json.load(open(caminho, encoding="utf-8"))
    llm, feitas = None, 0
    for p in rot["partes"]:
        falas = p.get("falas", [])
        falta = a.forcar or any(not f.get("en") for f in falas) or not p.get("titulo_en")
        if not falta or not falas:
            continue
        if llm is None:
            from llm_gratis import LLM
            llm = LLM(a.llm, a.modelo_llm, SISTEMA)
        lista = "\n".join(f"{i}. {f['texto']}" for i, f in enumerate(falas, 1))
        prompt = f"""Traduza para inglês americano natural e falado (é a legenda de um vídeo curto de games).
Mantenha uma tradução por fala, na mesma ordem e com a mesma quantidade ({len(falas)} itens). Frases curtas.
Não use palavras de drogas, palavrão ou violência gráfica: troque por termos neutros (cocaine -> white powder, kill -> take out).
Também traduza o título e a descrição.

TÍTULO: {p.get('titulo', '')}
DESCRIÇÃO: {p.get('descricao', '')}
FALAS:
{lista}

Responda: {{"titulo_en":"","descricao_en":"","en":["tradução da fala 1","tradução da fala 2"]}}"""
        r = llm.json(prompt, 5000)
        en = r.get("en") or []
        if len(en) != len(falas):
            print(f"   AVISO parte {p['id']}: a IA devolveu {len(en)} traduções para {len(falas)} falas; usando as que alinham", flush=True)
        for f, t in zip(falas, en):
            if isinstance(t, str) and t.strip():
                f["en"] = " ".join(t.split())
        if r.get("titulo_en"):
            p["titulo_en"] = str(r["titulo_en"]).strip()
        if r.get("descricao_en"):
            p["descricao_en"] = str(r["descricao_en"]).strip()
        feitas += 1
        print(f"TRADUZIDO parte {p['id']}: {sum(1 for f in falas if f.get('en'))}/{len(falas)} falas", flush=True)
    if feitas:
        json.dump(rot, open(caminho, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    else:
        print("inglês já completo em todas as partes", flush=True)


if __name__ == "__main__":
    main()
