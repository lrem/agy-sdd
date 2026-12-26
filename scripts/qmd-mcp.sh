#!/usr/bin/env bash
#
# PATH-resilient launcher for the bundled qmd stdio MCP server.
# Ensures nvm, fnm, bun, Homebrew, volta, mise, asdf, pnpm, and npm-global
# installs of qmd (and node, for `#!/usr/bin/env node`) resolve reliably when
# spawned by the Antigravity Language Server with a minimal GUI PATH.
#
# Governing: ADR-0024 (qmd as hard dependency),
#            ADR-0038 (Antigravity-Native Port),
#            SPEC-0019 REQ "qmd-helpers Reference"

set -euo pipefail

if command -v qmd >/dev/null 2>&1; then
  exec qmd mcp "$@"
fi

extra_paths=()
fallback_node_bin=""

add_dir() {
  local dir="$1"
  local existing
  if [ -d "$dir" ]; then
    if [ "${#extra_paths[@]}" -gt 0 ]; then
      for existing in "${extra_paths[@]}"; do
        [ "$existing" = "$dir" ] && return 0
      done
    fi
    extra_paths+=("$dir")
  fi
}

# Search nvm installations so both qmd and its matching node binary are on PATH.
nvm_dir="${NVM_DIR:-$HOME/.nvm}"
if [ -d "$nvm_dir/versions/node" ]; then
  nvm_default=""
  if [ -f "$nvm_dir/alias/default" ]; then
    read -r nvm_default < "$nvm_dir/alias/default" || true
  fi

  nvm_bins=("$nvm_dir"/versions/node/*/bin)
  # Collect in reverse version order (falling back to lexicographic sort on older BSD sort).
  nvm_sorted=()
  if [ "${#nvm_bins[@]}" -gt 0 ] && [ -d "${nvm_bins[0]}" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] && nvm_sorted+=("$line")
    done < <(printf '%s\n' "${nvm_bins[@]}" | sort -V -r 2>/dev/null || printf '%s\n' "${nvm_bins[@]}" | sort -r)
  fi

  if [ "${#nvm_sorted[@]}" -gt 0 ]; then
    # Prefer default alias match first when it names a concrete version/prefix.
    if [ -n "$nvm_default" ] && [[ "$nvm_default" =~ ^v?[0-9]+(\.[0-9]+)*$ ]]; then
      normalized="${nvm_default#v}"
      for dir in "${nvm_sorted[@]}"; do
        ver_dir="$(basename "$(dirname "$dir")")"
        case "$ver_dir" in
          "v${normalized}"|"v${normalized}."*)
            if [ -x "$dir/qmd" ]; then
              add_dir "$dir"
            elif [ -z "$fallback_node_bin" ] && [ -x "$dir/node" ]; then
              fallback_node_bin="$dir"
            fi
            ;;
        esac
      done
    fi

    # Then scan all nvm versions for qmd (and remember the newest node bin).
    for dir in "${nvm_sorted[@]}"; do
      if [ -x "$dir/qmd" ]; then
        add_dir "$dir"
      elif [ -z "$fallback_node_bin" ] && [ -x "$dir/node" ]; then
        fallback_node_bin="$dir"
      fi
    done
  fi
fi

for candidate in \
  "$HOME/.local/share/fnm/aliases/default/bin" \
  "$HOME/Library/Application Support/fnm/aliases/default/bin" \
  "$HOME/.bun/bin" \
  "$HOME/.npm-global/bin" \
  "$HOME/.local/bin" \
  "$HOME/.volta/bin" \
  "$HOME/.local/share/mise/shims" \
  "$HOME/.asdf/shims" \
  "$HOME/Library/pnpm" \
  "$HOME/.local/share/pnpm" \
  "/opt/homebrew/bin" \
  "/usr/local/bin"; do
  add_dir "$candidate"
done

if [ -n "$fallback_node_bin" ]; then
  add_dir "$fallback_node_bin"
fi

if [ "${#extra_paths[@]}" -gt 0 ]; then
  joined=""
  for dir in "${extra_paths[@]}"; do
    if [ -z "$joined" ]; then
      joined="$dir"
    else
      joined="${joined}:${dir}"
    fi
  done
  export PATH="${joined}:${PATH:-/usr/bin:/bin}"
fi

if command -v qmd >/dev/null 2>&1; then
  exec qmd mcp "$@"
fi

printf '%s\n' "qmd not found on PATH. Install with 'npm install -g @tobilu/qmd' or 'bun install -g @tobilu/qmd'." >&2
exit 127
