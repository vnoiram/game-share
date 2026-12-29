#!/bin/sh
# Install or update game-share: checks what this host supports, then places
# the files and services that fit. Never overwrites config.json or secrets,
# never applies rules, never starts the bot.
#
#   sudo sh install.sh [--bot] [--dry-run] [--init systemd|openrc]
#
# DESTDIR=/some/dir installs into a directory tree instead (no users are
# created and no services are enabled).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
DEST=${DESTDIR:-}; BOT=0; DRY=0; INIT=
usage() { sed -n '2,10s/^# \{0,1\}//p' "$0"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --bot) BOT=1 ;;
    --dry-run) DRY=1 ;;
    --init) [ $# -ge 2 ] || { usage >&2; exit 2; }; INIT=$2; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
die() { echo "Error: $*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
do_() { if [ $DRY = 1 ]; then echo "would run: $*"; else "$@"; fi; }
put() { do_ install -m "$1" "$HERE/$2" "$DEST$3"; }           # mode, file, target
system_() { if [ -n "$DEST" ]; then echo "skipped (DESTDIR): $*"; else do_ "$@"; fi; }

[ "$(id -u)" = 0 ] || die "run as root (sudo)"

# --- what does this host support?
missing=
for c in python3 nft ip; do have "$c" || missing="$missing $c"; done
[ -z "$missing" ] || die "missing:$missing
  Debian/Ubuntu: apt install python3 nftables iproute2 conntrack
  Alpine:        apk add python3 nftables iproute2 conntrack-tools"
have tailscale || echo "NOTE: tailscale not found; game-share needs it to be running"
have conntrack || echo "NOTE: conntrack not found; stopped connections are still dropped, but linger in the kernel table"

if [ -z "$INIT" ]; then
  if [ -d /run/systemd/system ]; then INIT=systemd
  elif [ -e /run/openrc ] || [ -x /sbin/openrc-run ]; then INIT=openrc
  else die "neither systemd nor OpenRC detected (choose one with --init)"; fi
fi
case "$INIT" in systemd|openrc) ;; *) die "--init must be systemd or openrc" ;; esac
echo "init system: $INIT"

# Prints "nftables: full" or "nftables: compat", or fails if neither works.
python3 -I "$HERE/game-share" nft-check || die "this host cannot load the game-share rules; nothing was changed"

# Registered ports are closed on every interface: do not cut off SSH. Ask
# sshd itself, because sudo drops SSH_CONNECTION.
if [ -e "$DEST/var/lib/game-share/rules.json" ]; then
  sshd=$(command -v sshd || echo /usr/sbin/sshd)
  ssh_ports=$("$sshd" -T 2>/dev/null | awk '$1 == "port" { print $2 }') || ssh_ports=
  # shellcheck disable=SC2086  # one argument per port
  python3 -I - "$DEST/var/lib/game-share/rules.json" $ssh_ports <<'P' || die "an SSH port is registered in game-share. This version closes registered ports on every network.
  Release it with the installed version first: game-share del ID; game-share unreserve tcp PORT"
import json, os, sys
ports = {22, *map(int, sys.argv[2:])}
conn = os.environ.get('SSH_CONNECTION', '').split()
if len(conn) == 4: ports.add(int(conn[3]))
sys.exit(any(p == 'tcp' and n in ports for p, n in json.load(open(sys.argv[1]))['reserved']))
P
fi

# --- files
do_ install -d -m 755 "$DEST/usr/local/sbin" "$DEST/etc/game-share"
# Running this twice must not replace the kept version with the new one.
if [ -e "$DEST/usr/local/sbin/game-share" ] && ! cmp -s "$HERE/game-share" "$DEST/usr/local/sbin/game-share"; then
  do_ cp -p "$DEST/usr/local/sbin/game-share" "$DEST/etc/game-share/game-share.previous"
  echo "previous version kept as /etc/game-share/game-share.previous"
fi
put 755 game-share /usr/local/sbin/game-share
put 644 data/game-presets.json /etc/game-share/game-presets.json
put 644 data/crawler-ips.json /etc/game-share/crawler-ips.json
if [ -e "$DEST/etc/game-share/config.json" ]; then echo "config.json kept"
else put 600 examples/game-share-config.example.json /etc/game-share/config.json; fi

# --- boot hook
if [ "$INIT" = systemd ]; then
  do_ install -d -m 755 "$DEST/etc/systemd/system"
  for u in expire guard relay; do put 644 services/systemd/game-share-$u.service /etc/systemd/system/game-share-$u.service; done
  if [ -e "$DEST/etc/systemd/system/game-share-expire.timer" ]; then  # polling timer of old versions
    system_ systemctl disable --now game-share-expire.timer
  fi
  system_ systemctl daemon-reload
  system_ systemctl enable game-share-expire.service game-share-guard.service
else
  do_ install -d -m 755 "$DEST/etc/init.d"
  for u in expire guard relay; do put 755 services/openrc/game-share-$u.openrc /etc/init.d/game-share-$u; done
  system_ rc-update add game-share-expire default
  system_ rc-update add game-share-guard boot
fi

# --- bot
if [ $BOT = 1 ]; then
  if [ -z "$DEST" ] && ! id game-share-bot >/dev/null 2>&1; then
    if have useradd; then
      do_ useradd --system --user-group --no-create-home --shell /usr/sbin/nologin game-share-bot
    else
      do_ addgroup -S game-share-bot
      do_ adduser -S -D -H -s /sbin/nologin -G game-share-bot game-share-bot
    fi
  fi
  system_ chown root:game-share-bot /etc/game-share/config.json
  do_ chmod 640 "$DEST/etc/game-share/config.json"
  if have sudo; then
    if have visudo; then visudo -cqf "$HERE/auth/game-share-bot.sudoers" || die "sudoers file rejected"; fi
    do_ install -d -m 750 "$DEST/etc/sudoers.d"
    put 440 auth/game-share-bot.sudoers /etc/sudoers.d/game-share-bot
  elif have doas && [ -d "$DEST/etc/doas.d" ]; then
    put 600 auth/game-share-bot.doas /etc/doas.d/game-share-bot.conf
  else
    echo "TODO: neither sudo nor /etc/doas.d found; add auth/game-share-bot.doas to your doas configuration"
  fi
  secret() { # target: create an empty private file once
    [ -e "$DEST$1" ] || { do_ install -d -m 755 "$DEST$(dirname "$1")"; do_ install -m 600 /dev/null "$DEST$1"; }
  }
  venv=/opt/game-share-bot/bin/python
  if [ "$INIT" = systemd ]; then
    secret /etc/game-share/bot.env
    put 644 services/systemd/game-share-bot.service /etc/systemd/system/game-share-bot.service
    if [ -x "$DEST$venv" ]; then
      do_ sed -i "s|^ExecStart=/usr/local|ExecStart=$venv /usr/local|" "$DEST/etc/systemd/system/game-share-bot.service"
    fi
    system_ systemctl daemon-reload
    echo "bot: run game-share discord-setup (asks for the token, writes it to /etc/game-share/bot.env), then: systemctl enable --now game-share-bot"
  else
    secret /etc/conf.d/game-share-bot
    put 755 services/openrc/game-share-bot.openrc /etc/init.d/game-share-bot
    echo "bot: run game-share discord-setup (asks for the token, writes it to /etc/conf.d/game-share-bot), then: rc-update add game-share-bot default; rc-service game-share-bot start"
    if [ -x "$DEST$venv" ]; then echo "     and: command=$venv / command_args=\"/usr/local/sbin/game-share bot\""; fi
  fi
  [ -x "$DEST$venv" ] || echo "bot: discord.py is needed, e.g.: python3 -m venv /opt/game-share-bot && /opt/game-share-bot/bin/pip install discord.py, then run this script again"
fi

# The relay keeps running the old program until it is restarted.
if [ "$INIT" = systemd ]; then system_ systemctl try-restart game-share-relay.service
elif [ -z "$DEST" ] && [ $DRY = 0 ] && rc-service game-share-relay status >/dev/null 2>&1; then rc-service game-share-relay restart; fi

if [ -e "$DEST/etc/systemd/system/game-share-bot.service" ] || [ -e "$DEST/etc/init.d/game-share-bot" ]; then
  echo "If the bot is already running, restart it to use this version (game-share-bot service)"
fi
[ $DRY = 0 ] || { echo "dry run: nothing was changed"; exit 0; }
echo "OK. Next: edit /etc/game-share/config.json, then run: game-share validate-config; game-share sync-config; game-share doctor"
echo "After an update: game-share apply (then sync-config if the config has changed)"
