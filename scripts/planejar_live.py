#!/usr/bin/env python3
"""
Decide como analisar uma live: inteira numa máquina ou em PARTES em paralelo (lives longas).

  planejar_live.py <url> --job J [--inicio h:mm:ss] [--fim h:mm:ss] [--parte-h 3] [--limite-h 4]

Escreve no GITHUB_OUTPUT:  partes=[{"job":"J-p1","inicio":"0:00:00","fim":"3:00:00"}, ...]   e   varias=true|false
Até 4 h: uma parte só (job = J). Acima: partes de ~3 h, rodando ao mesmo tempo (cada 1 h de áudio leva ~20-25 min).
Se não der para saber a duração (live ainda no ar), analisa tudo numa parte só.
"""
import argparse, json, math, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--job", required=True)
    ap.add_argument("--inicio", default="")
    ap.add_argument("--fim", default="")
    ap.add_argument("--parte-h", type=float, default=3.0)
    ap.add_argument("--limite-h", type=float, default=4.0)
    a = ap.parse_args()
    import baixar
    ini = baixar.seg(a.inicio) or 0.0
    fim = baixar.seg(a.fim)
    dur = None
    try:
        url, extra = baixar.resolver(a.url)
        _, i = baixar.info_com_reserva(url, extra)
        dur = i.get("duration") or extra.get("duracao")
    except SystemExit:
        raise
    except Exception as e:
        print(f"não consegui medir a duração ({str(e)[:120]}); analisando tudo numa parte", flush=True)
    fim_real = fim if fim else dur
    partes = [{"job": a.job, "inicio": a.inicio, "fim": a.fim}]
    if fim_real and (fim_real - ini) > a.limite_h * 3600:
        total = fim_real - ini
        n = min(8, math.ceil(total / (a.parte_h * 3600)))
        passo = total / n
        partes = []
        for k in range(n):
            ps = ini + k * passo
            pe = ini + (k + 1) * passo
            partes.append({"job": f"{a.job}-p{k + 1}", "inicio": baixar.hms(ps),
                           "fim": baixar.hms(pe) if (k < n - 1 or fim) else ""})
    print(f"live de {((dur or 0) / 3600):.1f} h -> {len(partes)} parte(s): {json.dumps(partes)}", flush=True)
    saida = os.environ.get("GITHUB_OUTPUT")
    if saida:
        with open(saida, "a") as f:
            f.write(f"partes={json.dumps(partes)}\nvarias={'true' if len(partes) > 1 else 'false'}\n")


if __name__ == "__main__":
    main()
