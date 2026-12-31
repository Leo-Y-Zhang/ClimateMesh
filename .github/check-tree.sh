#!/usr/bin/env bash
# The top of this repository holds these files and folders and nothing else. Any other name is a
# folder that is not part of this repository, pushed by mistake. Something new that does belong
# here is added to this list in the same commit.
set -euo pipefail
ours=".gitattributes .github .gitignore .gitleaks.toml .streamlit LICENSE PRINCIPLES.md README.md SECURITY.md
ai backend config dashboard data docs evidence firmware pytest.ini requirements.txt run.py scripts sensors
setup_pi.sh simulation start.bat tests"
# Every commit since the one before this check, not only the last: what was added and removed again
# is public all the same. A rebuilt history needs a new number here.
since=7cb26cad5b0660229564d4f0c190a91481682cae

names() { git -c core.quotePath=false "$@" | cut -d/ -f1; }
now=$(names ls-files)
before=$(names log -m --no-renames --diff-filter=A --name-only --format= "$since..HEAD")
others=$(printf '%s\n' "$now" "$before" | sort -u | sed '/^$/d' | grep -vxF "$(printf '%s\n' $ours)" || true)
if [ -n "$others" ]; then
  # The log of a public repository is public too, so the names stay out of it.
  echo "Refused: $(wc -l <<< "$others") name(s) at the top that are not part of this repository."
  echo "To see them on your own computer: bash .github/check-tree.sh --show"
  [ "${1:-}" = "--show" ] && echo "$others"
  echo "Take them out of every commit that was pushed, or, if they belong here, add them to the list."
  exit 1
fi
echo "Everything at the top is part of this repository."
