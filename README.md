# game-share 7.0

自宅の LAN にあるゲームサーバーへ、友人だけを TCP/UDP の転送で通すツールです。Linux の nftables を使います。IPv4 が基本で、IPv6 はプロファイルごとに有効にできます。

| `mode` | 友人の接続方法 | 向いている場合 |
|---|---|---|
| `tailscale` | Tailscale の Node Sharing | 友人も Tailscale を使える |
| `public` | グローバル IP。許可した IP だけ通す | 友人に何も入れてもらえない |
| `both`（既定） | 両方 | 併用する |

`public` と `both` では、友人が Discord bot の `/allow` から自分の IP を許可できます。

## 導入

```sh
sudo sh install.sh --dry-run        # 何をするか確認
sudo sh install.sh                  # bot も使う場合は --bot を付ける
sudo vi /etc/game-share/config.json
sudo game-share validate-config
sudo game-share sync-config         # 設定を反映。前の版からの更新では、先に sudo game-share apply
sudo game-share doctor
```

Debian／Ubuntu（systemd）と Alpine（OpenRC）に対応しています。更新も同じスクリプトです。手動での導入、更新、アンインストールは [INSTALL.md](docs/INSTALL.md) を参照してください。

### 適用する前に

- **SSH のポートは登録しないでください。** 登録したポートは、OFF や削除の後もこのホスト自身のサービスへ届かなくなります（[解放の方法](docs/USAGE.md#予約ポートの解放)）。
- **`public`／`both` でポートを登録すると、インターネット側からの IPv6 は、許可した友人のゲーム通信を除いて全ポート drop します。** IPv6 で SSH している場合は切れるので、IPv4 か Tailscale で接続してください。
- **登録していないポートは閉じません。** 公開ホストでは、[既定 drop のファイアウォール](docs/INSTALL.md#既定-drop-のファイアウォール公開ホストでは必須)を必ず設定してください。
- 公開ホストでは、管理元や DNS の IP を `discord.ignore_ips` に入れてください（[公開ホストでの注意](docs/PROTECTION.md#公開ホストでの注意)）。

## 使い方

```sh
game-share presets minecraft                                              # ゲームを探す
sudo game-share create minecraft-java --name Minecraft --target 192.168.1.100
sudo game-share on --profile Minecraft --ttl 3h                           # 3 時間だけ ON
sudo game-share list
sudo game-share off --profile Minecraft
sudo game-share suspend                                                   # すべて止める
sudo game-share tui                                                       # 画面で操作
sudo game-share discord-setup                                             # bot を使う場合: ユーザーやチャンネルを名前で選んで設定
```

`public` と `both` では、ON にしたうえで友人の IP を許可します。ON だけでは誰も接続できません。

```sh
sudo game-share allow Minecraft 203.0.113.5 --ttl 6h
sudo game-share allows
sudo game-share unallow Minecraft 203.0.113.5 --no-ban   # --no-ban なしでは 1 時間 BAN
```

### IPv6 でも遊べるようにする

ゲームによって IPv6 に対応しているかが違うため、プロファイルごとに選びます。既定は `off` です。

```json
"profiles": {
  "Minecraft": { "preset": "minecraft-java", "ipv6": "to-v4" },
  "Factorio":  { "preset": "factorio", "ipv6": "on", "target6": "fd00:1234::100" }
}
```

| `ipv6` | 動作 | 使う場面 |
|---|---|---|
| `"off"`（既定） | IPv6 は閉じたまま | 友人のゲームが IPv6 で接続できない |
| `"to-v4"` | このホストが IPv6 を IPv4 に変換する | ゲームサーバーが IPv4 だけで動いている。迷ったらこちら |
| `"on"` | IPv6 のままゲームサーバーへ転送する | ゲームサーバーが IPv6 で待ち受けている。`target6` にその IPv6 アドレスを書く |

どちらも、**友人のゲームが IPv6 の接続先を指定できること**が前提です。書いたら `sudo game-share sync-config` で反映します。友人の IPv6 は `/64`（家庭や端末ごとの単位）で許可します。

```sh
sudo game-share allow Minecraft 2400:1234:5678:9a00::5   # 2400:1234:5678:9a00::/64 を許可
sudo game-share ipv6 Minecraft off                       # config を使わずに切り替える場合
```

必要な準備と注意点は [NETWORK.md](docs/NETWORK.md#ipv6-で遊ぶ) を参照してください。

BAN とブロックリストの操作です。

```sh
sudo game-share unban 203.0.113.5              # BAN を解除
sudo game-share block 198.51.100.7             # ずっと拒否（--remove で外す）
sudo game-share update-blocklist               # 公開ブラックリストを更新（1 日 1 回程度、cron で）
sudo game-share blocklist-exempt 203.0.113.5   # 公開ブラックリストから外す
```

Tailscale で遊ぶ場合は、管理画面でこのホストを友人に Node Sharing し、Grants でゲーム用ポートだけを許可してください。

## 構成例: Cloudflare Tunnel を bot の前段に置く

友人が開く URL のページだけを Cloudflare Tunnel（`cloudflared`）で公開する例です。証明書の用意と、80／443 番の開放が要りません。

```text
/allow の URL:  友人 → Cloudflare → cloudflared → bot（127.0.0.1:8765）
ゲーム:         友人 → このホストのグローバル IP（Tunnel は通らない）
```

1. Cloudflare の管理画面で Tunnel を作り、表示されるコマンドをこのホストで実行します（[公式手順](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/)）。
2. Tunnel に「Published application」を追加します。ホスト名は `games.example.com`、Service URL は `http://127.0.0.1:8765` です。
3. `config.json` の `discord` を次のようにして、bot を再起動します。

   ```json
   "public_base_url": "https://games.example.com",
   "http_bind": "127.0.0.1",
   "http_port": 8765,
   "trust_forwarded_for": true,
   "client_ip_header": "CF-Connecting-IP"
   ```

`ipv6` が `off` のプロファイルでは、IPv6 で開いた友人の IP は、ブラウザが調べた IPv4 の自己申告になります（[仕組みと、避ける方法](docs/NETWORK.md#cloudflare-を通す場合)）。

友人にゲームの接続先として渡すのは、`games.example.com` ではなくグローバル IP です。設定ファイルで管理する方法などは [BOT.md](docs/BOT.md#cloudflare-tunnelcloudflared) を参照してください。

## 詳しい説明

| ファイル | 内容 |
|---|---|
| [INSTALL.md](docs/INSTALL.md) | 手動導入、ファイアウォール、更新、アンインストール |
| [USAGE.md](docs/USAGE.md) | TTL、alias、2 台での中継、長期間動かすとき、予約ポート、制約 |
| [BOT.md](docs/BOT.md) | Discord bot、webhook、HTTPS と Let's Encrypt |
| [PROTECTION.md](docs/PROTECTION.md) | BAN、ブロックリスト、レート制限、状態遷移図 |
| [CONFIG.md](docs/CONFIG.md) | `config.json` の全項目 |
| [NETWORK.md](docs/NETWORK.md) | 友人に伝えること、IPv6、IPoE や共有 IP の注意点 |
| [TESTING.md](docs/TESTING.md) | テストと、外部からの確認 |

## フォルダ

| 場所 | 中身 |
|---|---|
| `game-share` | 本体 |
| `install.sh`、`test.sh` | 導入と更新、テスト |
| `services/systemd/`、`services/openrc/` | 起動時フック、起動時ガード、bot、IPv6 変換のサービス |
| `services/legacy/` | 旧版が使っていた timer と logrotate の設定。今の版では使いません |
| `auth/` | bot 用の sudoers と doas |
| `data/` | ゲームのカタログ、クローラーの IP |
| `examples/` | 設定とファイアウォールの見本 |
| `tests/`、`docs/` | テスト、説明 |

## 制約

- 転送先は、既定では直接届く LAN の IP に限ります。
- ゲームのポート一覧には未確認の候補値を含みます。
- Raspberry Pi 実機での統合試験は未実施です。
