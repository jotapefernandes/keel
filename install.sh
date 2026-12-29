#!/bin/bash
# Instala o Keel (ou atualiza). Compila no seu Mac a partir do codigo do repositorio.
set -euo pipefail

# tudo dentro de main: se o download do script for cortado no meio, nada roda
main() {
REPO="${KEEL_REPO:-https://github.com/jotapefernandes/keel.git}"
SRC="$HOME/Library/Application Support/Keel/src"
# mensagens no idioma do Mac: say <portugues> <ingles>
MAC_LANG="$(defaults read -g AppleLanguages 2>/dev/null | sed -n 2p || true)"
say() { case "$MAC_LANG" in *pt*) echo "$1" ;; *) echo "$2" ;; esac; }

if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install >/dev/null 2>&1 || true
  say "Instale as Command Line Tools (janela que abriu) e rode este comando de novo." \
      "Install the Command Line Tools (in the window that opened) and run this command again."
  exit 1
fi
if [ -d "$SRC/.git" ]; then
  git -C "$SRC" fetch --quiet --tags origin || say "Aviso: nao consegui atualizar tudo; uso o que ja tenho." \
    "Warning: could not fetch everything; using what is already here."
else
  mkdir -p "$(dirname "$SRC")"
  git clone --quiet "$REPO" "$SRC"
fi
TAG="$(git -C "$SRC" tag --list 'v*' --sort=-v:refname | head -n 1)"
if [ -z "$TAG" ]; then say "Nenhuma versao publicada: nada instalado." "No published version: nothing installed."; exit 1; fi
# S18: so compila versao assinada com a chave do projeto
SIGNERS="$(mktemp)"
printf '%s\n' "keel-release ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK0zdfxouZuiD+sM2uVss2MKw5h2dmd1UDVONcg4cVlO keel-release" > "$SIGNERS"
if ! git -C "$SRC" -c gpg.program=/usr/bin/false -c gpg.openpgp.program=/usr/bin/false \
     -c gpg.x509.program=/usr/bin/false -c gpg.format=ssh -c gpg.ssh.allowedSignersFile="$SIGNERS" verify-tag "refs/tags/$TAG" >/dev/null 2>&1 \
   || ! git -C "$SRC" cat-file tag "refs/tags/$TAG" | grep -qx "tag $TAG"; then
  rm -f "$SIGNERS"; say "A assinatura da versao $TAG nao confere: nada instalado." "The signature of version $TAG does not match: nothing installed."; exit 1
fi
rm -f "$SIGNERS"
# pelo commit, nunca pelo nome: um branch chamado "refs/tags/vX.Y.Z" teria preferencia sobre a etiqueta
COMMIT="$(git -C "$SRC" rev-parse --verify --quiet "refs/tags/$TAG^{commit}")"
git -C "$SRC" checkout --quiet --detach "$COMMIT"
bash "$SRC/app/build.sh"
[ -n "${KEEL_NO_OPEN:-}" ] || open "$HOME/Applications/Keel.app"
}

main "$@"
