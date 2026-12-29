# テスト

開発時のテストと、導入後の外部からの確認です。

```sh
sh test.sh
```

単体・回帰テストと CLI スモークテストを実行します。必要なのは Python 3 だけです。root は不要です。

結合テストは root が必要です。隔離したネットワーク名前空間に Pi、LAN 側ホスト、友人役、インターネット側ホストを作り、実際の nftables と TCP/UDP 通信で確認します。

確認するのは転送、OFF、TTL 期限切れ、再起動後の復旧、公開 allow、BAN、blocklist の復元です。ホストのネットワークや `/var/lib/game-share`、`/etc/game-share` には触れません。

Tailscale 本体と Node Sharing は再現しません。

```sh
sudo sh tests/integration_netns.sh
# 一部だけ: GSIT_ONLY=core / public / relay / conflict / compat / paths / permanent / lists / matrix / robust / damaged / random / ipv6 / convert（同時に実行できます）
sudo env GSIT_ONLY=public sh tests/integration_netns.sh
```

`random` は、複数プロファイル・公開・Tailscale・BAN・再起動・ホスト側ファイアウォールをランダムに組み合わせ、操作のたびに実際の通信の結果を、仕様だけから書いたモデル（`tests/random_states.py`）と照合します。`GSIT_SEED` で同じ操作を再現し、`GSIT_STEPS` で長くできます。

`ipv6` は IPv6 のままの転送、`convert` は IPv4 への変換の確認です。IPv6 が無効なカーネルでは、この 2 つと `random` の IPv6 の分は自動で飛ばします。遅い機械では `GSIT_SLOW=2` のように待ち時間を延ばせます。

## 外部からの確認

導入後の最初の確認用です。クラウド側のファイアウォールや実際の回線、bot の動作は、外からしか確かめられません。友人側の端末（Tailscale と VPN は切る）に `tests/external_check.py` を 1 つコピーして実行します。必要なのは Python 3.8 以上だけです。

```sh
python external_check.py games.example.com --game tcp/25565 --game udp/19132 --unallow
```

許可前は閉じている、URL を開いてボタンを押すと繋がる、使っていないポートは閉じている、`/unallow` で再び閉じる、の順に確認します。

IPv6 の確認は `--ipv6` を付けます。その端末が IPv6 で外につながることが条件です。

- 自分が管理しているサーバーだけに使ってください。
- ドメインが Cloudflare などのプロキシを通る場合は、ドメインの代わりにサーバーのグローバル IP を指定してください。
- UDP は、ゲームが問い合わせに応答しない場合「?」になります。実際のゲームで確認してください。
