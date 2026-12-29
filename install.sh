#!/bin/bash
# Instala o Keel (ou atualiza). Compila no seu Mac a partir do codigo do repositorio.
set -euo pipefail

# tudo dentro de main: se o download do script for cortado no meio, nada roda
main() {
REPO="${KEEL_REPO:-https://github.com/jotapefernandes/keel.git}"
SRC="$HOME/Library/Application Support/Keel/src"

if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install >/dev/null 2>&1 || true
  echo "Instale as Command Line Tools (janela que abriu) e rode este comando de novo."
  exit 1
fi
if [ -d "$SRC/.git" ]; then
  git -C "$SRC" fetch --quiet --tags origin || echo "Aviso: nao consegui atualizar tudo; uso o que ja tenho."
else
  mkdir -p "$(dirname "$SRC")"
  git clone --quiet "$REPO" "$SRC"
fi
TAG="$(git -C "$SRC" tag --list 'v*' --sort=-v:refname | head -n 1)"
[ -n "$TAG" ] && git -C "$SRC" checkout --quiet "$TAG"
bash "$SRC/app/build.sh"
[ -n "${KEEL_NO_OPEN:-}" ] || open "$HOME/Applications/Keel.app"
}

main "$@"
