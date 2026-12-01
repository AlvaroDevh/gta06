#!/usr/bin/env python3
"""
Baixa o CHAT de um VOD da Twitch (o chat que passou durante a live), para o ranking de momentos usar.
O chat explodindo é o sinal mais forte de um bom corte (nos testes, sozinho acerta mais que a voz e o texto juntos).

  chat_vod.py --job J [--inicio h:mm:ss] [--fim h:mm:ss] [--max-min 25]

Lê o link do VOD em jobs/J/meta.json e grava jobs/J/chat.jsonl  ({"t": segundos no vídeo, "u": usuário, "m": texto}).
É "melhor esforço": usa a biblioteca chat-downloader (acesso não oficial). Se falhar, avisa e o resto do robô segue sem chat.
"""
import argparse, json, os, re, sys, time


def seg(v):
    if v in (None, ""):
        return None
    t = 0.0
    for x in str(v).split(":"):
        t = t * 60 + float(x)
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--inicio", default="")
    ap.add_argument("--fim", default="")
    ap.add_argument("--max-min", type=float, default=25.0, help="para depois desse tempo (a live segue sem o resto do chat)")
    a = ap.parse_args()
    pasta = os.path.join("jobs", a.job)
    meta = json.load(open(os.path.join(pasta, "meta.json"), encoding="utf-8"))
    url = meta.get("url") or ""
    if not re.search(r"twitch\.tv/videos/\d+", url):
        print(f"CHAT_INDISPONIVEL: só VODs da Twitch têm chat baixável (link: {url[:60]})", flush=True)
        return
    destino = os.path.join(pasta, "chat.jsonl")
    if os.path.isfile(destino) and os.path.getsize(destino) > 1000:
        print("chat já existe, mantendo", flush=True)
        return
    try:
        from chat_downloader import ChatDownloader
        ini, fim = seg(a.inicio), seg(a.fim)
        kw = {}
        if ini:
            kw["start_time"] = ini
        if fim:
            kw["end_time"] = fim
        chat = ChatDownloader().get_chat(url, **kw)
        t0, n = time.time(), 0
        ultimo_log = t0
        with open(destino + ".tmp", "w", encoding="utf-8") as f:
            for m in chat:
                txt = (m.get("message") or "").strip()
                if not txt:
                    continue
                t = float(m.get("time_in_seconds") or 0)
                f.write(json.dumps({"t": round(t, 1), "u": (m.get("author") or {}).get("name", ""), "m": txt},
                                   ensure_ascii=False) + "\n")
                n += 1
                if time.time() - ultimo_log > 60:
                    ultimo_log = time.time()
                    print(f"   chat: {n} mensagens, até {t / 60:.0f} min do vídeo", flush=True)
                if time.time() - t0 > a.max_min * 60:
                    print(f"   chat: parei por tempo ({a.max_min:.0f} min); fica só o que deu para baixar", flush=True)
                    break
        os.replace(destino + ".tmp", destino)
        print(f"CHAT_OK {n} mensagens", flush=True)
    except Exception as e:
        for p in (destino + ".tmp",):
            if os.path.exists(p):
                os.remove(p)
        print(f"CHAT_INDISPONIVEL: {str(e)[:200]}. Seguindo sem o chat (o ranking usa só voz e texto).", flush=True)


if __name__ == "__main__":
    main()
