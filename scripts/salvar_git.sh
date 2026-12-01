#!/usr/bin/env bash
# Salva arquivos no repositório sem brigar com outras execuções (push ao mesmo tempo, mesmo arquivo criado por duas).
#   bash scripts/salvar_git.sh "mensagem do commit" jobs/MEU-JOB [outros caminhos...]
# Se houver conflito, vale a versão DESTA execução nos caminhos informados (os outros arquivos do repositório não são tocados).
msg="$1"; shift
RAMO="${GITHUB_REF_NAME:-main}"
git config user.name "robo-cortes"
git config user.email "robo-cortes@users.noreply.github.com"
git add -A -- "$@"
if git diff --cached --quiet; then echo "nada novo para salvar"; exit 0; fi
git commit -q -m "$msg"
for i in 1 2 3 4 5; do
  if git pull --rebase -q -X theirs origin "$RAMO" && git push -q origin "HEAD:$RAMO"; then echo "salvo"; exit 0; fi
  git rebase --abort 2>/dev/null || true   # sem isto o próximo pull falha com "unmerged files" (o erro que apareceu antes)
  sleep $((i * 4))
done
# último recurso: recomeça da ponta do ramo e refaz o commit só com estes caminhos
git fetch -q origin "$RAMO"
git reset -q "origin/$RAMO"
git add -A -- "$@"
if git diff --cached --quiet; then exit 0; fi
git commit -q -m "$msg"
git push -q origin "HEAD:$RAMO" && echo "salvo (refeito sobre a ponta do ramo)"
