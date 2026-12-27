#!/usr/bin/env bash
#
# Structural lint for the agy-sdd Antigravity plugin. Validates:
# - every tracked JSON file parses cleanly
# - root plugin.json has valid Antigravity manifest fields and semver version
# - no duplicate *plugin.json manifests exist anywhere in the repo
# - every skills/sdd-*/SKILL.md has valid frontmatter (name matches dir, sdd-
#   prefix, non-empty description, no Claude-only allowed-tools/argument-hint)
# - every skills/sdd-*/SKILL.md and references/shared-patterns.md fits under
#   the 45,000-byte single-read ceiling
# - skills/_index.json is bidirectionally consistent with skills/
# - evals/ definitions reference existing sdd-* skills
# - no bare JSX.Element annotations appear in templates/ or docs-site/src
# - no leftover Claude Code symbols leak into skills/*/SKILL.md
# - constitution files parse and hold decisions only (no code blocks)
# - shellcheck passes on scripts/*.sh (when installed)
#
# Governing: ADR-0021 (eval validation),
#            ADR-0029 (skills/_index.json drives skill page generation),
#            ADR-0038 (Antigravity-Native Port)

set -euo pipefail

cd "$(dirname "$0")/.."

failures=0

fail() {
  printf 'FAIL  %s\n' "$1" >&2
  failures=$((failures + 1))
}

pass() {
  printf 'ok    %s\n' "$1"
}

list_files() {
  local pattern="$1"
  if git rev-parse --git-dir >/dev/null 2>&1; then
    git ls-files "$pattern"
  else
    find . \
      \( -name node_modules -o -name .git -o -name build -o -name .docusaurus \) -prune -o \
      -name "${pattern##*/}" -print \
      | sed 's|^\./||'
  fi
}

# --- JSON syntax -----------------------------------------------------------

json_bad=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  if ! python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$f" 2>/dev/null; then
    fail "$f: not valid JSON"
    json_bad=1
  fi
done < <(list_files '*.json')
[ "$json_bad" -eq 0 ] && pass "all tracked JSON files parse"

# --- Plugin manifest -------------------------------------------------------

manifest=plugin.json

if [ ! -f "$manifest" ]; then
  fail "$manifest: missing — Antigravity loads the plugin from here"
else
  manifest_err=$(python3 - "$manifest" <<'PY'
import json, re, sys

ALLOWED = {
    "name", "displayName", "version", "description", "logo",
    "suggestedPrompts", "author", "homepage", "repository", "disabled",
}
REQUIRED = ("name", "version", "description")

path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
except (OSError, ValueError) as exc:
    print(f"{path}: unreadable ({exc})")
    sys.exit(0)

errors = []
for field in REQUIRED:
    if not data.get(field):
        errors.append(f'{path}: missing or empty "{field}"')

unknown = sorted(set(data.keys()) - ALLOWED)
if unknown:
    errors.append(f"{path}: unknown top-level field(s): {', '.join(unknown)}")

version = str(data.get("version", ""))
if version and not re.match(r"^[0-9]+\.[0-9]+\.[0-9]+$", version):
    errors.append(f'{path}: version "{version}" is not semver (X.Y.Z)')

print("\n".join(errors), end="")
PY
)
  if [ -n "$manifest_err" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      fail "$line"
    done <<<"$manifest_err"
  else
    version=$(python3 -c "import json; print(json.load(open('$manifest')).get('version',''))")
    pass "$manifest: valid Antigravity manifest at v$version"
  fi
fi

# Reject duplicate manifests anywhere else in the repo.
strays=$(list_files '*plugin.json' | grep -v '^plugin\.json$' || true)
if [ -n "$strays" ]; then
  while IFS= read -r stray; do
    fail "$stray: duplicate plugin manifest — $manifest is the only one"
  done <<<"$strays"
else
  pass "no duplicate plugin manifests"
fi

# --- Skill frontmatter -----------------------------------------------------

skill_bad=0
skill_dirs=()
for dir in skills/*/; do
  name=$(basename "$dir")
  skill_dirs+=("$name")
  skill_md="${dir}SKILL.md"

  if [ ! -f "$skill_md" ]; then
    fail "$dir: no SKILL.md"
    skill_bad=1
    continue
  fi

  if ! grep -Eq '^sdd-[a-z0-9-]+$' <<<"$name"; then
    fail "$dir: skill directory name must start with \"sdd-\""
    skill_bad=1
  fi

  if [ "$(head -n 1 "$skill_md")" != "---" ]; then
    fail "$skill_md: no YAML frontmatter"
    skill_bad=1
    continue
  fi

  frontmatter=$(awk 'NR>1 { if ($0 == "---") exit; print }' "$skill_md")

  declared=$(printf '%s\n' "$frontmatter" | sed -n 's/^name: *//p' | head -n 1)
  if [ -z "$declared" ]; then
    fail "$skill_md: frontmatter has no \"name\""
    skill_bad=1
  elif [ "$declared" != "$name" ]; then
    fail "$skill_md: frontmatter name \"$declared\" != directory \"$name\""
    skill_bad=1
  fi

  if ! grep -q '^description: *[^ ]' <<<"$frontmatter"; then
    fail "$skill_md: frontmatter has no \"description\" (skills trigger on it)"
    skill_bad=1
  fi

  if grep -qE '^(allowed-tools|argument-hint):' <<<"$frontmatter"; then
    fail "$skill_md: frontmatter contains Claude-only key (allowed-tools or argument-hint)"
    skill_bad=1
  fi

  if grep -qE '^description:.*/sdd:' <<<"$frontmatter"; then
    fail "$skill_md: frontmatter description names a /sdd: slash command"
    skill_bad=1
  fi
done
[ "$skill_bad" -eq 0 ] && pass "${#skill_dirs[@]} sdd-* skills have well-formed Antigravity frontmatter"

# --- Context budget (45,000-byte single-read ceiling) ----------------------

size_limit=45000
size_bad=0
for f in skills/sdd-*/SKILL.md references/shared-patterns.md; do
  [ -f "$f" ] || continue
  bytes=$(wc -c < "$f" | tr -d '[:space:]')
  if [ "$bytes" -ge "$size_limit" ]; then
    fail "$f: ${bytes} bytes (>= ${size_limit}-byte single-read ceiling)"
    size_bad=1
  fi
done
[ "$size_bad" -eq 0 ] && pass "all skills/sdd-*/SKILL.md and references/shared-patterns.md are under ${size_limit} bytes"

# --- skills/_index.json <-> skills/ ---------------------------------------

index=skills/_index.json
if [ ! -f "$index" ]; then
  fail "$index: missing — the docs site generates skill pages from it"
else
  listed=$(python3 -c "
import json
groups = json.load(open('$index'))
for names in groups.values():
    for n in names:
        print(n)
" | sort)

  on_disk=$(printf '%s\n' "${skill_dirs[@]}" | sort)

  missing=$(comm -13 <(printf '%s\n' "$listed") <(printf '%s\n' "$on_disk"))
  orphaned=$(comm -23 <(printf '%s\n' "$listed") <(printf '%s\n' "$on_disk"))
  dupes=$(printf '%s\n' "$listed" | uniq -d)

  index_bad=0
  for s in $missing; do
    fail "$index: skill \"$s\" exists on disk but is in no group"
    index_bad=1
  done
  for s in $orphaned; do
    fail "$index: lists \"$s\", but skills/$s/ does not exist"
    index_bad=1
  done
  for s in $dupes; do
    fail "$index: \"$s\" appears in more than one group"
    index_bad=1
  done
  [ "$index_bad" -eq 0 ] && pass "$index matches skills/ on disk"
fi

# --- Eval definitions ------------------------------------------------------

if [ -d evals ]; then
  eval_errors=$(
    python3 - "${skill_dirs[@]}" <<'PY'
import glob, json, os, sys

known = set(sys.argv[1:])
errors = []


def load(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        errors.append(f"{path}: unreadable ({exc})")
        return None


evals_path = "evals/evals.json"
if not os.path.exists(evals_path):
    errors.append(f"{evals_path}: missing")
else:
    doc = load(evals_path)
    entries = (doc or {}).get("evals")
    if not isinstance(entries, list) or not entries:
        errors.append(f"{evals_path}: .evals must be a non-empty array")
    else:
        seen = set()
        for entry in entries:
            ident = entry.get("id")
            label = ident if ident is not None else "<no id>"
            if ident is None:
                errors.append(f"{evals_path}: an eval has no id")
            elif ident in seen:
                errors.append(f"{evals_path}: duplicate eval id {ident}")
            else:
                seen.add(ident)

            skill = entry.get("skill")
            if not isinstance(skill, str) or not skill:
                errors.append(f"{evals_path}: eval {label} has no skill")
            elif skill not in known:
                errors.append(
                    f"{evals_path}: eval {label} references unknown skill '{skill}'"
                )

            if not isinstance(entry.get("prompt"), str) or not entry["prompt"]:
                errors.append(f"{evals_path}: eval {label} has no prompt")

            assertions = entry.get("assertions")
            if not isinstance(assertions, list) or not assertions:
                errors.append(f"{evals_path}: eval {label} has no assertions")
            elif any(not isinstance(a.get("text"), str) or not a["text"] for a in assertions):
                errors.append(f"{evals_path}: eval {label} has an assertion with no text")

            for file_ref in entry.get("files") or []:
                if isinstance(file_ref, str) and not os.path.exists(file_ref):
                    errors.append(
                        f"{evals_path}: eval {label} references missing file '{file_ref}'"
                    )

            fixture = entry.get("fixture")
            if fixture is not None:
                if not isinstance(fixture, dict):
                    errors.append(f"{evals_path}: eval {label} fixture must be an object")
                else:
                    repo_preset = fixture.get("repo")
                    if not isinstance(repo_preset, str) or not repo_preset:
                        errors.append(f"{evals_path}: eval {label} fixture missing repo preset")
                    else:
                        preset_path = f"evals/fixtures/repos/{repo_preset}.json"
                        if not os.path.exists(preset_path):
                            errors.append(
                                f"{evals_path}: eval {label} references missing repo fixture '{preset_path}'"
                            )
                    tracker = fixture.get("tracker")
                    if tracker is not None:
                        if not isinstance(tracker, str) or not os.path.exists(tracker):
                            errors.append(
                                f"{evals_path}: eval {label} references missing tracker fixture '{tracker}'"
                            )

for path in sorted(glob.glob("evals/triggers/*.json")):
    name = os.path.basename(path)[: -len(".json")]
    if name not in known:
        errors.append(f"{path}: no matching skills/{name}/")
    cases = load(path)
    if cases is None:
        continue
    if not isinstance(cases, list) or not cases:
        errors.append(f"{path}: must be a non-empty array of trigger cases")
        continue
    for case in cases:
        if not isinstance(case.get("query"), str) or not case["query"]:
            errors.append(f"{path}: a case has no query")
        if not isinstance(case.get("should_trigger"), bool):
            errors.append(f"{path}: a case has no boolean should_trigger")

for path in sorted(glob.glob("evals/pipeline/*.json")):
    scenario = load(path)
    if scenario is None:
        continue
    for field in ("id", "description"):
        if not isinstance(scenario.get(field), str) or not scenario[field]:
            errors.append(f"{path}: missing {field}")
    strategy = (scenario.get("setup") or {}).get("repo_strategy")
    if strategy not in ("local-tmp-init", "gh-disposable"):
        errors.append(f"{path}: setup.repo_strategy must be local-tmp-init or gh-disposable")
    steps = scenario.get("steps")
    if not isinstance(steps, list) or not steps:
        errors.append(f"{path}: steps must be a non-empty array")
    else:
        for step in steps:
            skill = step.get("skill")
            if not isinstance(skill, str) or not skill:
                errors.append(f"{path}: a step has no skill")
            elif skill not in known:
                errors.append(f"{path}: step references unknown skill '{skill}'")
            if not isinstance(step.get("prompt"), str) or not step["prompt"]:
                errors.append(f"{path}: a step has no prompt")
            if not isinstance(step.get("verify"), list) or not step["verify"]:
                errors.append(f"{path}: a step has no verify assertions")
    if not isinstance(scenario.get("final_assertions"), list) or not scenario["final_assertions"]:
        errors.append(f"{path}: final_assertions must be a non-empty array")

print("\n".join(errors), end="")
PY
  )

  if [ -n "$eval_errors" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      fail "$line"
    done <<<"$eval_errors"
  else
    pass "eval definitions are well-formed"
  fi
fi

# --- Scaffolded template hygiene -------------------------------------------

bad_jsx=$(grep -rln '[^.]JSX\.Element' templates/ docs-site/src 2>/dev/null || true)
if [ -n "$bad_jsx" ]; then
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    fail "$f: bare \"JSX.Element\" — use \"React.JSX.Element\" (React 19 removed the global JSX namespace)"
  done <<<"$bad_jsx"
else
  pass "no bare JSX.Element annotations in templates or docs-site"
fi

# --- Antigravity-native cleanliness ----------------------------------------

leaky_pattern='CLAUDE_PLUGIN_ROOT|AskUserQuestion|TeamCreate|TeamDelete|TaskCreate|TaskUpdate|TaskList|TaskGet|EnterWorktree|ToolSearch|/sdd:|\.claude/worktrees|\.claude/settings\.local\.json|harness-compat|claude-md-template|/autofix-pr|mcp__plugin_|disable-model-invocation'
leaky_hits=$(grep -rnE "$leaky_pattern" skills/ references/ 2>/dev/null | grep -vE '<!-- Governing:|# Governing:|Governing:.*REQ "|SPEC-[0-9]+ REQ "' || true)
cgg_slash_hits=$(grep -rnE '(^|[^A-Za-z0-9_./:-])/cgg([^A-Za-z0-9_-]|$)' skills/ references/ 2>/dev/null || true)
if [ -n "$leaky_hits" ] || [ -n "$cgg_slash_hits" ]; then
  if [ -n "$leaky_hits" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      fail "Claude Code leak: ${line:0:200}"
    done <<<"$leaky_hits"
  fi
  if [ -n "$cgg_slash_hits" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      fail "Claude Code /cgg slash-command leak: ${line:0:200}"
    done <<<"$cgg_slash_hits"
  fi
else
  pass "no stray Claude Code symbols in skills/ or references/"
fi

eval_leaky_pattern='AskUserQuestion|ToolSearch|SendMessage|TaskCreate|TeamCreate|EnterWorktree|CLAUDE_PLUGIN_ROOT|\.claudeignore|\.claude/settings\.json|/autofix-pr|joestump/agy-sdd|/sdd:'
eval_leaky_hits=$(grep -rnE "$eval_leaky_pattern" evals/evals.json evals/triggers/*.json 2>/dev/null || true)
if [ -n "$eval_leaky_hits" ]; then
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    fail "Stale Claude-era token in evals: ${line:0:200}"
  done <<<"$eval_leaky_hits"
else
  pass "no stale Claude-era tokens in evals/evals.json or evals/triggers/"
fi

# --- Constitutions ----------------------------------------------------------

constitution_files=()
if [ -n "${CONSTITUTION_FILES:-}" ]; then
  read -r -a constitution_files <<<"$CONSTITUTION_FILES"
else
  while IFS= read -r constitution_file; do
    [ -n "$constitution_file" ] || continue
    constitution_files+=("$constitution_file")
  done < <(
    {
      list_files '*constitution.md'
      list_files '*constitution-example.md'
    } | grep -v '^references/constitution\.md$' | sort -u
  )
fi

if [ "${#constitution_files[@]}" -eq 0 ]; then
  printf 'skip  no constitution files tracked\n'
else
  constitution_errors=$(
    python3 - "${constitution_files[@]}" <<'PY'
import re
import sys

SKILLS = {"sdd-work", "sdd-respond", "sdd-review", "sdd-check", "sdd-status"}
GOVERNS = re.compile(r"^(ADR-\d{4}|SPEC-\d{4}(?:\s+Req\s+\d+)?)(?:\s*,\s*(ADR-\d{4}|SPEC-\d{4}(?:\s+Req\s+\d+)?))?$")
RULE_HEAD = re.compile(r"^### Rule (\d+)(?:\s*[—–-]\s*(.*))?$")
BAD_HEAD = re.compile(r"^###\s+Rule\b", re.IGNORECASE)

errors = []

for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        errors.append(f"{path}: unreadable ({exc})")
        continue

    if any(line.lstrip().startswith(chr(96) * 3) for line in lines):
        errors.append(
            f"{path}: contains a fenced code block; a constitution holds decisions, "
            "not procedures or commands (ADR-0037)"
        )

    if not any(line.strip() == "## Rules" for line in lines):
        errors.append(f"{path}: no '## Rules' section, so no skill can read it")
        continue

    numbers = {}
    current = None

    def close(rule):
        if rule is None:
            return
        if rule["retired"]:
            return
        if not rule["decision"]:
            errors.append(
                f"{path}: Rule {rule['num']} ({rule['title'] or 'untitled'}) has no "
                "- **Decision**: line, so it can never be applied"
            )

    for offset, line in enumerate(lines, start=1):
        head = RULE_HEAD.match(line)
        if head:
            close(current)
            num = int(head.group(1))
            if num < 1:
                errors.append(f"{path}: line {offset}: rule numbers start at 1, not {num}")
            if num in numbers:
                errors.append(
                    f"{path}: line {offset}: Rule {num} already defined at line {numbers[num]}; "
                    "numbers MUST be unique"
                )
            else:
                numbers[num] = offset
            current = {"num": num, "title": (head.group(2) or "").strip(),
                       "decision": "", "retired": False, "fields": []}
            continue
        if BAD_HEAD.match(line):
            errors.append(
                f"{path}: line {offset}: rule heading does not match "
                "'### Rule N — Title' with a positive integer N"
            )
            continue
        if current is None:
            continue
        if line.startswith("## ") and not line.startswith("### "):
            close(current)
            current = None
            continue
        field = re.match(r"^\s*-\s+\*\*(.+?)\*\*\s*:\s*(.*)$", line)
        if not field:
            continue
        name, value = field.group(1).strip(), field.group(2).strip()
        lowered = name.lower()
        current["fields"].append(lowered)
        if lowered == "decision":
            current["decision"] = value
        elif lowered == "status":
            current["retired"] = value.lower() == "retired"
            if value.lower() not in {"retired", "active"}:
                errors.append(
                    f"{path}: line {offset}: rule Status MUST be 'retired' or omitted, got '{value}'"
                )
        elif lowered == "governs":
            if not value or not GOVERNS.match(value):
                errors.append(
                    f"{path}: line {offset}: Governs must name an ADR-XXXX or "
                    f"SPEC-XXXX Req N (optionally both), got '{value}'"
                )
        elif lowered == "applies to":
            wanted = [part.strip().lower() for part in value.split(",") if part.strip()]
            if not wanted:
                errors.append(f"{path}: line {offset}: Applies to is empty; omit the field to mean all skills")
            unknown = [part for part in wanted if part not in SKILLS]
            if unknown:
                errors.append(
                    f"{path}: line {offset}: Applies to names unknown skill(s) "
                    f"{', '.join(unknown)} (known: {', '.join(sorted(SKILLS))})"
                )
    close(current)

for problem in errors:
    print(problem)
PY
  )
  if [ -n "$constitution_errors" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      fail "$line"
    done <<<"$constitution_errors"
  else
    pass "constitution files parse and hold decisions only"
  fi
fi

# --- Shell ----------------------------------------------------------------

if command -v shellcheck >/dev/null 2>&1; then
  if shellcheck scripts/*.sh; then
    pass "shellcheck clean"
  else
    fail "shellcheck reported problems"
  fi
else
  printf 'skip  shellcheck not installed\n'
fi

# --------------------------------------------------------------------------

if [ "$failures" -gt 0 ]; then
  printf '\n%d structural check(s) failed\n' "$failures" >&2
  exit 1
fi

printf '\nall structural checks passed\n'
