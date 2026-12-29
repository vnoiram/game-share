# game-share 設定リファレンス（7.0）

`config.json` の全キーの説明です。見本は `examples/game-share-config.example.json` です。

既定の配置先は `/etc/game-share/config.json` で、権限は 600 にしてください。
bot を使う場合だけ、所有者 `root:game-share-bot`、権限 640 にします。
`--config` で別のファイルも指定できます。

未知のトップレベルキーはエラーになります。
変更後は `game-share validate-config` で確認してください。

プロファイルや mode、DoS BAN 対象ポートなどの反映には、原則として次が必要です。

```sh
sudo game-share sync-config
```

Discord bot の設定変更コマンドで変えた値は、config へ自動で書き戻されます。

## トップレベル

| キー | 型 | 必須 | 既定 | 意味 |
|---|---|---|---|---|
| `mode` | 文字列 | 任意 | `"both"` | 転送経路の切替。下記参照 |
| `default_target` | 文字列 | 任意 | なし | 転送先の既定値。ホスト名、IP、`hosts` のエイリアスのいずれか |
| `default_target6` | 文字列 | 任意 | なし | `"ipv6": "on"` のプロファイルの、IPv6 の転送先の既定値 |
| `hosts` | オブジェクト | 任意 | `{}` | 転送先エイリアス表 |
| `presets` | オブジェクト | 任意 | `{}` | カスタムプリセット（ポート定義） |
| `profiles` | オブジェクト | 任意 | `{}` | プロファイル定義 |
| `preset_file` | 文字列 | 任意 | 下記 | ゲームカタログ JSON のパス |
| `discord` | オブジェクト | bot 使用時のみ | `{}` | Discord bot と公開 allow の設定 |
| `dosban_ports` | 整数の配列 | 任意 | 管理ポート一式 | DoS BAN 対象に追加する TCP ポート（IPv4 のみ） |
| `dosban_profile_ports` | 真偽値 | 任意 | `true` | プロファイルのポートを DoS BAN 対象にするか |
| `dosban_rate_pps` | 整数 | 任意 | `200` | DoS BAN 判定レート（毎秒の新規接続数、burst は 2 倍） |
| `lan_ban_exempt` | 真偽値 | 任意 | `false` | LAN（ローカル IP）の通信を BAN・blocklist の対象外にするか |
| `block_crawlers` | 真偽値 | 任意 | `true` | 著名なクローラーの IP を全ポートで拒否するか |
| `allow_global_targets` | 真偽値 | 任意 | `false` | グローバル IP を転送先に許可するか（CGNAT は別条件、下記参照） |

トップレベルのキーは Discord から変更できません。すべてサーバー側設定です。

### `mode`

| 値 | 意味 |
|---|---|
| `"tailscale"` | Tailscale 経由の転送のみ。公開 allow は無効で、CLI `allow`、Discord `/allow`、webhook は拒否されます |
| `"public"` | 公開 allow のみ。Tailscale 向け DNAT は出ません |
| `"both"` | 両方有効。省略時もこの扱いです |

例:

```json
"mode": "both"
```

config を書き換えただけでは反映されません。`sync-config` が必要です。

### `default_target`

プロファイルや `create` / `add` で転送先を省略したときに使う値です。

IP リテラル、ホスト名、`hosts` のエイリアスのいずれかを書けます。
転送先は既定では RFC1918 の LAN アドレスに限定されます。グローバル IP は `allow_global_targets: true` の場合のみ指定できます。CGNAT（100.64.0.0/10、Tailscale IP）は `allow_global_targets` 不要ですが、`mode` が `both`／`public` の場合のみ選択でき、経路が tailscale0 経由でなければ拒否します。

```json
"default_target": "games"
```

転送先がどこにも書かれていない場合はエラーになります。

### `default_target6`

`"ipv6": "on"` のプロファイルで `target6` を省略したときに使う、ゲームサーバーの IPv6 アドレスです。書き方は `target6` と同じです（[profiles](#profiles)）。

```json
"default_target6": "fd00:1234::100"
```

### `allow_global_targets`

既定 `false` では、転送先（`default_target`、`hosts`、プロファイルの `target`、`add` / `create` / `retarget` の転送先）は RFC1918 の LAN アドレスのみです（CGNAT は下記の別条件で可）。

`true` にすると、グローバル IPv4 アドレスも転送先にできます。CGNAT（100.64.0.0/10、Tailscale IP）はこの設定によらず、`mode: both`／`public` かつ経路が tailscale0 経由の場合のみ転送先にできます。ループバック等は `true` でも転送先にできません。

IPv6 の転送先（`target6`）は、LAN の端末もグローバルアドレスを持つのが普通なので、直接届くものはこの設定なしで使えます。ゲートウェイの先にあるグローバル IPv6 だけ、`true` が必要です。

```json
"allow_global_targets": true
```

真偽値以外はエラーです。Discord からは変更できません。
グローバル転送先のルールがある状態で `false` に戻すと、`sync-config` はエラーになります。先に該当ルールを削除してください。

### `hosts`

名前から転送先への対応表です。値は IP リテラルかホスト名です。
エイリアスは連鎖できます（`a` → `b` → IP）。循環はエラーです。

```json
"hosts": {
  "games": "192.168.1.100",
  "second": "gamebox.local"
}
```

IP リテラルと同じ名前のエイリアスは無効です。リテラルが優先され、`validate-config` が警告します。
ホスト名は、`target` では IPv4 アドレスが、`target6` では IPv6 アドレスが、ちょうど 1 つに解決される必要があります。値に IPv6 アドレスも書けますが、使えるのは `target6` と `default_target6` だけです。

### `presets`

カタログにないゲームのポート定義です。キーがプリセット名、値がポート項目の配列です。
カタログと同名の場合はカスタム側が優先され、`validate-config` が警告します。

ポート項目のキー:

| キー | 型 | 必須 | 意味 |
|---|---|---|---|
| `proto` | 文字列 | 必須 | `"tcp"`、`"udp"`、`"both"` のいずれか |
| `port` | 整数 | 必須 | ポート番号 |
| `name` | 文字列 | 任意 | 表示名。省略時は `"Game"` |

```json
"presets": {
  "custom-game": [
    { "proto": "both", "port": 7777, "name": "Game" }
  ],
  "my-valheim": [
    { "proto": "udp", "port": 2456, "name": "Valheim" },
    { "proto": "udp", "port": 2457, "name": "Valheim query" }
  ]
}
```

同じプロトコルとポートの重複はエラーです。未知のキーもエラーです。

### `profiles`

プロファイル名をキーにした定義です。`on --profile 名前` や Discord `/allow 名前` の単位になります。

| キー | 型 | 必須 | 意味 |
|---|---|---|---|
| `preset` | 文字列 | 必須 | 使うプリセット名。カタログか `presets` の名前 |
| `aliases` | 文字列の配列 | 任意 | プロファイル名の代わりに使える別名。複数可、最大 20 個、各 80 文字まで |
| `target` | 文字列 | 任意 | 転送先。省略時は `default_target` |
| `rate_pps` | 整数 | 任意 | allow ごとのレート制限（pps）。省略時は 200 |
| `ipv6` | 文字列か真偽値 | 任意 | `"off"`（既定）、`"on"`、`"to-v4"`。`true`／`false` は `"on"`／`"off"` と同じ |
| `target6` | 文字列 | `"on"` のとき | IPv6 の転送先。IPv6 アドレス、AAAA レコードを持つホスト名、`hosts` のエイリアス。省略時は `default_target6` |
| `warn_port_conflict` | 真偽値 | 任意 | 他ツールとのポート重複を警告するか。省略時は `true` |

```json
"profiles": {
  "Minecraft": { "preset": "minecraft-java", "aliases": ["MC", "マイクラ"], "rate_pps": 200 },
  "Palworld": { "preset": "palworld", "aliases": ["パルワールド"], "target": "second", "rate_pps": 300 }
}
```

`aliases` を書くと、`/allow MC`、`game-share allow MC <IP>`、`on --profile MC` のように、正規プロファイル名の代わりに alias で指定できます。対象は Discord `/allow`、webhook の `profile`、`discord.profiles` の要素、CLI の `allow` / `unallow`、`on` / `off` / `del` / `list` の `--profile`、`switch`、`retarget`、`ipv6`、`add --profile`、`profile`（割り当て）です。内部では常に正規名に解決して保存されます。

重複の扱いは次のとおりです。

- 同じ alias を複数のプロファイルが主張した場合、先に読み込んだ（config に先に書かれた）方が有効です。後から読み込んだプロファイルの、その alias だけが無効になります。プロファイル自体と他の alias は使えます。
- alias がいずれかのプロファイル名と一致する場合は、書かれた順序によらずプロファイル名が優先され、その alias は無効です。
- 無効になった alias は `validate-config` と `doctor` が警告し、bot 起動時にもログへ警告します。エラーにはなりません。

CLI では、登録済みルールに同じ名前のプロファイルがあれば、alias よりそちらを優先します。

alias の照合は大文字小文字・全角半角・濁点の合成/分解を区別しません（例: `mc`、`ＭＣ`、`ﾏｲｸﾗ`）。正規化後に重複する alias も後読み込み側だけ無効になります。

alias は config から毎回解決されます。alias の追加・変更に `sync-config` は不要で、bot も `/allow` のたびに config を読み直すため再起動不要です。プロファイル定義そのもの（alias 含む）はサーバー側設定のみで、Discord からは変更できません。

`ipv6` は、友人が IPv6 で接続できるようにする設定です。IPv4 の動作は変わりません。

| 値 | 動作 |
|---|---|
| `"off"` | IPv6 は閉じたまま（既定） |
| `"on"` | `target6` へ IPv6 のまま転送する。このホストで IPv6 の転送（`net.ipv6.conf.all.forwarding`）を有効にする必要があります |
| `"to-v4"` | このホストが受けて IPv4 に変換し、`target` へ渡す。ゲームサーバーは IPv4 のままでよく、IPv6 の転送の有効化も要りません |

- 反映は `sync-config` です。ON のままでも切り替えられます。`off` にすると、そのプロファイルの IPv6 の許可は消えます。
- 転送先のポートは IPv4 と同じ番号です。
- `target6` に使えるのは、ULA（`fd00::/8`）、グローバル、Tailscale（`fd7a:115c:a1e0::/48`、`mode` が `both`／`public` のとき）です。リンクローカル（`fe80::`）は使えません。
- プロバイダーから配られたアドレスを使う場合は、変わったときに `game-share refresh`（ホスト名の場合）か設定の変更が必要です。LAN 内だけの ULA を付けると変わりません。
- Discord からは変更できません。

準備と使い分けは [NETWORK.md](NETWORK.md#ipv6-で遊ぶ) を参照してください。

`warn_port_conflict: false` は、そのプロファイルのポートについて `Port conflict` の警告だけを消します。他ツールより game-share が優先され、allow の無い通信を drop する動作は変わりません。同じポートを使う別のプロファイルが警告ありの場合は、警告が出ます。`sync-config` は不要で、Discord からは変更できません。

`rate_pps` の burst は値の 2 倍です。
目安は、通常のゲームは数十 pps、64 tick シューターは 300〜500 程度です。

注意点が 2 つあります。

- `rate_pps` はサーバー側設定のみです。Discord からは変更できません。
- DoS BAN の判定は `dosban_rate_pps` で、`rate_pps` には追随しません。`rate_pps` は確立済み通信を含む全パケットを、`dosban_rate_pps` は新規接続だけを数えます。

プロファイル定義そのものも Discord から変更できません。

### `preset_file`

ゲームカタログ JSON のパスです。見本 config には含まれていません。

省略時の探索順は次のとおりです。

1. `/etc/game-share/game-presets.json`
2. 本体と同じディレクトリの `data/game-presets.json`、無ければ `game-presets.json`

相対パスは config ファイルのあるディレクトリ基準で解決されます。
カレントディレクトリ基準ではありません。

```json
"preset_file": "my-presets.json"
```

### `dosban_ports`

DoS BAN（`dosban_rate_pps`、既定 毎秒 200 件超の新規接続で 1 時間 BAN）の対象に追加する TCP ポートです。
管理ポートや web ポートを守るための設定です。

```json
"dosban_ports": [22, 80, 443, 8765]
```

省略時、または空配列のときは、管理ポート一式が既定になります。

```text
22, 53, 80, 443, 3389, 5900, 8080, 8443
```

対象は TCP のみです。既存の他テーブルのルールを乗っ取るものではありません。
game-share 管理テーブル内の判定にだけ使います。

### `dosban_profile_ports`

各プロファイルのポートへの DoS BAN を一律で有効・無効にする設定です。

- `true`（既定）: プロファイルのポートも DoS BAN 対象
- `false`: プロファイルのポートは対象外。`dosban_ports` 側は有効なまま

```json
"dosban_profile_ports": true
```

### `lan_ban_exempt`

`true` にすると、ローカル IP（10/8、172.16/12、192.168/16、169.254/16）の通信を BAN と blocklist の判定から外します。

- ローカル IP がセットに載っていても drop しない（広い範囲の掲載に含まれた場合など）
- LAN 端末がこのホストを経由して始めた通信と、このホスト自身がローカル IP から始めた通信は、相手が BAN 中や blocklist 掲載中でも通す（応答を含む）

`false`（既定）でも、LAN を自動 BAN することはありません。ただし LAN 端末から BAN 中・掲載中の IP への通信は止まります。

この設定は IPv4 だけのものです。IPv6 では LAN 端末もグローバルアドレスを使い、インターネット側と区別できないためです。

転送先に登録したゲームサーバーの IP から始める通信は、`true` でも対象外になりません。BAN した相手へ送信を続けられないようにするためです。相手側から始まる通信は、これまで通り止まります。

```json
"lan_ban_exempt": true
```

### `block_crawlers`

`true`（既定）では、著名なクローラーが公式に公開している IP を、全ポートで拒否します。
`false` にすると、これらの IP は公開 blocklist に載っていても拒否しません。
変更は `sync-config` で反映します。

```json
"block_crawlers": true
```

### `dosban_rate_pps`

DoS BAN の判定レートです。送信元 IP ごと・宛先ポートごとの毎秒の新規接続数（UDP は新しい送信元ポートの数）がこの値を超えると 1 時間 BAN します。確立済み通信のパケットは数えないため、SSH や SCP の大きな転送では発火しません。
burst は設定値の 2 倍です。

```json
"dosban_rate_pps": 200
```

- 既定: `200`
- 範囲: 1〜100000 の整数
- サーバー側設定のみ。Discord からは変更できません
- 変更後は `sync-config` で反映します

## `discord`

Discord bot と、ワンタイム URL 受け口の設定です。
bot を使わない場合（Tailscale のみ、CLI allow のみ）は省略できます。

### Discord から変更できるもの

管理者（`admin_user_ids` 登録者）が `/gs-config` で変更できます。
変更は config へ永続化されます。

ただし次の場合は変更できません。

- `locked` にそのキー名が列挙されている
- `config_via_discord` が `false`

| キー | コマンド |
|---|---|
| `voice_channel_ids` | `/gs-config voice-add` / `voice-remove` |
| `allow_ttl` | `/gs-config ttl` |
| `allowed_role_id` | `/gs-config role` |
| `notify_channel_id` | `/gs-config notify-channel` |
| `expiry_channel_id` | `/gs-config expiry-channel` |
| `public_ip`、`public_ip6` | `/gs-config public-ip`（IPv4 か IPv6 かは書いた IP で決まる） |
| `token_ttl` | `/gs-config token-ttl` |

上記以外はすべてサーバー側設定のみです。
ユーザー、ロール、チャンネルの ID は、サーバーで `sudo game-share discord-setup` を実行すると、名前で選んで書き込めます（[説明](BOT.md#名前で選んで設定する)）。
`profiles` と `rate_pps` は、`locked` の指定がなくても常に Discord から変更できません。

### 接続先と受け口

| キー | 型 | 必須 | 既定 | 意味 |
|---|---|---|---|---|
| `public_base_url` | 文字列 | bot 使用時は必須 | なし | ワンタイム URL の基底。友人が開く公開 URL |
| `public_ip` | 文字列または `null` | 任意 | `null` | 公開 DNAT の宛先制限 IP |
| `public_ip6` | 文字列または `null` | 任意 | `null` | `public_ip` の IPv6 版 |
| `http_bind` | 文字列 | 任意 | `"127.0.0.1"` | 受け口の bind アドレス |
| `http_port` | 整数 | 任意 | `8765` | 受け口のポート |
| `trust_forwarded_for` | 真偽値 | 任意 | `false` | プロキシ経由の実 IP 取得を信頼するか |
| `client_ip_header` | 文字列 | 任意 | `"X-Forwarded-For"` | 実 IP を読むヘッダ名 |
| `ipv4_lookup` | 真偽値 | 任意 | `true` | IPv6 で開いた友人の IPv4 を、ブラウザに調べさせるか |
| `ipv6_lookup` | 真偽値 | 任意 | `true` | `ipv6` が有効なプロファイルで、IPv4 で開いた友人の IPv6 を、ブラウザに調べさせるか |
| `tls_cert` | 文字列または `null` | 任意 | `null` | HTTPS 直接待ち受け用の証明書パス |
| `tls_key` | 文字列または `null` | 任意 | `null` | HTTPS 直接待ち受け用の秘密鍵パス |
| `acme_challenge_dir` | 文字列または `null` | 任意 | `null` | Let's Encrypt HTTP-01 チャレンジ配信ディレクトリ |

`public_base_url` の例:

```json
"public_base_url": "https://games.example.com"
```

発行される URL は次の形式です。

```text
https://games.example.com/<起動時ランダム値>/allow/<64文字ランダム>?token=<64文字ランダム>
```

パス prefix 付きの基底（`https://example.com/game` 等）は未対応です。
ドメイン直下を前提にしてください。

`public_ip` を設定すると、公開 DNAT はその IP 宛のパケットだけに制限されます。
グローバル IP が NIC に直接付いている場合は設定を推奨します。クラウドの 1:1 NAT では `null` のままにしてください（設定すると allow がエラーになります）。`/profiles` の接続先表示にも使われます。
グローバル IPv4 を指定してください。見本の `203.0.113.10` は文書用アドレスなので、実 IP に変えてください。

`public_ip6` は IPv6 の許可に使います。`/profiles` に IPv6 の接続先として表示され、IPv6 の転送はその IP 宛だけになります。このホストに付いている、変わらないグローバル IPv6 アドレスを書いてください。`null` なら、このホストのどの IPv6 アドレス宛でも受けます（このホストを経由するだけの通信は対象外）。

`http_bind` は既定でループバックのみです。リバースプロキシの背後に置く想定です。
単体で待ち受ける場合は `"0.0.0.0"` にします。`"::"` なら IPv4 と IPv6 の両方で待ち受けますが、公開側の IPv6 は game-share が閉じるため、インターネットから届くのは IPv4 だけです。

`trust_forwarded_for` が `true` のとき、実 IP は `client_ip_header` のヘッダだけから読みます。
直前のプロキシが実 IP を入れるヘッダ名を指定してください（Cloudflare は `"CF-Connecting-IP"`、nginx で `proxy_set_header X-Real-IP $remote_addr;` とした場合は `"X-Real-IP"`）。
プロキシが必ず上書きするヘッダを選びます。訪問者が送った値をそのまま通すヘッダでは、IP を詐称できます。
値が複数ある場合は、最後の値を使います。ヘッダが無いリクエストは許可せず、bot のログに警告を出します。

`ipv4_lookup` が `true` なら、Cloudflare などのプロキシへ IPv6 で接続した友人も許可できます。`false` にすると、IPv6 で開いた友人にはエラーを表示します。
ボタンを押したときに、友人のブラウザが IPv4 専用の外部サービス（`1.1.1.1`、失敗したら `api.ipify.org`）で自分の IPv4 を調べ、bot に送ります。
この IP は自己申告なので、有効な URL を持つ人は任意のグローバル IPv4 を許可できます。Discord の通知にも自己申告と表示します。
IPv4 で開いた友人には使わず、今までどおり接続元の IP を許可します。

`ipv6` が有効なプロファイルでは、開いたときの IP に加えて、もう片方の種類の IP も調べて許可します。ゲームが IPv4 と IPv6 のどちらでつながるかは、友人の環境と接続先の書き方で決まるためです。IPv6 で開いた友人の IPv4 は `ipv4_lookup`、IPv4 で開いた友人の IPv6 は `ipv6_lookup`（`2606:4700:4700::1111`、失敗したら `api6.ipify.org`）で切り替えます。調べられなくても、開いたときの IP は許可します。使い分けは [NETWORK.md](NETWORK.md#cloudflare-を通す場合) を参照してください。

前提として、オリジンへ直接到達できるとヘッダ詐称が可能になります。
オリジンはプロキシの IP レンジに制限するか、トンネル等で迂回を塞いでください。

`trust_forwarded_for: true` のまま非ループバックに bind すると、起動時にエラーになります。

`tls_cert` と `tls_key` の両方を設定すると、受け口が HTTPS で直接待ち受けます。
片方だけでは有効になりません。ファイルが更新されると、次の接続から新しい証明書を使います。
読めない場合や、証明書と鍵が合わない場合は、前の証明書を使い続けて警告を出します。
Let's Encrypt の自動更新の手順は [BOT.md](BOT.md#lets-encrypt) の「Let's Encrypt」を参照してください。

`acme_challenge_dir` を設定すると、`/.well-known/acme-challenge/` を配信します。
certbot の webroot モードと組み合わせるための設定です。
`-w <dir>` に対して `<dir>/.well-known/acme-challenge` を指定します。
配信するのは受け口が開いている間だけで、`tls_cert` を設定すると確認に使えません。自動更新には向かないので、DNS-01 か standalone を使ってください。

受け口は通常、発行済みトークンがある間だけ待ち受けます。
`webhook_secret` を設定した場合は常駐します。

### 期限

| キー | 型 | 必須 | 既定 | 意味 |
|---|---|---|---|---|
| `token_ttl` | 整数（秒） | 任意 | `300` | ワンタイム URL の有効期間 |
| `allow_ttl` | 文字列 | 任意 | `"1h"` | allow の有効期間と延長の単位 |
| `max_allow_lifetime` | 文字列 | 任意 | `"24h"` | 延長の最大寿命 |

`token_ttl` は 60〜3600 秒に丸められます。整数でない場合は 300 秒として扱われます。
URL は 1 回限りで、償還に失敗した場合は消費されません。

`allow_ttl` と `max_allow_lifetime` は期間文字列です。
形式は数字と単位（`s`、`m`、`h`、`d`）で、範囲は 1 分から 30 日です。
例: `"30m"`、`"1h"`、`"1d"`。

allow は、在席・ボイス参加・実通信のいずれかがある間、5 分ごとに `allow_ttl` 分延長されます。
`allow_ttl` が 15 分より短い場合は、その 3 分の 1 の間隔（最短 20 秒）で確認します。
Discord の応答が一時的に無くても切れないよう、15 分以上を推奨します。1 時間なら、50 分ほど確認できなくても許可は残ります。
ただし初回許可から `max_allow_lifetime` を過ぎると延長は止まります。再度 `/allow` が必要です。

### 利用者と管理者の制限

| キー | 型 | 必須 | 既定 | 意味 |
|---|---|---|---|---|
| `admin_user_ids` | 配列 | 任意 | `[]` | 管理者の Discord ユーザー ID |
| `allowed_user_ids` | 配列 | 任意 | `[]` | `/allow` と webhook の利用許可ユーザー ID |
| `allowed_role_id` | 整数または `null` | 任意 | `null` | `/allow` に必要なロール ID |
| `allowed_channel_ids` | 配列 | 任意 | `[]` | `/allow` を使えるチャンネル ID |
| `rate_limit` | オブジェクト | 任意 | 下記 | `/allow` と webhook の試行回数制限 |
| `ignore_ips` | 文字列の配列 | 任意 | `[]` | BAN しない IP の一覧（IPv6 は `/64` 単位） |

`admin_user_ids` が管理者判定の正です。Discord の管理者権限では判定しません。
空の間は誰も管理者になれません。未登録者が設定コマンドを使うと、自分のユーザー ID が表示されるので、運用者がサーバー側で追加してください。
このリストは Discord から変更できません。

`allowed_user_ids` が空なら全員が `/allow` を使えます。
ロール制限やチャンネル制限と併用できます。Discord から変更できません。

`allowed_role_id` を設定すると、そのロールを持つユーザーだけが `/allow` を使えます。
`null` で制限なしです。

`allowed_channel_ids` にチャンネル ID を入れると、そのチャンネルでのみ `/allow` が使えます。
空なら制限なしです。初期設定時にサーバー側で入れてください。Discord から変更できません。

`rate_limit` の中身:

| キー | 型 | 既定 | 意味 |
|---|---|---|---|
| `max` | 整数 | `5` | 窓内の最大試行回数 |
| `window_seconds` | 整数 | `600` | 窓の長さ（秒） |

```json
"rate_limit": { "max": 5, "window_seconds": 600 }
```

ユーザー単位の制限です。Discord から変更できません。

`ignore_ips` の IP は BAN されません。fail2ban の ignoreip 相当です。
bot 経由の BAN だけでなく、nft 側の DoS BAN、connlimit BAN からも除外されます。LAN（プライベート IP）は、書かなくても自動 BAN の対象外です。blocklist には効きません（`game-share blocklist-exempt <IP>` を使います）。
反映には `sync-config` が必要です。bot 使用時は bot も再起動してください。Discord から変更できません。

公開ホストでは、管理用の接続元 IP と DNS リゾルバを必ず入れてください。送信元を詐称した大量のパケットにより、第三者が任意の IP を BAN させられるためです。

```json
"ignore_ips": ["198.51.100.20"]
```

### bot の動作

| キー | 型 | 必須 | 既定 | 意味 |
|---|---|---|---|---|
| `profiles` | 文字列の配列 | 任意 | 全プロファイル | bot で `/allow` できるプロファイル名（alias も可、正規名に解決されます） |
| `voice_channel_ids` | 整数の配列 | 任意 | `[]` | 在席判定に使うボイスチャンネル ID |
| `notify_channel_id` | 整数または `null` | 任意 | `null` | 許可通知の送信先チャンネル ID |
| `expiry_channel_id` | 整数または `null` | 任意 | `null` | 許可が切れたことを本人に知らせるチャンネル ID。IP は載せない。`null` なら `notify_channel_id` と同じ |
| `guild_id` | 整数または `null` | 任意 | `null` | コマンドを即時同期するサーバー ID |
| `config_via_discord` | 真偽値 | 任意 | `true` | Discord からの設定変更を許可するか |
| `locked` | 文字列の配列 | 任意 | `[]` | Discord から変更できないキー名の一覧 |
| `reload_config` | 真偽値 | 任意 | `false` | サーバー側で編集した設定を、bot の再起動なしで読み直すか（対象は「反映タイミング」） |
| `webhook_secret` | 文字列または `null` | 任意 | `null` | 汎用 webhook の共有シークレット |
| `token` | 文字列 | 任意 | なし | Discord bot トークン。環境変数が優先 |

`profiles` を省略、または空にすると、トップレベルの `profiles` 全件が対象になります。
プロファイル定義そのものではなく、bot で使える範囲の絞り込みです。
要素には alias も書けます。内部では正規名に解決され、重複は取り除かれます。
Discord から変更できません（`/gs-config profile-toggle` は常に拒否されます）。

`/allow` でプロファイルを省略すると、そのアカウントが前回指定したプロファイルが自動で選ばれます。これは config ではなく bot の状態ファイル（`bot-tokens.json` の `last_profile`）にアカウントごとに保存されます。成功した `/allow`（URL 発行）のたびに正規名で更新されます。webhook で `profile` を省略した場合も同じ前回プロファイルを使い、指定した場合は前回プロファイルを更新します。

`voice_channel_ids` のボイスチャンネルに参加している間も、allow が延長されます。

`notify_channel_id` を設定すると、許可されたユーザーと IP がそのチャンネルへ通知されます。本人への案内とは別で、チャンネルを見られる全員に IP が見えるため、管理者用のチャンネルを指定してください。

`guild_id` を設定すると、スラッシュコマンドはそのサーバーへ即時同期されます。
省略時はグローバル同期で、反映まで数分かかる場合があります。
設定すると、`/allow` はそのサーバー以外では使えません。

`config_via_discord: false` で、Discord からの設定変更をすべて禁止できます。
日常設定もサーバー側のみになります。

`locked` には変更を禁止したいキー名を列挙します。`public_ip` を書くと `public_ip6` も変更できなくなります。

```json
"locked": ["public_ip"]
```

`webhook_secret` を設定すると、汎用 webhook が有効になります。
`POST /webhook` にヘッダ `X-Game-Share-Secret` と JSON `{"user":"...","profile":"..."}` を送ると、ワンタイム URL が返ります。`profile` は alias でもよく、省略時はその `user` の前回プロファイルを使います。応答には解決後の正規名 `profile` も含まれます。
16 文字以上が必須です。シークレット保持者は任意の許可ユーザー名義で発行できる前提です。
Discord から変更できません。

`token` は見本 config には含まれていません。
通常は環境変数 `DISCORD_TOKEN` で渡してください。両方ある場合は環境変数が優先されます。
config に書くと bot のグループからも読めるため、環境変数を推奨します。

## 反映タイミング

設定によって反映のされ方が違います。

| 対象 | 反映方法 |
|---|---|
| `mode`、`dosban_ports`、`dosban_profile_ports`、`dosban_rate_pps`、`lan_ban_exempt`、`block_crawlers`、`allow_global_targets`、`default_target`、`default_target6`、`hosts`、`presets`、`profiles`、`ignore_ips`（nft 側） | `sync-config` |
| `admin_user_ids`、`allowed_user_ids`、`rate_limit`、`locked`、`config_via_discord`、`webhook_secret` | bot がコマンド実行時と 5 分ごとに再読込。bot 再起動不要 |
| `mode`（`/allow` と webhook の拒否判定） | bot が実行時に再読込 |
| `profiles.*.aliases`、`discord.profiles`（alias 解決） | CLI は毎回、bot は `/allow`・webhook 実行時に再読込。`sync-config`・bot 再起動不要 |
| `allowed_role_id`、`allowed_channel_ids`、`allow_ttl`、`max_allow_lifetime`、`token_ttl`、`public_ip`、`public_ip6`、`notify_channel_id`、`expiry_channel_id`、`voice_channel_ids` | bot 再起動。`reload_config: true` なら、コマンド実行時と 5 分ごとに再読込 |
| 上記以外の `discord.*`（`reload_config` 自体を含む） | bot 再起動 |
| Discord コマンドで変更した値 | 即時反映され、config へ保存 |

allow の追加・延長では、root 側の処理が毎回その時点の config を読みます。このため `allow_ttl`、`max_allow_lifetime`、`public_ip`、`public_ip6` の変更は、bot の再起動前でも、次の許可や延長から効きます。

## 最小構成の例

Tailscale のみで使う場合:

```json
{
  "mode": "tailscale",
  "default_target": "192.168.1.100",
  "profiles": {
    "Minecraft": { "preset": "minecraft-java" }
  }
}
```

公開ホストで Discord bot も使う場合:

```json
{
  "mode": "both",
  "default_target": "192.168.1.100",
  "profiles": {
    "Minecraft": { "preset": "minecraft-java", "rate_pps": 200 }
  },
  "discord": {
    "public_base_url": "https://games.example.com",
    "public_ip": "198.51.100.10",
    "admin_user_ids": [123456789012345678],
    "allowed_user_ids": [123456789012345678],
    "locked": ["public_ip"]
  },
  "dosban_ports": [22, 80, 443, 8765],
  "dosban_profile_ports": true,
  "dosban_rate_pps": 200,
  "lan_ban_exempt": false
}
```

bot トークンは環境変数で渡します。起動方法は [BOT.md](BOT.md#bot-の導入) の「bot の導入」を参照してください。
