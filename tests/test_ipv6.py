"""IPv6: the "ipv6" option of a profile, allows per /64, lists, bot, relay."""
import argparse, copy, io, json, os, re, signal, socket, subprocess, sys, tempfile, threading, time, unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_game_share as base
g, live_for = base.g, base.live_for
TS = '100.100.10.20'
RELAY = 'fd12:3456:789a::7'
A = '2600:a:0:1::/64'


def state(ipv6='on', allows=('8.8.8.8', A), **rule):
    now = int(time.time())
    r = {'id': 1, 'name': 'x', 'proto': 'tcp', 'port': 25565, 'target': '192.168.1.100', 'target_port': 1234, 'enabled': True, 'profile': 'MC', 'ipv6': ipv6}
    if ipv6 == 'on': r['target6'] = 'fd00::10'
    if ipv6 == 'to-v4': r['relay_port'] = 61001
    if ipv6 == 'off': del r['ipv6']
    r.update(rule)
    return {'next_id': 2, 'reserved': [['tcp', 25565]], 'rules': [r], 'last_ts': TS, 'relay_ip': RELAY,
            'allows': [{'profile': 'MC', 'ip': ip, 'issued': now, 'expires': now + 3600} for ip in allows]}


def table(s, family='ip6', chain=None, **kw):
    text = g.render(s, TS, **kw); part = text[text.index(f'table {family} '):]
    part = part[:part.index('\n}') + 2]
    if chain is None: return part
    part = part[part.index(f' chain {chain} {{'):]; return part[:part.index('\n }')].splitlines()[2:]


class Addresses(unittest.TestCase):
    def test_sources_count_by_64(self):
        for text, key in (('8.8.8.8', '8.8.8.8'), ('2600:A:0:1:5::9', A), (A, A), ('2600:a:0:1::/80', A), ('::ffff:8.8.8.8', '8.8.8.8')):
            self.assertEqual(g.source_key(text), key)
        for bad in ('', 'x', '2600:a::/48', 'fe80::1%eth0', '8.8.8.0/24', None, 5):
            self.assertRaises(ValueError, g.source_key, bad); self.assertFalse(g._valid_source(bad))
        self.assertFalse(g._valid_source('2600:a:0:1::5'))  # valid, but not the form that is stored
        for ip, ok in ((A, True), ('fd00::/64', False), ('fe80::/64', False), ('2001:db8::/64', False), ('64:ff9b::/64', False), ('8.8.8.8', True), ('10.0.0.1', False)):
            self.assertEqual(g.global_source(ip), ok, ip)

    def test_set_arithmetic_keeps_the_families_apart(self):
        self.assertEqual(g.cut_out(['0.0.0.1', '::1', '2600:a::/32'], ['0.0.0.1']), ['::1', '2600:a::/32'])
        self.assertEqual(g.cut_out(['2600:a::/126', '8.8.8.0/30'], ['2600:a::1', '8.8.8.0']), ['2600:a::', '2600:a::2-2600:a::3', '8.8.8.1-8.8.8.3'])
        self.assertEqual(g.outside_of(['fd00::/16', '2600::/16', '10.1.0.0/16', '8.8.8.8 timeout 9s'], (*g.LAN_NETS, *g.LAN_NETS6)), ['2600::/16', '8.8.8.8 timeout 9s'])

    def test_target6(self):
        for good in ('fd00::10', '2600:a::1'): self.assertEqual(g.target_ip6(good), good)
        for bad in ('fe80::1', '::1', '::ffff:1.2.3.4', 'ff02::1', '2001:db8::1', 'fd00::1%eth0', '192.168.1.1'): self.assertRaises(ValueError, g.target_ip6, bad)
        self.assertRaises(ValueError, g.target_ip6, 'fd7a:115c:a1e0::2', 'tailscale'); self.assertTrue(g.target_ip6('fd7a:115c:a1e0::2', 'both'))

    def test_names_resolve_by_family(self):
        config = {'hosts': {'box': 'box.lan', 'six': 'fd00::5'}, 'default_target6': 'box'}
        def lookup(name, port, family, kind):
            return [(0, 0, 0, '', (a, 0)) for a in (['fd00::7', 'fe80::7'] if family == socket.AF_INET6 else ['192.168.1.7'])]
        with patch.object(g.socket, 'getaddrinfo', lookup):
            self.assertEqual(g.resolve_target6(None, config), 'fd00::7'); self.assertEqual(g.resolve_target('box', config), '192.168.1.7')
            self.assertEqual(g.resolve_target6('six', config), 'fd00::5')
            with self.assertRaisesRegex(ValueError, 'target6'): g.resolve_target('six', config)
            with self.assertRaisesRegex(ValueError, 'not an IPv6'): g.resolve_target6('192.168.1.1', config)
            with self.assertRaisesRegex(ValueError, 'to-v4'): g.resolve_target6(None, {})


class Rules(unittest.TestCase):
    def test_without_the_option_ipv6_stays_closed(self):
        r = table(state('off'))
        self.assertNotIn('dnat to', r); self.assertNotIn('61001', r); self.assertIn('ip6 saddr != { fe80::/10, fc00::/7 } meta l4proto != ipv6-icmp counter drop', r)
        self.assertEqual(table(state('off'), chain='postrouting'), []); self.assertEqual(table(state('off'), chain='output'), [])

    def test_on_forwards_to_the_ipv6_target(self):
        s = state(); pre = table(s, chain='prerouting'); fwd = table(s, chain='forward')
        self.assertIn('  iifname "tailscale0" fib daddr . iif type local tcp dport 25565 counter dnat to [fd00::10]:1234', pre)
        self.assertIn(f'  iifname != "tailscale0" ip6 saddr {A} fib daddr type local tcp dport 25565 ip6 saddr & ffff:ffff:ffff:ffff:: @allowed counter dnat to [fd00::10]:1234', pre)
        accepts = [i for i, l in enumerate(fwd) if l.endswith('accept') and A in l]; self.assertEqual(len(accepts), 2)
        first = lambda text: next(i for i, l in enumerate(fwd) if text in l)
        self.assertLess(first('@blocklist'), accepts[0]); self.assertLess(accepts[-1], first('proto-dst 25565 counter drop'))
        self.assertIn('elements = { 2600:a:0:1:: timeout', table(s))
        self.assertNotIn('2600', table(s, 'ip')); self.assertNotIn('8.8.8.8', table(s))  # nothing leaks into the other table

    def test_to_v4_stays_on_this_host(self):
        s = state('to-v4'); inp = table(s, chain='input'); out = table(s, chain='output')
        self.assertNotIn('dnat to [fd00::10]', table(s)); self.assertIn(f'dnat to [{RELAY}]:61001', table(s)); self.assertEqual(table(s, chain='postrouting'), [])
        self.assertEqual(out[-1], f'  oifname != "lo" ip6 saddr {RELAY} counter drop')
        for listed in ('ip6 daddr & ffff:ffff:ffff:ffff:: @ban', 'ip6 daddr @blocklist'): self.assertIn(f'tcp sport 61001 {listed} counter drop', '\n'.join(out[:2]))
        # At boot the relay may already run: its port is closed there too, whether the rule is ON or not.
        for on in (True, False):
            s['rules'][0]['enabled'] = on; self.assertIn('  iifname != "lo" tcp dport 61001 counter drop', table(s, chain='input', guard_only=True))
            self.assertEqual(table(s, chain='output', guard_only=True), [f'  oifname != "lo" ip6 saddr {RELAY} counter drop']); self.assertNotIn('dnat to', table(s, guard_only=True))
        s['rules'][0]['enabled'] = True
        accept = max(i for i, l in enumerate(inp) if l.endswith('accept') and 'dnat' in l)
        for closed in ('  iifname != "lo" tcp dport 61001 counter drop', '  iifname != "lo" tcp dport 25565 counter drop', '  iifname != "lo" ct status dnat meta l4proto tcp ct original proto-dst 25565 counter drop'):
            self.assertLess(accept, inp.index(closed))
        self.assertEqual(g.relay_map(s), {'tcp:61001': ['192.168.1.100', 1234, RELAY]}); s['rules'][0]['enabled'] = False; self.assertEqual(g.relay_map(s), {})

    def test_every_packet_needs_an_allow_that_still_runs(self):
        for option, chains in (('on', ('forward',)), ('to-v4', ('input', 'output'))):
            s = state(option); accepts = [l for c in chains for l in table(s, chain=c) if A in l and l.endswith('accept')]; self.assertEqual(len(accepts), 2)
            there, bound = ('fd00::10', 1234) if option == 'on' else (RELAY, 61001)
            for l in accepts: self.assertRegex(l, r'ip6 [sd]addr & ffff:ffff:ffff:ffff:: @allowed counter accept$'); self.assertIn(f'ct reply ip6 saddr {there} ct reply proto-src {bound} ', l)
            fwd = '\n'.join(table(s, chain='forward'))
            for listed in ('iifname != "tailscale0" ip6 saddr & ffff:ffff:ffff:ffff:: @ban', 'oifname != "tailscale0" ip6 daddr & ffff:ffff:ffff:ffff:: @ban', 'iifname != "tailscale0" ip6 saddr @blocklist', 'oifname != "tailscale0" ip6 daddr @blocklist'): self.assertIn(f'  {listed} counter drop', fwd)

    def test_the_address_of_the_relay_is_drawn_once(self):
        drawn = set()
        for _ in range(9):
            s = state('to-v4'); del s['relay_ip']; g.validate(s); ip = s['relay_ip']; drawn.add(ip)
            self.assertTrue(ip.startswith('fd')); self.assertEqual(g.validate(copy.deepcopy(s))['relay_ip'], ip); self.assertIn(f'dnat to [{ip}]:61001', table(s))
        self.assertEqual(len(drawn), 9)
        s = state('off'); del s['relay_ip']; self.assertNotIn('relay_ip', g.validate(s))  # nothing to convert
        a, b = state('to-v4'), state('to-v4'); b['relay_ip'] = 'fd00::1'; self.assertNotEqual(g.fingerprint(a, TS), g.fingerprint(b, TS))
        for bad in ('2600::1', 'fd00::0:1', '::1', 'x', 5, None):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, 'relay_ip'): g.validate({**state('to-v4'), 'relay_ip': bad})

    def test_a_changed_address_replaces_the_old_one(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(g, 'RELAY_FILE', Path(tmp)/'run'/'relay.json'), patch.object(g, 'relay_running', return_value=True), \
             patch.object(g, 'run') as run, patch.object(g, 'capture', return_value=(0, '')) as capture:
            s = state('to-v4'); self.assertTrue(g.update_relay(s)); self.assertIn(RELAY + '/128', run.call_args[0][0]); capture.assert_not_called()
            s['relay_ip'] = 'fd00::1'; g.update_relay(s); self.assertIn('fd00::1/128', run.call_args[0][0]); capture.assert_called_once_with(['ip', '-6', 'addr', 'del', RELAY + '/128', 'dev', 'lo'])
            capture.reset_mock(); s['rules'][0]['enabled'] = False; g.update_relay(s)
            self.assertEqual(capture.call_args_list[0][0][0], ['ip', '-6', 'addr', 'del', 'fd00::1/128', 'dev', 'lo']); self.assertFalse(g.RELAY_FILE.exists())

    def test_a_lost_file_does_not_keep_the_relay(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(g, 'RELAY_FILE', Path(tmp)/'run'/'relay.json'), patch.object(g, 'relay_running', return_value=True), \
             patch.object(g, 'init_system', return_value='systemd'), patch.object(g, 'capture', return_value=(0, '')) as capture:
            s = state('to-v4'); s['rules'][0]['enabled'] = False; self.assertTrue(g.update_relay(s)); calls = [c[0][0] for c in capture.call_args_list]
            self.assertEqual(calls, [['ip', '-6', 'addr', 'del', RELAY + '/128', 'dev', 'lo'], ['systemctl', 'stop', '--no-block', 'game-share-relay.service']]); self.assertFalse(g.RELAY_FILE.exists())
            capture.reset_mock(); s = state('off'); del s['relay_ip']; self.assertTrue(g.update_relay(s)); capture.assert_not_called()

    def test_openrc_takes_a_killed_relay_for_started(self):
        for status, zapped in ((64, True), (32, True), (3, False)):
            with self.subTest(status), tempfile.TemporaryDirectory() as tmp, patch.object(g, 'RELAY_FILE', Path(tmp)/'run'/'relay.json'), patch.object(g, 'init_system', return_value='openrc'), \
                 patch.object(g, 'run'), patch.object(g, 'capture', lambda argv: calls.append(argv[-1]) or (status if argv[-1] == 'status' else 0, '')):
                calls = []; self.assertTrue(g.update_relay(state('to-v4'))); self.assertEqual([x for x in calls if x != 'status'], ['zap', 'start'] if zapped else ['start'])

    def test_modes(self):
        for option in ('on', 'to-v4'):
            s = state(option); s['mode'] = 'public'; self.assertNotIn('fib daddr . iif', table(s)); self.assertIn(A, table(s))
            s['mode'] = 'tailscale'; self.assertIn('fib daddr . iif', table(s)); self.assertNotIn(A, table(s))
            self.assertNotIn('dnat to', table(s, guard_only=True))

    def test_no_way_from_tailscale_back_into_it(self):
        self.assertNotIn('fib daddr . iif', table(state('to-v4', target='100.64.0.9')))
        self.assertNotIn('fib daddr . iif', table(state('on', target6='fd7a:115c:a1e0::9')))

    def test_bans_judge_allowed_sources_only_and_never_a_target(self):
        s = state(target6='2600:77::10'); s['ignore_ips'] = ['2600:5::1', '9.9.9.9']
        judged = [l for l in table(s, chain='prerouting') if 'add @ban' in l]; self.assertEqual(len(judged), 2)
        for l in judged:
            self.assertIn('ip6 saddr != { 2600:5::/64, 2600:77::/64 }', l); self.assertIn('@allowed tcp dport', l)
            self.assertIn('delete @allowed { ip6 saddr & ffff:ffff:ffff:ffff:: } add @ban', l)
        s['ban_compat'] = True; self.assertNotIn('delete @allowed', g.render(s, TS))
        self.assertNotIn('add @ban', table(state(allows=['8.8.8.8'])))
        self.assertNotIn('dosban_tcp_25565', table(state(allows=[A]), 'ip'))  # an IPv6 allow opens nothing in IPv4
        self.assertNotIn('2600:5', table(s, 'ip'))

    def test_icmpv6_passes_a_ban(self):
        for l in table(state(), chain='input'):
            if '@ban' in l or '@blocklist' in l: self.assertIn('meta l4proto != ipv6-icmp', l)

    def test_kernel_match(self):
        for option in ('off', 'on', 'to-v4'):
            s = state(option); live = live_for(s, TS); self.assertTrue(g.matches(live, s, TS))
            self.assertFalse(g.matches([x for x in live if x.get('chain', {}).get('name') != 'output'], s, TS))
        prints = {g.fingerprint(state(**k), TS) for k in ({'ipv6': 'off'}, {}, {'target6': 'fd00::11'}, {'ipv6': 'to-v4'}, {'ipv6': 'to-v4', 'relay_port': 61002}, {'allows': [A]})}
        self.assertEqual(len(prints), 6)


class State(unittest.TestCase):
    def test_older_state_and_config_load_unchanged(self):
        s = state('off', allows=['8.8.8.8']); self.assertEqual(g.validate(copy.deepcopy(s)), s)

    def test_validate(self):
        for bad in ({'ipv6': 'yes'}, {'target6': None}, {'target6': 'fe80::1'}):
            s = state(); s['rules'][0].update(bad); self.assertRaises(ValueError, g.validate, s)
        s = state('to-v4'); s['next_id'] = 3; s['reserved'].append(['udp', 1]); s['rules'].append(dict(s['rules'][0], id=2, proto='udp', port=1))
        with self.assertRaisesRegex(ValueError, 'relay_port'): g.validate(s)  # two rules on one relay port
        for ip in ('2600:a:0:1::5', 'fd00::/64'): self.assertRaises(ValueError, g.validate, state(allows=[ip]))

    def config(self, tmp, **profile):
        path = Path(tmp)/'c.json'
        path.write_text(json.dumps({'default_target': '192.168.1.100', 'presets': {'p': [{'proto': 'both', 'port': 7000}, {'proto': 'udp', 'port': 7001}]},
                                    'profiles': {'MC': {'preset': 'p', **profile}, 'X': {'preset': 'q', 'ipv6': 'to-v4'}}, }).replace('"q"', '"r"').replace('"presets": {', '"presets": {"r": [{"proto": "udp", "port": 9000}], '))
        return g.read_config(path)

    def test_config_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            for value, option in (('on', 'on'), (True, 'on'), ('off', 'off'), (False, 'off'), (None, 'off'), ('to-v4', 'to-v4')):
                extra = {} if value is None else {'ipv6': value}
                self.assertEqual(g.ipv6_option(self.config(tmp, target6='fd00::1', **extra)['profiles']['MC'].get('ipv6')), option)
            with self.assertRaisesRegex(ValueError, 'to-v4'): self.config(tmp, ipv6='on')  # no address: says what to do
            self.assertRaises(ValueError, self.config, tmp, ipv6='yes'); self.assertRaises(ValueError, self.config, tmp, target6=5)

    def test_sync_config_changes_running_rules(self):
        ports = lambda s: {r['port']: r.get('relay_port') for r in s['rules']}
        with tempfile.TemporaryDirectory() as tmp, patch.object(g, 'preset_metadata', lambda c: {}):
            s = g.sync_profiles({'next_id': 1, 'rules': [], 'reserved': []}, self.config(tmp, ipv6='to-v4'))
            self.assertEqual(len(set(ports(s).values())), 3); first = ports(s)
            for r in s['rules']: r['enabled'] = True
            s = g.sync_profiles(s, self.config(tmp, ipv6='on', target6='fd00::1'))
            self.assertEqual([(g.ipv6_of(r), r.get('target6'), r['enabled']) for r in s['rules'] if r['profile'] == 'MC'], [('on', 'fd00::1', True)]*2)
            self.assertEqual(ports(s)[9000], first[9000])  # the other profile keeps its port
            s = g.sync_profiles(s, self.config(tmp)); self.assertEqual({g.ipv6_of(r) for r in s['rules'] if r['profile'] == 'MC'}, {'off'})
            for r in s['rules']: r['enabled'] = False
            s = g.sync_profiles(s, self.config(tmp, ipv6='to-v4')); again = ports(s)
            self.assertEqual(ports(g.sync_profiles(s, self.config(tmp, ipv6='to-v4'))), again)

    def test_allows_end_with_the_option(self):
        s = state('off'); g.drop_idle_allows6(s); self.assertEqual([a['ip'] for a in s['allows']], ['8.8.8.8'])
        s = state(enabled=False); g.drop_idle_allows6(s); self.assertEqual(len(s['allows']), 2)  # OFF is only dormant

    def test_a_ban_in_the_kernel_reaches_the_saved_allows(self):
        s = state(); live = [{'set': {'family': 'ip', 'name': 'allowed', 'elem': ['8.8.8.8']}}, {'set': {'family': 'ip6', 'name': 'allowed'}}]
        self.assertEqual([a['ip'] for a in g.reconcile_allows(s, live)], [A]); self.assertEqual([a['ip'] for a in s['allows']], ['8.8.8.8'])

    def test_validate_config_reports(self):
        entries = {'p': [('tcp', 1, 'x')]}
        check = lambda **c: g.config_static_checks({'default_target': '192.168.1.1', **c}, entries)
        with self.assertRaisesRegex(ValueError, 'target6'): check(profiles={'a': {'preset': 'p', 'target': 'fd00::1'}})
        with self.assertRaisesRegex(ValueError, 'not an IPv6'): check(profiles={'a': {'preset': 'p', 'ipv6': 'on', 'target6': '192.168.1.1'}})
        self.assertIn('not used', check(profiles={'a': {'preset': 'p', 'target6': 'fd00::1'}})[0])
        self.assertEqual(check(hosts={'six': 'fd00::1'}, default_target6='six', profiles={'a': {'preset': 'p', 'ipv6': 'on'}}), [])


class Lists(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.sent = []
        for name, value in (('DIR', Path(tmp.name)), ('BAN_HISTORY', {}), ('IGNORE_IPS', set()), ('nft_script', lambda text, timeout=60: self.sent.append(text) or '')):
            p = patch.object(g, name, value); p.start(); self.addCleanup(p.stop)

    def test_ban_history_and_permanent(self):
        for n in (1, 2, 3): self.assertEqual(g.ban_ip(A), n)
        self.assertEqual(self.sent[0], f'add element ip6 {g.TABLE} ban {{ 2600:a:0:1:: timeout 1h }}\n')
        self.assertIn(A, g.permanently_banned()); self.assertEqual(g._load_persisted_set_elements()['ban'], [{'ip': A, 'expires_at': None}])
        g.unban_ip('2600:a:0:1::77'); self.assertEqual(g.permanently_banned(), set())
        self.assertIn('delete element ip6', self.sent[-1])

    def test_kernel_sets_of_both_families_are_saved_and_restored(self):
        def nft(argv, **kw):
            family, name = argv[4], argv[6]
            elem = {('ip', 'ban'): [{'elem': {'val': '8.8.8.8', 'timeout': 3600, 'expires': 60}}], ('ip6', 'ban'): [{'elem': {'val': '2600:a:0:1::', 'timeout': 3600, 'expires': 90}}, '2600:b::'],
                    ('ip', 'blocklist'): ['9.9.9.9'], ('ip6', 'blocklist'): [{'prefix': {'addr': '2600:c::', 'len': 32}}, {'range': ['2600:d::1', '2600:d::3']}]}[family, name]
            return argparse.Namespace(stdout=json.dumps({'nftables': [{'set': {'family': family, 'name': name, 'elem': elem}}]}))
        with patch.object(g.subprocess, 'run', nft): saved = g.dump_set_elements()
        g.load_tables('',g.set_elements(saved)); text = ''.join(self.sent)
        self.assertRegex(text, r'add element ip \S+ ban \{ 8.8.8.8 timeout \d+s \}'); self.assertRegex(text, r'add element ip6 \S+ ban \{ 2600:a:0:1:: timeout \d+s, 2600:b:: \}')
        self.assertIn('blocklist { 2600:c::/32, 2600:d::1-2600:d::3 }', text)
        # After a reboot the sets are empty; one family missing must not cost the other.
        self.sent.clear(); g.load_tables('',g.set_elements({'ban': ['8.8.4.4'], 'blocklist': []})); text = ''.join(self.sent)
        self.assertIn('8.8.4.4', text); self.assertNotIn('8.8.8.8', text); self.assertIn('2600:a:0:1::', text); self.assertIn('2600:c::/32', text)

    def test_a_ban_added_while_a_redraw_is_prepared_is_kept(self):
        def nft(argv, **kw):
            family, name = argv[4], argv[6]; reads.append((family, name))
            late = reads.count((family, name)) > 1
            if late and family == broken: return argparse.Namespace(stdout='')
            elem = [] if name == 'blocklist' else {'ip': ['8.8.8.8'] + ['8.8.4.4'] * late, 'ip6': ['2600:a:0:1::'] + ['2600:b::'] * late}[family]
            return argparse.Namespace(stdout=json.dumps({'nftables': [{'set': {'family': family, 'name': name, 'elem': elem}}]}))
        for broken, late in ((None, True), ('ip6', False)):
            reads = []
            with patch.object(g.subprocess, 'run', nft), patch.object(g, 'checked_batch', return_value='TABLES\n'), patch.object(g, 'save'), patch.object(g, 'update_relay'), \
                 patch.object(g, 'load_tables') as load, patch.object(g, 'with_permanent', side_effect=lambda parts, s: reads.append('blocklist ready') or parts):
                g.commit({'rules': []}, '100.64.0.1', None, check=False)
            ban = load.call_args[0][1]['ban']
            self.assertIn('8.8.8.8', ban); self.assertIn('2600:a:0:1::', ban)  # a failed second read keeps the first
            self.assertEqual(('8.8.4.4' in ban, '2600:b::' in ban), (late, late))
            self.assertEqual(reads[-3:], ['blocklist ready', ('ip', 'ban'), ('ip6', 'ban')])

    def test_tables_and_sets_are_loaded_together(self):
        with patch.object(g, 'run') as run:
            g.load_tables('TABLES\n', {'ban': 'BAN\n', 'blocklist': 'LIST\n'}); self.assertEqual(self.sent, ['TABLES\nBAN\nLIST\n']); run.assert_not_called()
            # A set that does not load: the tables all the same, and the other set.
            seen = []
            with patch.object(g, 'nft_script', lambda text, timeout=60: seen.append(text) or ('bad' if 'BAN' in text else '')), redirect_stderr(io.StringIO()) as err:
                g.load_tables('TABLES\n', {'ban': 'BAN\n', 'blocklist': 'LIST\n'})
            run.assert_called_once_with(['nft', '-f', '-'], 'TABLES\n'); self.assertEqual(seen[1:], ['BAN\n', 'LIST\n']); self.assertIn('could not restore the ban set', err.getvalue()); self.assertNotIn('blocklist', err.getvalue())
            run.reset_mock(); g.load_tables('TABLES\n', {}); run.assert_called_once()

    def test_damaged_entries(self):
        (g.DIR/g.BAN_ELEMENTS_FILE).write_text(json.dumps({'ban': [A, '2600:a::5', {'ip': 'x::'}], 'blocklist': ['2600:c::/32', '2600::/129', 'fe80', ':', '2600::5-2600::1', '1:2-3.4']}))
        with redirect_stderr(io.StringIO()): got = g._load_persisted_set_elements()
        self.assertEqual(got, {'ban': [A], 'blocklist': ['2600:c::/32']})

    def test_block_and_exempt(self):
        s = state()
        with patch.object(g, 'dump_set_elements', lambda: {'blocklist': []}):
            self.assertEqual(g.block_address('2600:c::1', s), '2600:c::/64'); self.assertEqual(g.block_address('2600:d::/32', s), '2600:d::/32')
            for bad in ('::/0', '2000::/3', 'fd00::/32', '2001:db8::/32', 'fe80::1'): self.assertRaises(ValueError, g.block_address, bad, s)
            self.assertTrue(g.blocklisted('2600:d:0:9::/64', s)); g.exempt_from_blocklist('2600:d:0:9::1'); self.assertFalse(g.blocklisted('2600:d:0:9::/64', s))
            self.assertTrue(g.blocklisted('2600:d:0:8::/64', s)); self.assertEqual(g.unblock_hint('2600:c::/64'), 'game-share block 2600:c::/64 --remove')
            with redirect_stderr(io.StringIO()) as err: g.block_address('2600:77::/32', state(target6='2600:77::10'))
            self.assertIn('2600:77::/64', err.getvalue())
            g.block_address('2600:c::1', s, remove=True); self.assertFalse(g.blocklisted('2600:c::/64', s))

    def test_feeds(self):
        self.assertEqual(g.parse_blocklist_text('2600:c::/32 ; SBL1\n2600:d::5\nfd00::/8\n::/0\n2001:db8::/32\n1.2.3.4'), ['2600:c::/32', '2600:d::5/128', '1.2.3.4/32'])
        self.assertEqual(g.crawler_parts(['2600:c::/32', '2600::/12', '8.8.8.0/24']), ['2600:c::/32', '8.8.8.0/24'])
        class R(io.BytesIO): pass
        def feed(url, timeout):
            if 'v6' in url: raise OSError('down')
            return R(b'1.2.3.4\n')
        g._persist_set_elements({'blocklist': ['2600:c::/32', '2600:d::-2600:f:ffff:ffff:ffff:ffff:ffff:ffff', '9.9.9.9']})
        real = g.BLOCKLIST_MAX_FEED_BYTES
        for answer in (None, b'<html>moved</html>', b'', b'2600:1::/32\n' * 9):
            with patch.object(g, 'open_feed', lambda url, timeout: R(answer) if 'v6' in url and answer is not None else feed(url, timeout)), \
                 patch.object(g, 'BLOCKLIST_MAX_FEED_BYTES', 50), redirect_stderr(io.StringIO()) as err: got = g.fetch_blocklist()
            self.assertEqual(got, ['1.2.3.4/32', '2600:c::/32', '2600:d::-2600:f:ffff:ffff:ffff:ffff:ffff:ffff']); self.assertIn('IPv6 blocklist not updated', err.getvalue())

    def test_blocklist_loads_into_the_table_of_an_earlier_version(self):
        for rc, want in ((1, False), (0, True)):
            with patch.object(g, 'capture', return_value=(rc, '')), patch.object(g, 'nft_script', return_value=None) as load: g.load_blocklist(['1.2.3.4', '2600:c::/32'])
            self.assertIn('1.2.3.4', load.call_args[0][0]); self.assertEqual('ip6' in load.call_args[0][0], want)

    def test_shipped_crawler_lists_still_load(self):
        with patch.object(g, 'CRAWLER_FILE', base.ROOT/'data/crawler-ips.json'): self.assertGreater(len(base.REAL_CRAWLER_NETS({})), 10)


class Commands(unittest.TestCase):
    """The command line, with the kernel replaced as in the other tests."""
    def run_main(self, argv, s, **kw):
        t = base.MainTests('test_unreserve'); return t.run_main(argv, s, **kw)

    def test_allow(self):
        s = state(allows=()); out = self.run_main(['allow', 'MC', '2600:a:0:1::9'], s, inspect_value=live_for(s, TS))[1]['s']
        self.assertEqual([a['ip'] for a in out['allows']], [A])
        s = state('off', allows=())
        with self.assertRaisesRegex(ValueError, 'does not serve IPv6'): self.run_main(['allow', 'MC', '2600:a::9'], s, inspect_value=live_for(s, TS))
        s = state(allows=())
        with self.assertRaisesRegex(ValueError, 'global'): self.run_main(['allow', 'MC', 'fd00::9'], s, inspect_value=live_for(s, TS))
        with self.assertRaisesRegex(ValueError, 'same IP version'): self.run_main(['allow', 'MC', '2600:a::9', '--daddr', '8.8.8.8'], s, inspect_value=live_for(s, TS))

    def test_ipv6_command(self):
        s = state('off')
        out = self.run_main(['ipv6', 'MC', 'to-v4'], s, inspect_value=live_for(s, TS))[1]['s']; self.assertEqual(out['rules'][0]['relay_port'], 61001)
        s = state()
        with redirect_stderr(io.StringIO()): out = self.run_main(['ipv6', 'MC', 'off'], s, inspect_value=live_for(s, TS))[1]['s']
        self.assertEqual([a['ip'] for a in out['allows']], ['8.8.8.8']); self.assertNotIn('target6', out['rules'][0])

    def test_a_deleted_table_comes_back(self):
        # Neither a TTL nor an allow: only the bot's sync-bans looks after it.
        for allows in ((), ('8.8.8.8', A)):
            s = state('to-v4', allows=allows); full = live_for(s, TS); family = lambda x: next((v.get('family') for k, v in x.items() if k != 'metainfo'), None)
            for name, live in (('ip6', [x for x in full if family(x) != 'ip6']), ('ip', [x for x in full if family(x) != 'ip']), ('both', None)):
                for cmd in ('expire', 'sync-bans'):
                    with self.subTest(gone=name, cmd=cmd):
                        result, captured, _, _ = self.run_main([cmd], copy.deepcopy(s), inspect_value=live)
                        self.assertFalse(result); self.assertTrue(captured['s']['rules'][0]['enabled']); self.assertEqual(captured['s']['allows'], s['allows'])
        # Nothing registered, or rules that were changed instead of deleted: hands off.
        self.assertNotIn('s', self.run_main(['sync-bans'], {'next_id': 1, 'rules': [], 'reserved': []}, inspect_value=None)[1])
        s = state('to-v4'); live = [x for x in live_for(s, TS) if 'rule' not in x or x['rule']['chain'] != 'input']
        for cmd in ('expire', 'sync-bans'): self.assertNotIn('s', self.run_main([cmd], copy.deepcopy(s), inspect_value=live)[1])

    def test_a_deleted_table_does_not_extend_what_has_ended(self):
        s = state('to-v4', expires=1)
        for a in s['allows']: a['expires'] = 1
        out = self.run_main(['sync-bans'], s, inspect_value=None)[1]['s']; self.assertFalse(out['rules'][0]['enabled']); self.assertEqual(out['allows'], [])

    def test_the_command_says_when_the_config_differs(self):
        for declared, argv, note in (({'ipv6': 'on', 'target6': 'fd00::10'}, ['on', '--target6', 'fd00::11'], '"target6": "fd00::11"'), ({'ipv6': 'on', 'target6': 'fd00::10'}, ['on', '--target6', 'fd00::10'], None),
                                     ({'ipv6': 'on', 'target6': 'fd00::10'}, ['to-v4'], '"ipv6": "to-v4" there'), ({'ipv6': 'to-v4'}, ['to-v4'], None), ({'ipv6': 'on'}, ['on'], None)):
            with self.subTest(declared=declared, argv=argv):
                s = state('off'); config = json.dumps({'default_target6': 'fd00::99', 'profiles': {'MC': {'preset': 'minecraft-java', **declared}}})
                err = self.run_main(['ipv6', 'MC', *argv], s, inspect_value=live_for(s, TS), config_text=config)[1]['stderr']
                self.assertIn(note, err) if note else self.assertNotIn('NOTE', err)

    def test_the_command_takes_the_address_from_the_config(self):
        for top in ({}, {'default_target6': 'fd00::99'}):
            s = state('off'); config = json.dumps({**top, 'profiles': {'MC': {'preset': 'minecraft-java', 'ipv6': 'on', 'target6': 'fd00::10'}}})
            out = self.run_main(['ipv6', 'MC', 'on'], s, inspect_value=live_for(s, TS), config_text=config)[1]
            self.assertEqual(out['s']['rules'][0]['target6'], 'fd00::10'); self.assertNotIn('NOTE', out['stderr'])

    def test_block_lists_an_ipv6_network_as_it_is(self):
        with patch.object(g, 'permanently_banned', return_value={'9.9.9.9': 1}), patch.object(g, 'permanent_list', return_value={'2600:1234::/32': 'manual', '8.8.8.8/32': 'manual'}), patch.object(g, 'print', create=True) as shown:
            self.run_main(['block'], state(), inspect_value=None)
        out = '\n'.join(c[0][0] for c in shown.call_args_list)
        self.assertIn('2600:1234::/32  manual', out); self.assertIn('8.8.8.8  manual', out)

    def test_unban_names_a_mistyped_address(self):
        with self.assertRaisesRegex(ValueError, "invalid IP address: 'xyz'"): g.unban_ip('xyz')

    def test_a_dead_name_elsewhere_does_not_matter(self):
        s = state(target_spec='dead.lan', target6_spec='dead6.lan', enabled=False, allows=())
        s['rules'].append({**state('off')['rules'][0], 'id': 2, 'port': 7000, 'profile': 'B', 'enabled': False}); s['next_id'] = 3; s['reserved'].append(['tcp', 7000])
        with patch.object(g.socket, 'getaddrinfo', side_effect=OSError('down')), redirect_stderr(io.StringIO()):
            for argv in (['add', 'tcp', '7777', '192.168.1.9'], ['retarget', 'B', '192.168.1.7'], ['retarget', 'MC', '192.168.1.7'], ['ipv6', 'MC', 'off']):
                with self.subTest(argv): self.run_main(argv, copy.deepcopy(s), inspect_value=live_for(s, TS))
            with self.assertRaisesRegex(ValueError, 'dead.lan'): self.run_main(['refresh'], copy.deepcopy(s), inspect_value=live_for(s, TS))

    def test_refresh_follows_target6_and_ipv4_does_not_depend_on_it(self):
        def lookup(six):
            def f(name, port, family, kind):
                if family == socket.AF_INET6 and not six: raise OSError('down')
                return [(0, 0, 0, '', (six if family == socket.AF_INET6 else '192.168.1.7', 0))]
            return f
        s = state(target_spec='box', target6_spec='box', enabled=False)
        with patch.object(g.socket, 'getaddrinfo', lookup('fd00::77')): r = g.refresh_targets(s, {})['rules'][0]
        self.assertEqual((r['target'], r['target6']), ('192.168.1.7', 'fd00::77'))
        with patch.object(g.socket, 'getaddrinfo', lookup(None)), redirect_stderr(io.StringIO()) as err: r = g.refresh_targets(s, {})['rules'][0]
        self.assertEqual((r['target'], r['target6']), ('192.168.1.7', 'fd00::10')); self.assertIn('target6 not refreshed', err.getvalue())

    def test_retarget(self):
        s = state(enabled=False)
        with redirect_stderr(io.StringIO()) as err: r = g.retarget(s, 'MC', '192.168.1.7', {})['rules'][0]
        self.assertEqual((r['target'], r['target6']), ('192.168.1.7', 'fd00::10')); self.assertIn('still goes to fd00::10', err.getvalue())
        self.assertEqual(g.retarget(s, 'MC', '192.168.1.7', {}, 'fd00::9')['rules'][0]['target6'], 'fd00::9')
        for config in ({}, {'default_target': '192.168.1.99'}):  # the new IPv6 address alone: IPv4 stays where it is
            r = g.retarget(s, 'MC', None, config, 'fd00::9')['rules'][0]; self.assertEqual((r['target'], r['target6']), (s['rules'][0]['target'], 'fd00::9'))
            out = self.run_main(['retarget', 'MC', '--target6', 'fd00::9'], copy.deepcopy(s), inspect_value=live_for(s, TS), config_text=json.dumps(config))[1]['s']['rules'][0]
            self.assertEqual((out['target'], out['target6']), (s['rules'][0]['target'], 'fd00::9'))
        with self.assertRaisesRegex(ValueError, '--target'): g.retarget(s, 'MC', None, {})
        with self.assertRaisesRegex(ValueError, 'no use'): g.retarget(state('off', enabled=False), 'MC', '192.168.1.7', {}, 'fd00::9')

    def test_ipv6_trouble_does_not_stop_ipv4(self):
        s = state()
        with patch.object(g, 'check_routes'), patch.object(g, 'check_routes6', lambda rules, s: ['no route'] if rules else []), patch.object(g, 'checked_batch', return_value=''), \
             patch.object(g, 'save') as save, patch.object(g, 'dump_set_elements', return_value={}), patch.object(g, 'run'), patch.object(g, 'set_elements', return_value={}), patch.object(g, 'update_relay'):
            with redirect_stderr(io.StringIO()) as err: g.commit(s, TS, None, before6={1: g.rule_state6(s['rules'][0])})
            self.assertIn('no route', err.getvalue()); save.assert_called_once(); save.reset_mock()
            with self.assertRaisesRegex(RuntimeError, 'Nothing was changed'): g.commit(s, TS, None, before6={1: (False, 'on', 'fd00::10')})
            save.assert_not_called()

    def test_full_disk(self):
        s = state()
        with patch.object(g, 'check_routes'), patch.object(g, 'check_routes6', return_value=[]), patch.object(g, 'checked_batch', return_value='X'), patch.object(g, 'save', side_effect=OSError(28, 'full')), \
             patch.object(g, 'dump_set_elements', return_value={}), patch.object(g, 'run') as run, patch.object(g, 'set_elements', return_value={}), patch.object(g, 'update_relay'):
            with self.assertRaisesRegex(RuntimeError, 'Nothing was changed'): g.commit(s, TS, None)
            run.assert_not_called()
            with tempfile.TemporaryDirectory() as tmp, patch.object(g, 'DB', Path(tmp)/'rules.json'):
                self.assertIsInstance(g.commit(s, TS, None, check=False), OSError); run.assert_called_once()  # stopping goes on
                g.DB.write_text(json.dumps(s, indent=9) + ' ' * 99); s['rules'][0]['enabled'] = False; s['allows'] = []
                self.assertIsNone(g.commit(s, TS, None, check=False)); self.assertEqual(json.loads(g.DB.read_text()), s)  # saved in the space it had

    def test_routes(self):
        def routes(route):
            def check(far=False, **rule):
                with patch.object(g, 'run', lambda argv: json.dumps([route])), patch.object(g.Path, 'exists', lambda p: True), patch.object(g.Path, 'read_text', lambda p, **k: '1'):
                    return g.check_routes6(state(**rule)['rules'], {'allow_global_targets': far})
            return check
        self.assertEqual(routes({'dev': 'eth0', 'prefsrc': 'fd00::1'})(), [])
        self.assertIn('directly', routes({'dev': 'eth0', 'gateway': 'fe80::1'})(target6='2600::1')[0]); self.assertEqual(routes({'dev': 'eth0', 'gateway': 'fe80::1'})(far=True, target6='2600::1'), [])
        self.assertIn('directly', routes({'dev': 'tailscale0'})()[0]); self.assertIn('itself', routes({'type': 'local', 'dev': 'lo'})()[0])
        self.assertIn('must route via', routes({'dev': 'eth0'})(target6='fd7a:115c:a1e0::2')[0]); self.assertEqual(routes({'dev': 'tailscale0'})(target6='fd7a:115c:a1e0::2'), [])
        self.assertEqual(g.check_routes6(state('off')['rules'], {}), [])

    def test_counters(self):
        rule = lambda chain, right: {'rule': {'chain': chain, 'expr': [{'match': {'left': {'payload': {'field': 'saddr'}}, 'right': right}}, {'match': {'left': {'meta': {'key': 'l4proto'}}, 'right': 'tcp'}},
                 {'match': {'left': {'ct': {'key': 'proto-dst'}}, 'right': 25565}}, {'match': {'left': {'&': [{'payload': {'field': 'saddr'}}, 'x']}, 'right': '@allowed'}}, {'counter': {'packets': 7}}, {'accept': None}]}}
        self.assertEqual(g.allow_counters([rule('input', {'prefix': {'addr': '2600:a:0:1::', 'len': 64}}), rule('forward', '8.8.8.8')]), {(A, 'tcp', 25565): 7, ('8.8.8.8', 'tcp', 25565): 7})


class Relay(unittest.TestCase):
    """The converter itself, over loopback. Skipped where IPv6 is unavailable."""
    def setUp(self):
        try:
            with socket.socket(socket.AF_INET6) as s: s.bind(('::1', 0))
        except OSError: self.skipTest('no IPv6 here')

    def test_tcp_and_udp(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o755); path = Path(tmp)/'relay.json'
            free = [socket.create_server(('::1', 0), family=socket.AF_INET6) for _ in range(3)]; P1, P2, P3 = (x.getsockname()[1] for x in free)
            for x in free: x.close()
            tcp = socket.create_server(('127.0.0.1', 0)); udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); udp.bind(('127.0.0.1', 0))
            def echo():
                while True:
                    c, _ = tcp.accept(); data = b''
                    while x := c.recv(65536): data += x
                    c.sendall(data[::-1]); c.close()  # only after the other side has finished
            def echo_udp():
                while True: d, a = udp.recvfrom(65535); udp.sendto(d + b'!', a)
            for f in (echo, echo_udp): threading.Thread(target=f, daemon=True).start()
            write = lambda x: (path.write_text(json.dumps({k: [*v, '::1'] for k, v in x.items()})), path.chmod(0o644))
            write({'tcp:%d' % P1: list(tcp.getsockname()), 'udp:%d' % P1: list(udp.getsockname()), 'tcp:%d' % P2: ['127.0.0.1', 1]})
            code = f"import importlib.machinery as m; g=m.SourceFileLoader('g',{str(base.ROOT/'game-share')!r}).load_module(); g.run_relay({str(path)!r})"
            p = subprocess.Popen([sys.executable, '-B', '-W', 'ignore', '-c', code], stderr=subprocess.PIPE, text=True); self.addCleanup(p.stderr.close); self.addCleanup(p.wait); self.addCleanup(p.kill)
            for _ in range(100):
                try: c = socket.create_connection(('::1', P1), 5); break
                except OSError: time.sleep(0.1)
            data = os.urandom(300000); c.sendall(data); c.shutdown(socket.SHUT_WR); got = b''
            while x := c.recv(65536): got += x
            self.assertEqual(got, data[::-1]); c.close()
            u = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM); self.addCleanup(u.close); u.settimeout(5); u.connect(('::1', P1))
            for size in (0, 1, 1200, 9000): u.send(b'x'*size); self.assertEqual(u.recv(65535), b'x'*size + b'!')
            with socket.create_connection(('::1', P2), 5) as bad: self.assertEqual(bad.recv(1), b'')  # server down: closed, not hanging
            # The port is taken away: both sides end at once, even if the server ignores a half close.
            fds = lambda: len(os.listdir(f'/proc/{p.pid}/fd')); write({'tcp:%d' % P1: list(tcp.getsockname())}); time.sleep(1); before = fds()
            deaf = socket.create_server(('127.0.0.1', 0)); write({'tcp:%d' % P3: list(deaf.getsockname()), 'tcp:%d' % P1: list(tcp.getsockname())}); time.sleep(1)
            c = socket.create_connection(('::1', P3), 5); c.sendall(b'x'); held = deaf.accept()[0]; held.settimeout(5); self.assertEqual(held.recv(9), b'x')
            write({'tcp:%d' % P1: list(tcp.getsockname())}); time.sleep(1); self.assertEqual(fds(), before); write({}); time.sleep(1); deaf.close(); held.close(); c.close()
            self.assertRaises(OSError, socket.create_connection, ('::1', P1), 5)
            write({'tcp:%d' % P1: list(tcp.getsockname())}); time.sleep(1); socket.create_connection(('::1', P1), 5).close()


class Bot(base.BotHttpTests):
    """The link page for a profile that serves IPv6."""
    V6 = '2600:a:0:1::9'
    def ask(self, url, ip, data=None):
        import urllib.error, urllib.request
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers={'X-Forwarded-For': ip}), timeout=5) as r: return r.status, r.read().decode()
        except urllib.error.HTTPError as e: return e.code, e.read().decode()
    def with_bot(self, body, ipv6='to-v4', **kw):
        self.run_bot(body, trust_forwarded_for=True, top={'profiles': {'MC': {'preset': 'p', 'ipv6': ipv6}}}, **kw)
    @staticmethod
    def link(invoke): return invoke('allow', profile='MC').split(': ', 1)[1].strip('<>')
    def allowed(self, calls): return [c['ip'] for c in calls if c['op'] == 'allow']

    def test_ipv6_visitor_is_allowed_by_what_is_seen(self):
        def body(invoke, calls, cfg):
            url = self.link(invoke); code, page = self.ask(url, self.V6)
            self.assertEqual(code, 200); self.assertIn('api.ipify.org', page); self.assertNotIn('noscript', page)
            self.assertEqual(self.ask(url, self.V6, b'ip=')[0], 200); self.assertEqual(self.allowed(calls), [A])
        self.with_bot(body)

    def test_both_addresses(self):
        for seen, data, other in ((self.V6, b'ip=9.9.9.9', 'api.ipify'), ('9.9.9.9', b'ip6=2600%3Aa%3A0%3A1%3A%3A9', 'api6.ipify')):
            def body(invoke, calls, cfg):
                url = self.link(invoke); self.assertIn(other, self.ask(url, seen)[1])
                self.assertEqual(self.ask(url, seen, data)[0], 200); self.assertEqual(set(self.allowed(calls)), {A, '9.9.9.9'})
                saved = json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']['7:MC']; self.assertEqual((saved['ip'], saved['ips']), ('9.9.9.9', ['9.9.9.9', A]))
                invoke('unallow'); self.assertEqual({c['ip'] for c in calls if c['op'] == 'revoke'}, {A, '9.9.9.9'})
            self.with_bot(body)

    def test_a_reported_address_never_replaces_the_seen_one(self):
        def body(invoke, calls, cfg):
            for data in (b'ip=9.9.9.9', b'ip6=fd00::1', b'ip6=9.9.9.9', b'ip6=x'):
                self.assertEqual(self.ask(self.link(invoke), '8.8.8.8', data)[0], 200)
            self.assertEqual(self.allowed(calls), ['8.8.8.8']*4)
        self.with_bot(body, rate_limit={'max': 9})

    def test_lookup_can_be_turned_off(self):
        def body(invoke, calls, cfg):
            url = self.link(invoke); self.assertNotIn('<script', self.ask(url, '8.8.8.8')[1]); self.assertNotIn('<script', self.ask(url, self.V6)[1])
        self.with_bot(body, ipv6_lookup=False, ipv4_lookup=False)

    def test_one_working_address_is_enough(self):
        def body(invoke, calls, cfg):
            self.assertEqual(self.ask(self.link(invoke), self.V6, b'ip=9.9.9.9')[0], 200)
            self.assertEqual(json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']['7:MC']['ips'], ['9.9.9.9'])
        self.with_bot(body, answers={'allow': lambda req: (1 if ':' in req['ip'] else 0, '')})

    def test_a_failed_second_address_is_mentioned(self):
        import types
        said = []
        async def send(text): said.append(text)
        def body(invoke, calls, cfg):
            self.rounds(1, during=lambda: self.ask(self.link(invoke), '9.9.9.9', b'ip6=2600:b::1'), channel=types.SimpleNamespace(send=send))
        self.with_bot(body, notify_channel_id=11, answers={'allow': lambda req: (1 if ':' in req['ip'] else 0, '')})
        self.assertIn('<@7> 9.9.9.9 を MC に許可しました（2600:b::/64 は許可できませんでした', said[-1])

    def test_revoke_does_not_ban_an_address_the_player_only_named(self):
        def body(invoke, calls, cfg):
            import types
            self.assertEqual(self.ask(self.link(invoke), '9.9.9.9', b'ip6=2600:b::1')[0], 200)
            invoke('revoke', user=types.SimpleNamespace(id=7, mention='x'))
            self.assertEqual({(c['ip'], c.get('own', False)) for c in calls if c['op'] == 'revoke'}, {('9.9.9.9', False), ('2600:b::/64', True)})
        self.with_bot(body)

    def test_revoke_does_not_ban_a_named_address_that_was_allowed_alone(self):
        import types
        def body(invoke, calls, cfg):
            self.assertEqual(self.ask(self.link(invoke), self.V6, b'ip=9.9.9.9')[0], 200); invoke('revoke', user=types.SimpleNamespace(id=7, mention='x'))
            self.assertEqual([(c['ip'], c.get('own', False)) for c in calls if c['op'] == 'revoke'], [('9.9.9.9', True)]); self.assertIn('あと60分', invoke('allow', profile='MC'))
        self.with_bot(body, answers={'allow': lambda req: (1 if ':' in req['ip'] else 0, '')})  # its own address failed
        self.with_bot(body, ipv6='off')

    def test_revoke_while_the_link_is_being_redeemed(self):
        import types
        for rc, said, left in ((0, '1件取り消しました', [('9.9.9.9', False), ('2600:b::/64', True)]), (1, '0件取り消しました', [])):
            def body(invoke, calls, cfg):
                url = self.link(invoke); answer = []
                t = threading.Thread(target=lambda: answer.append(self.ask(url, '9.9.9.9', b'ip6=2600:b::1')[0])); t.start()
                while not self.allowed(calls): time.sleep(0.01)  # the first of two allows is running
                self.assertEqual(invoke('revoke', user=types.SimpleNamespace(id=7, mention='x')), said); t.join()
                self.assertEqual(len(self.allowed(calls)), 2); self.assertEqual([(c['ip'], c.get('own', False)) for c in calls if c['op'] == 'revoke'], left)
                saved = json.loads((cfg.parent/'bot-tokens.json').read_text()); self.assertEqual((saved['granted'], saved['tokens']), ({}, {}))
                self.assertEqual(self.ask(url, '9.9.9.9', b'')[0], 403)  # a failed redeem gives the link back, but not after this
            self.with_bot(body, answers={'allow': (rc, '')})

    def test_after_a_revoke_there_is_no_way_back_in_over_the_other_address(self):
        import types
        def body(invoke, calls, cfg):
            self.ask(self.link(invoke), '9.9.9.9', b'ip6=2600:b::1'); invoke('revoke', user=types.SimpleNamespace(id=7, mention='x'))
            self.assertIn('あと60分', invoke('allow', profile='MC')); self.assertIn('?token=', invoke('allow', uid=8, profile='MC'))
            self.assertEqual(list(json.loads((cfg.parent/'bot-tokens.json').read_text())['revoked']), ['7'])
        self.with_bot(body)
        for left, refused in ((900, True), (-5, False)):  # after a restart of the bot
            self.with_bot(lambda invoke, calls, cfg: self.assertEqual('あと15分' in invoke('allow', profile='MC'), refused), saved={'tokens': {}, 'revoked': {'7': time.time() + left}})
        for bad in ([1], {'7': 'x'}, 5): self.with_bot(lambda invoke, calls, cfg: self.assertIn('?token=', invoke('allow', profile='MC')), saved={'tokens': {}, 'revoked': bad})

    @staticmethod
    def grant(*ips, **more): return {'ip': ips[0], 'ips': list(ips), 'issued': 1, 'expires': 2**40, **more}
    def during_revoke(self, start, then):
        """Runs then() while the helper call of the first revoke hangs."""
        begun, go, real = threading.Event(), threading.Event(), g.subprocess.run
        def slow(argv, **kw):
            if json.loads(kw['input'])['op'] == 'revoke' and not begun.is_set(): begun.set(); go.wait(9)
            return real(argv, **kw)
        with patch.object(g.subprocess, 'run', slow):
            t = threading.Thread(target=start); t.start(); self.assertTrue(begun.wait(5))
            try: then()
            finally: go.set(); t.join()

    def test_after_a_revoke_no_link_whatever_was_allowed(self):
        import types
        for revoke in (True, False):  # only the address it was opened from: the other one is not known, and not banned
            def body(invoke, calls, cfg):
                self.ask(self.link(invoke), self.V6, b'ip=')
                invoke('revoke', user=types.SimpleNamespace(id=7, mention='x')) if revoke else invoke('unallow')
                self.assertEqual('あと60分' in invoke('allow', profile='MC'), revoke)
            self.with_bot(body)

    def test_no_link_while_a_revoke_is_running(self):
        import types
        def body(invoke, calls, cfg):
            self.during_revoke(lambda: invoke('revoke', user=types.SimpleNamespace(id=7, mention='x')), lambda: self.assertIn('あと60分', invoke('allow', profile='MC')))
        self.with_bot(body, saved={'tokens': {}, 'granted': {'7:MC': self.grant('9.9.9.9'), '7:PW': self.grant('8.8.4.4', reported='8.8.4.4')}})

    def test_a_link_handed_out_just_before_a_revoke_is_dead(self):
        kept = {}
        def first(invoke, calls, cfg): kept['url'] = self.link(invoke); kept['saved'] = json.loads((cfg.parent/'bot-tokens.json').read_text())
        self.with_bot(first)
        for revoked, code in ({}, 200), ({'7': time.time() + 900}, 403):
            def second(invoke, calls, cfg):
                base_url = self.link(lambda name, **kw: invoke(name, uid=8, **kw)).split('/', 3)[:3]
                self.assertEqual(self.ask('/'.join([*base_url, kept['url'].split('/', 3)[3]]), '9.9.9.9', b'')[0], code); self.assertEqual(self.allowed(calls), ['9.9.9.9'] if code == 200 else [])
            self.with_bot(second, saved={**kept['saved'], 'revoked': revoked})

    def test_what_is_allowed_during_unallow_is_not_forgotten(self):
        def body(invoke, calls, cfg):
            self.during_revoke(lambda: invoke('unallow'), lambda: self.assertEqual(self.ask(self.link(invoke), '9.9.9.10', b'')[0], 200))
            self.assertEqual(json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']['7:MC']['ip'], '9.9.9.10')
        self.with_bot(body, ipv6='off', saved={'tokens': {}, 'granted': {'7:MC': self.grant('9.9.9.9')}})

    def test_naming_the_address_of_someone_else_does_not_cut_them_off(self):
        import types
        def body(invoke, calls, cfg):
            invoke('revoke', user=types.SimpleNamespace(id=7, mention='x')); self.assertEqual([c['ip'] for c in calls if c['op'] == 'revoke'], left)
            self.assertEqual(list(json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']), ['8:MC'])
        for reported, left in (({'reported': '9.9.9.9'}, [A]), ({}, ['9.9.9.9', A])):  # one it was seen with ends for everybody
            self.with_bot(body, saved={'tokens': {}, 'granted': {'7:MC': self.grant('9.9.9.9', A, **reported), '8:MC': self.grant('9.9.9.9')}})

    def test_profile_that_is_off_is_mentioned(self):
        def body(invoke, calls, cfg):
            self.assertIn('今 OFF', self.ask(self.link(invoke), '9.9.9.9', b'')[1])
        self.with_bot(body, ipv6='off', answers={'allow': (0, 'PROFILE-OFF\nOK: allow\n')})

    def test_partial_revoke_keeps_what_failed(self):
        saved = {'tokens': {}, 'granted': {'7:MC': {'ip': '9.9.9.9', 'ips': ['9.9.9.9', A], 'issued': 1, 'expires': 2**40}}}
        def body(invoke, calls, cfg):
            invoke('unallow'); left = json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']['7:MC']; self.assertEqual((left['ip'], left['ips']), (A, [A]))
        self.with_bot(body, saved=saved, answers={'revoke': lambda req: (1 if ':' in req['ip'] else 0, '')})

    def test_someone_else_in_the_same_network_keeps_playing(self):
        grant = lambda *ips: {'ip': ips[0], 'ips': list(ips), 'issued': 1, 'expires': 2**40}
        saved = {'tokens': {}, 'granted': {'7:MC': grant('9.9.9.9', A), '8:MC': grant('9.9.9.10', A)}}
        def body(invoke, calls, cfg):
            invoke('unallow'); self.assertEqual([c['ip'] for c in calls if c['op'] == 'revoke'], ['9.9.9.9'])
        self.with_bot(body, saved=saved)

    def renewal(self, live, counters=((), ()), ips=('9.9.9.9', A), member=True):
        """Two rounds for a grant of these addresses: (renewed addresses, grant afterwards)."""
        now = int(time.time()); samples = [json.dumps(x) for x in counters]; out = []
        answers = {'allows': (0, ''.join(f'MC {ip} until {now + left} ({left}s left)\n' for ip, left in live.items())), 'profiles': (0, 'MC: 1/1 saved ON\n'),
                   'counters': lambda req: (0, samples.pop(0) if samples else '[]')}
        def body(invoke, calls, cfg):
            self.rounds(2, [self.member(status='online')] if member else []); invoke('allow', profile='MC')
            out.append(({c['ip'] for c in calls if c['op'] == 'renew'}, json.loads((cfg.parent/'bot-tokens.json').read_text())['granted'].get('7:MC')))
        self.with_bot(body, answers=answers, saved={'tokens': {}, 'granted': {'7:MC': {'ip': ips[0], 'ips': ips, 'issued': now - 60, 'expires': now + 600}}}); return out[0]

    def test_renewal_covers_both_addresses(self):
        self.assertEqual(self.renewal({'9.9.9.9': 600, A: 600})[0], {'9.9.9.9', A})
        renewed, grant = self.renewal({A: 600}); self.assertEqual((renewed, grant['ip'], grant['ips']), ({A}, A, [A]))  # the other one was lost
        self.assertEqual(self.renewal({'9.9.9.9': 600, A: 600}, member=False)[0], set())
        self.assertEqual(self.renewal({'9.9.9.9': 600, A: 600}, [[['MC', A, 'udp', 1]], [[A, 'udp', 1, 5]]], member=False)[0], set())
        played = [[[A, 'udp', 25565, 5]], [[A, 'udp', 25565, 500]]]
        self.assertEqual(self.renewal({'9.9.9.9': 600, A: 600}, played, member=False)[0], {'9.9.9.9', A})
        now = int(time.time()); samples = [json.dumps(x[0]) for x in ([[[A, 'udp', 25565, 5]]], [[[A, 'udp', 25565, 9]]], [[[A, 'udp', 25565, 9]]], [[[A, 'udp', 25565, 9]]])]
        answers = {'allows': (0, f'MC {A} until {now + 600} (600s left)\n'), 'profiles': (0, 'MC: 1/1 saved ON\n'), 'counters': lambda req: (0, samples.pop(0) if samples else '[]')}
        def body(invoke, calls, cfg): self.rounds(4); self.assertEqual(sum(c['op'] == 'renew' for c in calls), 3)  # an even flow of packets counts as well
        self.with_bot(body, answers=answers, saved={'tokens': {}, 'granted': {'7:MC': {'ip': A, 'issued': now - 60, 'expires': now + 600}}})
        grant = self.renewal({'9.9.9.9': -5, A: 600}, member=False)[1]; self.assertIsNotNone(grant); self.assertGreater(grant['expires'], time.time())  # the longer one counts

    def test_link_local_visitor_can_still_report(self):
        def body(invoke, calls, cfg):
            url = self.link(invoke); self.assertEqual(self.ask(url, 'fe80::1%eth0')[0], 200)
            self.assertEqual(self.ask(url, 'fe80::1%eth0', b'ip=9.9.9.9')[0], 200); self.assertEqual(self.allowed(calls), ['9.9.9.9'])
        self.with_bot(body)

    def test_damaged_grants(self):
        for ips in (5, 'x', {}, None, [5, None]):
            self.assertIn(g.grant_ips({'ip': '9.9.9.9', 'ips': ips}), (['9.9.9.9'], []))

    def test_public_ip_command(self):
        def body(invoke, calls, cfg):
            for ip, key in (('2600:9::1', 'public_ip6'), ('9.9.9.9', 'public_ip')):
                invoke('public-ip', ip=ip); self.assertEqual([(c['key'], c['value']) for c in calls if c['op'] == 'config-set'][-1], (key, ip))
            n = len(calls)
            for bad in ('fd00::1', 'fe80::1', '2600::/64', '10.0.0.1', 'x:y'): self.assertIn('グローバルIP', invoke('public-ip', ip=bad))
            self.assertEqual(len(calls), n)
        self.with_bot(body)

    def test_replaced_addresses_are_taken_back(self):
        saved = {'tokens': {}, 'granted': {'7:MC': {'ip': '9.9.9.9', 'ips': ['9.9.9.9', A], 'issued': 1, 'expires': 2**40}}}
        def body(invoke, calls, cfg):
            self.assertEqual(self.ask(self.link(invoke), '9.9.9.9', b'ip6=2600:b::1')[0], 200)
            self.assertEqual([c['ip'] for c in calls if c['op'] == 'unallow'], [A])
        self.with_bot(body, saved=saved)

    def test_limits_count_a_household(self):
        def body(invoke, calls, cfg):
            url = self.link(invoke)
            for n in range(30): self.ask(url + 'x', f'2600:a:0:1::{n + 1:x}')
            self.assertEqual(self.ask(url, '2600:a:0:1::ffff')[0], 429); self.assertEqual(self.ask(url, '2600:a:0:2::1')[0], 200)
        self.with_bot(body)

    def test_profiles_shows_the_ipv6_address(self):
        listing = 'ID SAVED\n1    ON     tcp    25565 -> 192.168.1.100:25565  MC / Game\n  #1 IPv6: to-v4 (this host converts to IPv4)\n'
        def body(invoke, calls, cfg):
            text = invoke('profiles'); self.assertIn('MC: 9.9.9.1:25565 (tcp) ON', text); self.assertIn('IPv6: [2600:9::1]:25565', text)
        self.with_bot(body, answers={'list': (0, listing)}, public_ip='9.9.9.1', public_ip6='2600:9::1')

    def test_mapped_peer_of_a_dual_stack_socket(self):
        self.assertEqual(g.http_client_ip({}, '::ffff:8.8.8.8', False), '8.8.8.8'); self.assertEqual(g.http_client_ip({}, '2600::1', False), '2600::1')
        self.assertEqual(g.unmapped('::ffff:808:808'), '8.8.8.8'); self.assertEqual(g.unmapped('x'), 'x')

# Only the tests above, not the inherited ones again.
for _name in ('rounds', 'member', 'guild'): setattr(Bot, _name, vars(base.BotBehaviourTests)[_name])
for _name in dir(base.BotHttpTests):
    if _name.startswith('test_') and _name not in vars(Bot): setattr(Bot, _name, None)


class Helper(unittest.TestCase):
    def test_the_root_side_picks_the_destination_by_family(self):
        config = {'profiles': {'MC': {'preset': 'p', 'ipv6': 'to-v4'}}, 'discord': {'public_ip': '9.9.9.1', 'public_ip6': '2600:9::1'}}
        for ip, key, here in (('2600:a:0:1::9', A, '2600:9::1'), ('8.8.8.8', '8.8.8.8', '9.9.9.1')):
            seen = []
            with patch.object(g, 'read_config', return_value=config), patch.object(g.subprocess, 'run', lambda argv, **k: seen.append(argv) or argparse.Namespace(stdout='', stderr='', returncode=0)):
                g.bot_helper('x', json.dumps({'op': 'allow', 'profile': 'MC', 'ip': ip}))
            self.assertIn(key, seen[0]); self.assertEqual(seen[0][seen[0].index('--daddr') + 1], here)

    def test_locking_public_ip_locks_both(self):
        self.assertTrue(g.discord_locked({'locked': ['public_ip']}, 'public_ip6')); self.assertFalse(g.discord_locked({'locked': ['public_ip6']}, 'public_ip'))

    def test_public_ip6_setting(self):
        ok = g.DISCORD_SETTABLE['public_ip6']; self.assertTrue(ok('2600:9::1'))
        for bad in ('9.9.9.1', 'fd00::1', '2600:9::/64', '2600:09::1', None, 5): self.assertFalse(ok(bad))


if __name__ == '__main__': unittest.main()
