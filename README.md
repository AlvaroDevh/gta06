# cortes-lives-app

Robô de cortes de live: você manda **só o link** (Twitch, YouTube ou Kick) e saem cortes verticais prontos, com título e legenda palavra por palavra.

## Como funciona
1. **Analisar** (`.github/workflows/analisar.yml`) – baixa só o **áudio** da live, transcreve com Whisper (rodando aqui mesmo, sem API paga) e marca picos de volume. Salva tudo em `jobs/<nome>/`.
2. **Escolher** – o Claude lê a transcrição e escreve `jobs/<nome>/cortes.json` com os melhores momentos.
3. **Renderizar** (`.github/workflows/renderizar.yml`) – baixa **só os trechos escolhidos** em até 1080p, monta o vídeo vertical 9:16 com legenda e publica tudo numa **Release** com o nome do trabalho.

- **Legenda inteligente** (`.github/workflows/legendar.yml`) – legenda gravada no vídeo como de editor: palavra por palavra, só branco com o amarelo passando na palavra dita, quem fala separado (itálico e travessão na troca), posição que sobe sozinha quando cobriria o personagem, e revisão do Claude antes de gravar. Serve para os cortes e para qualquer vídeo avulso. Detalhes em `LEGENDAR.md`.
- **Cortes automáticos de live** (`.github/workflows/cortes-auto.yml`) – do link ao corte pronto, sem escrever `cortes.json`: analisa, escolhe os melhores momentos com IA gratuita, renderiza e legenda. Detalhes e auditoria de qualidade em `CORTES_AUTO.md`.
- **Resumir e dublar vídeo** (`.github/workflows/dublar.yml`) – pega um vídeo inteiro em outra língua (ex.: 25 min em inglês), resume o roteiro, divide em partes, dubla em português, legenda palavra por palavra e monta em 9:16 com fundo borrado. Tudo grátis. Detalhes em `DUBLAR.md`.

Os cortes ficam em **Releases** (lado direito da página do repositório). Depois é só baixar e postar, com o título, a descrição e as hashtags do `publicacao.md`.

## Usar pelo Claude
Mande o link e diga "faz os cortes". Exemplos:
- `https://www.twitch.tv/nomedocanal` → pega a live atual (o que já foi transmitido) ou a última
- `https://www.twitch.tv/videos/123456789`
- `https://kick.com/nomedocanal` → pega o último VOD (a live atual só aparece quando termina)
- `https://www.youtube.com/watch?v=...` (depois que a live terminar; o YouTube costuma bloquear)

## Usar na mão
Aba **Actions** → "1 - Analisar live" → **Run workflow** → link + nome. Depois crie `jobs/<nome>/cortes.json` e rode "2 - Renderizar cortes".

## Limites
- Twitch: funciona durante e depois da live (enquanto o VOD existir e for público).
- YouTube/Kick: mande depois que a live virar VOD. O YouTube às vezes bloqueia downloads vindos de servidores.
- Cada análise roda até ~5,5 h no GitHub; lives maiores são analisadas em partes.

Respeite os direitos dos streamers: dê crédito e prefira canais que liberam cortes.
