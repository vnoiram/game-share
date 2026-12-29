# 使い方の詳細

CLI の動作と制約です。設定項目は [CONFIG.md](CONFIG.md) を参照してください。

## 操作例

```sh
game-share presets minecraft
game-share preset minecraft-java
sudo game-share create minecraft-java --target 192.168.1.100
sudo game-share list
sudo game-share on --profile minecraft-java
sudo game-share off --profile minecraft-java
sudo game-share tui
```

転送先は実際の LAN IP に変更してください。

Tailscale 管理画面で Pi を Node Sharing してください。Grants では必要なゲーム用ポートだけを許可してください。

友人は Pi の Tailscale IP とポートを指定します。既存の広範な許可設定にも注意してください。

## 公開ホスト向け allow

Global IP を持つホストに game-share を置く場合、プロファイル単位で送信元 IP 限定の公開転送ができます。

```sh
sudo game-share allow Minecraft 203.0.113.5 --ttl 6h
sudo game-share allows
sudo game-share unallow Minecraft 203.0.113.5            # 許可を消して 1 時間 BAN
sudo game-share unallow Minecraft 203.0.113.5 --no-ban   # 許可を消すだけ
sudo game-share unallow Minecraft                        # プロファイル全員の許可を消す（BAN なし）
# alias でも同じです（Minecraft に aliases: ["MC"] がある場合）
sudo game-share allow MC 203.0.113.5 --ttl 6h
```

許可は有効な（ON の）プロファイルルールに対してのみ効きます。

逆に、**ON にしただけでは、公開側からは誰も接続できません。** 許可した IP だけを通し、それ以外は drop します（転送ルール自体も、許可した相手がいる間だけ作ります）。「ON なのにつながらない」ときは、`sudo game-share allows` で許可が残っているか確認してください。

期限切れは既存のワンショット expire で自動削除されます。

### IPv6

プロファイルの `ipv6` が有効なら、IPv6 も同じコマンドで許可できます。アドレスを 1 つ書くと、その `/64` を許可します。

```sh
sudo game-share ipv6 Minecraft to-v4                      # このホストで IPv4 に変換（ON のまま切り替え可）
sudo game-share ipv6 Factorio on --target6 fd00:1234::100 # IPv6 のまま転送
sudo game-share ipv6 Minecraft off                        # 閉じる。IPv6 の許可も消える
sudo game-share allow Minecraft 2400:1234:5678:9a00::5    # 2400:1234:5678:9a00::/64 を許可
```

config に書いたプロファイルでは、`ipv6` コマンドの変更は次の `sync-config` で config の値に戻ります。`add` と `create` にも `--ipv6` と `--target6` を付けられます。`"ipv6": "on"` のプロファイルのサーバーを替えるときは、`retarget` に `--target6` も付けます（付けないと IPv6 は前のサーバーのままで、その旨を表示します。逆に `--target6` だけを付けると、IPv4 は変わりません）。準備は [NETWORK.md](NETWORK.md#ipv6-で遊ぶ) を参照してください。`unban`、`block`、`blocklist-exempt` にも IPv6 を書けます。

Tailscale 経由の転送とは独立した公開経路です。

## 2 台での中継（A → B → ゲームサーバー）

公開 IP を持つホスト A で受け、Tailscale 経由でホスト B に渡し、B の LAN 内のゲームサーバーへ転送できます。両方に game-share を入れます。

```sh
# B（ゲームサーバーと同じ LAN）。config は "mode": "tailscale"
sudo game-share create minecraft-java --name Minecraft --target 192.168.1.100
sudo game-share on --profile Minecraft

# A（公開ホスト）。config は "mode": "public"。転送先は B の Tailscale IP
sudo game-share create minecraft-java --name Minecraft --target 100.64.0.2
sudo game-share on --profile Minecraft
sudo game-share allow Minecraft <友人のグローバル IP> --ttl 6h
```

- 公開 allow、BAN、レート制限、bot は A だけで使います。B から見た接続元はすべて A の Tailscale IP になるため、B では友人を区別できません。
- A の公開ポートと B の受信ポートは一致させてください。変える場合は A の `add` で転送先ポートを指定します。
- Tailscale の ACL／Grants では、A から B のゲーム用ポートを許可してください。B が Tailscale 上で A 以外からも見える場合は、A だけに絞ると安全です。
- Tailscale 上の相手が A を経由して B へ行く経路は使えません。直接 B に接続してください。
- ゲームサーバーが B 自身で動いている場合、B の game-share は不要です。A の転送先を B の Tailscale IP にするだけです。
- Tailscale の MTU は 1280 です。接続後に大きなデータで止まる場合は、経路上で ICMP（Fragmentation Needed）が遮断されていないか確認してください。
- 停止は A と B のどちらでも効きます。A で止めると公開側だけが閉じます。

## mode

`mode` は `tailscale`、`public`、`both` で明示切替できます。

Discord 設定は必須ではありません。bot を使わない公開運用（CLI allow や webhook のみ）も可能です。

mode は render に効きます。

- `tailscale`: 公開 allow が無効
- `public`: Tailscale DNAT が無効
- `both`: 両方有効

## プロファイル alias

config のプロファイル定義に `aliases`（文字列の配列）を書くと、プロファイル名の代わりに alias で指定できます。複数指定できます。

```json
"profiles": {
  "Minecraft": { "preset": "minecraft-java", "aliases": ["MC", "マイクラ"] }
}
```

この場合、`/allow MC`、`/allow マイクラ`、`sudo game-share allow MC <IP>`、`on --profile MC`、`switch MC` などはすべて `Minecraft` として扱われます。CLI の `allow` / `unallow`、`on` / `off` / `del` / `list` の `--profile`、`switch`、`retarget`、`ipv6`、ルールへのプロファイル割り当て（`add --profile`、`profile`）で解決されます。webhook の `profile` と `discord.profiles` の要素にも alias を書けます。

重複した alias は、後から読み込んだプロファイルのその alias だけが無効になります。先に読み込んだ方が有効です。プロファイル自体や他の alias は使えます。

alias がいずれかのプロファイル名と一致する場合は、プロファイル名が優先され、その alias は無効です。

alias の照合は大文字小文字・全角半角・濁点の合成/分解を区別しません（例: `mc`、`ＭＣ`、`ﾏｲｸﾗ`）。正規化後に重複する alias も後読み込み側だけ無効になります。

無効になった alias は `validate-config` と `doctor` が警告します。bot 起動時にもログへ警告します。

alias は config から毎回解決されます。alias の追加・変更に `sync-config` は不要です。bot は `/allow` のたびに config を読み直すため、bot 再起動も不要です。

## ホストエイリアスとプリセット

ホストエイリアスは連鎖できます（`a` → `b` → IP）。

IP リテラルを直接指定した場合は、同名エイリアスより優先されます。同名エイリアスは無効になり、`validate-config` が警告します。

相対パスの `preset_file` は、config ファイルのあるディレクトリ基準で解決されます。カレントディレクトリ基準ではありません。

カスタムプリセットがカタログと同名の場合は、カスタム側が優先されます。`validate-config` が警告します。

## TTL

```sh
sudo game-share on --profile minecraft-java --ttl 3h
```

ルールの TTL についてはポーリングしません。一番近い期限にワンショットタイマーを設置します。systemd では `systemd-run`、Alpine では sleep プロセスです。

発火時に期限到来分を止め、次の期限へ張り替えます。厳密な期限保証ではなく、Node Sharing の解除も行いません。

TTL 付きで ON のルールに再度 `on` しても、期限は消えません。恒常化する場合は `on --no-ttl` を明示してください。

`switch` でも選択プロファイルの期限は保持されます。

ワンショット設置に失敗した場合は、警告と終了コード 1 で知らせます。期限は DB に残るため、起動時フックか手動 `expire` で止まります。

`doctor` は欠けたワンショットを再設置します。

期限が過ぎたルールを再度 `on` する場合は、`--ttl` か `--no-ttl` の明示が必要です。黙って恒常化しません。

期限到来分がある場合、expire はそれだけを止め、残りの有効なルールを保存状態どおりに再描画します。恒常ルールを巻き添えで止めません。

保存状態が全 OFF なのにカーネルが転送し続けている場合は、expire と起動時フックがガードのみへ整合します。停止保存後の失敗や強制終了が該当します。

再起動後は、起動時フックが期限を確認し、期限切れルールを削除したうえで、有効なルールと allow を復旧します。再起動後に転送を再開したくない場合は、事前に `sudo game-share suspend` を実行してください。

不一致のまま期限が来ていない場合は、expire が終了コード 1 で知らせます。IPv4 と IPv6 のテーブルの両方か片方が削除されている場合は、`expire` と `sync-bans` が復旧します。

対象を絞った `off`、`del`、`unreserve` は、全 OFF になる場合に限り不一致状態でも行えます。`ipv6 <プロファイル> off` は行えません。すぐ止めるには `suspend` を使います。

期限切れ時に nft テーブルが手動削除されていても、遮断用ガードテーブルを再設置します。古い DNAT conntrack の復帰を防ぐためです。

Tailscale が停止していても、最後に使った Tailscale IP で `off`、`del`、`suspend`、期限切れ停止が行えます。`mode` が `both`／`public` なら `allow` と `apply` もできます。Tailscale IP が変わった場合は、次の `expire` か `sync-bans` で自動的に追従します。

## 長期間動かすとき

状態ファイル、nft のセット、bot と IPv6 変換のメモリは、動かし続けても増え続けません。例外は BAN の履歴で、3 回で永久 BAN にするため消さずに残します（1 万件で約 0.2MB）。

止まる原因になりやすいのは、期限や変化のある次のものです。

| もの | 起きること | 対処 |
|---|---|---|
| Tailscale のキー | 既定では 180 日で切れ、`tailscale`／`both` の接続が止まる | 管理画面でこのホストの [Key expiry を無効](https://tailscale.com/kb/1028/key-expiry)にするか、期限前に再認証する |
| グローバル IP | 回線の再接続などで変わると、友人に渡した接続先と `discord.public_ip`（IPv6 は `public_ip6`）が古くなる。IPv6 は `target6` も変わることがある | 新しい IP を伝え直し、設定している場合は更新する |
| ブロックリスト | 自動では更新されない | [cron で 1 日 1 回更新する](PROTECTION.md#blocklist) |
| HTTPS の証明書 | bot が直接 HTTPS を受ける場合、更新が止まると URL を開けなくなる | [自動更新](BOT.md#lets-encrypt)を設定する。Tunnel なら不要 |
| 24 時間を超える連続プレイ | `max_allow_lifetime`（既定 24 時間）で許可が終わる | `/allow` をやり直す |
| ログ | bot は許可中の人がいる間、5 分ごとに `sudo` を数回呼び、そのつど数行記録される | journald や logrotate の上限に任せる。上限を外している場合だけ注意する |

ときどき `sudo game-share doctor` を実行すると、ルールや期限タイマーの異常が分かります。

## 予約ポートの解放

登録したポートは、OFF や削除の後も遮断用に予約されます。そのため Pi 自身の同ポートのサービスへ、Tailscale、LAN、公開側のどこからも到達できなくなります。Pi 内部（ループバック）からは使えます。

管理ポート 22 等を登録すると警告が出ます。SSH のポートを登録すると新しい接続も既存の接続も切れるため、登録しないでください。ルールを削除したうえで解放できます。

```sh
sudo game-share del --profile minecraft-java
sudo game-share unreserve tcp 25565
```

解放すると、残っている conntrack や Pi ローカルのリスナーが、Tailscale、LAN、公開側から到達可能になる場合があります。

`list` にはガード専用の予約ポートが表示されます。

確認プロンプトでキャンセルした場合は、終了コード 1 を返します。確認中に状態が変わった場合は、何もせずエラーになります。

## `--config` の扱い

明示した config ファイルが存在しない場合、設定を使う操作はエラーになります。タイプミスで空設定として動くことはありません。

緊急停止系（off、del、suspend、expire、unreserve、unallow、sync-bans）と list、preview、doctor は例外です。タイプミスした config に引きずられないよう、存在しない明示 config を無視します。

`validate-config` は既定パスでも `config.json` の存在を必須とします。

`config.json` は権限 600 です。bot を使う場合だけ `root:game-share-bot` の 640 にします。通常ユーザーで `presets` を実行すると、カスタムプリセットは表示されず警告が出ます。カタログ検索自体は可能です。

## 制約と検証範囲

54 ゲームのカタログは候補値を含みます。reference は Valheim のみで、全件の公式ポート照合は未完了です。

candidate は `create --on` では有効化できません。作成と有効化の時に警告が出ます。

例示 config のカスタムプリセットを加えると、`validate-config` は 56 件と表示します。

IPv4 の転送先は既定では RFC1918 かつ直接到達可能な LAN に限定します。状況に応じてグローバル IP の転送先が必要な場合は、config の `allow_global_targets: true` で許可できます（既定 `false`）。CGNAT（100.64.0.0/10、Tailscale IP）は `allow_global_targets` 不要ですが、`mode` が `both`／`public` の場合のみ選択でき、経路が tailscale0 経由でなければ拒否します（public で受けて Tailscale 先ホストへ転送する用途）。ループバック等は転送先にできません。

Pi 自身の IP や、ゲートウェイ経由の転送先は拒否します。

予約ポートは、IPv6 でも許可した通信以外を遮断します。Pi ローカルの同ポートへの到達、他ツール（Docker など）による IPv6 の転送、このホストを経由して LAN 内の IPv6 アドレスへ直接届く通信が対象で、公開側も Tailscale 側も同じです。

`mode` が `both` か `public` で、ポートを 1 つでも登録している場合は、**インターネット側からの IPv6 を、ポートに関係なく全て drop します**。例外は、`ipv6` が有効なプロファイルで許可した相手の、そのゲームのポートだけです。このホスト宛と、このホストを経由する転送の両方です。

- **IPv6 で SSH している場合は、適用すると切れます。** IPv4 か Tailscale で接続してください。リバースプロキシも IPv4 で受けてください。
- 通すもの: Tailscale 経由、ループバック、リンクローカル／ULA（`fe80::/10`、`fc00::/7`）からの通信、こちらから始めた通信への応答、ICMPv6（IPv6 の動作に必要）。
- LAN の端末がグローバル IPv6 アドレスで接続した場合も、インターネット側と区別できないため drop します。このホストを LAN の IPv6 ルーターにしている場合は、LAN からの IPv6 通信も止まります。

既存の Tailscale ルールは変更しません。ただし他のファイアウォールとの相互作用は、実機確認が必要です。

`flush ruleset` は実行しないでください。

同名でも game-share のリビジョンチェーンを持たない nft テーブルは、上書きも削除もしません。旧版テーブルで止まる場合は、内容を確認のうえ手動で削除してください。

カーネル状態の照合では、リビジョンチェーンだけでなく次も確認します。

- チェーン構成
- フック、優先度、ポリシー
- ルール数と順番
- 各ルールの終端判定

テーブルが手動で flush されたり、同数で改変・並べ替えされたりすると、不一致として検出されます。

fingerprint はカーネルに関係する状態だけで計算します。有効ルール（IPv6 の設定を含む）、許可、予約ポート、Tailscale IP などです。名前や TTL だけの変更は不一致になりません。

OFF や削除のときは、該当する conntrack も消します。`conntrack` コマンドが無い環境では残るため、再 ON 時に既存接続が復帰することがあります。

`doctor` は問題があると終了コード 1 を返します。対象は次のようなものです。

- ワンショット欠落
- 起動時フック未 enable の期限付きルール
- 期限切れのまま ON
- 設定やカタログの不正
- 状態不一致
- 状態ファイルや設定ファイルの権限
- ローカルリスナー競合
- IPv6 の転送や経路の問題、IPv6 変換プロセスの停止（`ipv6` が有効なプロファイルが ON のとき）

外部 NAT ルールの手動確認警告だけでは失敗しません。

新規導入直後（テーブル未設置、ルールなし）は正常として扱います。

単体テストは実カーネルを使用しません。Pi での TCP/UDP、Node Sharing、TTL、TUI の統合試験は未実施です。

緊急時は Node Sharing を解除してください。
