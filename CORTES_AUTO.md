# Cortes automáticos de live (do link ao corte pronto)

Um workflow só, **sem escrever `cortes.json` à mão**: **Actions → "0 - Cortes automáticos (do link ao corte pronto)" → Run workflow.**

```
planejar -> analisar (voz + texto, em paralelo se a live for longa) -> baixar o chat (Twitch) -> escolher os melhores
momentos -> renderizar (a edição de sempre, não a da dublagem) -> legenda automática -> Release
```

## Campos
| Campo | O que colocar |
|---|---|
| `url` | link da live/VOD (Twitch, YouTube, Kick) ou do canal (pega o último VOD) |
| `job` | nome do trabalho, ex.: `2026-11-30-streamer` |
| `quantidade` | `auto` (cerca de 1 a cada 5 min de live, **só os que passarem na nota mínima**) ou um número |
| `legenda` | `auto` (legenda automática) · `nenhuma` · `rascunho` (espera a revisão do Claude, como antes) |
| `inicio` / `fim` | opcional, para analisar só um pedaço (`h:mm:ss`) |
| `idioma`, `modelo` | `auto` e `small` (padrões) |
| `opcoes` | JSON opcional: `{"min_s":25,"max_s":90,"nota_minima":6.5,"llm":"auto","modelo_llm":"","chat":true}` |

## O que sai
- Release com `corte_01_vertical.mp4`, `corte_02...` (**01 é o de maior nota**).
- `jobs/<job>/publicacao.md`: título com gancho, descrição **com crédito**, hashtags (títulos e descrições passam pelo filtro family friendly).
- `jobs/<job>/selecao.md`: nota e motivo de cada momento escolhido **e dos descartados**, para você conferir se a IA errou.
- `jobs/<job>/cortes.json`: gerado sozinho (pode editar e rodar `2 - Renderizar cortes` de novo).

## Como ele escolhe (e como eu medi se está bom)
1. **Ranking** (`scripts/momentos.py`): soma sinais numa janela de ~40 s: velocidade do chat e mensagens de reação (kkk, LUL, Pog), voz alta, risada e exclamações no texto.
2. **IA gratuita** (Gemini ou GitHub Models) lê o trecho de cada candidato e decide: serve? onde começa e termina? qual título? Mesmas regras do `SKILL.md`: gancho, clímax, entende-se sozinho, no máximo 90 s.
3. **Limites ajustados** para não cortar no meio da fala; cortes da mesma cena são descartados; entrega os N melhores acima da nota mínima. Se a live não tem N bons momentos, entrega menos, de propósito.
4. Sem IA (cota acabou, sem chave): usa só o ranking, com títulos genéricos, e avisa.

**Auditoria da análise antiga e do ranking novo** (`python scripts/avaliar_momentos.py`): usei os 66 cortes que o Claude escolheu em 22 blocos de 20 min como "gabarito" e medi quantos aparecem entre os K primeiros candidatos:

| Método | top 3 | top 5 | top 8 |
|---|---|---|---|
| Acaso | 18% | 30% | 48% |
| Análise antiga (só "!!" de energia da voz) | 32% | 52% | 80% |
| **Ranking novo** | **52%** | **71%** | **85%** |

Achados: (a) o **chat é o sinal mais forte** (sozinho, 65% no top 5), mas o link de VOD não baixava chat: agora baixa (Twitch); (b) normalizar cada sinal pelo "normal local" **piorava** o resultado e foi trocado por soma em janelas de 40 s; (c) o campo de picos sem fala (`picos.txt`) não ajudou (peso zero). Só com o ranking, sem IA, o robô repete **55%** dos cortes que o Claude escolheu (3 por bloco). O resto vem do conteúdo (história engraçada sem pico de chat), que é o trabalho da IA.

## Legenda automática
Medi 69 legendas que o Claude revisou: ele mexe em só 1,3% das palavras (apaga) e 2,1% (troca), reduz as vozes de 2,9 para 1,8 por corte e junta ~20% dos blocos. A etapa `auto` faz isso sozinha (no máximo 2 vozes, apaga fragmento de baixa confiança, junta bloco curtíssimo, mantém a posição estável): fica com 1.605 blocos contra 1.596 do Claude e 96% do mesmo texto. Palavras que o Whisper erra (nomes, gírias) **não** são corrigidas; o `vocabulario` do `cortes.json` ajuda.

## Fluxo ao vivo (blocos de 20 min)
O `gravar-bloco` agora escolhe os cortes sozinho logo depois de analisar cada bloco (`auto=1`, padrão) e dispara a legenda automática. Para voltar ao modo "o Claude escolhe": rode com `auto=0`. A quantidade vem de `quantidade` (padrão `auto`, ~4 por bloco de 20 min, só os bons).

## Limites e cuidados
- **Gemini** (segredo `GEMINI_API_KEY`, grátis) ou GitHub Models; a cota diária é limitada. Uma live usa umas 4 a 8 chamadas.
- **Chat de VOD** vem de uma biblioteca não oficial (`chat-downloader`): é "melhor esforço". Se falhar, o log diz `CHAT_INDISPONIVEL` e o ranking segue só com voz e texto (cai de 52% para ~41% no top 3).
- **YouTube** pode bloquear o servidor: use o segredo `YT_COOKIES` (já suportado).
- Lives longas (mais de 4 h) são divididas em partes de ~3 h analisadas ao mesmo tempo.
- Direitos: a live é do streamer. Cortes de lives de terceiros pedem autorização/crédito (já vai no `publicacao.md`) e **música de fundo da live pode gerar claim**.
