#!/bin/sh
# game-share integration test in isolated network namespaces.
#
#   sudo sh tests/integration_netns.sh [path/to/game-share]
#
# GSIT_ONLY=core|public|relay|conflict|compat|paths|permanent|lists|matrix|robust|damaged|
# random|ipv6|convert runs one part; parts are independent and may
# run at the same time. GSIT_SLOW=3 waits longer, for slow machines.
#
# Builds five namespaces (pi / lan / friend / internet / LAN behind the
# friend, which doubles as a second game-share host) joined by TUN pairs relayed in
# userspace (no veth module needed); the Pi's TUN towards the friend is
# named tailscale0, like the real Tailscale interface. Real nftables and real
# TCP/UDP traffic are used; Tailscale itself is not (a stub prints the
# Tailscale IP, and systemctl/systemd-run stubs stand in for the one-shot).
# game-share's state/config paths are redirected to a temp dir, so the
# host's /var/lib/game-share, /etc/game-share and host network are not
# touched. Needs root, iproute2 (ip, ss), nftables, python3.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
GS=$(cd "$(dirname "${1:-$HERE/../game-share}")" && pwd)/$(basename "${1:-$HERE/../game-share}")
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 2; }
for c in ip nft python3; do
  command -v "$c" >/dev/null 2>&1 || { echo "missing command: $c"; exit 2; }
done
[ -f "$GS" ] || { echo "game-share script not found: $GS"; exit 2; }

P=gsit-pi-$$; L=gsit-lan-$$; F=gsit-fr-$$; W=gsit-wan-$$; G=gsit-lanb-$$
TS4=100.101.102.103; TS6=fd7a:115c:a1e0::1
LANIP=192.168.77.10; PILAN=192.168.77.1
WORK=$(mktemp -d /tmp/gs-it.XXXXXX)
PIDS=''
PASS=0; FAIL=0
want() { [ -z "${GSIT_ONLY:-}" ] || [ "$GSIT_ONLY" = "$1" ]; }

cleanup() {
  for pid in $PIDS $(cat "$WORK/relay.pid" 2>/dev/null); do kill "$pid" 2>/dev/null || true; done
  ip netns del "$P" 2>/dev/null || true
  ip netns del "$L" 2>/dev/null || true
  ip netns del "$F" 2>/dev/null || true
  ip netns del "$W" 2>/dev/null || true
  ip netns del "$G" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT INT TERM

mkdir -p "$WORK/state" "$WORK/etc" "$WORK/bin"
echo up > "$WORK/ts_state"; echo active > "$WORK/timer_state"

cat > "$WORK/bin/tailscale" <<EOF
#!/bin/sh
[ "\$(cat $WORK/ts_state)" = up ] || { echo "tailscaled not running (stub)" >&2; exit 1; }
case "\$1" in
  ip) echo $TS4 ;;
  status) echo "$TS4 pi stub linux -" ;;
  *) exit 1 ;;
esac
EOF
cat > "$WORK/bin/systemctl" <<EOF
#!/bin/sh
case "\$1" in
  is-active) cat $WORK/timer_state ;;
  is-enabled) echo enabled ;;
  show) echo success ;;
esac
EOF
cat > "$WORK/bin/systemd-run" <<EOF
#!/bin/sh
[ "\$(cat $WORK/timer_state)" = active ] || exit 1
echo active > $WORK/timer_state
EOF
# The relay is a real process, started the way systemd would.
cat >> "$WORK/bin/systemctl" <<EOF
case "\$*" in
  *game-share-relay*)
    pid=\$(cat $WORK/relay.pid 2>/dev/null)
    case "\$1" in
      start) [ ! -e $WORK/no_relay ] || exit 5
        setsid "\${PYTHON:-python3}" -I $WORK/gs.py "$GS" $WORK relay >>$WORK/relay.log 2>&1 </dev/null & echo \$! > $WORK/relay.pid ;;
      stop) kill "\$pid" 2>/dev/null; rm -f $WORK/relay.pid ;;
    esac ;;
esac
EOF
sed -i '/^  is-active)/i\  is-active) case "$2" in game-share-relay*) [ -s '"$WORK"'/relay.pid ] \&\& kill -0 "$(cat '"$WORK"'/relay.pid 2>/dev/null)" 2>/dev/null \&\& echo active || echo inactive ;; *) cat '"$WORK"'/timer_state ;; esac ;;' "$WORK/bin/systemctl"
chmod 711 "$WORK"; : > "$WORK/relay.log"; chmod 666 "$WORK/relay.log"
chmod 755 "$WORK/bin/tailscale" "$WORK/bin/systemctl" "$WORK/bin/systemd-run"
echo '{}' > "$WORK/etc/config.json"; chmod 600 "$WORK/etc/config.json"

# Runs the real game-share main() with state/config paths and the two stubs
# redirected; everything else (nft, ip, ss, sysctl) is the real tool.
cat > "$WORK/gs.py" <<'EOF'
import argparse, importlib.machinery, importlib.util, os, subprocess, sys
from pathlib import Path
gs_path, work = sys.argv[1], Path(sys.argv[2])
sys.argv = ['game-share'] + sys.argv[3:]
loader = importlib.machinery.SourceFileLoader('game_share', gs_path)
spec = importlib.util.spec_from_loader('game_share', loader)
g = importlib.util.module_from_spec(spec); loader.exec_module(g)
g.DIR = work / 'state'; g.DB = g.DIR / 'rules.json'
g.CONFIG = work / 'etc' / 'config.json'
g.TS_IF = os.environ.get('GSIT_TS_IF', g.TS_IF)
if (work / 'old_nft').exists():  # stand-in for a kernel/nft without dynset delete
    real_run = g.run
    def old_run(args, data=None):
        if data and 'delete @allowed' in data: raise RuntimeError('Operation not supported (stub)')
        return real_run(args, data)
    g.run = old_run
g.PRESET_FILE = Path(gs_path).resolve().parent / 'data' / 'game-presets.json'
g.CRAWLER_FILE = Path(gs_path).resolve().parent / 'data' / 'crawler-ips.json'
g.RELAY_FILE = work / 'run' / 'relay.json'
real = g.cmd_path
g.self_command = lambda: [sys.executable, '-I', __file__, gs_path, str(work)]
g.cmd_path = lambda n: str(work / 'bin' / n) if n in ('tailscale', 'systemctl', 'systemd-run') or (work / 'bin' / n).exists() else real(n)
g.init_system = lambda: 'systemd'  # the systemctl stub above stands in for the timer
try:
    sys.exit(g.main())
except (ValueError, RuntimeError, OSError, IndexError, KeyError, TypeError, RecursionError,
        subprocess.SubprocessError, argparse.ArgumentTypeError) as e:
    sys.exit(f'Error: {e}')
EOF

# serve PROTO PORT TAG [v6] | probe PROTO HOST PORT | hold HOST PORT FLAG OUT
# relay NS_A IF_A NS_B IF_B ...  (TUN pairs copied in both directions)
cat > "$WORK/net.py" <<'EOF'
import os, socket, sys, time
cmd = sys.argv[1]; slow = float(os.environ.get('GSIT_SLOW') or 1)
def family(host): return socket.AF_INET6 if ':' in host else socket.AF_INET
if cmd == 'relay':
    import ctypes, fcntl, select, struct
    libc = ctypes.CDLL(None, use_errno=True)
    def open_tun(nspath, name):
        nsfd = os.open(nspath, os.O_RDONLY)
        if libc.setns(nsfd, 0x40000000) != 0:  # CLONE_NEWNET
            raise OSError(ctypes.get_errno(), 'setns ' + nspath)
        os.close(nsfd)
        fd = os.open('/dev/net/tun', os.O_RDWR)
        fcntl.ioctl(fd, 0x400454ca, struct.pack('16sH', name.encode(), 0x0001 | 0x1000))  # TUNSETIFF, IFF_TUN|IFF_NO_PI
        return fd
    args = sys.argv[2:]; peer = {}
    for i in range(0, len(args), 4):
        a = open_tun(args[i], args[i+1]); b = open_tun(args[i+2], args[i+3])
        peer[a] = b; peer[b] = a
    open(os.environ['GSIT_READY'], 'w').close()
    while True:
        for fd in select.select(list(peer), [], [])[0]:
            try: os.write(peer[fd], os.read(fd, 65535))
            except OSError: pass
def reply_tag(tag, peer): return f'{tag}:{peer[0]}'.encode()
if cmd == 'serve':
    proto, port, tag = sys.argv[2], int(sys.argv[3]), sys.argv[4]
    fam = socket.AF_INET6 if len(sys.argv) > 5 else socket.AF_INET
    kind = socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM
    s = socket.socket(fam, kind)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if fam == socket.AF_INET6: s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    s.bind(('::' if fam == socket.AF_INET6 else '0.0.0.0', port))
    if proto == 'udp':
        while True:
            data, peer = s.recvfrom(2048); s.sendto(reply_tag(tag, peer), peer)
    s.listen(16)
    while True:
        c, peer = s.accept()
        if os.fork() == 0:
            s.close()
            try:
                while True:
                    d = c.recv(2048)
                    if not d:
                        if tag == 'gameb': c.sendall(b'z' * 200000)
                        break
                    c.sendall(reply_tag(tag, peer))
            finally: os._exit(0)
        c.close()
elif cmd == 'probe':
    proto, host, port = sys.argv[2], sys.argv[3], int(sys.argv[4])
    fam = socket.AF_INET6 if ':' in host else socket.AF_INET
    try:
        s = socket.socket(fam, socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM)
        s.settimeout(1.5 * slow)
        if len(sys.argv) > 5: s.bind((sys.argv[5], int(sys.argv[6])))  # source address, port
        if proto == 'tcp':
            s.connect((host, port)); s.sendall(b'hi'); print(s.recv(2048).decode())
        else:
            s.sendto(b'hi', (host, port)); print(s.recvfrom(2048)[0].decode())
    except socket.timeout: print('TIMEOUT')
    except ConnectionRefusedError: print('REFUSED')
    except OSError as e: print('ERROR', e)
elif cmd == 'bulk':  # full-size TCP segments both ways across the smaller MTU
    s = socket.create_connection((sys.argv[2], int(sys.argv[3])), 5, (sys.argv[4], 0))
    s.sendall(b'y' * 200000); s.shutdown(socket.SHUT_WR); n = 0
    while d := s.recv(65536): n += d.count(b'z')
    print(f'bulk={n}')
elif cmd == 'flood':  # one UDP flow, many packets: count the replies
    s = socket.socket(family(sys.argv[2]), socket.SOCK_DGRAM); s.bind((sys.argv[4], 0))
    s.connect((sys.argv[2], int(sys.argv[3]))); s.settimeout(0.5); n = 0
    for i in range(1500):
        s.send(b'x')
        if i % 20 == 0: time.sleep(0.001)
    try:
        while True: s.recv(2048); n += 1
    except socket.timeout: print('LIMITED' if 100 <= n < 1200 else f'replies={n}')
elif cmd == 'push':  # UDP server that keeps sending to everyone who ever wrote to it
    s = socket.socket(family((sys.argv + [''])[3]), socket.SOCK_DGRAM); s.bind((sys.argv[3] if len(sys.argv) > 3 else '0.0.0.0', int(sys.argv[2]))); s.settimeout(0.05); peers = set()
    while True:
        try: peers.add(s.recvfrom(2048)[1])
        except socket.timeout: pass
        for peer in peers:
            try: s.sendto(b'p', peer)
            except OSError: pass
elif cmd == 'during':  # answers to a steady stream of packets until FLAG exists
    s = socket.socket(family(sys.argv[2]), socket.SOCK_DGRAM); s.bind((sys.argv[4], 0)); s.setblocking(False); got = sent = 0
    while not os.path.exists(sys.argv[5]):
        s.sendto(b'x', (sys.argv[2], int(sys.argv[3]))); sent += 1; time.sleep(0.002)
        try:
            while True: s.recv(99); got += 1
        except OSError: pass
    # The kernel publishes a long interval set some milliseconds after the rules.
    print('answers:', 'few' if got < 40 else got, 'sent:', 'enough' if sent > 50 else sent)
elif cmd == 'follow':  # write once, then only listen: does the return path stop after FLAG?
    s = socket.socket(family(sys.argv[2]), socket.SOCK_DGRAM); s.bind((sys.argv[4], 0)); s.settimeout(2 * slow * slow)
    result = 'NEVER'
    try:
        s.sendto(b'x', (sys.argv[2], int(sys.argv[3]))); s.recv(2048)
        open(sys.argv[5] + '.ready', 'w').close()
        while not os.path.exists(sys.argv[5]): s.recv(2048)
        end = time.time() + 0.3; s.settimeout(0.1)
        while time.time() < end:
            try: s.recv(2048)
            except socket.timeout: pass
        s.settimeout(1); s.recv(2048); result = 'STILL-SENDING'
    except socket.timeout: result = 'CUT' if os.path.exists(sys.argv[5]) else 'NEVER'
    open(sys.argv[6], 'w').write(result)
elif cmd == 'scan6':  # every TCP port: how many answer at all (open or refused)?
    import errno, selectors
    n = 0
    for lo in range(1, 65536, 800):
        sel = selectors.DefaultSelector()
        for port in range(lo, min(lo + 800, 65536)):
            s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM); s.setblocking(False)
            s.connect_ex((sys.argv[2], port)); sel.register(s, selectors.EVENT_WRITE)
        end = time.time() + 0.15
        while (left := end - time.time()) > 0:
            for k, _ in sel.select(left):
                n += k.fileobj.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) in (0, errno.ECONNREFUSED)
                sel.unregister(k.fileobj); k.fileobj.close()
        for k in list(sel.get_map().values()): k.fileobj.close()
    print(f'answered={n}')
elif cmd == 'storm':  # a flood of new connections from many source ports
    for port in range(2000, 2900):
        s = socket.socket(family(sys.argv[3]), socket.SOCK_DGRAM if sys.argv[2] == 'udp' else socket.SOCK_STREAM)
        s.setblocking(False); s.bind((sys.argv[5], port))
        try: s.connect_ex((sys.argv[3], int(sys.argv[4]))); sys.argv[2] == 'udp' and s.send(b'x')
        except OSError: pass
        s.close()
        if port % 50 == 0: time.sleep(0.005)
    time.sleep(0.3)
elif cmd == 'hold':
    host, port, flag, out = sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5]
    s = socket.create_connection((host, port), 1.5 * slow, (sys.argv[6], 0) if len(sys.argv) > 6 else None); s.sendall(b'1')
    first = s.recv(2048).decode()
    while not os.path.exists(flag): time.sleep(0.05)
    try: s.sendall(b'2'); second = s.recv(2048).decode() or 'CLOSED'
    except socket.timeout: second = 'TIMEOUT'
    except OSError as e: second = f'ERROR {e}'
    open(out, 'w').write(f'{first}|{second}\n')
EOF

inp() { ip netns exec "$P" "$@"; }
gs() { ip netns exec "$P" "${PYTHON:-python3}" -I "$WORK/gs.py" "$GS" "$WORK" "$@"; }
wprobe() { ip netns exec "$W" python3 -I "$WORK/net.py" probe "$@"; }
storm() { ip netns exec "$W" python3 -I "$WORK/net.py" storm "$@"; }
probe() { ip netns exec "$F" python3 -I "$WORK/net.py" probe "$@"; }
ok() { PASS=$((PASS+1)); echo "  ok   $1"; }
ng() { FAIL=$((FAIL+1)); echo "  FAIL $1 (got: $2)"; }
expect6() { # like expect, but only when IPv6 works here
  if [ $HAVE6 = 1 ]; then expect "$@"; else echo "  skip $1 (no IPv6)"; fi
}
expect() { # name actual pattern
  case "$2" in $3) ok "$1" ;; *) ng "$1" "$2" ;; esac
}
run_ok() { # name cmd...
  name=$1; shift
  if out=$("$@" 2>&1); then ok "$name"; else ng "$name" "$(echo "$out" | tail -2 | tr '\n' ' ')"; fi
}
run_fail() { # name pattern cmd...
  name=$1; pat=$2; shift 2
  if out=$("$@" 2>&1); then ng "$name" "unexpected success"; else expect "$name" "$out" "*$pat*"; fi
}
fresh() { # parts must not see each other's tables or saved state
  for t in "ip game_share_managed" "ip6 game_share_managed" "ip foreign" "ip6 foreign" "inet host_firewall"; do
    # shellcheck disable=SC2086
    inp nft delete table $t 2>/dev/null || true
  done
  rm -rf "$WORK/state"; mkdir "$WORK/state"; echo '{}' > "$WORK/etc/config.json"
}
kernel_line() { gs list 2>&1 | grep '^Kernel' || true; }

cat > "$WORK/relset.py" <<'EOF'
import json, sys
s = json.load(open(sys.argv[1]))
for a in s['allows']: a['expires'] = 1
json.dump(s, open(sys.argv[1], 'w'))
EOF
sed 's/^define SSH_PORT = .*/define SSH_PORT = 2222/; s/^define SSH_ADMIN = .*/define SSH_ADMIN = { 9.9.9.12 }/' "$(dirname "$GS")/examples/host-firewall.example.nft" > "$WORK/fw6.nft"

echo "== setup namespaces"
ip netns add "$P"; ip netns add "$L"; ip netns add "$F"; ip netns add "$W"; ip netns add "$G"
GSIT_READY="$WORK/relay.ready" python3 -I "$WORK/net.py" relay \
  "/run/netns/$P" tailscale0 "/run/netns/$F" ts-peer \
  "/run/netns/$P" lan0 "/run/netns/$L" eth0 \
  "/run/netns/$P" wan0 "/run/netns/$W" inet0 \
  "/run/netns/$F" lanb0 "/run/netns/$G" eth0 & PIDS="$PIDS $!"
i=0; while [ ! -e "$WORK/relay.ready" ]; do
  i=$((i+1)); [ $i -lt 100 ] || { echo "TUN relay did not start"; exit 1; }; sleep 0.05
done
for n in "$P" "$L" "$F" "$W" "$G"; do ip -n "$n" link set lo up; done
ip -n "$P" addr add "$TS4/10" dev tailscale0
HAVE6=1
ip -n "$P" addr add "$TS6/64" dev tailscale0 nodad 2>/dev/null || HAVE6=0
ip -n "$P" addr add "$PILAN/24" dev lan0
ip -n "$F" addr add 100.64.0.2/10 dev ts-peer
[ $HAVE6 = 0 ] || ip -n "$F" addr add fd7a:115c:a1e0::2/64 dev ts-peer nodad
[ $HAVE6 = 1 ] || echo "  (IPv6 unavailable in this kernel: IPv6 checks are skipped)"
ip -n "$L" addr add "$LANIP/24" dev eth0
# Real global addresses, but only inside these isolated namespaces.
ip -n "$P" addr add 9.9.9.1/24 dev wan0
for a in 10 11 12; do ip -n "$W" addr add 9.9.9.$a/24 dev inet0; done
ip -n "$P" link set wan0 up; ip -n "$W" link set inet0 up
ip -n "$P" link set tailscale0 up; ip -n "$P" link set lan0 up
ip -n "$F" link set ts-peer up; ip -n "$L" link set eth0 up
inp sh -c 'echo 1 > /proc/sys/net/ipv4/ip_forward'
# The LAN host has no route to 100.64.0.0/10: replies only work via masquerade.

ip netns exec "$L" python3 -I "$WORK/net.py" serve tcp 25565 lan & PIDS="$PIDS $!"
ip netns exec "$L" python3 -I "$WORK/net.py" serve udp 2456 lan & PIDS="$PIDS $!"
ip netns exec "$L" python3 -I "$WORK/net.py" serve udp 2999 lan & PIDS="$PIDS $!"
V6ARG=; [ $HAVE6 = 0 ] || V6ARG=v6
ip netns exec "$P" python3 -I "$WORK/net.py" serve tcp 25565 pi $V6ARG & PIDS="$PIDS $!"
ip netns exec "$P" python3 -I "$WORK/net.py" serve tcp 2222 pi $V6ARG & PIDS="$PIDS $!"
sleep 0.5

if want core; then
fresh
echo "== baseline (no game-share rules)"
expect "friend reaches Pi-local tcp/25565 over IPv4" "$(probe tcp $TS4 25565)" "pi:*"
expect6 "friend reaches Pi-local tcp/25565 over IPv6" "$(probe tcp $TS6 25565)" "pi:*"
expect "doctor on fresh install" "$(gs doctor 2>&1 | tail -1)" "Doctor: OK"

echo "== register OFF"
run_ok "add tcp/25565 OFF" gs add tcp 25565 "$LANIP" --profile mc --off
run_ok "add udp/2456 OFF" gs add udp 2456 "$LANIP" --profile val --off
expect "OFF: Pi-local tcp/25565 blocked (IPv4 guard)" "$(probe tcp $TS4 25565)" "TIMEOUT"
expect6 "OFF: Pi-local tcp/25565 blocked (IPv6 guard)" "$(probe tcp $TS6 25565)" "TIMEOUT"
expect "unrelated Pi-local port still reachable" "$(probe tcp $TS4 2222)" "pi:*"
expect "OFF: udp/2456 not forwarded" "$(probe udp $TS4 2456)" "TIMEOUT"

echo "== ON forwards TCP/UDP with masquerade"
run_ok "on --profile mc" gs on --profile mc
expect "TCP forwarded to LAN host, source masqueraded" "$(probe tcp $TS4 25565)" "lan:$PILAN"
run_ok "on --profile val" gs on --profile val
expect "UDP forwarded to LAN host, source masqueraded" "$(probe udp $TS4 2456)" "lan:$PILAN"
expect6 "IPv6 to forwarded port still blocked" "$(probe tcp $TS6 25565)" "TIMEOUT"
expect "list: kernel matches" "$(kernel_line)" "*matching revision*"
gs doctor >"$WORK/doctor.txt" 2>&1 || true
expect "doctor warns about Pi-local listener overlap" "$(cat "$WORK/doctor.txt")" "*Local listener overlaps tcp/25565*"

echo "== OFF cuts an established connection"
rm -f "$WORK/flag"
ip netns exec "$F" python3 -I "$WORK/net.py" hold $TS4 25565 "$WORK/flag" "$WORK/hold.txt" & HOLD=$!
sleep 0.5
run_ok "off --profile mc" gs off --profile mc
touch "$WORK/flag"; wait "$HOLD" || true
expect "established TCP: works before, cut after off" "$(cat "$WORK/hold.txt")" "lan:*|TIMEOUT"
expect "new TCP after off blocked" "$(probe tcp $TS4 25565)" "TIMEOUT"
expect "other profile (UDP) still forwarded" "$(probe udp $TS4 2456)" "lan:*"
expect "doctor OK with only UDP ON" "$(gs doctor 2>&1 | tail -1)" "Doctor: OK"

echo "== TTL"
echo inactive > "$WORK/timer_state"
run_fail "on --ttl warns when one-shot cannot be installed" "one-shot" gs on --profile mc --ttl 1h
echo active > "$WORK/timer_state"
run_ok "on --ttl 1h" gs on --profile mc --ttl 1h
expect "TTL rule forwards" "$(probe tcp $TS4 25565)" "lan:*"
python3 -I -c 'import json,sys
p=sys.argv[1]; s=json.load(open(p))
for r in s["rules"]:
    if "expires" in r: r["expires"]=1
json.dump(s,open(p,"w"))' "$WORK/state/rules.json"
run_fail "on of a still-ON but elapsed rule needs --ttl/--no-ttl" "TTL already elapsed" gs on --profile mc
gs expire >"$WORK/expire.txt" 2>&1 && ok "expire exits 0" || ng "expire exits 0" "$(cat "$WORK/expire.txt")"
expect "normal expiry prints no mismatch warning" "$(grep -c mismatch "$WORK/expire.txt" || true)" "0"
expect "expired TCP blocked" "$(probe tcp $TS4 25565)" "TIMEOUT"
expect "permanent UDP untouched by expiry" "$(probe udp $TS4 2456)" "lan:*"
expect "second expire tick is a no-op" "$(gs expire 2>&1 && echo rc=0 || echo rc=$?)" "*rc=0"

echo "== reboot simulation (tables gone, permanent UDP saved ON)"
inp nft delete table ip game_share_managed
inp nft delete table ip6 game_share_managed
expect "without table Pi-local tcp/25565 is exposed" "$(probe tcp $TS4 25565)" "pi:*"
gs expire >/dev/null 2>&1 && ok "expire after reboot exits 0" || ng "expire after reboot exits 0" "rc!=0"
expect "guard re-installed: Pi-local tcp/25565 blocked" "$(probe tcp $TS4 25565)" "TIMEOUT"
expect6 "guard re-installed: IPv6 blocked" "$(probe tcp $TS6 25565)" "TIMEOUT"
expect "permanent UDP restored after the expiry check" "$(probe udp $TS4 2456)" "lan:*"
expect "list matches after restore" "$(kernel_line)" "*matching revision*"
expect "next expire tick is a no-op" "$(gs expire 2>&1 && echo rc=0 || echo rc=$?)" "*rc=0"
run_ok "apply" gs apply
expect "UDP forwarded again after apply" "$(probe udp $TS4 2456)" "lan:*"
expect "reply reaches a client using the game port as source port" "$(probe udp $TS4 2456 100.64.0.2 2456)" "lan:*"

echo "== Tailscale down: stopping still works"
echo down > "$WORK/ts_state"
run_fail "on refused while Tailscale is down" "tailscaled" gs on --profile mc --no-ttl
run_ok "off --profile val with Tailscale down" gs off --profile val
expect "UDP stopped" "$(probe udp $TS4 2456)" "TIMEOUT"
echo up > "$WORK/ts_state"

echo "== suspend / del / unreserve"
run_ok "on --profile mc --no-ttl" gs on --profile mc --no-ttl
run_ok "suspend" gs suspend
expect "suspend stops TCP" "$(probe tcp $TS4 25565)" "TIMEOUT"
run_ok "del all --yes" gs del all --yes
expect "deleted rule's port stays guard-reserved" "$(probe tcp $TS4 25565)" "TIMEOUT"
run_ok "unreserve tcp 25565 --yes" gs unreserve tcp 25565 --yes
expect "unreserved: Pi-local tcp/25565 reachable again" "$(probe tcp $TS4 25565)" "pi:*"

echo "== foreign table is never replaced"
run_ok "unreserve udp 2456 --yes" gs unreserve udp 2456 --yes
inp nft delete table ip game_share_managed
inp nft delete table ip6 game_share_managed
inp nft add table ip game_share_managed
inp nft add chain ip game_share_managed somebody_elses
run_fail "apply refuses foreign table" "refusing to replace" gs apply
expect "foreign table left intact" "$(inp nft list table ip game_share_managed)" "*somebody_elses*"
fi

if want public; then
fresh
echo "== public allow (global source IP)"
expect "before registration: host-local service is public" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "pi:*"
run_ok "register tcp/25565 OFF" gs add tcp 25565 "$LANIP" --profile shut --off
expect "OFF: closed to the internet" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
expect "loopback still works" "$(inp python3 -I "$WORK/net.py" probe tcp 127.0.0.1 25565)" "pi:*"
run_ok "on without allow" gs on --profile shut
expect "ON without allow: still closed" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
expect "no allow: dropped, not banned" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "pi:*"
run_ok "allow opens it" gs allow shut 9.9.9.12 --ttl 1h
expect "allowed source reaches the game server" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "lan:*"
run_ok "unallow closes it" gs unallow shut 9.9.9.12 --no-ban
expect "closed again" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
run_ok "del shut" gs del --profile shut --yes
expect "deleted but reserved: closed" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
run_ok "unreserve tcp 25565" gs unreserve tcp 25565 --yes
expect "unreserved: host-local service is public again" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "pi:*"

echo "== external_check.py, run from the internet side"
# answers each prompt after running the matching command; prints rc=N last
extcheck() { # flags...
  mkfifo "$WORK/answers"; : > "$WORK/ext.txt"
  ip netns exec "$W" python3 -I "$(dirname "$GS")/tests/external_check.py" 9.9.9.1 --timeout 1 --game tcp/25565 --game udp/30000 "$@" \
    < "$WORK/answers" > "$WORK/ext.txt" 2>&1 & extpid=$!
  exec 9> "$WORK/answers"
  extwait 1 && { [ "$EXT_ALLOW" = 0 ] || gs allow ext 9.9.9.10 --ttl 1h >/dev/null 2>&1; echo >&9; }
  case " $* " in *" --unallow "*) extwait 2 && { gs unallow ext 9.9.9.10 --no-ban >/dev/null 2>&1; echo >&9; } ;; esac
  if wait $extpid; then echo rc=0 >> "$WORK/ext.txt"; else echo "rc=$?" >> "$WORK/ext.txt"; fi
  exec 9>&-; rm "$WORK/answers"
}
extwait() { # until prompt N is shown, at most 20 s
  n=0; while [ "$(grep -c 'Enter: ' "$WORK/ext.txt")" -lt "$1" ]; do
    n=$((n+1)); [ $n -lt 200 ] || return 1; sleep 0.1
  done
}
EXT_ALLOW=0 extcheck
expect "reports an unregistered open port" "$(cat "$WORK/ext.txt")" "*NG  tcp/25565: 開いている*rc=1"
gs add tcp 25565 "$LANIP" --profile ext >/dev/null; gs add udp 30000 "$LANIP" 2999 --profile ext >/dev/null
EXT_ALLOW=1 extcheck --unallow
expect "a correct host passes, including unallow" "$(cat "$WORK/ext.txt")" "*ok  tcp/25565: 応答なし*ok  tcp/25565: 接続できる*ok  udp/30000: 接続できる*ok  tcp/25565: 応答なし*問題は見つかりませんでした*rc=0"
EXT_ALLOW=1 extcheck --closed tcp/2222
expect "reports a port the host left open" "$(cat "$WORK/ext.txt")" "*NG  tcp/2222: 開いている*rc=1"
gs unallow ext 9.9.9.10 --no-ban >/dev/null 2>&1
EXT_ALLOW=0 extcheck
expect "reports a game that stays unreachable" "$(cat "$WORK/ext.txt")" "*NG  tcp/25565: 接続できない*?   udp/30000*rc=1"
run_ok "clean up" gs del --profile ext --yes
run_ok "unreserve tcp 25565" gs unreserve tcp 25565 --yes
run_ok "unreserve udp 30000" gs unreserve udp 30000 --yes
echo "== public allow over UDP"
run_ok "add udp/30000 -> 2999" gs add udp 30000 "$LANIP" 2999 --profile pub
expect "not allowed yet" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
run_fail "renew never creates an allow" "No live allow" gs allow pub 9.9.9.10 --renew
run_ok "allow 9.9.9.10" gs allow pub 9.9.9.10 --ttl 1h
expect "allowed source is forwarded" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "lan:$PILAN"
expect "list: kernel matches with an allow" "$(kernel_line)" "*matching revision*"
expect "per-packet rate limit applies within one flow" "$(ip netns exec "$W" python3 -I "$WORK/net.py" flood 9.9.9.1 30000 9.9.9.10)" "LIMITED"
expect "other source gets nothing" "$(wprobe udp 9.9.9.1 30000 9.9.9.11 0)" "TIMEOUT"
expect "one stray packet does not ban" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "pi:*"
storm udp 9.9.9.1 30000 9.9.9.11
expect "a flood does" "$(inp nft list set ip game_share_managed ban)" "*9.9.9.11*"
expect "banned source cannot reach other ports" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "TIMEOUT"
expect "unrelated source can" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "pi:*"
python3 -I -c 'import json,sys
json.dump({"ban":[],"blocklist":["20.%d.%d.%d"%(a,b,c) for a in range(2) for b in range(100) for c in range(0,200,2)]},open(sys.argv[1],"w"))' "$WORK/state/ban-elements.json"
inp nft flush set ip game_share_managed blocklist  # empty: the saved copy comes back
run_ok "re-render with a large blocklist" gs apply
expect "large blocklist restored" "$(inp nft list set ip game_share_managed blocklist)" "*20.1.99.198*"
expect "ban survives the re-render" "$(inp nft list set ip game_share_managed ban)" "*9.9.9.11*"
wprobe udp 9.9.9.1 30000 9.9.9.10 4000 >/dev/null
run_ok "unallow --no-ban" gs unallow pub 9.9.9.10 --no-ban
expect "established flow (target port differs) is cut" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "TIMEOUT"
expect "no live allow: public traffic to the port is not banned" "$(wprobe udp 9.9.9.1 30000 9.9.9.12 0; inp nft list set ip game_share_managed ban | grep -c 9.9.9.12)" "*0"
run_ok "allow for the unallow test" gs allow pub 9.9.9.10 --ttl 1h
run_ok "unallow" gs unallow pub 9.9.9.10
expect "unallow bans the address like Discord does" "$(inp nft list set ip game_share_managed ban)" "*9.9.9.10*"
run_ok "allow again, right away and without unban" gs allow pub 9.9.9.10 --ttl 1h
expect "allow lifts the ban" "$(inp nft list set ip game_share_managed ban | grep -c 9.9.9.10 || true)" "0"
expect "forwarded again" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "lan:*"
run_ok "add tcp/30002 for someone else" gs add tcp 30002 "$LANIP" 25565 --profile other
run_ok "allow only 9.9.9.12 there" gs allow other 9.9.9.12 --ttl 1h
expect "9.9.9.10 is in the kernel allow set" "$(inp nft list set ip game_share_managed allowed)" "*9.9.9.10*"
expect "9.9.9.10 is not allowed there" "$(wprobe tcp 9.9.9.1 30002 9.9.9.10 0)" "TIMEOUT"
expect "but keeps its own allow" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "lan:*"
storm tcp 9.9.9.1 30002 9.9.9.10
expect "its allow leaves the kernel at once" "$(inp nft list set ip game_share_managed allowed | grep -c 9.9.9.10 || true)" "0"
expect "the other player's allow stays" "$(wprobe tcp 9.9.9.1 30002 9.9.9.12 0)" "lan:*"
inp nft flush set ip game_share_managed ban
expect "ban set lost: established flow stays cut" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "TIMEOUT"
expect "ban set lost: new flow refused" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
expect "allows no longer lists it" "$(gs allows | grep -c 9.9.9.10 || true)" "0"
inp nft flush set ip game_share_managed ban
run_ok "re-render" gs apply
expect "re-render does not bring it back" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
run_ok "del other" gs del --profile other --yes
run_ok "unreserve tcp 30002" gs unreserve tcp 30002 --yes
run_ok "unban" gs unban 9.9.9.10
run_ok "allow it again" gs allow pub 9.9.9.10 --ttl 1h
expect "works again" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "lan:*"
FW="$(dirname "$GS")/examples/host-firewall.example.nft"
sed 's/^define SSH_PORT = .*/define SSH_PORT = 2222/; s/^define SSH_ADMIN = .*/define SSH_ADMIN = { 9.9.9.12 }/' "$FW" > "$WORK/fw.nft"
expect "without host firewall: unmanaged port is public" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "pi:*"
run_ok "host firewall example loads" inp nft -f "$WORK/fw.nft"
run_ok "and reloads" inp nft -f "$WORK/fw.nft"
expect "host firewall: admin reaches SSH" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "pi:*"
expect "host firewall: others do not" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "TIMEOUT"
expect "host firewall: Tailscale reaches SSH" "$(probe tcp $TS4 2222)" "pi:*"
expect "host firewall: allowed game traffic passes" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "lan:*"
run_ok "game-share re-renders next to it" gs apply
expect "host firewall survives the re-render" "$(inp nft list table inet host_firewall)" "*policy drop*"
expect "list: kernel matches next to it" "$(kernel_line)" "*matching revision*"
inp nft delete table inet host_firewall
run_ok "del pub" gs del --profile pub --yes
expect "del cuts the established public flow" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "TIMEOUT"
expect "del drops the profile's allows" "$(gs allows | grep -c '^pub ' || true)" "0"
run_ok "unreserve udp 30000" gs unreserve udp 30000 --yes
fi

if want relay; then
fresh
echo "== relay: internet -> A (allow) -> B over Tailscale -> game server"
# A is the Pi namespace; B is the friend namespace with its own game-share.
mkdir -p "$WORK/b/state" "$WORK/b/etc" "$WORK/b/bin"
echo '{"mode":"tailscale"}' > "$WORK/b/etc/config.json"
cp "$WORK/bin/systemctl" "$WORK/bin/systemd-run" "$WORK/b/bin/"
sed "s/$TS4/100.64.0.2/g" "$WORK/bin/tailscale" > "$WORK/b/bin/tailscale"; chmod 755 "$WORK/b/bin/tailscale"
gsb() { ip netns exec "$F" env GSIT_TS_IF=ts-peer "${PYTHON:-python3}" -I "$WORK/gs.py" "$GS" "$WORK/b" "$@"; }
ip -n "$F" addr add 192.168.88.1/24 dev lanb0; ip -n "$F" link set lanb0 up
ip -n "$G" addr add 192.168.88.10/24 dev eth0; ip -n "$G" link set eth0 up
ip -n "$P" link set tailscale0 mtu 1280; ip -n "$F" link set ts-peer mtu 1280
ip netns exec "$F" sh -c 'echo 1 > /proc/sys/net/ipv4/ip_forward'
ip netns exec "$G" python3 -I "$WORK/net.py" serve tcp 25565 gameb & PIDS="$PIDS $!"
ip netns exec "$G" python3 -I "$WORK/net.py" serve udp 2456 gameb & PIDS="$PIDS $!"
sleep 0.3
echo '{"mode":"tailscale"}' > "$WORK/etc/config.json"
run_fail "A: mode=tailscale refuses a Tailscale target" "requires mode both or public" gs add tcp 25565 100.64.0.2 --profile relay
echo '{"mode":"public"}' > "$WORK/etc/config.json"
run_ok "A: add tcp/25565 -> B" gs add tcp 25565 100.64.0.2 --profile relay
run_ok "A: add udp/30001 -> B" gs add udp 30001 100.64.0.2 --profile relay
echo '{"mode":"public","profiles":{"relay":{"preset":"minecraft-java"}},"discord":{"allow_ttl":"1h","public_ip":"9.9.9.1"}}' > "$WORK/etc/config.json"
helper() { echo "$1" | gs bot-helper; }
cp "$WORK/etc/config.json" "$WORK/etc/good.json"
sed 's/"public_ip":"9.9.9.1"/"public_ip":"9.9.9.77"/' "$WORK/etc/good.json" > "$WORK/etc/config.json"
run_fail "A: public_ip that is not on this host is refused" "1:1 NAT" helper '{"op":"allow","profile":"relay","ip":"9.9.9.10"}'
expect "A: doctor reports it" "$(gs doctor 2>&1 || true)" "*discord.public_ip 9.9.9.77 is not an address*"
cp "$WORK/etc/good.json" "$WORK/etc/config.json"
run_ok "A: bot-helper allows the visitor" helper '{"op":"allow","profile":"relay","ip":"9.9.9.10"}'
run_ok "A: bot-helper renews" helper '{"op":"renew","profile":"relay","ip":"9.9.9.10"}'
run_fail "A: bot-helper refuses other commands" "unknown operation" helper '{"op":"suspend"}'
expect "B not forwarding yet" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 0)" "TIMEOUT"
run_ok "B: add tcp/25565 -> game server" gsb add tcp 25565 192.168.88.10 --profile relay
run_ok "B: add udp/30001 -> game server udp/2456" gsb add udp 30001 192.168.88.10 2456 --profile relay
expect "TCP crosses both hosts" "$(wprobe tcp 9.9.9.1 25565 9.9.9.10 0)" "gameb:192.168.88.1"
expect "UDP crosses both hosts" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 5000)" "gameb:192.168.88.1"
expect "UDP with equal source and game port" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 30001)" "gameb:192.168.88.1"
expect "bulk TCP across MTU 1280" "$(ip netns exec "$W" timeout 20 python3 -I "$WORK/net.py" bulk 9.9.9.1 25565 9.9.9.10)" "bulk=200000"
expect "A: bot-helper reports game traffic" "$(helper '{"op":"counters"}')" '*"9.9.9.10", "tcp", 25565*'
expect "A: kernel matches" "$(kernel_line)" "*matching revision*"
expect "B: kernel matches" "$(gsb list 2>&1 | grep '^Kernel')" "*matching revision*"
expect "visitor without allow is stopped at A" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
expect "tailnet peers cannot use A as a relay (mode=public)" "$(probe tcp $TS4 25565)" "TIMEOUT"
storm tcp 9.9.9.1 25565 9.9.9.12
expect "a flood is banned" "$(inp nft list set ip game_share_managed ban)" "*9.9.9.12*"
run_ok "A: that visitor redeems a link" helper '{"op":"allow","profile":"relay","ip":"9.9.9.12"}'
expect "redeeming lifts the automatic ban" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "gameb:*"
run_ok "A: revoke that visitor" helper '{"op":"revoke","profile":"relay","ip":"9.9.9.12"}'
run_ok "A: redeem again" helper '{"op":"allow","profile":"relay","ip":"9.9.9.12"}'
expect "a revoke ban is not lifted" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
run_ok "A: an admin allows it" gs allow relay 9.9.9.12 --ttl 1h
expect "which lifts the revoke ban" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "game*"
run_ok "A: own unallow" helper '{"op":"revoke","profile":"relay","ip":"9.9.9.12","own":true}'
expect "is a ban too" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
run_ok "A: redeem a new link" helper '{"op":"allow","profile":"relay","ip":"9.9.9.12"}'
expect "which lets the player back in" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "game*"
run_ok "B: off" gsb off --profile relay
expect "B off cuts the established UDP flow" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 5000)" "TIMEOUT"
run_ok "B: on" gsb on --profile relay
expect "B on restores it" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 5000)" "gameb:*"
run_ok "A: bot-helper revokes" helper '{"op":"revoke","profile":"relay","ip":"9.9.9.10"}'
expect "revoked visitor is banned" "$(inp nft list set ip game_share_managed ban)" "*9.9.9.10*"
expect "A revoke cuts the established UDP flow" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 5000)" "TIMEOUT"
run_ok "A: del relay" gs del --profile relay --yes
run_ok "A: unreserve tcp 25565" gs unreserve tcp 25565 --yes
run_ok "A: unreserve udp 30001" gs unreserve udp 30001 --yes
fi

if want conflict; then
fresh
echo "== conflict: another tool publishes the same port"
foreign() { inp nft -f - <<N
table ip foreign
delete table ip foreign
table ip foreign {
 chain n { type nat hook prerouting priority $1; udp dport 30000 dnat to $LANIP:2999; }
 chain m { type nat hook postrouting priority 100; ip daddr $LANIP masquerade; }
 chain i0 { type filter hook input priority -300; accept; }
 chain i1 { type filter hook input priority 0; accept; }
 chain f0 { type filter hook forward priority -300; accept; }
 chain f1 { type filter hook forward priority 0; accept; }
}
N
}
for prio in -100 -150; do
foreign $prio
expect "[$prio] foreign DNAT works before registration" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "lan:*"
run_ok "[$prio] register OFF" gs add udp 30000 "$LANIP" 2456 --profile x --off
expect "[$prio] OFF: closed despite foreign DNAT and accepts" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
gs doctor > "$WORK/doctor.txt" 2>&1 || true
expect "[$prio] doctor names the conflicting port while OFF" "$(cat "$WORK/doctor.txt")" "*Port conflict: udp/30000 also translated by ip 'foreign'*"
expect "[$prio] and stays OK" "$(tail -1 "$WORK/doctor.txt")" "Doctor: OK"
echo '{"profiles":{"x":{"preset":"valheim","warn_port_conflict":false}}}' > "$WORK/etc/config.json"
gs doctor > "$WORK/doctor.txt" 2>&1 || true
expect "[$prio] warning off for the profile" "$(grep -c 'Port conflict:' "$WORK/doctor.txt" || true)" "0"
expect "[$prio] doctor says it is off" "$(cat "$WORK/doctor.txt")" "*turned off for: x*"
expect "[$prio] still closed with the warning off" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
echo '{}' > "$WORK/etc/config.json"
expect "[$prio] boot hook warns too" "$(gs expire --boot 2>&1)" "*Port conflict: udp/30000*"
run_ok "[$prio] on" gs on --profile x
run_ok "[$prio] allow" gs allow x 9.9.9.10 --ttl 1h
# Translated by the other tool first (-150), it would reach that tool's target: closed.
[ "$prio" = -150 ] && pass=TIMEOUT || pass="lan:*"
expect "[$prio] allowed source reaches only our target" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "$pass"
expect "[$prio] others closed" "$(wprobe udp 9.9.9.1 30000 9.9.9.12 0)" "TIMEOUT"
gs unban 9.9.9.12 >/dev/null 2>&1
run_ok "[$prio] del" gs del --profile x --yes
expect "[$prio] deleted: closed" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
gs unreserve udp 30000 --yes >/dev/null 2>&1
done
inp nft delete table ip foreign
fi

spawn() { ns=$1; shift; ip netns exec "$ns" python3 -I "$WORK/net.py" "$@" & PIDS="$PIDS $!"; }
# cut NAME PORT cmd...: the server's packets to 9.9.9.10 must stop after cmd
cut() {
  name=$1; cport=$2; shift 2; rm -f "$WORK/fl" "$WORK/fl.ready" "$WORK/fl.out"
  ip netns exec "$W" python3 -I "$WORK/net.py" follow 9.9.9.1 "$cport" 9.9.9.10 "$WORK/fl" "$WORK/fl.out" & fpid=$!
  n=0; while [ ! -e "$WORK/fl.ready" ] && [ $n -lt 40 ]; do n=$((n+1)); sleep 0.1; done
  "$@" >"$WORK/cmd.txt" 2>&1 || ng "$name: command" "$(tail -1 "$WORK/cmd.txt")"
  touch "$WORK/fl"; wait $fpid || true
  expect "$name" "$(cat "$WORK/fl.out")" "CUT"
}
elem() { inp nft "$1" element ip game_share_managed "$2" "{ 9.9.9.10 }"; }

if want permanent; then
fresh
echo "== permanent list and crawlers: every port, until removed"
conf() { echo "$1" > "$WORK/etc/config.json"; run_ok "sync-config $1" gs sync-config; }
bl() { inp nft list set ip game_share_managed blocklist; }
echo '{"mode":"both"}' > "$WORK/etc/config.json"
run_ok "add target" gs add udp 30000 "$LANIP" 3000 --profile perm
spawn "$L" push 3000 "$LANIP"; sleep 0.4
gpt=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["sources"]["openai-gptbot"]["nets"][0].split("/")[0])' "$(dirname "$GS")/data/crawler-ips.json")
has() { inp nft get element ip game_share_managed blocklist "{ $1 }" >/dev/null 2>&1 && echo yes || echo no; }
expect "shipped crawlers are blocked from the first rule on" "$(has "$gpt")" "yes"
expect "an ordinary visitor reaches other ports" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "[!T]*"
gs allow perm 9.9.9.10 --ttl 1h >/dev/null 2>&1
expect "an allowed visitor gets in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
echo '{"sources":{"bing":{"fetched":99999999999,"nets":["9.9.9.10/32"]}}}' > "$WORK/state/crawler-ips.json"
run_ok "redraw with a newer crawler list" gs apply
expect "a crawler is out on the game port" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
expect "and on every other port" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "TIMEOUT"
expect "others are not" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "[!T]*"
conf '{"mode":"both","block_crawlers":false}'
expect "option off: it gets in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
expect "option off: shipped ones are gone" "$(has "$gpt")" "no"
expect "kernel matches" "$(kernel_line)" "*matching revision*"
conf '{"mode":"both"}'
expect "option on again: out" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
run_ok "exempt it" gs blocklist-exempt 9.9.9.10
expect "exempt: in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
run_ok "end the exemption" gs blocklist-exempt 9.9.9.10 --remove
rm "$WORK/state/crawler-ips.json"; inp nft flush set ip game_share_managed blocklist; echo '{}' > "$WORK/state/ban-elements.json"
run_ok "redraw" gs apply
expect "back in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
run_ok "block a network by hand" gs block 9.9.9.10/31
expect "blocked at once" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
expect "on every port" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "TIMEOUT"
inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
run_ok "reboot" gs expire --boot
expect "after a reboot too" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "TIMEOUT"
expect "listed" "$(gs block)" "9.9.9.10/31  manual*Crawlers: *bing*"
expect "the LAN cannot be blocked" "$(gs block 192.168.77.0/24 2>&1)" "*Only public addresses*"
run_ok "remove it" gs block 9.9.9.10/31 --remove
expect "in again" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
expect "crawlers stay blocked" "$(has "$gpt")" "yes"
for i in 1 2 3; do gs allow perm 9.9.9.10 --ttl 1h >/dev/null 2>&1; echo "{\"history\":{\"9.9.9.10\":2}}" > "$WORK/state/ban-history.json"; done
gs unallow perm 9.9.9.10 >/dev/null 2>&1
expect "the third ban is on the list" "$(gs block)" "9.9.9.10  3 bans*"
expect "and out" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "TIMEOUT"
rm -f "$WORK/state/ban-history.json" "$WORK/state/ban-elements.json"
inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
run_ok "reboot without the history" gs expire --boot
expect "still out" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "TIMEOUT"
run_ok "remove the ban from the list" gs block 9.9.9.10 --remove
expect "not blocked any more" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "[!T]*"
fi

if want lists; then
fresh
echo "== LAN devices behind this host, and taking an address off the blocklist"
ip -n "$L" addr add 192.168.77.20/24 dev eth0
ip -n "$L" route add default via "$PILAN"; ip -n "$W" route add 192.168.77.0/24 via 9.9.9.1
spawn "$L" push 3000 "$LANIP"; spawn "$W" serve udp 3001 wan
sleep 0.4
echo '{"mode":"both"}' > "$WORK/etc/config.json"
run_ok "add LAN target" gs add udp 30000 "$LANIP" 3000 --profile lan
# Keeps the set from being empty: then the saved copy would come back.
inp nft add element ip game_share_managed blocklist '{ 203.0.113.9 }'
lprobe() { ip netns exec "$L" python3 -I "$WORK/net.py" probe udp 9.9.9.10 3001 "$1" 0; }
expect "a LAN device reaches the internet through this host" "$(lprobe 192.168.77.20)" "wan:*"
for set in ban blocklist; do
elem add $set
expect "[$set] a LAN device cannot reach a blocked address" "$(lprobe 192.168.77.20)" "TIMEOUT"
echo '{"mode":"both","lan_ban_exempt":true}' > "$WORK/etc/config.json"; run_ok "[$set] lan_ban_exempt on" gs sync-config
expect "[$set] kernel matches" "$(kernel_line)" "*matching revision*"
expect "[$set] now it can" "$(lprobe 192.168.77.20)" "wan:*"
expect "[$set] a game server still cannot" "$(lprobe "$LANIP")" "TIMEOUT"
expect "[$set] and the blocked address still cannot get in" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "TIMEOUT"
gs allow lan 9.9.9.11 --ttl 1h >/dev/null 2>&1; elem delete $set; gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1
cut "[$set] the return path to a visitor is still cut" 30000 elem add $set
gs unallow lan --no-ban >/dev/null 2>&1; elem delete $set
echo '{"mode":"both"}' > "$WORK/etc/config.json"; run_ok "[$set] lan_ban_exempt off" gs sync-config
done
echo '{"mode":"both","lan_ban_exempt":true}' > "$WORK/etc/config.json"; run_ok "lan_ban_exempt on" gs sync-config
gs allow lan 9.9.9.11 --ttl 1h >/dev/null 2>&1
lans() { inp nft "$1" element ip game_share_managed blocklist '{ 192.168.77.0/24 }'; }
lans add
expect "a listed LAN: an allowed visitor still gets through" "$(wprobe udp 9.9.9.1 30000 9.9.9.11 0)" "p"
expect "a listed LAN: so does Tailscale" "$(probe udp $TS4 30000)" "p"
expect "a listed LAN: the game server reaches the internet" "$(lprobe "$LANIP")" "wan:*"
lans delete
echo '{"mode":"both"}' > "$WORK/etc/config.json"; run_ok "lan_ban_exempt off again" gs sync-config
gs unallow lan --no-ban >/dev/null 2>&1
inp nft add element ip game_share_managed blocklist '{ 9.9.9.8/29 }'
gs allow lan 9.9.9.10 --ttl 1h > "$WORK/cmd.txt" 2>&1
expect "allowing a listed address warns" "$(cat "$WORK/cmd.txt")" "*blocklist-exempt 9.9.9.10*"
expect "and it stays out" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
expect "unban points to the command" "$(gs unban 9.9.9.10 2>&1)" "*blocklist-exempt 9.9.9.10*"
run_ok "take it off the blocklist" gs blocklist-exempt 9.9.9.10
expect "it gets in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
expect "the rest of that network does not" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "TIMEOUT"
run_ok "redraw" gs apply
expect "still in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
echo '{"ban":[],"blocklist":["9.9.9.8/29"]}' > "$WORK/state/ban-elements.json"
inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
run_ok "reboot with an older saved list" gs expire --boot
expect "after the reboot: still in" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
expect "after the reboot: the rest is blocked" "$(wprobe tcp 9.9.9.1 2222 9.9.9.11 0)" "TIMEOUT"
expect "listed as exempt" "$(gs blocklist-exempt)" "9.9.9.10"
run_ok "end the exemption" gs blocklist-exempt 9.9.9.10 --remove
inp nft flush set ip game_share_managed blocklist; echo '{}' > "$WORK/state/ban-elements.json"
gs unallow lan --no-ban >/dev/null 2>&1
fi

if want robust; then
fresh
echo "== nothing outside may break the core paths"
# conntrack -D [-s ip] [-p proto] [--dport n], over netlink: the tool may be missing here
cat > "$WORK/bin/conntrack" <<'EOF'
#!/usr/bin/python3 -I
import socket,struct,sys
a=sys.argv[1:]; o=dict(zip(a[1::2],a[2::2]))
s=socket.socket(16,socket.SOCK_RAW,12); s.bind((0,0))
def attrs(b):
    d={}
    while len(b)>=4:
        l,t=struct.unpack('HH',b[:4])
        if l<4: break
        d[t&0x3fff]=b[4:l]; b=b[(l+3)&~3:]
    return d
def msg(t,f,p): 
    b=struct.pack('BBH',2,0,0)+p; return struct.pack('IHHII',16+len(b),t,f,1,0)+b
s.send(msg(0x101,0x301,b'')); es=[];end=False
while not end:
    b=s.recv(1<<20)
    while b:
        l,t,_,_,_=struct.unpack('IHHII',b[:16])
        if t in(2,3): end=True;break
        es.append(b[20:l]); b=b[(l+3)&~3:]
n=0
for e in es:
    d=attrs(e); raw=d[1]; tp=attrs(raw); ipt=attrs(tp[1]); pr=attrs(tp[2])
    if 1 not in ipt: continue
    src=socket.inet_ntoa(ipt[1]); dst=socket.inet_ntoa(ipt[2]); proto={6:'tcp',17:'udp'}.get(pr[1][0])
    sp=struct.unpack('!H',pr[2])[0] if 2 in pr else 0; dp=struct.unpack('!H',pr[3])[0] if 3 in pr else 0
    if ('-s' in o and o['-s']!=src) or ('-p' in o and o['-p']!=proto) or ('--dport' in o and int(o['--dport'])!=dp) or ('--sport' in o and int(o['--sport'])!=sp): continue
    s.send(msg(0x102,5,struct.pack('HH',len(raw)+4,0x8001)+raw)); s.recv(65536); n+=1
sys.exit(0 if n else 1)
EOF
chmod 755 "$WORK/bin/conntrack"
# forge.py SOURCE PORT COUNT: SYNs from the internet with a forged source
cat > "$WORK/forge.py" <<'EOF'
import socket,struct,sys,time
src,dst,port,n=sys.argv[1],'9.9.9.1',int(sys.argv[2]),int(sys.argv[3])
def ck(b):
    t=sum(struct.unpack('!%dH'%(len(b)//2),b)); t=(t>>16)+(t&0xffff); t+=t>>16; return ~t&0xffff
# IP_HDRINCL replaces a zero source, so go through the TUN with AF_PACKET
p=socket.socket(socket.AF_PACKET,socket.SOCK_DGRAM,0x0008); 
for i in range(n):
    sp=10000+i
    ps=socket.inet_aton(src)+socket.inet_aton(dst)+struct.pack('!BBH',0,6,20)
    t=struct.pack('!HHIIBBHHH',sp,port,1,0,0x50,2,1000,0,0); t=t[:16]+struct.pack('!H',ck(ps+t))+t[18:]
    h=struct.pack('!BBHHHBBH4s4s',0x45,0,40,i,0,64,6,0,socket.inet_aton(src),socket.inet_aton(dst)); h=h[:10]+struct.pack('!H',ck(h))+h[12:]
    p.sendto(h+t,('inet0',0x0800))
    if i%100==0: time.sleep(.005)
time.sleep(.3)
EOF
# keep.py SOURCE HOST PORT SECONDS: one socket that keeps trying; prints the last state
cat > "$WORK/keep.py" <<'EOF'
import socket,sys,time
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.bind((sys.argv[1],0)); s.settimeout(.1); r='-'; end=time.time()+float(sys.argv[4])
while time.time()<end:
    try: s.sendto(b'x',(sys.argv[2],int(sys.argv[3]))); r=s.recv(99).decode().split(':')[0]
    except OSError: r='-'
    time.sleep(.05)
print(r)
EOF
# tick.py serve|get ...: a TCP server that alone sends, 30 lines in 3 s
cat > "$WORK/tick.py" <<'EOF'
import os,socket,sys,time
if sys.argv[1]=='serve':
    s=socket.socket(); s.setsockopt(1,2,1); s.bind((sys.argv[2],int(sys.argv[3]))); s.listen(9)
    while 1:
        c,_=s.accept()
        if os.fork()==0:
            for i in range(30): c.sendall(b'%d\n'%i); time.sleep(.1)
            os._exit(0)
        c.close()
s=socket.create_connection((sys.argv[3],int(sys.argv[4])),2,(sys.argv[2],int(sys.argv[5]))); s.settimeout(2); b=b''
try:
    while d:=s.recv(99): b+=d
except OSError: pass
print(len(b.split()))
EOF
net() { nsx=$1; shift; ip netns exec "$nsx" python3 -I "$@"; }
local_() { inp python3 -I "$WORK/net.py" probe udp "$1" 5353; }
banset() { inp nft list set ip game_share_managed ban | tr -d '\n\t'; }
ip -n "$P" link set lo up; ip -n "$W" addr add 9.9.9.50/24 dev inet0
spawn "$P" serve udp 5353 loc; spawn "$L" push 3000 "$LANIP"; spawn "$W" push 3000 9.9.9.50
net "$L" "$WORK/tick.py" serve "$LANIP" 2998 & PIDS="$PIDS $!"
net "$W" "$WORK/tick.py" serve 9.9.9.12 2998 & PIDS="$PIDS $!"

# A client that is already trying before the port exists (own conntrack user, so entries form)
inp nft -f - <<N
table ip other { chain i { type filter hook input priority 0; ct state established accept; }; }
N
net "$W" "$WORK/keep.py" 9.9.9.10 9.9.9.1 30000 6 > "$WORK/k1" & k1=$!
net "$F" "$WORK/keep.py" 100.64.0.2 $TS4 30000 6 > "$WORK/k2" & k2=$!
sleep 1
echo '{"mode":"both","allow_global_targets":true}' > "$WORK/etc/config.json"
run_ok "register" gs add udp 30000 "$LANIP" 3000 --profile lan
run_ok "allow" gs allow lan 9.9.9.10 --ttl 1h
wait $k1; wait $k2
expect "a client that was trying before gets in (internet)" "$(cat "$WORK/k1")" "p"
expect "a client that was trying before gets in (Tailscale)" "$(cat "$WORK/k2")" "p"

for src in 127.0.0.1 0.0.0.0 9.9.9.1 $TS4; do net "$W" "$WORK/forge.py" $src 22 900; done
expect "a forged flood does not ban loopback" "$(banset)" "*elements*"
case "$(banset)" in *127.0.0.1*|*0.0.0.0*) ng "loopback in the set" "$(banset)" ;; *) ok "loopback not in the set" ;; esac
expect "loopback works" "$(local_ 127.0.0.1)" "loc:*"
expect "own public address works from here" "$(local_ 9.9.9.1)" "loc:*"
expect "own Tailscale address works from here" "$(local_ $TS4)" "loc:*"
expect "friend still served" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
inp nft flush set ip game_share_managed ban

run_ok "global target" gs add udp 30001 9.9.9.50 3000 --profile glo
run_ok "allow" gs allow glo 9.9.9.10 --ttl 1h
net "$W" "$WORK/forge.py" 9.9.9.50 22 900
expect "a flood forged as the game server does not ban it" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 0)" "p"
gs allow glo 9.9.9.50 --ttl 1h >/dev/null 2>&1; gs unallow glo 9.9.9.50 >/dev/null 2>&1
expect "nor does unallowing a player at its address" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 0)" "p"
gs allow glo 9.9.9.50 --ttl 1h >/dev/null 2>&1
cutprep() { wprobe udp 9.9.9.1 30001 9.9.9.10 4000; }
expect "flow while the server itself is a player" "$(cutprep)" "p"
gs unallow glo 9.9.9.10 --no-ban >/dev/null 2>&1; sleep 0.3
expect "an unallowed friend is cut all the same" "$(wprobe udp 9.9.9.1 30001 9.9.9.10 4000)" "TIMEOUT"
run_ok "del" gs del --profile glo --yes

# Unrelated and still allowed connections survive the conntrack cleanup
run_ok "two profiles on one port" gs add tcp 30050 "$LANIP" 2998 --profile c
gs add tcp 30050 "$LANIP" 2997 --profile d --off >/dev/null 2>&1; gs add tcp 30060 "$LANIP" 2998 --profile z --off >/dev/null 2>&1
gs allow c 9.9.9.10 --ttl 1h >/dev/null 2>&1; gs allow d 9.9.9.10 --ttl 1h >/dev/null 2>&1
net "$W" "$WORK/tick.py" get 9.9.9.10 9.9.9.1 30050 0 > "$WORK/k1" & k1=$!
net "$P" "$WORK/tick.py" get 9.9.9.1 9.9.9.12 2998 30060 > "$WORK/k2" & k2=$!
sleep 0.7; gs unallow d 9.9.9.10 --no-ban >/dev/null 2>&1; wait $k1; wait $k2
expect "ending the other allow leaves the session alone" "$(cat "$WORK/k1")" "30"
expect "so does it an own connection from a closed port's number" "$(cat "$WORK/k2")" "30"

inp nft add element ip game_share_managed ban '{ 9.9.9.12 timeout 1h }'; gs sync-bans >/dev/null
echo '{"mode":"both","discord":{"ignore_ips":["9.9.9.12"]}}' > "$WORK/etc/config.json"; run_ok "ignore a banned address" gs sync-config
expect "which lifts its ban" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "pi:*"

echo "-- Tailscale changes its address, or is down"
N=100.101.102.99
readdr() { ip -n "$P" addr del "$1/10" dev tailscale0; ip -n "$P" addr add "$2/10" dev tailscale0; sed -i "s/$1/$2/g" "$WORK/bin/tailscale"; }
readdr $TS4 $N
expect "new address: not served yet" "$(probe udp $N 30000)" "TIMEOUT"
run_ok "periodic expire" gs expire
expect "new address: served after expire" "$(probe udp $N 30000)" "p"
readdr $N $TS4; run_ok "sync-bans" gs sync-bans
expect "and after sync-bans" "$(probe udp $TS4 30000)" "p"
expect "friend unaffected" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
echo down > "$WORK/ts_state"
run_ok "Tailscale down: a new friend can be allowed" gs allow lan 9.9.9.11 --ttl 1h
expect "and gets in" "$(wprobe udp 9.9.9.1 30000 9.9.9.11 0)" "p"
echo up > "$WORK/ts_state"; run_ok "kernel still matches" gs expire
expect "Tailscale friend after that" "$(probe udp $TS4 30000)" "p"
expect "kernel matches" "$(kernel_line)" "*matching revision*"
fi

if want damaged; then
fresh
echo "== damaged saved files never keep friends out"
ip -n "$L" route add default via "$PILAN"; spawn "$L" push 3000 "$LANIP"; sleep 0.3
echo '{"mode":"both"}' > "$WORK/etc/config.json"
run_ok "register" gs add udp 30000 "$LANIP" 3000 --profile lan
while IFS='|' read -r f json; do
  inp nft flush set ip game_share_managed ban; inp nft flush set ip game_share_managed blocklist
  rm -f "$WORK"/state/ban-*.json "$WORK/state/blocklist-exempt.json" "$WORK/state/bot-tokens.json"
  printf '%s' "$json" > "$WORK/state/$f.json"
  res=''; gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1 || res="$res allow"
  gs expire >/dev/null 2>&1 || res="$res expire"
  inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
  printf '%s' "$json" > "$WORK/state/$f.json"
  gs boot-guard >/dev/null 2>&1; gs expire --boot >/dev/null 2>&1 || res="$res boot"
  expect "$f $json" "$res $(wprobe udp 9.9.9.1 30000 9.9.9.10 0) $(probe udp $TS4 30000)" " p p"
done <<'N'
ban-elements|{
ban-elements|{"ban":[{"ip":"203.0.113.7","expires_at":"soon"}]}
ban-elements|{"ban":[5,null,["x"],{"elem":null},{"elem":5}],"blocklist":[{"range":null},{"prefix":5},"x"]}
ban-elements|{"blocklist":["192.168.0.0/16","9.9.9.200"]}
ban-elements|{"ban":["127.0.0.1","192.168.77.10","100.64.0.2"]}
ban-history|{"history":{"1.2.3.4":"x","bad":9}}
ban-history|{"seen":{"1.2.3.4":"x","1.2.3.5":[1]}}
ban-history|{"seen":[1],"manual":{"9.9.9.10":{"until":"x"}}}
bot-tokens|{"ban_history":{"1.2.3.4":"x"}}
blocklist-exempt|{
N
rm -f "$WORK"/state/bot-tokens.json "$WORK/state/blocklist-exempt.json"
echo '{"ban":[{"ip":"bad"},{"ip":"9.9.9.12","expires_at":null}]}' > "$WORK/state/ban-elements.json"
inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
run_ok "restore with one bad entry" gs expire --boot
expect "the good ban is restored" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "TIMEOUT"
fi

if want matrix; then
fresh
echo "== every path, with every kind of address on each set, without and with lan_ban_exempt"
DEV=192.168.77.20
ip -n "$L" addr add $DEV/24 dev eth0
ip -n "$L" route add default via "$PILAN"; ip -n "$W" route add 192.168.77.0/24 via 9.9.9.1
spawn "$L" push 3000 "$LANIP"; spawn "$L" push 3005 $DEV; spawn "$F" push 3000
spawn "$W" serve udp 3001 wan; spawn "$F" serve udp 3001 peer; spawn "$P" serve udp 30005 pi
sleep 0.4
inp nft -f - <<N
table ip foreign { chain n { type nat hook prerouting priority -100; iifname != "tailscale0" udp dport 31000 dnat to $DEV:3005; }; }
N
one() { case "$(ip netns exec "$2" python3 -I "$WORK/net.py" probe udp "$3" "$4" ${5:+"$5" 0} 2>&1)" in TIMEOUT) printf - ;; *:*|p) printf o ;; *) printf '?' ;; esac > "$WORK/mx.$1"; }
# From the internet: to the LAN server, the Tailscale server, a LAN device behind
# another tool's forward, this host. Tailscale: LAN server, LAN device, this host.
# LAN server: internet, this host. LAN device: internet, this host, Tailscale.
# This host: internet from its public and its LAN address, LAN server, LAN device.
row() {
  mp=''; n=10
  while read -r ns args; do
    eval "one $n \"\$$ns\" $args" & mp="$mp $!"; n=$((n+1))
  done <<N
W 9.9.9.1 30000 9.9.9.10
W 9.9.9.1 30001 9.9.9.10
W 9.9.9.1 31000 9.9.9.10
W 9.9.9.1 30005 9.9.9.10
F $TS4 30000
F $DEV 3005
F $TS4 30005
L 9.9.9.10 3001 $LANIP
L $PILAN 30005 $LANIP
L 9.9.9.10 3001 $DEV
L $PILAN 30005 $DEV
L 100.64.0.2 3001 $DEV
P 9.9.9.10 3001 9.9.9.1
P 9.9.9.10 3001 $PILAN
P $LANIP 3000
P $DEV 3005
N
  for pid in $mp; do wait "$pid" || true; done
  cat "$WORK"/mx.*
}
ip -n "$F" route add 192.168.77.0/24 dev ts-peer via "$TS4" 2>/dev/null || true
echo '{"mode":"both"}' > "$WORK/etc/config.json"
run_ok "add LAN target" gs add udp 30000 "$LANIP" 3000 --profile lan
run_ok "add Tailscale target" gs add udp 30001 100.64.0.2 3000 --profile rel
inp nft add element ip game_share_managed blocklist '{ 203.0.113.9 }'
mset() { inp nft "$1" element ip game_share_managed "$2" "{ $3 }"; }
for o in false true; do
echo "{\"mode\":\"both\",\"lan_ban_exempt\":$o}" > "$WORK/etc/config.json"; run_ok "[$o] sync-config" gs sync-config
gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1; gs allow rel 9.9.9.10 --ttl 1h >/dev/null 2>&1
expect "[$o] nothing listed: every path works" "$(row)" "oooooooooooooooo"
for set in ban blocklist; do
for who in "$LANIP" $DEV "$PILAN" 100.64.0.2 9.9.9.10; do
case "$o $set $who" in
  "true ban 9.9.9.10")        exp=----ooo-oooooooo ;;
  "true blocklist 9.9.9.10")  exp=----ooo-oooo-ooo ;;
  "false ban 9.9.9.10")       exp=----ooo-o-oooooo ;;
  "false blocklist 9.9.9.10") exp=----ooo-o-oo--oo ;;
  "false ban $LANIP")         exp=-ooo-oo--ooooooo ;;
  "false blocklist $LANIP")   exp=-ooo-oo--ooooo-o ;;
  "false ban $DEV")           exp=oo-oo-ooo---oooo ;;
  "false blocklist $DEV")     exp=oo-oo-ooo---ooo- ;;
  *)                          exp=oooooooooooooooo ;;
esac
mset add $set "$who"; expect "[$o] $set $who" "$(row)" "$exp"; mset delete $set "$who"
done; done; done
fi

if want paths; then
fresh
echo "== both directions, other ways in, and unrelated traffic"
ip -n "$L" addr add 192.168.77.11/24 dev eth0
ip -n "$L" route add default via "$PILAN"; ip -n "$W" route add 192.168.77.0/24 via 9.9.9.1
ip -n "$F" route add "$PILAN/32" via "$TS4" dev ts-peer
spawn "$L" push 3000 "$LANIP"; spawn "$L" push 3000 192.168.77.11; spawn "$F" push 3000; spawn "$W" serve udp 3001 wan; spawn "$F" serve udp 3001 peer
spawn "$P" serve udp 30005 pi
sleep 0.4
echo '{"mode":"both"}' > "$WORK/etc/config.json"
run_ok "add LAN target" gs add udp 30000 "$LANIP" 3000 --profile lan
run_ok "add Tailscale target" gs add udp 30001 100.64.0.2 3000 --profile rel
run_ok "register a port with a local listener" gs add tcp 25565 "$LANIP" --profile shut --off
run_ok "and one over UDP" gs add udp 30005 "$LANIP" --profile shut --off

for pp in lan:30000 rel:30001; do
prof=${pp%:*}; pt=${pp#*:}
gs allow "$prof" 9.9.9.10 --ttl 1h >/dev/null 2>&1
cut "[$prof] unallow stops the return path" "$pt" gs unallow "$prof" 9.9.9.10 --no-ban
gs allow "$prof" 9.9.9.10 --ttl 1h >/dev/null 2>&1
cut "[$prof] blocklist stops the return path" "$pt" elem add blocklist
elem delete blocklist
cut "[$prof] ban stops the return path" "$pt" elem add ban
elem delete ban
gs unallow "$prof" 9.9.9.10 --no-ban >/dev/null 2>&1
done

gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1; gs allow rel 9.9.9.10 --ttl 1h >/dev/null 2>&1
cut "off cuts the flow while the allow stays (dormant)" 30000 gs off --profile lan
expect "dormant: the allow is still recorded" "$(gs allows)" "*lan 9.9.9.10*"
expect "dormant: closed, though another profile is live" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
expect "dormant: no accept for that port" "$(inp nft list chain ip game_share_managed forward | grep -c '9.9.9.10.*proto-dst 30000.*accept' || true)" "0"
run_ok "wake it up" gs on --profile lan
expect "awake: forwarded again" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
retarget() { gs off --profile lan && gs retarget lan "$1" && gs on --profile lan; }
cut "retarget cuts the flow to the old server" 30000 retarget 192.168.77.11
expect "a new flow reaches the new one" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
retarget "$LANIP" >/dev/null 2>&1
storm udp 9.9.9.1 30000 9.9.9.10
expect "banned: own requests to that address are still answered" "$(inp python3 -I "$WORK/net.py" probe udp 9.9.9.10 3001)" "wan:*"
expect "banned: but it cannot reach this host" "$(wprobe tcp 9.9.9.1 2222 9.9.9.10 0)" "TIMEOUT"
expect "banned after a flood" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1
expect "allowed again: back in at once" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
gs unallow lan 9.9.9.10 --no-ban >/dev/null 2>&1
sleep 0.2
expect "the allow ends, one retry" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1
expect "and it is back after a new allow" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
gs unallow lan 9.9.9.10 --no-ban >/dev/null 2>&1; gs unallow rel 9.9.9.10 --no-ban >/dev/null 2>&1

inp nft -f - <<N
table ip foreign {
 chain n { type nat hook prerouting priority -100; udp dport 31000 dnat to $LANIP:3000; tcp dport 31001 redirect to :25565; }
 chain m { type nat hook postrouting priority 100; ip daddr $LANIP masquerade; }
}
N
cut "ban cuts another tool's forward with no allow present" 31000 elem add ban
elem delete ban
expect "redirect to a registered port is closed" "$(wprobe tcp 9.9.9.1 31001 9.9.9.12 0)" "TIMEOUT"
gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1
expect "also while somebody is allowed" "$(wprobe tcp 9.9.9.1 31001 9.9.9.12 0)" "TIMEOUT"
inp nft delete table ip foreign

expect "closed on this host's LAN address over Tailscale" "$(probe tcp "$PILAN" 25565)" "TIMEOUT"
expect "unregistered port there still open" "$(probe tcp "$PILAN" 2222)" "pi:*"
echo "== boot: closed before Tailscale is up, then restored"
gs allow lan 9.9.9.10 --ttl 1h >/dev/null 2>&1
reboot_() { inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed; }
reboot_; echo down > "$WORK/ts_state"
expect "no table: a local service is exposed" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "pi:*"
run_ok "boot-guard without Tailscale" gs boot-guard
expect "closed to the internet" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
expect "closed over Tailscale" "$(probe tcp $TS4 25565)" "TIMEOUT"
expect "an allow is not restored yet" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "TIMEOUT"
expect "other ports are not touched" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "pi:*"
run_ok "running it again changes nothing" gs boot-guard
echo up > "$WORK/ts_state"
run_ok "boot hook" gs expire --boot
expect "the allow is back" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 0)" "p"
expect "others stay closed" "$(wprobe tcp 9.9.9.1 25565 9.9.9.12 0)" "TIMEOUT"
expect "kernel matches after boot" "$(kernel_line)" "*matching revision*"
gs unban 9.9.9.12 >/dev/null 2>&1
reboot_; gs boot-guard >/dev/null
sed "s/$TS4/100.101.102.99/g" "$WORK/bin/tailscale" > "$WORK/bin/ts2"; cp "$WORK/bin/tailscale" "$WORK/bin/ts1"; cat "$WORK/bin/ts2" > "$WORK/bin/tailscale"
run_ok "boot hook after the Tailscale address changed" gs expire --boot
expect "matches with the new address" "$(kernel_line)" "*matching revision*"
cat "$WORK/bin/ts1" > "$WORK/bin/tailscale"; gs apply >/dev/null 2>&1
gs unallow lan 9.9.9.10 --no-ban >/dev/null 2>&1

inp nft -f - <<N
table ip foreign { chain r { type filter hook prerouting priority -300; udp dport 30005 notrack; }; }
N
expect "untracked packets are closed too" "$(wprobe udp 9.9.9.1 30005 9.9.9.12 0)" "TIMEOUT"
inp nft delete table ip foreign

expect "own request over Tailscale from a registered port number" "$(inp python3 -I "$WORK/net.py" probe udp 100.64.0.2 3001 "$TS4" 30001)" "peer:*"
expect "routed LAN request from a registered port number" "$(ip netns exec "$L" python3 -I "$WORK/net.py" probe udp 9.9.9.10 3001 "$LANIP" 30001)" "wan:*"

expect "kernel matches" "$(kernel_line)" "*matching revision*"

if [ $HAVE6 = 1 ]; then
ip -n "$P" addr add fd01::1/64 dev wan0 nodad; ip -n "$W" addr add fd01::2/64 dev inet0 nodad
ip -n "$P" addr add fd02::1/64 dev lan0 nodad; ip -n "$L" addr add fd02::10/64 dev eth0 nodad
ip -n "$L" route add default via fd02::1; inp sh -c 'echo 1 > /proc/sys/net/ipv6/conf/all/forwarding'
spawn "$L" serve tcp 3002 lan v6; sleep 0.3
inp nft -f - <<N
table ip6 foreign { chain n { type nat hook prerouting priority -100; tcp dport { 25565, 31002 } dnat to [fd02::10]:3002; }; }
N
expect "IPv6: another tool's forward works on an unregistered port" "$(wprobe tcp fd01::1 31002)" "lan:*"
expect "IPv6: but not on a registered one" "$(wprobe tcp fd01::1 25565)" "TIMEOUT"
inp nft delete table ip6 foreign
ip -n "$W" route add fd02::/64 via fd01::1
expect "IPv6: a LAN address is reachable directly" "$(wprobe tcp fd02::10 3002)" "lan:*"
echo '{"mode":"public"}' > "$WORK/etc/config.json"
run_ok "register that port" gs add tcp 3002 "$LANIP" --profile six --off
expect "IPv6: then it is closed from the internet (mode=public)" "$(wprobe tcp fd02::10 3002)" "TIMEOUT"
ip -n "$P" addr add 2001:db8:1::1/64 dev wan0 nodad; ip -n "$W" addr add 2001:db8:1::2/64 dev inet0 nodad
ip -n "$P" addr add 2001:db8:2::1/64 dev lan0 nodad; ip -n "$L" addr add 2001:db8:2::10/64 dev eth0 nodad
ip -n "$W" route add 2001:db8:2::/64 via 2001:db8:1::1
spawn "$L" serve tcp 3005 lan v6; spawn "$W" serve tcp 3006 wan v6; sleep 0.3
gs del --profile rel --yes >/dev/null 2>&1; echo '{"mode":"tailscale"}' > "$WORK/etc/config.json"
run_ok "mode=tailscale" gs sync-config
expect "IPv6: unregistered ports are not touched" "$(wprobe tcp 2001:db8:1::1 2222)" "pi:*"
expect "IPv6: the scan itself works" "$(ip netns exec "$W" python3 -I "$WORK/net.py" scan6 2001:db8:1::1)" "answered=[1-9]*"
expect "IPv6: nor forwarded ones" "$(wprobe tcp 2001:db8:2::10 3005)" "lan:*"
for m in both public; do
echo "{\"mode\":\"$m\"}" > "$WORK/etc/config.json"
run_ok "mode=$m" gs sync-config
expect "IPv6: [$m] every port of this host is closed to the internet" "$(wprobe tcp 2001:db8:1::1 2222)" "TIMEOUT"
expect "IPv6: [$m] a scan of all 65535 ports gets no answer" "$(ip netns exec "$W" python3 -I "$WORK/net.py" scan6 2001:db8:1::1)" "answered=0"
expect "IPv6: [$m] and nothing is forwarded from there" "$(wprobe tcp 2001:db8:2::10 3005)" "TIMEOUT"
expect "IPv6: [$m] own outgoing connections work" "$(inp python3 -I "$WORK/net.py" probe tcp 2001:db8:1::2 3006)" "wan:*"
expect "IPv6: [$m] Tailscale still reaches unregistered ports" "$(probe tcp $TS6 2222)" "pi:*"
expect "IPv6: [$m] so does a private LAN address" "$(ip netns exec "$L" python3 -I "$WORK/net.py" probe tcp fd02::1 2222)" "pi:*"
done
expect "IPv4: unregistered ports stay as they were" "$(wprobe tcp 9.9.9.1 2222 9.9.9.12 0)" "pi:*"
expect "kernel matches with the IPv6 rules" "$(kernel_line)" "*matching revision*"
fi
fi

if want compat; then
fresh
echo "== compatibility mode (old kernel/nft)"
expect "nft-check on this host" "$(gs nft-check)" "nftables: full"
: > "$WORK/old_nft"
expect "nft-check on an old host" "$(gs nft-check)" "nftables: compat*"
run_ok "add with fallback" gs add udp 30000 "$LANIP" 2999 --profile pub
run_ok "add another" gs add tcp 30002 "$LANIP" 25565 --profile other
run_ok "allow" gs allow pub 9.9.9.10 --ttl 1h
run_ok "allow someone else elsewhere" gs allow other 9.9.9.12 --ttl 1h
expect "forwards" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "lan:*"
expect "list: kernel matches" "$(kernel_line)" "*matching revision*"
expect "doctor mentions the mode" "$(gs doctor 2>&1 || true)" "*compatibility mode*"
storm tcp 9.9.9.1 30002 9.9.9.10
expect "a flooding source is dropped at once" "$(wprobe udp 9.9.9.1 30000 9.9.9.10 4000)" "TIMEOUT"
run_ok "expire tick" gs expire
expect "which removes the allow" "$(gs allows | grep -c 9.9.9.10 || true)" "0"
rm "$WORK/old_nft"
run_ok "apply after an upgrade" gs apply
expect "returns to the full rules" "$(inp nft list table ip game_share_managed)" "*delete @allowed*"

echo "== install.sh"
SRC=$(dirname "$GS"); R="$WORK/root"
setup() { inp env PATH="$WORK/bin:$PATH" DESTDIR="$R" sh "$SRC/install.sh" "$@"; }
run_ok "dry run" setup --init systemd --bot --dry-run
expect "changes nothing" "$(ls "$R" 2>&1 || true)" "*No such file*"
run_ok "systemd with bot" setup --init systemd --bot
expect "files placed" "$(cd "$R" && find . -type f | sort | tr '\n' ' ')" "*bot.env*config.json*game-presets.json*game-share-bot.service*game-share-expire.service*game-share-guard.service*sbin/game-share *"
expect "config is not world-readable" "$(stat -c %a "$R/etc/game-share/config.json" "$R/etc/game-share/bot.env" | tr '\n' ' ')" "640 600 "
echo '{"mode":"public"}' > "$R/etc/game-share/config.json"; echo keep > "$R/etc/game-share/bot.env"
mkdir -p "$R/opt/game-share-bot/bin"; cp "$WORK/bin/systemctl" "$R/opt/game-share-bot/bin/python"
run_ok "update" setup --init systemd --bot
expect "update keeps config and secrets" "$(cat "$R/etc/game-share/config.json" "$R/etc/game-share/bot.env" | tr '\n' ' ')" '{"mode":"public"} keep '
expect "same version is not kept as previous" "$(ls "$R/etc/game-share" | grep -c previous || true)" "0"
echo '# OLD' >> "$R/usr/local/sbin/game-share"
run_ok "update from an older version" setup --init systemd --bot
run_ok "run again" setup --init systemd --bot
expect "previous version survives a second run" "$(tail -1 "$R/etc/game-share/game-share.previous")" "# OLD"
expect "venv python used" "$(grep ^ExecStart "$R/etc/systemd/system/game-share-bot.service")" "ExecStart=/opt/game-share-bot/bin/python /usr/local/sbin/game-share bot"
mkdir -p "$R/var/lib/game-share"; echo '{"next_id":1,"rules":[],"reserved":[["tcp",22]]}' > "$R/var/lib/game-share/rules.json"
run_fail "refuses while SSH is registered" "SSH port is registered" setup --init systemd
printf '#!/bin/sh\necho "port 22"\necho "port 2222"\n' > "$WORK/bin/sshd"; chmod 755 "$WORK/bin/sshd"
echo '{"next_id":1,"rules":[],"reserved":[["tcp",2222]]}' > "$R/var/lib/game-share/rules.json"
run_fail "refuses for a custom SSH port, seen through sshd" "SSH port is registered" setup --init systemd
echo '{"next_id":1,"rules":[],"reserved":[["tcp",2223]]}' > "$R/var/lib/game-share/rules.json"
run_ok "other ports do not stop it" setup --init systemd
rm -r "$R"
run_ok "OpenRC" setup --init openrc
expect "OpenRC files placed" "$(cd "$R" && find . -type f | sort | tr '\n' ' ')" "*init.d/game-share-expire*init.d/game-share-guard*"
fi

if want ipv6 || want convert; then
if [ $HAVE6 = 0 ]; then echo "== IPv6 forwarding: skipped, this kernel has no IPv6"; else
A=2600:a::10; A2=2600:a::77; B=2600:b::10; C=2600:c::10; PUB6=2600:9::1; OTHER6=2600:9::5; LAN6=fd02::10
ip -n "$P" addr add $PUB6/64 dev wan0 nodad; ip -n "$P" addr add $OTHER6/64 dev wan0 nodad
ip -n "$W" addr add 2600:9::2/64 dev inet0 nodad; ip -n "$P" route add 2600::/16 via 2600:9::2
for a in $A $A2 $B $C; do ip -n "$W" addr add $a/128 dev inet0 nodad; done
ip -n "$P" addr add fd02::1/64 dev lan0 nodad; ip -n "$L" addr add $LAN6/64 dev eth0 nodad
ip -n "$P" addr add 2600:77::1/64 dev lan0 nodad; ip -n "$L" addr add 2600:77::10/64 dev eth0 nodad
ip -n "$W" route add 2600:77::/64 via $PUB6; ip -n "$L" route add default via fd02::1
ip -n "$F" route add fd02::/64 via $TS6 2>/dev/null || true
ip netns exec "$P" sh -c 'echo 1 > /proc/sys/net/ipv6/conf/all/forwarding'
spawn6() { ns=$1; shift; ip netns exec "$ns" python3 -I "$WORK/net.py" "$@" & PIDS="$PIDS $!"; }
# The IPv6 server answers "six:", the IPv4 one "four:"
spawn6 "$L" serve tcp 3101 six v6; spawn6 "$L" serve udp 3102 six v6; spawn6 "$L" push 3103 $LAN6
spawn6 "$L" serve tcp 3201 gameb; spawn6 "$L" serve udp 3202 four; spawn6 "$L" push 3203 "$LANIP"
sleep 0.5
set6() { inp nft list set ip6 game_share_managed "$1" | tr -d '\n\t'; }
delay() { [ "$1" = ipv6 ] || sleep "${GSIT_SLOW:-1}"; }  # the relay looks for changes four times a second
for part in ipv6 convert; do
want $part || continue
fresh
echo '{"mode":"both"}' > "$WORK/etc/config.json"
if [ $part = ipv6 ]; then
  echo "== IPv6 to the server's IPv6 address (ipv6: on)"
  seen=six:fd02::1; T=310; opt="--ipv6 on --target6 $LAN6"
else
  echo "== IPv6 converted to IPv4 on this host (ipv6: to-v4)"
  seen=*:$PILAN; T=320; opt="--ipv6 to-v4"
fi
# shellcheck disable=SC2086
add6() { gs add "$1" "$2" "$LANIP" "$T$3" --profile "$4" $opt; }
run_fail "an IPv6 allow needs a profile that serves IPv6" "Unknown profile" gs allow six $A
gs add tcp 30100 "$LANIP" ${T}1 --profile six >/dev/null 2>&1
run_fail "off by default: an IPv6 allow is refused" "does not serve IPv6" gs allow six $A
expect "off by default: closed" "$(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT"
if [ $part = ipv6 ]; then
  run_fail "on needs an address" "Specify --target6" gs ipv6 six on
  run_ok "switch it on" gs ipv6 six on --target6 $LAN6
else run_ok "switch it on" gs ipv6 six to-v4; fi
run_ok "a second port, UDP" add6 udp 30101 2 six
run_ok "a third one, whose server keeps sending" add6 udp 30102 3 six
expect "list shows it" "$(gs list)" "*#1 IPv6: *"
expect "kernel matches" "$(kernel_line)" "*matching revision*"
delay $part
expect "ON without allow: closed" "$(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT"
run_ok "allow an address" gs allow six $A --ttl 1h
expect "it counts by its /64" "$(gs allows)" "six 2600:a::/64 until*"
expect "kernel matches with an IPv6 allow" "$(kernel_line)" "*matching revision*"
expect "TCP reaches the server" "$(wprobe tcp $PUB6 30100 $A 0)" "$seen"
expect "UDP too" "$(wprobe udp $PUB6 30101 $A 0)" "$seen"
expect "from a new address of the same household" "$(wprobe udp $PUB6 30101 $A2 0)" "$seen"
expect "at the other address of this host" "$(wprobe udp $OTHER6 30101 $A 0)" "$seen"
expect "equal source and game port" "$(wprobe udp $PUB6 30101 $A 30101)" "$seen"
expect "bulk TCP" "$(ip netns exec "$W" timeout 30 python3 -I "$WORK/net.py" bulk $PUB6 30100 $A 2>&1)" "bulk=$([ $part = ipv6 ] && echo 0 || echo 200000)"
expect "others: closed" "$(wprobe tcp $PUB6 30100 $B 0)" "TIMEOUT"
expect "an unregistered port: closed to the allowed one as well" "$(wprobe tcp $PUB6 2222 $A 0)" "TIMEOUT"
expect "IPv4 still needs its own allow" "$(wprobe tcp 9.9.9.1 30100 9.9.9.10 0)" "TIMEOUT"
expect "a LAN address behind this host is not redirected" "$(wprobe udp 2600:77::10 30101 $A 0)" "TIMEOUT"
expect "Tailscale: reaches the server over IPv6" "$(probe tcp $TS6 30100)" "$seen"
expect "Tailscale: not at the LAN address of this host" "$(probe tcp fd02::1 30100)" "TIMEOUT"
expect "Tailscale: IPv4 as before" "$(probe udp $TS4 30101)" "*:$PILAN"
expect "bot counters see it" "$(gs allow six 9.9.9.10 --ttl 1h >/dev/null; echo '{"op":"counters"}' | gs bot-helper)" '*"2600:a::/64", "udp", 30101*'
expect "both kinds side by side" "$(wprobe udp 9.9.9.1 30101 9.9.9.10 0) $(wprobe udp $PUB6 30101 $A 0)" "*:$PILAN $seen"
expect "per-packet rate limit" "$(ip netns exec "$W" python3 -I "$WORK/net.py" flood $PUB6 30101 $A)" "LIMITED"
echo "-- ending it"
hold6() { rm -f "$WORK/flag"; ip netns exec "$W" python3 -I "$WORK/net.py" hold $PUB6 30100 "$WORK/flag" "$WORK/hold.txt" $A & HOLD=$!; sleep 1; "$@" >/dev/null 2>&1; touch "$WORK/flag"; wait $HOLD || true; }
cut6() {
  name=$1; shift; rm -f "$WORK/fl" "$WORK/fl.ready" "$WORK/fl.out"
  ip netns exec "$W" python3 -I "$WORK/net.py" follow $PUB6 30102 $A "$WORK/fl" "$WORK/fl.out" & fpid=$!
  n=0; while [ ! -e "$WORK/fl.ready" ] && [ $n -lt 60 ]; do n=$((n+1)); sleep 0.1; done
  "$@" >"$WORK/cmd.txt" 2>&1 || ng "$name: command" "$(tail -1 "$WORK/cmd.txt")"
  touch "$WORK/fl"; wait $fpid || true; expect "$name" "$(cat "$WORK/fl.out")" "CUT"
}
hold6 gs unallow six $A --no-ban
expect "unallow cuts a running TCP connection" "$(cat "$WORK/hold.txt")" "*:*|TIMEOUT"
expect "the IPv4 allow stays" "$(gs allows)" "six 9.9.9.10*"
gs allow six $A --ttl 1h >/dev/null; cut6 "unallow stops what the server sends" gs unallow six $A --no-ban
gs allow six $A --ttl 1h >/dev/null; cut6 "off stops it" gs off --profile six
expect "dormant: closed" "$(wprobe udp $PUB6 30101 $A 0)" "TIMEOUT"
gs on --profile six >/dev/null; delay $part
expect "on again: back" "$(wprobe udp $PUB6 30101 $A 0)" "$seen"
cut6 "turning IPv6 off stops it" gs ipv6 six off
expect "and ends the IPv6 allow, not the IPv4 one" "$(gs allows | tr '\n' ' ')" "six 9.9.9.10*s left) "
expect "IPv4 goes on" "$(wprobe udp 9.9.9.1 30101 9.9.9.10 0)" "*:$PILAN"
# shellcheck disable=SC2086
run_ok "and on" gs ipv6 six ${opt#--ipv6 }; gs allow six $A --ttl 1h >/dev/null; delay $part
expect "back again" "$(wprobe udp $PUB6 30101 $A 0)" "$seen"
echo "-- BAN and lists"
storm udp $PUB6 30101 $B
expect "a flood without an allow is dropped, not banned" "$(set6 ban)" "*[!:]"
case "$(set6 ban)" in *2600:b*) ng "not banned" "$(set6 ban)" ;; *) ok "indeed not in the set" ;; esac
storm udp $PUB6 30101 $A
expect "a flood with one is banned" "$(set6 ban)" "*2600:a::*"
expect "and loses the allow at once" "$(set6 allowed | grep -c 2600:a || true)" "0"
expect "it is out" "$(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT"
run_ok "sync-bans" gs sync-bans
expect "the saved allow is gone too" "$(gs allows | grep -c 2600:a || true)" "0"
run_ok "redraw" gs apply
expect "the ban survives" "$(set6 ban)" "*2600:a::*"
inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
run_ok "reboot: guard" gs boot-guard
expect "guard: closed" "$(wprobe tcp $PUB6 30100 $B 0)" "TIMEOUT"
run_ok "reboot: hook" gs expire --boot; delay $part
expect "the ban survives that as well" "$(set6 ban)" "*2600:a::*"
run_ok "allowing it again lifts the ban" gs allow six $A --ttl 1h
expect "in" "$(wprobe tcp $PUB6 30100 $A 0)" "$seen"
run_ok "unallow with a ban" gs unallow six $A
expect "banned" "$(set6 ban)" "*2600:a::*"
run_ok "unban by any address of the /64" gs unban $A2
expect "lifted" "$(set6 ban | grep -c 2600:a || true)" "0"
gs allow six $A --ttl 1h >/dev/null 2>&1
run_ok "block a network" gs block 2600:a::/32
expect "out in spite of the allow" "$(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT"
expect "redraw keeps it" "$(gs apply >/dev/null 2>&1; set6 blocklist)" "*2600:a::/32*"
run_ok "exempt one household" gs blocklist-exempt $A
expect "in" "$(wprobe tcp $PUB6 30100 $A 0)" "$seen"
gs block 2600:a::/32 --remove >/dev/null; gs blocklist-exempt $A --remove >/dev/null
echo "-- while the rules are redrawn"
python3 -I -c 'print("add element ip game_share_managed blocklist {",",".join("5.%d.%d.%d"%(i>>15,i>>7&255,i*2&255) for i in range(40000)),"}")' | inp nft -f -
gs block 2600:a::/32 >/dev/null; gs block 9.9.9.10 >/dev/null
for x in "$PUB6 $A" "9.9.9.1 9.9.9.10"; do
  rm -f "$WORK/drawn"; ip netns exec "$W" python3 -I "$WORK/net.py" during "${x% *}" 30101 "${x#* }" "$WORK/drawn" >"$WORK/during.txt" & dpid=$!
  gs apply >/dev/null 2>&1; gs apply >/dev/null 2>&1; sleep 0.3; touch "$WORK/drawn"; wait $dpid || true
  expect "a blocked source with an allow stays out in between: ${x#* }" "$(cat "$WORK/during.txt")" "answers: few sent: enough"
done
expect "the long list is still there" "$(inp nft list set ip game_share_managed blocklist | grep -o '\b5\.0\.[0-9]*\.[0-9]*' | wc -l)" "327*"
gs block 2600:a::/32 --remove >/dev/null; gs block 9.9.9.10 --remove >/dev/null; inp nft flush set ip game_share_managed blocklist
if [ $part = ipv6 ]; then
  cut6 "another target: the old server is cut off" gs ipv6 six on --target6 fd02::11
  run_ok "back to the first" gs ipv6 six on --target6 $LAN6
fi
cut6 "blocking stops what the server sends" gs block 2600:a::/32
run_ok "remove the network" gs block 2600:a::/32 --remove
echo '{"history":{"2600:a::/64":2}}' > "$WORK/state/ban-history.json"; gs unallow six $A >/dev/null 2>&1
expect "the third ban is for good" "$(gs block)" "2600:a::/64  3 bans*"
run_ok "remove it" gs block 2600:a::/64 --remove
gs allow six $A --ttl 1h >/dev/null 2>&1
expect "in" "$(wprobe tcp $PUB6 30100 $A 0)" "$seen"
echo '{"mode":"both","discord":{"ignore_ips":["2600:a::1"]}}' > "$WORK/etc/config.json"; run_ok "ignore_ips with an IPv6 address" gs sync-config
storm udp $PUB6 30101 $A
expect "is never banned" "$(set6 ban | grep -c 2600:a || true)" "0"
echo "-- next to the host firewall, and by mode"
run_ok "host firewall example loads" inp nft -f "$WORK/fw6.nft"
expect "allowed game traffic passes" "$(wprobe tcp $PUB6 30100 $A 0) $(wprobe udp $PUB6 30101 $A 0)" "$seen $seen"
expect "Tailscale passes" "$(probe udp $TS6 30101)" "$seen"
inp nft delete table inet host_firewall
echo '{"mode":"public"}' > "$WORK/etc/config.json"; run_ok "mode=public" gs sync-config
expect "Tailscale: closed" "$(probe tcp $TS6 30100)" "TIMEOUT"
expect "public: open" "$(wprobe tcp $PUB6 30100 $A 0)" "$seen"
echo '{"mode":"tailscale"}' > "$WORK/etc/config.json"; run_ok "mode=tailscale" gs sync-config
expect "public: closed" "$(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT"
expect "Tailscale: open" "$(probe tcp $TS6 30100)" "$seen"
expect "kernel matches" "$(kernel_line)" "*matching revision*"
echo '{"mode":"both"}' > "$WORK/etc/config.json"; run_ok "mode=both" gs sync-config
inp python3 -I "$WORK/relset.py" "$WORK/state/rules.json"; run_ok "the IPv6 allow runs out" gs expire
expect "closed" "$(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT"
if [ $part = ipv6 ]; then
  echo "-- targets"
  spawn6 "$F" serve tcp 3104 peer v6; sleep 0.3
  run_ok "a Tailscale target" gs add tcp 30110 100.64.0.2 3104 --profile rel --ipv6 on --target6 fd7a:115c:a1e0::2
  gs allow rel $A --ttl 1h >/dev/null
  expect "crosses the tailnet" "$(wprobe tcp $PUB6 30110 $A 0)" "peer:$TS6"
  expect "not from Tailscale back into it" "$(probe tcp $TS6 30110)" "TIMEOUT"
  gs del --profile rel --yes >/dev/null
  run_ok "a global target on the LAN" gs add tcp 30111 "$LANIP" 3101 --profile glo --ipv6 on --target6 2600:77::10
  gs allow glo $A --ttl 1h >/dev/null
  expect "works" "$(wprobe tcp $PUB6 30111 $A 0)" "six:2600:77::1"
  gs allow glo 2600:77::99 >/dev/null 2>&1; gs unallow glo 2600:77::99 >/dev/null 2>&1
  expect "its network is never banned" "$(set6 ban | grep -c 2600:77 || true)" "0"
  run_fail "a target behind a gateway is refused" "directly reachable" gs add tcp 30112 "$LANIP" 3101 --profile far --ipv6 on --target6 2600:b::10
  run_fail "this host as target is refused" "this host itself" gs add tcp 30112 "$LANIP" 3101 --profile far --ipv6 on --target6 $PUB6
  inp sh -c 'echo 0 > /proc/sys/net/ipv6/conf/all/forwarding'
  run_fail "doctor reports missing forwarding" "IPv6 forwarding is disabled" gs doctor
  run_fail "turning a profile on is refused" "Nothing was changed" gs ipv6 six on --target6 fd02::11
  run_ok "but an IPv4 player can still be allowed" gs allow six 9.9.9.11 --ttl 1h
  expect "and gets in" "$(wprobe udp 9.9.9.1 30101 9.9.9.11 0)" "*:$PILAN"
else
  echo "-- the relay"
  gs allow six $A --ttl 1h >/dev/null
  rp=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["rules"][1]["relay_port"])' "$WORK/state/rules.json")
  rp1=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["rules"][0]["relay_port"])' "$WORK/state/rules.json")
  expect "its own port is closed, allow or not" "$(wprobe udp $PUB6 "$rp" $A 0) $(probe udp $TS6 "$rp")" "TIMEOUT TIMEOUT"
  expect "it runs without privileges" "$(ps -o uid= -p "$(cat "$WORK/relay.pid")" | tr -d ' ')" "65534"
  expect "needs no IPv6 forwarding" "$(inp sh -c 'echo 0 > /proc/sys/net/ipv6/conf/all/forwarding'; wprobe tcp $PUB6 30100 $A 0)" "$seen"
  # A neighbour in the same network can set a route to it, and may even know the address.
  rip=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["relay_ip"])' "$WORK/state/rules.json")
  ip -n "$W" route add "$rip" via $PUB6; ip -n "$W" addr add fd99::9/128 dev inet0 nodad; ip -n "$P" route add fd99::/64 via 2600:9::2
  direct() { echo "$(wprobe tcp "$rip" "$rp1" "$1" 0) $(wprobe udp "$rip" "$rp" "$1" 0)"; }
  ip netns exec "$W" python3 -I -c 'import socket; s=socket.socket(socket.AF_INET6,socket.SOCK_DGRAM); s.bind(("2600:9::2",5999)); s.settimeout(2)
try: print(s.recvfrom(9)[0].decode())
except OSError: print("NOTHING")' >"$WORK/leak.txt" & lpid=$!
  sleep 0.5; inp python3 -I -c 'import socket,sys; s=socket.socket(socket.AF_INET6,socket.SOCK_DGRAM); s.bind((sys.argv[1],0))
try: s.sendto(b"LEAK",("2600:9::2",5999))
except OSError: pass  # dropped' "$rip"; wait $lpid || true
  expect "nothing on this host sends from its address" "$(cat "$WORK/leak.txt")" "NOTHING"
  expect "a neighbour cannot reach it directly" "$(direct $B) $(direct fd99::9)" "TIMEOUT TIMEOUT TIMEOUT TIMEOUT"
  for how in "delete table ip6 game_share_managed" "delete table ip game_share_managed" "flush ruleset"; do
    for by in expire sync-bans; do
      # shellcheck disable=SC2086
      inp nft $how; run_ok "$how: $by" gs $by
      expect "restores the rules" "$(kernel_line)" "*matching revision*"
    done
    expect "and closes it again" "$(wprobe udp "$rip" "$rp" $B 0) $(wprobe tcp $PUB6 2222 $B 0) $(wprobe tcp $PUB6 30100 $A 0)" "TIMEOUT TIMEOUT $seen"
  done
  inp nft flush ruleset; run_ok "only the guard, the relay still runs" gs boot-guard
  expect "closed to neighbours as well" "$(direct $B) $(direct fd99::9)" "TIMEOUT TIMEOUT TIMEOUT TIMEOUT"
  run_ok "back to the full rules" gs expire --boot
  inp nft delete table ip game_share_managed; inp nft delete table ip6 game_share_managed
  expect "the rules vanish: it is out of reach" "$(wprobe tcp $PUB6 "$rp1" $A 0) $(wprobe udp $PUB6 "$rp" $A 0) $(probe udp $TS6 "$rp") $(wprobe tcp $PUB6 30100 $A 0)" "REFUSED [RT]* [RT]* REFUSED"
  inp ip -6 addr flush dev lo scope global
  run_ok "the periodic check restores rules and address" gs expire; expect "back" "$(wprobe tcp $PUB6 30100 $A 0)" "$seen"
  kill "$(cat "$WORK/relay.pid")"; sleep 0.5
  expect "it died: closed" "$(wprobe udp $PUB6 30101 $A 0)" "[RT]*"  # refused, or silence
  : > "$WORK/no_relay"
  run_fail "doctor reports it" "relay is not running" gs doctor
  rm "$WORK/no_relay"; run_ok "the periodic check starts it again" gs expire; delay $part
  expect "back" "$(wprobe udp $PUB6 30101 $A 0)" "$seen"
  run_ok "suspend" gs suspend
  expect "nothing to convert: it does not run" "$(ls "$WORK/run" 2>&1; kill -0 "$(cat "$WORK/relay.pid" 2>/dev/null)" 2>&1 | wc -l)" "1"
  expect "its address is gone too" "$(inp ip -6 addr show dev lo | grep -c "$rip" || true)" "0"
  expect "no complaints" "$(cat "$WORK/relay.log")" ""
fi
done
fi; fi

if want random; then
fresh
echo "== random operations compared with a model (GSIT_SEED, GSIT_STEPS)"
RS="$HERE/random_states.py"; export GSIT_6=$HAVE6
ip -n "$L" addr add 192.168.77.20/24 dev eth0 2>/dev/null || true
ip -n "$W" addr add 9.9.9.13/24 dev inet0
ip -n "$F" route replace "$PILAN/32" via "$TS4" dev ts-peer
for x in "$P pi" "$L lan" "$F peer"; do ip netns exec "${x% *}" python3 -I "$RS" serve "${x#* }" & PIDS="$PIDS $!"; done
if [ $HAVE6 = 1 ]; then
ip -n "$P" addr add 2600:9::1/64 dev wan0 nodad; ip -n "$W" addr add 2600:9::2/64 dev inet0 nodad; ip -n "$P" route add 2600::/16 via 2600:9::2
for a in 2600:a::10 2600:b::10 2600:b::11; do ip -n "$W" addr add $a/128 dev inet0 nodad; done
ip -n "$P" addr add fd02::1/64 dev lan0 nodad; ip -n "$L" addr add fd02::10/64 dev eth0 nodad
inp sh -c 'echo 1 > /proc/sys/net/ipv6/conf/all/forwarding'
fi
sleep 0.4
if python3 -I "$RS" run "$P" "$L" "$F" "$W" ip netns exec "$P" "${PYTHON:-python3}" -I "$WORK/gs.py" "$GS" "$WORK"; then
  ok "every answer matches the model"; else ng "every answer matches the model" "see above"; fi
fi

echo
echo "passed: $PASS  failed: $FAIL"
[ "$FAIL" -eq 0 ]
