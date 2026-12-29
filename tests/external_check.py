#!/usr/bin/env python3
"""公開ホストの外部確認。友人側の端末（Tailscale と VPN は切る）で実行する。

  python external_check.py games.example.com --game tcp/25565 --game udp/19132
  python external_check.py games.example.com --ipv6 --game tcp/25565

1. 許可前: ゲームのポートが閉じている
2. ワンタイム URL を開き、ボタンを押す（手動）
3. 許可後: ゲームのポートへ繋がる
4. 使っていないはずのポートが閉じている
5. --unallow を付けた場合: /unallow 後に再び閉じる

自分が管理しているサーバーだけに使うこと。Python 3.8 以上だけで動く（管理者権限は不要）。
終了コード: 0 問題なし / 1 問題あり / 2 実行できない
"""
import argparse, ipaddress, socket, sys
from concurrent.futures import ThreadPoolExecutor

# 公開されていると危険か、公開する予定がないはずのポート。
# 80/443 はリバースプロキシが使うため含めない。
UNUSED = [21, 22, 23, 111, 2375, 3306, 3389, 5432, 5900, 6379, 8080, 8443, 8765, 27017]
# UDP は相手が返事をしないと開いているか分からない。よくある問い合わせを送る。
UDP_QUERIES = [
    b'\xff\xff\xff\xffTSource Engine Query\0',  # Steam 系 (A2S_INFO)
    b'\x01' + bytes(8) + bytes.fromhex('00ffff00fefefefefdfdfdfd12345678') + bytes(8),  # Minecraft 統合版
]


def port(text):
    proto, _, number = text.lower().partition('/')
    if proto not in ('tcp', 'udp') or not number.isdigit() or not 1 <= int(number) <= 65535:
        raise argparse.ArgumentTypeError('tcp/25565 や udp/19132 の形で指定してください')
    return proto, int(number)


def probe(ip, proto, number, timeout):
    """'open', 'refused' (閉じているが応答あり) or 'silent'."""
    with socket.socket(socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        try:
            s.connect((ip, number))
            if proto == 'udp':
                for query in UDP_QUERIES: s.send(query)
                s.recv(4096)
            return 'open'
        except (ConnectionRefusedError, ConnectionResetError):
            return 'refused'
        except OSError:  # timeout, unreachable
            return 'silent'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('host', help='サーバーのドメインかグローバル IP')
    ap.add_argument('--game', type=port, action='append', required=True, metavar='PROTO/PORT', help='許可で開くポート（複数可）')
    ap.add_argument('--closed', type=port, action='append', default=[], metavar='PROTO/PORT', help='閉じているはずのポートを追加')
    ap.add_argument('--unallow', action='store_true', help='最後に /unallow の動作も確認する')
    ap.add_argument('--ipv6', action='store_true', help='IPv6 で確認する（プロファイルの ipv6 が有効な場合）')
    ap.add_argument('--timeout', type=float, default=3, help='1 ポートの待ち時間（秒）')
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr): stream.reconfigure(errors='replace')

    family = socket.AF_INET6 if args.ipv6 or ':' in args.host else socket.AF_INET
    try: ip = socket.getaddrinfo(args.host, None, family, socket.SOCK_STREAM)[0][4][0]
    except OSError as e: print(f'名前解決できません: {args.host}: {e}', file=sys.stderr); return 2
    if not ipaddress.ip_address(ip).is_global:
        print(f'{ip} はグローバル IP ではないため、外部からの確認になりません。', file=sys.stderr); return 2
    print(f'対象: {args.host} ({ip})')

    problems, unknown = [], []
    def check(targets, want_open, hint):
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda t: probe(ip, *t, args.timeout), targets))
        for (proto, number), result in zip(targets, results):
            name = f'{proto}/{number}'
            if want_open and proto == 'udp' and result == 'silent':
                unknown.append(name); print(f'  ?   {name}: 応答なし。UDP では判定できないため、ゲームで接続して確認してください')
            elif (result == 'open') == want_open:
                # 閉じた UDP と、返事をしない UDP は外から区別できない。
                note = '応答なし' if proto == 'udp' and not want_open and result == 'silent' else {
                    'open': '接続できる', 'refused': '拒否', 'silent': '応答なし'}[result]
                print(f'  ok  {name}: {note}')
            else:
                problems.append(name); print(f'  NG  {name}: {"接続できない" if want_open else "開いている"}。{hint}')

    def pause(text):
        print(text + ' 終わったら Enter: ', end='', flush=True)
        if not sys.stdin.readline(): raise EOFError
        print()

    print('\n1. 許可前: 閉じていること')
    check(args.game, False, 'すでに許可済みなら /unallow 後にやり直してください。違うなら game-share に登録されていません')
    pause('\n2. この端末で、Discord の /allow の URL を開き、ボタンを押してください。')
    print('3. 許可後: 繋がること（ゲームサーバーは起動しておく）')
    check(args.game, True, 'ゲームサーバーの起動、クラウド側のファイアウォール、この端末と URL を開いた端末の IP が同じかを確認してください')
    print('\n4. 使っていないポート: 閉じていること')
    games = set(args.game)
    check([t for t in dict.fromkeys([('tcp', n) for n in UNUSED] + args.closed) if t not in games], False,
          '公開するつもりがなければ、ホストのファイアウォールで閉じてください')
    if args.unallow:
        pause('\n5. Discord で /unallow を実行してください。')
        check(args.game, False, '許可の取り消しが効いていません')
        print('もう一度遊ぶときは、/allow で新しい URL を発行してください。')

    if unknown: print('\n未確認（ゲームで接続して確認）: ' + ', '.join(dict.fromkeys(unknown)))
    print('\n結果: ' + ('問題あり: ' + ', '.join(dict.fromkeys(problems)) if problems else '問題は見つかりませんでした'))
    return 1 if problems else 0


if __name__ == '__main__':
    try: sys.exit(main())
    except (KeyboardInterrupt, EOFError): sys.exit('\n中断しました（すべては確認できていません）')
