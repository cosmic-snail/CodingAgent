#!/usr/bin/env bash
# Baseline pipeline and opt-in, versioned quality evaluation.
set -euo pipefail

readonly FROZEN_CANONICAL_ROOT="/Users/simon/CodingAgent"

fail() {
  printf 'run_all.sh: %s\n' "$*" >&2
  return 2
}

is_frozen_canonical() {
  [[ "$1" == "$FROZEN_CANONICAL_ROOT" ]]
}

select_python() {
  if [[ -n "${PYTHON_BIN:-}" ]]; then
    printf '%s\n' "$PYTHON_BIN"
  elif [[ -x /Users/simon/miniforge3/bin/python ]]; then
    printf '%s\n' /Users/simon/miniforge3/bin/python
  else
    printf '%s\n' python3
  fi
}

run_pipeline() {
  local project_root="$1" quality=0 run_id="" saw_run_id=0
  local -a generate_args=()
  shift

  while (($#)); do
    case "$1" in
      --quality)
        ((quality == 0)) || { fail "duplicate --quality"; return $?; }
        quality=1
        shift
        ;;
      --run-id)
        ((saw_run_id == 0)) || { fail "duplicate --run-id"; return $?; }
        (($# >= 2)) || { fail "--run-id requires a value"; return $?; }
        [[ "$2" != --* ]] || { fail "--run-id requires a value"; return $?; }
        run_id="$2"
        saw_run_id=1
        shift 2
        ;;
      *)
        generate_args+=("$1")
        shift
        ;;
    esac
  done

  if ((quality)); then
    [[ -n "$run_id" ]] || { fail "--quality requires --run-id"; return $?; }
    ((${#generate_args[@]} == 0)) || {
      fail "generate arguments are not valid with --quality: ${generate_args[*]}"
      return $?
    }
  elif ((saw_run_id)); then
    fail "--run-id is only valid with --quality"
    return $?
  fi
  [[ -z "$run_id" || "$run_id" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]] || {
    fail "unsafe --run-id: $run_id"
    return $?
  }

  if is_frozen_canonical "$project_root"; then
    fail "refusing to run in frozen canonical workspace $FROZEN_CANONICAL_ROOT; use a disposable worktree or verified copy"
    return $?
  fi

  local python_bin
  python_bin="$(select_python)"
  command -v "$python_bin" >/dev/null 2>&1 || {
    fail "Python interpreter is not executable: $python_bin"
    return $?
  }
  cd "$project_root"

  if ((quality)); then
    echo "=== [1/2] strict warnings and sanitizers ==="
    "$python_bin" src/quality_c.py --run-id "$run_id"
    echo "=== [2/2] aggregate baseline and quality metrics ==="
    "$python_bin" src/evaluate.py --quality-run-id "$run_id"
    return
  fi

  echo "=== [1/4] generate ==="
  if ((${#generate_args[@]})); then
    "$python_bin" src/generate.py "${generate_args[@]}"
  else
    "$python_bin" src/generate.py
  fi
  echo "=== [2/4] compile ==="
  "$python_bin" src/compile_c.py
  echo "=== [3/4] run tests ==="
  "$python_bin" src/run_tests.py
  echo "=== [4/4] evaluate ==="
  "$python_bin" src/evaluate.py
}

main() {
  local project_root
  project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
  run_pipeline "$project_root" "$@"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
