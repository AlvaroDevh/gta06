#!/usr/bin/env python3
"""
IA gratuita para os robôs: Gemini (segredo GEMINI_API_KEY) ou GitHub Models (GITHUB_TOKEN, permissão `models: read`).
Descobre sozinho os modelos Gemini que a sua chave pode usar, troca de modelo se um falhar e espera o limite por minuto.

  from llm_gratis import LLM
  llm = LLM("auto", "")          # auto = Gemini se houver chave, senão GitHub Models
  resposta = llm.json("... responda em JSON ...")
"""
import json, os, random, re, sys, time, urllib.error, urllib.parse, urllib.request, zlib

SISTEMA_PADRAO = "Responda SEMPRE e SOMENTE com JSON válido, sem texto antes ou depois."

# ------------------------------------------------------------------ LLM
class _Redir(urllib.request.HTTPRedirectHandler):
    """Segue redirecionamentos mantendo POST + corpo (como `curl -L`); não manda o token para outro domínio."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        cab = dict(req.header_items())
        if urllib.parse.urlparse(newurl).netloc != urllib.parse.urlparse(req.full_url).netloc:
            cab = {k: v for k, v in cab.items() if k.lower() not in ("authorization", "x-goog-api-key")}
        return urllib.request.Request(newurl, data=req.data, headers=cab, method=req.get_method())


_abrir = urllib.request.build_opener(_Redir).open


GEMINI_BASE = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")


def http_get_json(url, cab, tentativas=3):
    ultimo = ""
    for t in range(tentativas):
        try:
            with _abrir(urllib.request.Request(url, headers=cab), timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            ultimo = f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}"
            if e.code < 500 and e.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            ultimo = str(e)
        time.sleep(3 * (t + 1))
    raise RuntimeError(ultimo)


def http_json(url, corpo, cab, tentativas=6, rapido=False):
    dados = json.dumps(corpo).encode()
    ultimo, nao_json = "", 0
    for t in range(tentativas):
        req = urllib.request.Request(url, data=dados, headers=cab, method="POST")
        try:
            with _abrir(req, timeout=180) as r:
                bruto = r.read()
                try:
                    return json.loads(bruto)
                except ValueError:
                    ultimo = f"resposta que não é JSON (status {r.status}, de {r.geturl()}): {bruto[:300]!r}"
                    print("   " + ultimo, flush=True)
                    nao_json += 1
                    if nao_json >= 2:
                        break
                    time.sleep(6)
                    continue
        except urllib.error.HTTPError as e:
            ultimo = f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:900]}"
            if rapido:
                raise RuntimeError(ultimo)  # quem chama troca de modelo em vez de esperar aqui
            if e.code == 429 and re.search(r"per ?day|PerDay|daily", ultimo, re.I):
                raise RuntimeError(ultimo)  # cota do dia acabou: esperar não adianta
            if e.code in (429, 500, 502, 503, 504):
                espera = min(90.0, float(e.headers.get("Retry-After") or 0) or 10.0 * (t + 1))
                print(f"   LLM {e.code}, esperando {espera:.0f}s (tentativa {t + 1}/{tentativas})", flush=True)
                time.sleep(espera)
                continue
            raise RuntimeError(ultimo)
        except (urllib.error.URLError, TimeoutError) as e:
            ultimo = str(e)
            time.sleep(5 * (t + 1))
    raise RuntimeError("LLM indisponível: " + ultimo)


def modelos_gemini(chave, preferido=""):
    """Modelos 'flash' de texto que a SUA chave enxerga, do mais novo ao mais antigo (flash antes de flash-lite)."""
    achados = []
    try:
        r = http_get_json(f"{GEMINI_BASE}/models?pageSize=200", {"x-goog-api-key": chave})
        for m in r.get("models", []):
            nome = m.get("name", "").split("/")[-1]
            if "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            mm = re.fullmatch(r"gemini-(\d+(?:\.\d+)*)-flash(-lite)?", nome)
            if mm:
                achados.append((bool(mm.group(2)), [-int(x) for x in mm.group(1).split(".")], nome))
    except RuntimeError as e:
        if "API key not valid" in str(e) or "API_KEY_INVALID" in str(e):
            sys.exit("ERRO_ROTEIRO a GEMINI_API_KEY não é válida: copie a chave de novo em aistudio.google.com e atualize o segredo")
        print(f"   não consegui listar os modelos do Gemini ({str(e)[:140]})", flush=True)
    achados.sort(key=lambda x: (x[0], x[1]))
    lista = [n for _, _, n in achados]
    reserva = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-2.5-flash", "gemini-2.0-flash"]
    out = []
    for m in ([preferido] if preferido else []) + lista + reserva:
        if m and m not in out:
            out.append(m)
    return out


class LLM:
    def __init__(self, provedor, modelo, sistema=SISTEMA_PADRAO):
        self.sistema = sistema
        self.pausa = 13  # o plano grátis aceita poucos pedidos por minuto (~5 nos modelos flash)
        self.bloqueio = {}  # modelo -> até quando evitar (1e9 = não volta nesta execução)
        gem = os.environ.get("GEMINI_API_KEY", "")
        if provedor == "auto":
            provedor = "gemini" if gem else "github"
        self.provedor = provedor
        if provedor == "gemini":
            if not gem:
                sys.exit("ERRO_ROTEIRO falta o segredo GEMINI_API_KEY")
            cands = modelos_gemini(gem, modelo)
            seed = os.environ.get("JOB") or os.environ.get("GITHUB_RUN_ID") or ""
            if seed and not modelo and len(cands) > 2:
                # cada modelo tem a sua cota: trabalhos rodando juntos começam em modelos diferentes
                k = zlib.crc32(seed.encode()) % 3
                topo = cands[:3]
                cands = topo[k:] + topo[:k] + cands[3:]
            self.candidatos = cands
            self.modelo = cands[0]
            print("   modelos Gemini (ordem de tentativa):", ", ".join(cands[:5]), flush=True)
        else:
            if not os.environ.get("GITHUB_TOKEN"):
                sys.exit("ERRO_ROTEIRO falta GITHUB_TOKEN (e a permissão `models: read` no workflow)")
            self.modelo = modelo or "openai/gpt-4.1-mini"
            self.reservas = [m for m in ("openai/gpt-4o-mini", "openai/gpt-4.1") if m != self.modelo]
        self.json_mode = True
        print(f"LLM: {self.provedor} / {self.modelo}", flush=True)

    # ---- Gemini: descanso por modelo
    def _bloquear(self, modelo, msg, segundos=None):
        m = msg or ""
        if segundos is None:
            if re.search(r"HTTP (404|403)|no longer available|not found|limit:\s*0\b|per ?day|PerDay|daily", m, re.I):
                segundos = 1e9
            elif "HTTP 429" in m:
                r = re.search(r'retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"|retry in (\d+(?:\.\d+)?)s', m, re.I)
                segundos = float(r.group(1) or r.group(2)) + 3 if r else 65
            elif re.search(r"HTTP 5\d\d", m):
                segundos = 45
            else:
                segundos = 120
        self.bloqueio[modelo] = time.time() + segundos
        return segundos

    def _escolher(self):
        esperado = 0.0
        while True:
            agora = time.time()
            livres = [m for m in self.candidatos if self.bloqueio.get(m, 0) <= agora]
            if livres:
                return livres[0]
            ativos = [m for m in self.candidatos if self.bloqueio.get(m, 0) < 1e8]
            if not ativos:
                raise RuntimeError("todos os modelos Gemini estão sem cota hoje ou indisponíveis. Veja os limites em "
                                   "aistudio.google.com (Rate limits), rode menos vídeos ao mesmo tempo ou tente mais tarde.")
            espera = min(min(self.bloqueio[m] for m in ativos) - agora, 90)
            espera = max(espera, 2)
            esperado += espera
            if esperado > 900:
                raise RuntimeError("esperei 15 min e os modelos Gemini continuam ocupados (cota/sobrecarga do Google)")
            print(f"   todos os modelos Gemini ocupados; esperando {espera:.0f}s", flush=True)
            time.sleep(espera)

    def json(self, usuario, max_saida=3500):
        ultimo = ""
        for tentativa in range(4):
            txt = self._chamar(usuario if tentativa == 0 else
                               usuario + "\n\nIMPORTANTE: devolva apenas o JSON, sem comentários nem ``` .", max_saida)
            try:
                return extrair_json(txt)
            except Exception:
                ultimo = txt[:160].replace("\n", " ")
                print(f"   resposta não era JSON válido (começa com: {ultimo!r}); tentando de novo"
                      f"{' em outro modelo' if self.provedor == 'gemini' else ''}", flush=True)
                if self.provedor == "gemini":
                    self._bloquear(self.modelo, "json inválido", 120)
        raise RuntimeError("o modelo não devolveu JSON válido")

    def _chamar(self, usuario, max_saida):
        if self.provedor == "gemini":
            cab = {"Content-Type": "application/json", "x-goog-api-key": os.environ["GEMINI_API_KEY"]}
            corpo = {"systemInstruction": {"parts": [{"text": self.sistema}]},
                     "contents": [{"role": "user", "parts": [{"text": usuario}]}],
                     "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json",
                                          "maxOutputTokens": max_saida + 4000}}
            falhas = 0
            while True:
                self.modelo = self._escolher()
                try:
                    r = http_json(f"{GEMINI_BASE}/models/{self.modelo}:generateContent", corpo, cab, rapido=True)
                    if not r.get("candidates"):
                        raise RuntimeError("Gemini sem resposta: " + json.dumps(r, ensure_ascii=False)[:300])
                    txt = "".join(p.get("text", "") for p in r["candidates"][0].get("content", {}).get("parts", []))
                    corte = r["candidates"][0].get("finishReason") == "MAX_TOKENS"
                    if corte and corpo["generationConfig"]["maxOutputTokens"] < 16000:
                        # resposta cortada por falta de espaço: pede de novo com o dobro (consertar o JSON perderia o fim do roteiro)
                        corpo["generationConfig"]["maxOutputTokens"] *= 2
                        print(f"   resposta cortada pelo limite de tamanho; pedindo de novo com mais espaço", flush=True)
                        continue
                    if not txt.strip():
                        raise RuntimeError("Gemini devolveu texto vazio")
                    time.sleep(self.pausa + random.uniform(0, 4))
                    return txt
                except RuntimeError as e:
                    msg = str(e)
                    if "API key not valid" in msg or "API_KEY_INVALID" in msg:
                        sys.exit("ERRO_ROTEIRO a GEMINI_API_KEY não é válida: gere outra em aistudio.google.com e atualize o segredo")
                    seg = self._bloquear(self.modelo, msg)
                    falhas += 1
                    curto = re.sub(r"\s+", " ", msg)[:110]
                    print(f"   {self.modelo} indisponível ({curto}); "
                          f"{'fora desta execução' if seg > 1e8 else f'descansando {seg:.0f}s'}", flush=True)
                    if falhas >= 20:
                        raise RuntimeError("20 falhas seguidas nos modelos Gemini: " + curto)
        corpo = {"model": self.modelo, "temperature": 0.4, "max_tokens": max_saida,
                 "messages": [{"role": "system", "content": self.sistema}, {"role": "user", "content": usuario}]}
        if self.json_mode:
            corpo["response_format"] = {"type": "json_object"}
        cab = {"Content-Type": "application/json", "Accept": "application/vnd.github+json",
               "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "X-GitHub-Api-Version": "2022-11-28"}
        try:
            r = http_json("https://models.github.ai/inference/chat/completions", corpo, cab)
            if "choices" not in r:
                raise RuntimeError("resposta sem 'choices': " + json.dumps(r, ensure_ascii=False)[:300])
        except RuntimeError as e:
            if self.reservas and "429" not in str(e) and "RateLimit" not in str(e):
                print(f"   modelo {self.modelo} falhou ({str(e)[:160]}); tentando {self.reservas[0]}", flush=True)
                self.modelo = self.reservas.pop(0)
                return self._chamar(usuario, max_saida)
            if self.json_mode and "response_format" in str(e):
                self.json_mode = False
                return self._chamar(usuario, max_saida)
            if "429" in str(e) or "RateLimit" in str(e):
                raise RuntimeError(str(e) + "\n   Acabou a cota grátis do GitHub Models por hoje. Opções: tentar amanhã, "
                                   "criar o segredo GEMINI_API_KEY (grátis) ou pedir ao Claude para escrever o roteiro.json.")
            raise
        time.sleep(4)  # respeita o limite de pedidos por minuto da cota grátis
        return r["choices"][0]["message"]["content"]



def _reparar(txt):
    """JSON cortado no meio (resposta truncada): descarta o item incompleto e fecha colchetes e chaves."""
    pilha, em_str, esc, pontos = [], False, False, []
    for i, c in enumerate(txt):
        if em_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                em_str = False
            continue
        if c == '"':
            em_str = True
        elif c in "{[":
            pilha.append("}" if c == "{" else "]")
        elif c in "}]":
            if pilha:
                pilha.pop()
            pontos.append((i + 1, list(pilha)))
        elif c == ",":
            pontos.append((i, list(pilha)))
    for pos, p in reversed(pontos[-40:]):
        cand = txt[:pos].rstrip().rstrip(",") + "".join(reversed(p))
        try:
            return json.loads(cand)
        except ValueError:
            continue
    raise ValueError("JSON irreparável")


def extrair_json(txt):
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip(), flags=re.M).strip()
    i = txt.find("{")
    if i < 0:
        raise ValueError("sem JSON")
    j = txt.rfind("}")
    for trecho in (txt[i:j + 1], re.sub(r",\s*([}\]])", r"\1", txt[i:j + 1])):
        try:
            return json.loads(trecho)
        except ValueError:
            pass
    return _reparar(txt[i:])
