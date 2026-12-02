#!/usr/bin/env bash
# #14175: answer whether a master push commit is strictly older than origin/master.
#
# Prints "true" to stdout ONLY when origin/refs/heads/master resolves to a
# different commit AND HEAD/target commit is a strict ancestor of that master tip.
# Every error or ambiguity fails safe toward running the commit ("false").
set -uo pipefail

COMMIT_SHA="${1:-}"
REMOTE="${CI_SUPERSEDED_REMOTE:-origin}"

emit() {
  echo "$1"
  if [ $# -ge 2 ]; then
    echo "ci-master-superseded: $2" >&2
  fi
  exit 0
}

[ -n "$COMMIT_SHA" ] || emit false "no commit sha given"

if ! git cat-file -e "${COMMIT_SHA}^{commit}" 2>/dev/null; then
  emit false "commit ${COMMIT_SHA} not present locally"
fi

TIP="$(git ls-remote "$REMOTE" refs/heads/master 2>/dev/null | awk 'NR==1 {print $1}')" \
  || emit false "could not query ${REMOTE} master"

[ -n "$TIP" ] || emit false "empty master tip from ${REMOTE}"

if [ "$TIP" = "$COMMIT_SHA" ]; then
  emit false "${COMMIT_SHA} is master head"
fi

if ! git cat-file -e "${TIP}^{commit}" 2>/dev/null; then
  GIT_TERMINAL_PROMPT=0 git fetch --quiet "$REMOTE" refs/heads/master 2>/dev/null \
    || GIT_TERMINAL_PROMPT=0 git fetch --quiet "$REMOTE" "$TIP" 2>/dev/null \
    || true
fi

if ! git cat-file -e "${TIP}^{commit}" 2>/dev/null; then
  emit false "master tip ${TIP} unavailable locally"
fi

if git merge-base --is-ancestor "$COMMIT_SHA" "$TIP" 2>/dev/null; then
  emit true "${COMMIT_SHA} is superseded by master tip ${TIP}"
fi

emit false "${COMMIT_SHA} is not an ancestor of master tip ${TIP}"
