#!/usr/bin/env python3
"""Random operations against real nftables, compared with an independent model.

Run by integration_netns.sh (GSIT_ONLY=random). The model below is written from
the documented behaviour only: it never looks at the generated rules. After
every operation, real packets from every kind of source must get exactly the
answer the model predicts. GSIT_SEED / GSIT_STEPS repeat or lengthen a run.
"""
import json, os, random, select, socket, struct, subprocess, sys, time

TS, PUB, LAN = '100.101.102.103', '9.9.9.1', '192.168.77.1'
FRIENDS = ['9.9.9.10', '9.9.9.11', '9.9.9.12']
IGNORED, LANCLIENT, PEER = '9.9.9.13', '192.168.77.20', '100.64.0.2'
# profile: (proto, public port, target, target port, tag of the answering server)
PROFILES = {'a': ('udp', 30000, '192.168.77.10', 3100, 'A'),
            'b': ('tcp', 30002, '192.168.77.10', 3101, 'B'),
            'c': ('both', 30003, PEER, 3103, 'C'),        # relay over Tailscale
            'd': ('udp', 30000, '192.168.77.10', 3104, 'D')}  # shares its port with a
UNREG, FOREIGN = ('udp', 30009), ('udp', 31009)
# IPv6: the same friends at other addresses, two of them in one household.
SIX = os.environ.get('GSIT_6') == '1'
TS6, PUB6, PEER6 = 'fd7a:115c:a1e0::1', '2600:9::1', 'fd7a:115c:a1e0::2'
FRIENDS6 = ['2600:a::10', '2600:b::10', '2600:b::11']
TARGET6 = {'a': 'fd02::10', 'b': 'fd02::10', 'c': PEER6, 'd': 'fd02::10'}
SLOW = float(os.environ.get('GSIT_SLOW') or 1)
def house(ip): return ':'.join(ip.split(':')[:2]) + '::/64' if ':' in ip else ip  # what an allow or a ban covers
def fam(ip): return socket.AF_INET6 if ':' in ip else socket.AF_INET
SERVERS = {'pi': [('udp', 30000, 'pi'), ('tcp', 30002, 'pi'), ('udp', 30003, 'pi'), ('tcp', 30003, 'pi'), ('udp', 30009, 'pi')],
           'lan': [('udp', 3100, 'A'), ('tcp', 3101, 'B'), ('udp', 3104, 'D'), ('udp', 3109, 'foreign')],
           'peer': [('udp', 3103, 'C'), ('tcp', 3103, 'C')]}


def serve(which):
    socks = {}
    # One socket per address: a UDP reply must come from the address asked.
    addrs = (TS, PUB, LAN, *((TS6, PUB6) if SIX else ())) if which == 'pi' else ('0.0.0.0', *(('::',) if SIX else ()))
    for proto, port, tag, addr in [(*x, a) for x in SERVERS[which] for a in addrs]:
        s = socket.socket(fam(addr), socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM)
        if ':' in addr: s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((addr, port))
        if proto == 'tcp': s.listen(64)
        socks[s] = (proto, tag.encode())
    while True:
        for s in select.select(list(socks), [], [])[0]:
            proto, tag = socks[s]
            try:
                if proto == 'udp': s.sendto(tag, s.recvfrom(64)[1])
                else: c = s.accept()[0]; c.sendall(tag); c.close()
            except OSError: pass


def client():
    """stdin: [[src, sport, proto, dst, dport], ...] per line; stdout: answers."""
    for line in sys.stdin:
        jobs, out, socks = json.loads(line), {}, {}
        if isinstance(jobs, dict):  # flood: many new connections at once
            for sport in range(2000, 2900):
                s = socket.socket(fam(jobs['src']), socket.SOCK_STREAM if jobs['proto'] == 'tcp' else socket.SOCK_DGRAM)
                s.setblocking(False)
                try:
                    s.bind((jobs['src'], sport)); s.connect_ex((jobs['dst'], jobs['port']))
                    if jobs['proto'] == 'udp': s.send(b'x')
                except OSError: pass
                s.close()
                if sport % 50 == 0: time.sleep(0.005)
            time.sleep(0.3); print('[]', flush=True); continue
        for i, (src, sport, proto, dst, dport) in enumerate(jobs):
            s = socket.socket(fam(src), socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.setblocking(False)
            if proto == 'tcp': s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
            s.bind((src, sport)); s.connect_ex((dst, dport))
            if proto == 'udp': s.send(b'x')
            socks[s] = i
        end = time.time() + 0.3 * SLOW
        while socks and (left := end - time.time()) > 0:
            for s in select.select(list(socks), [], [], left)[0]:
                try: out[socks[s]] = s.recv(64).decode() or None
                except OSError as e: out[socks[s]] = 'refused' if e.errno == 111 else None
                del socks[s]; s.close()
        for s in socks: s.close()
        print(json.dumps([out.get(i) for i in range(len(jobs))]), flush=True)


class Model:
    def __init__(self):
        self.mode, self.fw = 'both', False
        self.rules, self.reserved, self.allows = {}, set(), set()   # rules: profile -> enabled
        self.banned, self.listed, self.revokes = {}, set(), {}      # banned: ip -> permanent?
        self.exempt, self.lanfree = set(), False
        self.six = {}  # profile -> 'on' or 'to-v4'

    @staticmethod
    def keys(p):
        proto, port = PROFILES[p][:2]
        return {(x, port) for x in (('tcp', 'udp') if proto == 'both' else (proto,))}

    def on(self, key): return next((p for p, e in self.rules.items() if e and key in self.keys(p)), None)
    def live(self): return set() if self.mode == 'tailscale' else self.allows
    def ban(self, ip, revoke=False):
        ip = house(ip)
        self.revokes[ip] = self.revokes.get(ip, 0) + revoke
        count = self.revokes[ip] + (not revoke)
        self.banned[ip] = self.banned.get(ip, False) or count >= 3
        self.allows = {a for a in self.allows if a[1] != ip}

    def public(self, ip, key):
        """(answer, would a flood of these get its sender banned?)"""
        if (ip in self.banned or ip in self.listed) and not (ip == LANCLIENT and self.lanfree): return None, False
        if key in self.reserved:
            p = self.on(key)
            flood = bool(p and any(a[0] == p and ':' not in a[1] for a in self.live()) and ip not in (IGNORED, LANCLIENT))
            return PROFILES[p][4] if p and (p, ip) in self.live() else None, flood
        if key == FOREIGN: return 'foreign', False  # DNATed by another tool; the host firewall permits DNAT
        return (None if self.fw else 'pi'), False

    def public6(self, ip, key):
        if house(ip) in self.banned or house(ip) in self.listed: return None, False
        if key in self.reserved:
            p = self.on(key); good = bool(p and p in self.six and (p, house(ip)) in self.live())
            return PROFILES[p][4] if good else None, good
        # Documented: with anything registered, a public host drops all other IPv6 from the internet.
        return (None if self.fw or self.reserved and self.mode != 'tailscale' else 'pi'), False

    def tailnet6(self, key):
        if key not in self.reserved: return 'pi'
        p = self.on(key)
        return PROFILES[p][4] if p in self.six and p != 'c' and self.mode != 'public' else None

    def tailnet(self, dst, key):
        if key not in self.reserved: return 'pi'
        p = self.on(key)
        # Tailscale to Tailscale is documented as unusable: closed.
        return PROFILES[p][4] if p and p != 'c' and dst == TS and self.mode != 'public' else None


class Run:
    def __init__(self, seed, steps, ns, gs):
        self.r, self.steps, self.ns, self.gsargv, self.m = random.Random(seed), steps, ns, gs, Model()
        self.log, self.bad, self.checked, self.answered, self.n = [], 0, 0, 0, 0
        self.friends = FRIENDS + (FRIENDS6 if SIX else [])
        self.cl = {k: subprocess.Popen(['ip', 'netns', 'exec', ns[k], sys.executable, '-I', __file__, 'client'],
                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for k in ('wan', 'lan', 'peer')}

    def pi(self, *argv, data=None):
        argv = argv if argv[0] == 'ip' else ('ip', 'netns', 'exec', self.ns['pi'], *argv)
        return subprocess.run(argv, input=data, capture_output=True, text=True)
    def gs(self, *args, ok=True):
        r = self.pi(*self.gsargv, *args); self.log.append(' '.join(args) + ('' if r.returncode == 0 else ' (refused)'))
        if (r.returncode == 0) != ok: self.fail(f'rc={r.returncode}, expected {"success" if ok else "refusal"}: {(r.stderr or r.stdout).strip()[-200:]}')
        return r
    def fail(self, text):
        self.bad += 1
        if self.bad <= 5: print(f'  MISMATCH {text}\n    after: ' + ' ; '.join(self.log[-7:]))

    def ask(self, who, jobs):
        c = self.cl[who]; c.stdin.write(json.dumps(jobs) + '\n'); c.stdin.flush(); return json.loads(c.stdout.readline())
    def check(self, who, cases):
        """cases: [(src, dst, key, expected)], each over a new and over a long-lived flow"""
        if not cases: return
        self.n += 1; jobs, meta = [], []
        for src, dst, (proto, port), want in cases:
            for old in (False, True) if proto == 'udp' else (False,):
                sport = 0 if proto == 'tcp' else 20000 + port % 1000 + (0 if old else 1000 + self.n % 40 * 1000)
                jobs.append([src, sport, proto, dst, port]); meta.append((src, dst, proto, port, want, old))
        got = self.ask(who, jobs)
        for _ in range(2):  # a lost packet is not a finding; an unexpected answer always is
            again = [i for i, m in enumerate(meta) if got[i] is None and m[4] and not m[5]]
            if not again: break
            for i, g in zip(again, self.ask(who, [jobs[i] for i in again])): got[i] = g
        for g, (src, dst, proto, port, want, old) in zip(got, meta):
            self.checked += 1; self.answered += g is not None
            # A long-lived flow may have to be reopened, but must never reach anything else.
            # The host firewall example keeps established flows, so those may go on too.
            if g != want and not (old and (g is None or (self.m.fw and (proto, port) == UNREG and g == 'pi'))):
                self.fail(f'{src} -> {dst} {proto}/{port}{" (long-lived flow)" if old else ""}: got {g}, expected {want}; '
                          f'mode={self.m.mode} on={[p for p, e in self.m.rules.items() if e]} allows={sorted(self.m.live())} '
                          f'six={self.m.six} banned={sorted(self.m.banned)} listed={sorted(self.m.listed)} fw={self.m.fw}')

    def probe(self):
        m = self.m
        keys = sorted({k for p in PROFILES for k in m.keys(p)} | {UNREG, FOREIGN})
        self.check('peer', [(PEER, d, k, m.tailnet(d, k)) for d in (TS, LAN) for k in keys
                            if k != FOREIGN])
        trigger = []
        if SIX:
            if 'to-v4' in m.six.values(): time.sleep(0.6 * SLOW)  # the relay looks for changes
            keys6 = [k for k in keys if k != FOREIGN]
            self.check('peer', [(PEER6, TS6, k, m.tailnet6(k)) for k in keys6])
            cases = []
            for ip in FRIENDS6:
                for k in keys6:
                    want, bans = m.public6(ip, k)
                    if bans: trigger.append(('wan', PUB6, ip, k))
                    cases.append((ip, PUB6, k, want))
            self.check('wan', cases)
        for who, dst, sources in (('wan', PUB, FRIENDS + [IGNORED]), ('lan', LAN, [LANCLIENT])):
            cases = []
            for ip in sources:
                for k in keys:
                    want, bans = m.public(ip, k)
                    if bans: trigger.append((who, dst, ip, k))
                    cases.append((ip, dst, k, want))
            self.check(who, cases)
        if self.r.random() < 0.05 and m.reserved:  # the LAN and ignore_ips are never banned
            for who, dst, ip in (('lan', LAN, LANCLIENT), ('wan', PUB, IGNORED)):
                k = self.r.choice(sorted(m.reserved)); self.ask(who, {'src': ip, 'proto': k[0], 'dst': dst, 'port': k[1]})
                self.log.append(f'[{ip} floods {k[0]}/{k[1]}]'); self.check(who, [(ip, dst, UNREG, m.public(ip, UNREG)[0])])
        if trigger and self.r.random() < 0.25:  # flood: banned everywhere
            who, dst, ip, k = self.r.choice(trigger)
            self.ask(who, {'src': ip, 'proto': k[0], 'dst': dst, 'port': k[1]}); m.ban(ip); self.log.append(f'[{ip} floods {k[0]}/{k[1]}]')
            self.check(who, [(ip, dst, x, None) for x in keys if x != FOREIGN or ':' not in ip])
            self.gs('sync-bans')

    def saved(self, change):
        path = self.gsargv[-1] + '/state/rules.json'; s = json.load(open(path)); change(s); json.dump(s, open(path, 'w'))
    def config(self): json.dump({'mode': self.m.mode, 'lan_ban_exempt': self.m.lanfree, 'discord': {'ignore_ips': [IGNORED]}}, open(self.gsargv[-1] + '/etc/config.json', 'w'))

    def step(self):
        m, r = self.m, self.r
        p, ip = r.choice(list(PROFILES)), r.choice(self.friends); h = house(ip)
        relay_blocked = p == 'c' and m.mode == 'tailscale'
        op = r.choices(['add', 'on', 'off', 'switch', 'allow', 'unallow', 'noban', 'revoke', 'unban', 'list', 'unlist', 'exempt', 'mode',
                        'del', 'unreserve', 'suspend', 'reboot', 'expallow', 'exprule', 'fw', 'apply', 'six'],
                       [6, 9, 4, 4, 14, 3, 3, 2, 4, 3, 2, 2, 3, 1, 2, .5, 3, 3, 2, 2, 1, 8 * SIX])[0]
        if op in ('on', 'off', 'switch', 'allow', 'six') and p not in m.rules: op = 'add'
        if op == 'add':
            if p in m.rules: return False
            proto, port, target, tport, _ = PROFILES[p]
            self.gs('add', proto, str(port), target, str(tport), '--profile', p, '--off', ok=not relay_blocked)
            if not relay_blocked: m.rules[p] = False; m.reserved |= m.keys(p)
        elif op == 'on':
            good = not relay_blocked and not any(e and q != p and m.keys(q) & m.keys(p) for q, e in m.rules.items())
            self.gs('on', '--profile', p, ok=good)
            if good: m.rules[p] = True
        elif op == 'off': self.gs('off', '--profile', p); m.rules[p] = False
        elif op == 'switch':
            self.gs('switch', p, '--yes', ok=not relay_blocked)
            if not relay_blocked: m.rules = {q: q == p for q in m.rules}
        elif op == 'allow':
            good = m.mode != 'tailscale' and (':' not in ip or p in m.six); self.gs('allow', p, ip, '--ttl', '1h', ok=good)
            if good and m.banned.get(h): self.gs('apply')  # permanent ban: the allow is void
            elif good: m.allows.add((p, h)); m.banned.pop(h, None)
        elif op == 'six':
            how = r.choice(['on', 'on', 'to-v4', 'to-v4', 'off'])
            self.gs('ipv6', p, how, *(['--target6', TARGET6[p]] if how == 'on' else []))
            if how == 'off': m.six.pop(p, None); m.allows = {a for a in m.allows if a[0] != p or ':' not in a[1]}
            else: m.six[p] = how
        elif op in ('unallow', 'noban', 'revoke'):
            held = (p, h) in m.live()
            self.gs('unallow', p, ip, *{'unallow': [], 'noban': ['--no-ban'], 'revoke': ['--revoke']}[op])
            m.allows.discard((p, h))
            if held and op != 'noban': m.ban(ip, op == 'revoke')
        elif op == 'unban': self.gs('unban', ip); m.banned.pop(h, None); m.revokes.pop(h, None)
        elif op == 'exempt':
            if h in m.exempt: self.gs('blocklist-exempt', ip, '--remove'); m.exempt.discard(h)
            else: self.gs('blocklist-exempt', ip); m.exempt.add(h); m.listed.discard(h)
        elif op in ('list', 'unlist'):
            if r.random() < 0.3: ip = h = LANCLIENT
            if (h in m.listed) == (op == 'list') or not m.reserved: return False
            r_ = self.pi('nft', 'add' if op == 'list' else 'delete', 'element', 'ip6' if ':' in h else 'ip', 'game_share_managed', 'blocklist',
                         '{ %s, %s }' % ('2600:ffff::1' if ':' in h else '203.0.113.9', h) if op == 'list' else '{ %s }' % h)
            if r_.returncode: self.fail('blocklist: ' + r_.stderr)
            self.log.append(f'{op} {ip}'); (m.listed.add if op == 'list' and h not in m.exempt and h != LANCLIENT else m.listed.discard)(h)
            self.gs('apply')  # saves the set, as update-blocklist does
        elif op == 'mode':
            old, m.mode, oldfree, m.lanfree = m.mode, r.choice(['both', 'both', 'public', 'tailscale']), m.lanfree, r.random() < .5; self.config()
            good = not (m.mode == 'tailscale' and m.rules.get('c')); self.log.append(f'mode {m.mode} lanfree={m.lanfree}'); self.gs('sync-config', ok=good)
            if not good: m.mode, m.lanfree = old, oldfree; self.config()
        elif op == 'del':
            if p not in m.rules: return False
            self.gs('del', '--profile', p, '--yes'); del m.rules[p]; m.six.pop(p, None); m.allows = {a for a in m.allows if a[0] != p}
        elif op == 'unreserve':
            if p in m.rules or not m.keys(p) & m.reserved or any(m.keys(q) & m.keys(p) for q in m.rules): return False
            self.gs('unreserve', PROFILES[p][0], str(PROFILES[p][1]), '--yes'); m.reserved -= m.keys(p)
        elif op == 'suspend': self.gs('suspend'); m.rules = dict.fromkeys(m.rules, False); m.allows = set()
        elif op == 'reboot':
            if not m.reserved: return False
            for f in ('ip', 'ip6'): self.pi('nft', 'delete', 'table', f, 'game_share_managed')
            if self.gs('boot-guard').returncode == 0:
                self.check('wan', [(i, PUB6 if ':' in i else PUB, k, None) for i in self.friends for k in sorted(m.reserved)])
                self.check('peer', [(PEER, TS, k, None) for k in sorted(m.reserved)])
            self.gs('expire', '--boot')
        elif op == 'expallow':
            if not m.allows: return False
            gone = r.choice(sorted(m.allows)); m.allows.discard(gone)
            self.saved(lambda s: [a.update(expires=1) for a in s['allows'] if (a['profile'], a['ip']) == gone])
            self.log.append(f'allow {gone} runs out'); self.gs('expire')
        elif op == 'exprule':
            if not m.rules.get(p): return False
            self.saved(lambda s: [x.update(expires=1) for x in s['rules'] if x['profile'] == p]); m.rules[p] = False
            self.log.append(f'TTL of {p} runs out'); self.gs('expire')
        elif op == 'fw':
            m.fw = not m.fw; self.log.append(f'host firewall {"on" if m.fw else "off"}')
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'examples', 'host-firewall.example.nft')
            r_ = self.pi('nft', '-f', path) if m.fw else self.pi('nft', 'delete', 'table', 'inet', 'host_firewall')
            if r_.returncode: self.fail('host firewall: ' + r_.stderr)
        else: self.gs('apply')
        return True

    def run(self):
        self.config()
        r = self.pi('nft', '-f', '-', data='''table ip foreign {
 chain n { type nat hook prerouting priority -100; udp dport { 30000, 31009 } dnat to 192.168.77.10:3109; }
 chain m { type nat hook postrouting priority 100; ip daddr 192.168.77.10 udp dport 3109 masquerade; }
}
''')
        if r.returncode: self.fail('foreign table: ' + r.stderr)
        # Finished flows should not pile up against the limit of 50 per source.
        self.pi('sh', '-c', 'cd /proc/sys/net/netfilter; echo 8 > nf_conntrack_udp_timeout; echo 8 > nf_conntrack_udp_timeout_stream')
        done, end = 0, time.time() + 240 * SLOW
        for p in PROFILES: self.gs('add', PROFILES[p][0], str(PROFILES[p][1]), PROFILES[p][2], str(PROFILES[p][3]), '--profile', p, '--off'); self.m.rules[p] = False; self.m.reserved |= self.m.keys(p)
        self.gs('sync-config')
        while done < self.steps and self.bad <= 5 and time.time() < end:
            if self.step(): done += 1; self.probe()
        r = self.pi(*self.gsargv, 'list')
        if 'matching revision' not in r.stdout: self.fail('kernel does not match at the end: ' + r.stdout[-200:])
        for c in self.cl.values(): c.stdin.close(); c.wait()
        print(f'  {done} operations, {self.checked} probes ({self.answered} answered), {self.bad} mismatches')
        return 1 if self.bad or done < self.steps else 0


if __name__ == '__main__':
    if sys.argv[1] == 'serve': serve(sys.argv[2])
    elif sys.argv[1] == 'client': client()
    else:  # run PI LAN PEER WAN gs-command...
        seed = int(os.environ.get('GSIT_SEED') or random.randrange(10**6)); print(f'  seed {seed}')
        sys.exit(Run(seed, int(os.environ.get('GSIT_STEPS') or 40), dict(zip(('pi', 'lan', 'peer', 'wan'), sys.argv[2:6])), sys.argv[6:]).run())
