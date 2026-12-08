#!/bin/sh
# Storkseek uninstaller: removes what install.sh set up.
#
#   curl -fsSL https://storkseek.com/uninstall.sh | sh
#
# Stops and removes the storkseek container, its image and its volumes (browser profile, MCP logins,
# downloads, call history), then compose.yml and .env from ~/storkseek (STORKSEEK_DIR if you changed it)
# and the folder if nothing else is in it. Docker itself stays. Asks first; -y skips the question:
#   curl -fsSL https://storkseek.com/uninstall.sh | sh -s -- -y

# All of it sits in main, called on the last line, so a download cut short runs nothing.
main() {
  set -eu
  dir=${STORKSEEK_DIR:-$HOME/storkseek}
  [ -f "$dir/compose.yml" ] || die "no install found: $dir/compose.yml does not exist."
  dir=$(cd "$dir" && pwd)

  say "This removes the storkseek container, image and volumes (browser profile, logins, downloads,"
  say "call history) and $dir. It cannot be undone."
  if [ "${1:-}" != "-y" ]; then
    # stdin is the script itself under curl | sh, so the answer comes from the terminal.
    printf 'Continue? [y/N] '
    read -r answer 2>/dev/null </dev/tty || die "no terminal to ask on. Run: curl -fsSL https://storkseek.com/uninstall.sh | sh -s -- -y"
    case $answer in
      y | Y | yes) ;;
      *) die "nothing removed." ;;
    esac
  fi

  cd "$dir"
  docker compose down --volumes --rmi all --remove-orphans
  rm -f compose.yml .env
  cd /
  if rmdir "$dir" 2>/dev/null; then
    say "Storkseek removed."
  else
    say "Storkseek removed. Kept $dir: it holds files the installer did not put there."
  fi
}

say() { printf '%s\n' "$*"; }
die() {
  printf 'storkseek: %s\n' "$*" >&2
  exit 1
}

main "$@"
