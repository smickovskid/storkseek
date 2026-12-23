#!/bin/sh
# Storkseek installer.
#
#   curl -fsSL https://storkseek.com/install.sh | sh
#
# What it does, and nothing else:
#   1. Checks that Docker with the Compose plugin (docker compose) is installed and running. It never installs Docker or uses sudo.
#   2. Saves compose.yml to ~/storkseek (STORKSEEK_DIR=/other/dir to change it).
#   3. Makes the login: ~/storkseek/.env (mode 600) gets DASH_USER=admin and a random DASH_PASSWORD,
#      unless it already sets a password. Show it again any time: grep '^DASH_' ~/storkseek/.env
#   4. Pulls the image, starts it on port 8931 and waits until it answers.
#   5. Prints the login and the command that connects Claude Code.
# Run it again to update: it replaces compose.yml, pulls the new image and restarts. A password already
# in .env stays, and so does every other setting there. Read it first if you like:
#   curl -fsSL https://storkseek.com/install.sh -o install.sh && less install.sh && sh install.sh
# Remove everything: curl -fsSL https://storkseek.com/uninstall.sh | sh

# All of it sits in main, called on the last line, so a download cut short runs nothing.
main() {
  set -eu
  dir=${STORKSEEK_DIR:-$HOME/storkseek}
  url=http://localhost:8931

  command -v curl >/dev/null 2>&1 || die "curl is missing."
  if ! command -v docker >/dev/null 2>&1; then
    case $(uname -s) in
      Darwin) die "Docker is not installed. Install Docker Desktop (https://docs.docker.com/desktop/setup/install/mac-install/), OrbStack or Colima, start it, then run this again." ;;
      Linux) die "Docker is not installed. Docker's own script installs it (needs root):
  curl -fsSL https://get.docker.com | sudo sh
or follow https://docs.docker.com/engine/install/ for your distribution. Then run this again." ;;
      *) die "Docker is not installed: https://docs.docker.com/get-started/get-docker/" ;;
    esac
  fi
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is missing: https://docs.docker.com/compose/install/"
  docker info >/dev/null 2>&1 || die "Docker is installed but not reachable. Start it. On Linux, run this as a user in the docker group (https://docs.docker.com/engine/install/linux-postinstall/) or as root."

  mkdir -p "$dir"
  cd "$dir"
  say "Saving compose.yml to $dir"
  curl --proto '=https' -fsSL https://storkseek.com/compose.yml -o compose.yml.part
  mv compose.yml.part compose.yml

  # The one secret: the dashboard and MCP login. The server derives its cookie and file-link keys from it.
  umask 077
  touch .env
  if ! grep -q '^DASH_PASSWORD=.' .env; then
    say "Making a login in $dir/.env"
    password=$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)
    { grep -v -e '^DASH_PASSWORD=' -e '^DASH_USER=$' .env || true
      grep -q '^DASH_USER=.' .env || echo "DASH_USER=admin"
      echo "DASH_PASSWORD=$password"; } >.env.part
    mv .env.part .env
  fi

  # Pull on its own first: if the registry refuses, stop here with its error. up would instead fall back
  # to the build: section and fail on a Dockerfile that is not in this folder.
  say "Pulling the image (large the first time, only changed layers on updates)"
  docker compose pull
  docker compose up -d --remove-orphans

  say "Waiting for the server"
  i=0
  until curl -fsS -o /dev/null "$url/healthz" 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -lt 90 ] || die "no answer from $url/healthz after 90 s. See: cd $dir && docker compose logs"
    sleep 1
  done

  say ""
  say "Storkseek is running: $url"
  say "Login (dashboard and MCP), from $dir/.env:"
  grep '^DASH_' .env | sed 's/^/  /'
  say "Show it again: grep '^DASH_' $dir/.env"
  say ""
  say "Connect Claude Code:"
  say "  claude mcp add --transport http storkseek $url/mcp"
  say ""
  say "Files and settings: $dir (.env, see https://storkseek.com/install/)"
  say "Update: run this installer again. Remove: curl -fsSL https://storkseek.com/uninstall.sh | sh"
}

say() { printf '%s\n' "$*"; }
die() {
  printf 'storkseek: %s\n' "$*" >&2
  exit 1
}

main "$@"
