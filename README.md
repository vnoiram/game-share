# game-share 6.34

Raspberry Pi の Tailscale Subnet Router に、IPv4 の TCP/UDP 転送を追加するツールです。

公開 IP を持つホストでは、Discord bot 経由で友人の IP だけを許可する公開転送も使えます。


## 新規導入

### セットアップスクリプト（推奨）

環境を判定して、合うファイルとサービスを配置します。更新にも使えます。

```sh
sudo sh install.sh --dry-run   # 何をするか確認
sudo sh install.sh             # bot も使う場合は --bot を付ける
```

- systemd と OpenRC を判別し、起動時フックを登録します。
- nftables の対応状況を調べます（`game-share nft-check` と同じ）。古い環境では自動で互換モードになります。
- 既存の `config.json` とトークンは上書きしません。更新時は、前の版を `/etc/game-share/game-share.previous` に残します。
- SSH のポートが登録済みの場合は、締め出しを防ぐため中断します。
- ルールの適用と bot の起動は行いません。最後に表示される手順に従ってください。

互換モードでは、BAN した IP の通信は同じくすぐに止まります。違いは、allow が外れるのが BAN と同時ではなく、最長 30 分後（bot があれば 5 分以内）になる点です。カーネルや nftables を更新すると、次の適用時に自動で通常モードへ戻ります。

以下は手動で行う場合の手順です。

### 共通

本体と設定を配置します。config.json は存在しない場合だけコピーしてください。

```sh
install -m 755 game-share /usr/local/sbin/game-share
install -d -m 755 /etc/game-share
install -m 644 game-presets.json /etc/game-share/game-presets.json
install -m 644 crawler-ips.json /etc/game-share/crawler-ips.json
[ -e /etc/game-share/config.json ] || install -m 600 game-share-config.example.json /etc/game-share/config.json
vi /etc/game-share/config.json
game-share validate-config
game-share doctor
```

### systemd

Debian／Ubuntu 系の例です。他のディストリビューションでは、パッケージ名とインストール方法を読み替えてください。

```sh
sudo apt install python3 nftables iproute2 conntrack
sudo install -m 644 game-share-expire.service game-share-guard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable game-share-expire.service game-share-guard.service
```

### Alpine Linux（OpenRC）

systemd の代わりに OpenRC 用スクリプトを使います。

`sudo` が無い環境では `doas` か root で実行してください。

```sh
apk add python3 nftables iproute2 conntrack-tools tailscale-openrc
echo 'net.ipv4.ip_forward=1' > /etc/sysctl.d/game-share.conf
sysctl -p /etc/sysctl.d/game-share.conf
rc-update add tailscale default
rc-service tailscale start
tailscale up --advertise-routes=192.168.1.0/24   # 既存 Subnet Router なら不要。LAN に合わせて変更
# 起動時フック（TTL・ガード再設置用）
install -m 755 game-share-expire.openrc /etc/init.d/game-share-expire
rc-update add game-share-expire default
# 起動時ガード（ネットワーク開始前に登録済みポートを閉じる）
install -m 755 game-share-guard.openrc /etc/init.d/game-share-guard
rc-update add game-share-guard boot
```

TTL はポーリングしません。期限にワンショット（sleep プロセス）を設置します。

起動時フックは、発火しなかった期限切れルールを削除し、ガードを再設置します。

`doctor` はワンショットの有無、boot runlevel 登録、最終 expire 時刻を確認します。欠けていれば再設置します。

`nftables-openrc` サービスを有効化している場合は注意してください。その設定で game-share のテーブルを消さないようにしてください。game-share 自体はそのサービスを必要としません。

TUI は python3 同梱の curses を使います。表示が崩れる場合は `apk add ncurses-terminfo-base` を入れてください。

## 既定 drop のファイアウォール（公開ホストでは必須）

**使っていないポートは、既定ですべて drop にしてください。** game-share が閉じるのは登録済みポートだけです。それ以外のポートは管理外なので、ホスト側で閉じる必要があります。クラウドのファイアウォールがある場合も、両方で閉じることを推奨します。

| 担当 | テーブル | 優先度 | 役割 |
|---|---|---|---|
| game-share | `ip` / `ip6` `game_share_managed` | -5（先） | 登録済みポートの drop、allow、BAN |
| ホスト | `inet host_firewall` | 100（最後） | 許可していない通信をすべて drop |

見本は `host-firewall.example.nft` です。テーブルを分けてあるため、game-share がルールを再描画しても影響しません。nftables では、どこかで drop された通信は確定で、別テーブルの accept では復活しません。そのため、最後の既定 drop を通るには両方の許可が必要です。

1. 見本をコピーし、`SSH_ADMIN`（管理元 IP）と `SSH_PORT` を必ず書き換えます。bot を使う場合は、リバースプロキシの 80／443 の行も有効にします。

   ```sh
   sudo install -d -m 755 /etc/nftables.d
   sudo install -m 600 host-firewall.example.nft /etc/nftables.d/host-firewall.nft
   sudo vi /etc/nftables.d/host-firewall.nft
   sudo nft -c -f /etc/nftables.d/host-firewall.nft
   ```

2. 締め出しに備え、2 分後に自動で取り消す予約をしてから適用します。

   ```sh
   sudo systemd-run --unit=host-firewall-rollback --on-active=2m "$(command -v nft)" delete table inet host_firewall
   sudo nft -f /etc/nftables.d/host-firewall.nft
   ```

3. **今の SSH は閉じずに**、別の端末から新しく SSH 接続できることを確認します。確認できたら予約を取り消します。

   ```sh
   sudo systemctl stop host-firewall-rollback.timer
   ```

4. 起動時に読み込むようにします。`/etc/systemd/system/host-firewall.service` を作り、`sudo systemctl enable host-firewall.service` を実行します。

   ```ini
   [Unit]
   Description=Default-drop host firewall
   DefaultDependencies=no
   After=local-fs.target
   Before=network-pre.target
   Wants=network-pre.target

   [Service]
   Type=oneshot
   RemainAfterExit=yes
   ExecStart=/usr/sbin/nft -f /etc/nftables.d/host-firewall.nft

   [Install]
   WantedBy=multi-user.target
   ```

**他のルールとの順番**: game-share は専用テーブルを使い、他ツールの標準的な位置より先に評価されます（DNAT は -101、フィルタは -5）。他ツールの accept では、game-share の drop は覆りません。登録済みポートを Docker などが同時に公開していても、allow の無い送信元は drop します。この動作は設定で変えられません。allow のある送信元も、届くのは game-share の転送先だけです（他ツールが -101 より先に別の宛先へ変換した通信は drop します）。

重複を見つけると、`Port conflict` としてポート番号と相手のルールを警告します（OFF のルールも対象）。警告だけで、動作や終了コードは変わりません。

- 出るタイミング: `doctor`、起動時フック、`on` や `apply` などの変更時
- そのポートを相手のツールに任せる場合は、`del` してから `unreserve` してください
- 承知のうえで重複させている場合や誤検出の場合は、プロファイルに `"warn_port_conflict": false` を書くと、そのプロファイルの警告だけを消せます。drop の動作は変わりません。`doctor` には抑止中のプロファイル名が表示されます
- 起動時フックより後に起動したツールの分は、起動時には出ません。`doctor` で確認してください
- `iptables-legacy` で作られたルールは検出できません

逆に、他ツールの drop も game-share の許可では覆りません。Docker や ufw が転送を既定 drop にしている環境では、allow しても通らないことがあります。その場合は、そのツール側でも転送を許可してください（Docker の例: `iptables -I DOCKER-USER -m conntrack --ctstate DNAT -j ACCEPT`）。

- Alpine に `systemd-run` はありません。手順 2 は `(sleep 120; nft delete table inet host_firewall) &` で代用し、確認後にそのプロセスを止めます。起動時の読み込みは OpenRC のサービスで行ってください。
- ディストリビューション標準の `nftables` サービスは、設定の先頭に `flush ruleset` があることが多く、再起動すると game-share と Tailscale のルールまで消えます。消えた場合は、Tailscale を再起動してから `sudo game-share apply` で戻してください。
- ufw や firewalld を使っている場合は、それを既定 drop にし、転送側で `ct status dnat` を許可してください。この見本との併用は不要です。
- Subnet Router を兼ねるホストでは、見本の forward にある `tailscale0` の行を有効にしてください。

## 既存版からの更新

1. `sudo game-share validate-config` で既存 config を確認する。22 などの管理ポートを登録済みの場合は、更新前に旧版で `del` と `unreserve` を行う（登録済みポートは LAN と公開側からも閉じるため、SSH が切れます）
2. `sudo game-share suspend` で全ルールを OFF にする
3. `/var/lib/game-share` と `/etc/game-share` をバックアップする
4. 本体とカタログを更新する。既存の `config.json` は上書きしない
5. systemd の場合は unit を更新し、`sudo systemctl daemon-reload` する
6. 旧版の `game-share-expire.timer` があれば `sudo systemctl disable --now game-share-expire.timer` で止めて削除する
7. `sudo systemctl enable game-share-expire.service game-share-guard.service` で起動時フックと起動時ガードを有効化する
8. Alpine の場合は init スクリプトを差し替え、`rc-update add game-share-expire default` と `rc-update add game-share-guard boot` を実行する
9. 再度 `sudo game-share suspend` で同期する
10. 必要なプロファイルだけ `on` し直す

## `--config` の扱い

明示した config ファイルが存在しない場合、設定を使う操作はエラーになります。タイプミスで空設定として動くことはありません。

緊急停止系（off、del、suspend、expire、unreserve）と list、preview、doctor は例外です。タイプミスした config に引きずられないよう、存在しない明示 config を無視します。

`validate-config` は既定パスでも `config.json` の存在を必須とします。

`config.json` は権限 600 です。bot を使う場合だけ `root:game-share-bot` の 640 にします。通常ユーザーで `presets` を実行すると、カスタムプリセットは表示されず警告が出ます。カタログ検索自体は可能です。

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

## プロファイル alias

config のプロファイル定義に `aliases`（文字列の配列）を書くと、プロファイル名の代わりに alias で指定できます。複数指定できます。

```json
"profiles": {
  "Minecraft": { "preset": "minecraft-java", "aliases": ["MC", "マイクラ"] }
}
```

この場合、`/allow MC`、`/allow マイクラ`、`sudo game-share allow MC <IP>`、`on --profile MC`、`switch MC` などはすべて `Minecraft` として扱われます。CLI の `allow` / `unallow`、`on` / `off` / `del` / `list` の `--profile`、`switch`、`retarget`、ルールへのプロファイル割り当て（`add --profile`、`profile`）で解決されます。webhook の `profile` と `discord.profiles` の要素にも alias を書けます。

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

不一致のまま期限が来ていない場合は、expire が終了コード 1 で知らせます。

対象を絞った `off`、`del`、`unreserve` は、全 OFF になる場合に限り不一致状態でも行えます。

期限切れ時に nft テーブルが手動削除されていても、遮断用ガードテーブルを再設置します。古い DNAT conntrack の復帰を防ぐためです。

Tailscale が停止していても、最後に使った Tailscale IP で `off`、`del`、`suspend`、期限切れ停止が行えます。`mode` が `both`／`public` なら `allow` と `apply` もできます。Tailscale IP が変わった場合は、次の `expire` か `sync-bans` で自動的に追従します。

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

## アンインストール

まず `sudo game-share suspend` を実行してください。起動時フックを止めてから、テーブルと状態を削除してください。

古い conntrack が残っている間は転送が復帰する可能性があります。緊急時は Node Sharing の解除が確実です。

```sh
sudo game-share suspend
sudo systemctl disable --now game-share-bot.service || true
sudo systemctl disable game-share-expire.service game-share-guard.service || true
# Alpine: rc-service game-share-bot stop; rc-update del game-share-bot default
sudo systemctl stop 'game-share-expire-oneshot-*.timer' || true
# Alpine: kill $(cat /var/lib/game-share/expire-oneshot.pid) 2>/dev/null || true
# Alpine: rc-update del game-share-expire default; rc-update del game-share-guard boot
# Alpine 残骸: /etc/sysctl.d/game-share.conf（ip_forward 有効化）
sudo nft delete table ip game_share_managed || true
sudo nft delete table ip6 game_share_managed || true
sudo rm -rf /var/lib/game-share /etc/game-share /usr/local/sbin/game-share
sudo rm -f /etc/systemd/system/game-share-expire.service /etc/systemd/system/game-share-expire.timer /etc/init.d/game-share-expire /etc/systemd/system/game-share-guard.service /etc/init.d/game-share-guard
# bot を使っていた場合
sudo rm -rf /var/lib/game-share-bot /opt/game-share-bot
sudo rm -f /etc/sudoers.d/game-share-bot /etc/systemd/system/game-share-bot.service /etc/init.d/game-share-bot /etc/conf.d/game-share-bot
sudo userdel game-share-bot || true
sudo systemctl daemon-reload || true
```

## 制約と検証範囲

54 ゲームのカタログは候補値を含みます。reference は Valheim のみで、全件の公式ポート照合は未完了です。

candidate は `create --on` では有効化できません。作成と有効化の時に警告が出ます。

例示 config のカスタムプリセットを加えると、`validate-config` は 55 件と表示します。

転送は IPv4 のみです。転送先は既定では RFC1918 かつ直接到達可能な LAN に限定します。状況に応じてグローバル IP の転送先が必要な場合は、config の `allow_global_targets: true` で許可できます（既定 `false`）。CGNAT（100.64.0.0/10、Tailscale IP）は `allow_global_targets` 不要ですが、`mode` が `both`／`public` の場合のみ選択でき、経路が tailscale0 経由でなければ拒否します（public で受けて Tailscale 先ホストへ転送する用途）。ループバック等は転送先にできません。

Pi 自身の IP や、ゲートウェイ経由の転送先は拒否します。

予約ポートは IPv6 でも遮断します。Pi ローカルの同ポートへの到達、他ツール（Docker など）による IPv6 の転送、このホストを経由して LAN 内の IPv6 アドレスへ直接届く通信が対象で、公開側も Tailscale 側も同じです。

`mode` が `both` か `public` で、ポートを 1 つでも登録している場合は、**インターネット側からの IPv6 をポートに関係なく全て drop します**（公開は IPv4 だけのため）。このホスト宛と、このホストを経由する転送の両方です。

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

fingerprint はカーネルに関係する状態だけで計算します。有効ルール、予約ポート、Tailscale IP です。名前や TTL だけの変更は不一致になりません。

OFF や削除の後も conntrack は残ります。再 ON 時に既存接続が復帰する可能性があります。

`doctor` は問題があると終了コード 1 を返します。対象は次のようなものです。

- ワンショット欠落
- 起動時フック未 enable の期限付きルール
- 期限切れのまま ON
- 設定やカタログの不正
- 状態不一致
- 状態ファイルや設定ファイルの権限
- ローカルリスナー競合

外部 NAT ルールの手動確認警告だけでは失敗しません。

新規導入直後（テーブル未設置、ルールなし）は正常として扱います。

単体テストは実カーネルを使用しません。Pi での TCP/UDP、Node Sharing、TTL、TUI の統合試験は未実施です。

緊急時は Node Sharing を解除してください。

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

期限切れは既存のワンショット expire で自動削除されます。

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

## Discord bot

Discord bot も内蔵しています。bot は専用ユーザー `game-share-bot` で動き、root では起動できません。

### bot の導入

root で実行します。先に config の `discord` 節を設定してください。

`sudo sh install.sh --bot` で、ユーザー作成、権限、sudoers、サービスの配置まで行えます。手動の場合は次のとおりです。

```sh
# 専用ユーザー（Alpine: addgroup -S game-share-bot; adduser -S -D -H -s /sbin/nologin -G game-share-bot game-share-bot）
useradd --system --user-group --no-create-home --shell /usr/sbin/nologin game-share-bot

# bot は config を読むだけです。書き込み権限は与えません
chown root:game-share-bot /etc/game-share/config.json
chmod 640 /etc/game-share/config.json

# discord.py（venv の例）
python3 -m venv /opt/game-share-bot
/opt/game-share-bot/bin/pip install discord.py

# root 操作の入口を 1 つだけ許可（sudo が無い Alpine では game-share-bot.doas を使う）
install -m 440 game-share-bot.sudoers /etc/sudoers.d/game-share-bot
visudo -c
```

systemd の場合:

```sh
install -m 600 /dev/null /etc/game-share/bot.env
vi /etc/game-share/bot.env          # DISCORD_TOKEN=... を 1 行書く
install -m 644 game-share-bot.service /etc/systemd/system/
systemctl edit --full game-share-bot.service   # venv を使う場合は ExecStart を変更
systemctl enable --now game-share-bot.service
```

OpenRC の場合:

```sh
install -m 755 game-share-bot.openrc /etc/init.d/game-share-bot
install -m 600 /dev/null /etc/conf.d/game-share-bot
vi /etc/conf.d/game-share-bot       # export DISCORD_TOKEN=... と、venv を使う場合は command / command_args
rc-update add game-share-bot default
rc-service game-share-bot start
```

以前 root で bot を動かしていた場合は、停止してから状態ファイルを移すと、発行済みの許可の延長と前回プロファイルを引き継げます。

```sh
install -d -m 700 -o game-share-bot -g game-share-bot /var/lib/game-share-bot
install -m 600 -o game-share-bot -g game-share-bot /var/lib/game-share/bot-tokens.json /var/lib/game-share-bot/
```

### bot の権限

bot が root で実行できるのは `game-share bot-helper` だけです。引数は取らず、標準入力の JSON で次の操作だけを受け付けます。

- 公開 allow の追加、延長、取り消し
- プロファイルの ON／OFF
- 状態の表示と BAN 履歴の同期
- `/gs-config` で変更できる項目の保存

allow の期限、宛先 IP、最大寿命、使えるプロファイル、`locked` は、helper が config を読んで判定します。bot が乗っ取られても、ルールの追加や転送先の変更、管理者や webhook シークレットの変更はできません。一方で、上の操作自体と、config に書かれた秘密値の読み取りは可能です。bot トークンは config ではなく環境変数で渡してください。

bot は既定の `/etc/game-share/config.json` だけに対応します。

### bot の使い方

友人が `/allow Minecraft` と打つと、ワンタイム URL が発行されます。有効期限は 5 分、1 回限りです。プロファイル alias でも指定できます（例: `/allow MC`）。

プロファイルを省略して `/allow` とだけ打つと、そのアカウントが前回指定したプロファイルが自動で選ばれます。前回指定は bot の状態ファイル（`bot-tokens.json` の `last_profile`）にアカウントごとに保存され、bot 再起動後も残ります。まだ一度も指定していないアカウントは、プロファイル指定を求められます。前回プロファイルが bot で使える範囲から外れている場合も、指定し直しを求められます。

許可されるのは、ボタンを押したときのグローバル IPv4 だけです。開いた画面の「このIPを許可する」ボタンで確定します。チャットのリンクプレビューやセキュリティ製品の自動検査が URL を読み込んだだけでは、許可も消費もされません。`/allow` の返信では、Discord のリンクプレビューも抑制しています。受け口は `robots.txt` で、検索エンジンや AI を含むすべてのクローラーを拒否します。AI 向けの意思表示（`Content-Signal`、`Content-Usage`、`ai.txt`、`tdmrep.json`）と `X-Robots-Tag` ヘッダも返します。従うかどうかは相手次第なので、著名なクローラーは IP でも拒否します（[永続ブロックリスト](#永続ブロックリスト)）。webhook で受け取った URL を Discord に貼る場合は、`<URL>` のように山括弧で囲むとプレビューされません。

- 友人には「ゲームをする端末で、VPN を切って開く」よう伝えてください。
- URL のドメインは IPv4 専用（A レコードのみ）にしてください。

Cloudflare、IPoE、共有 IP などの詳細は [NETWORK.md](NETWORK.md) を参照してください。

Discord でログイン中は 5 分ごとに TTL が延長されます。ログアウト後は `allow_ttl`（既定 1 時間）で失効します。最大寿命は 24 時間です。

延長条件は次のいずれかです。

- Discord プレゼンスがオフラインでない
- 設定したボイスチャンネル（`discord.voice_channel_ids`）に参加している
- 実際のゲーム通信がある（allow の forward ルールの nft カウンタが増えている）

URL 公開先はリバースプロキシ想定です。`trust_forwarded_for` 有効時は `X-Forwarded-For` を実 IP として使います。

プロキシ以外から直接届く構成では、`trust_forwarded_for` を無効にしてください。

bot には Presence Intent と Server Members Intent の有効化が必要です。

### bot の参加方法（初期設定）

1. https://discord.com/developers/applications で「New Application」を作成します。
2. 左メニュー「Bot」→「Add Bot」を選びます。同じ画面の「Privileged Gateway Intents」で Presence Intent と Server Members Intent を ON にして保存します。「Reset Token」でトークンを取得してください。トークンはサーバー側でのみ保持し、公開しないでください。他人が自分のサーバーへ bot を追加できないよう、「Installation」の Install Link を None にしてから「Public Bot」を OFF にします。`guild_id` か `allowed_user_ids` の設定も推奨します。
3. 左メニュー「OAuth2」→「URL Generator」で、スコープ `bot` と `applications.commands` にチェックします。Bot Permissions は最小限（Send Messages 程度）でよいです。生成された URL を開き、参加させたい Discord サーバーを選んで「認証」します。サーバー管理権限が必要です。
4. bot がサーバーに参加し、オンライン表示になれば参加完了です。スラッシュコマンド `/allow` が候補に出ることを確認してください。グローバル同期は反映まで数分かかる場合があります。`discord.guild_id` を設定すると、そのサーバーへ即時同期されます。
5. サーバー側 config の `discord` 節に `public_base_url` と自分の `admin_user_ids`（Discord ユーザー ID）を設定します。上の「bot の導入」の手順で起動してください。
6. 以後の日常設定と運用は Discord コマンドで実施します。

### 利用者と管理者の制限

`/allow` の利用者は、サーバー側 config の `discord.allowed_user_ids` で制限できます。空なら全員です。ロール制限と併用できます。

試行回数制限は `discord.rate_limit` です。既定は 600 秒に 5 回です。

どちらも Discord からは変更できません。

初期設定で `discord.allowed_channel_ids` にチャンネル ID を入れると、そのチャンネルでのみ `/allow` が使えます。空なら制限なしです。

管理者判定は Discord の管理者権限ではありません。サーバー側 config の `discord.admin_user_ids` が正です。

このリスト自体は Discord から変更できません。

未登録者が設定コマンドを使うと、自分のユーザー ID が表示されます。運用者がサーバー側で追加してください。

### Discord コマンドでの設定と運用

設定は Discord コマンドでも変更できます。`admin_user_ids` への登録が必要です。変更は config へ永続化されます。

```text
/gs-config voice-add|voice-remove|ttl|profile-toggle|show|role|notify-channel|public-ip|token-ttl
/gs status|profile-on|profile-off|revoke
```

いずれも管理者向けです。

サーバー側 config の `discord.locked` にキー名（例: `public_ip`）を列挙すると、その設定は Discord から変更できなくなります。

#### サーバー側で config を編集したとき

`discord` 節をファイルで直接編集した場合は、確認してから bot を再起動して適用します。発行済みの URL と許可は、再起動しても期限まで有効です。

```sh
sudo game-share validate-config
sudo systemctl restart game-share-bot     # OpenRC: sudo rc-service game-share-bot restart
```

`ignore_ips` は、加えて `sudo game-share sync-config` も必要です。

`admin_user_ids`、`allowed_user_ids`、`rate_limit`、`locked`、`config_via_discord`、`webhook_secret` は、取り消しをすぐ効かせるため、再起動なしで読み直します。

ロール、チャンネル、TTL なども再起動なしで反映したい場合は、`discord.reload_config` を `true` にして bot を一度再起動します。以後はコマンド実行時と 5 分ごとに読み直します。既定は `false` です。対象の一覧は [CONFIG.md](CONFIG.md) の「反映タイミング」を参照してください。

`discord.config_via_discord: false` で、全設定をサーバー側のみに固定できます。

`discord.public_ip` を設定すると、公開 DNAT の宛先をその IP に制限します。グローバル IP が NIC に直接付いている場合は設定を推奨します。クラウドの 1:1 NAT（NIC はプライベート IP）では一致しないため、`null` のままにしてください。

`discord.guild_id` を設定すると、コマンドはそのサーバーへ即時同期されます。

`/profiles` では、プロファイル一覧（ON/OFF、ポート）と接続先（global IP:port）を表示します。有効な alias がある場合は `alias: MC, マイクラ -> Minecraft` の形でも表示します。

プロファイル定義とレート制限（`rate_pps`）はサーバー側設定のみです。Discord 側では変更できません。

HTTP 受け口は、ループバックに bind してリバースプロキシの背後に置くことを推奨します。

ワンタイム URL の形式は次のとおりです。

`https://games.example.com/<起動時ランダム値>/allow/<64文字ランダム>?token=<64文字ランダム>`

起動時ランダム値は初回起動時に生成され、`bot-tokens.json` に保存されます。再起動しても同じ値が使われ、発行済み URL は自身の有効期限まで有効です。パス側と `token` 側の 64 文字ランダム値は毎回別々に生成され、両方が保存されたハッシュと一致しなければ許可されません。

同じユーザー・プロファイルで IP が変わって再許可された場合、旧 IP の許可は取り消されます。プロファイルが OFF（DORMANT）の間、bot は許可を延長しません。

## webhook

Discord の Webhook は送信専用で、コマンド受信はできません。

bot の代わりに汎用 webhook で受ける場合は、`discord.webhook_secret` を設定してください。

`POST /webhook` にヘッダ `X-Game-Share-Secret` と JSON `{"user":"...","profile":"..."}` を送ると、ワンタイム URL を返します。`user` は 80 文字以内で、`:` は使えません。`profile` には alias も書けます。`profile` を省略すると、その `user` が前回指定したプロファイルを使います。応答 JSON には解決後の正規プロファイル名 `profile` も含まれます。

シークレット保持者は、任意の許可ユーザー名義で発行できる前提です。シークレットは 16 文字以上が必須です。

この場合は受け口が常駐します。プレゼンス判定とボイス判定は使えません。ゲーム通信カウンタ判定は有効です。

## 受け口の単体待ち受けと HTTPS

受け口は単体でも待ち受けられます。

`discord.http_bind: "0.0.0.0"` で全インターフェースに bind します。

`discord.tls_cert` と `tls_key` を設定すると、HTTPS で直接待ち受けます。証明書は Let's Encrypt 等を使ってください。

その場合は `trust_forwarded_for: false` にしてください。有効なまま非ループバックに bind すると IP 詐称が可能になるため、起動時にエラーにします。

### Let's Encrypt

HTTPS をリバースプロキシやトンネルに任せる場合、この節は不要です。bot が直接 HTTPS で待ち受ける場合だけ、次のどちらかで取得します。いずれも bot の受け口を使わないので、受け口が閉じている間も自動で更新できます。

| 方式 | 外から届く必要があるポート | 向いている場合 |
|---|---|---|
| DNS-01 | なし | DNS 事業者の API を certbot のプラグインなどで操作できる |
| HTTP-01（standalone） | 80 | DNS を自動で操作できない |

確認に使うポートは 80 に固定で、変更できません。取得した証明書は、どのポートの HTTPS でも使えます（例: `https://games.example.com:8765`）。bot は非 root なので、1024 未満のポートでは待ち受けられません。443 で公開する場合は、ルーターなどで 443 を `http_port` へ転送してください。

DNS-01 の例です。プラグイン名と認証情報の書き方は、DNS 事業者ごとに違います。プラグインは別途インストールし、認証情報のファイルは `chmod 600` にしてください。

```sh
certbot certonly --dns-cloudflare --dns-cloudflare-credentials /root/dns.ini -d games.example.com
```

DNS-01 では更新のたびに TXT レコードの値が変わります。手作業（`--manual`）では自動更新できないので、API で書き換えられない場合は standalone を使ってください。

standalone では、certbot が確認の間だけ自分で待ち受けます。ルーターで外の 80 をこのホストの 8080 へ転送する例です。ホストの 80 に直接届く場合は `--http-01-port` を外してください。

```sh
certbot certonly --standalone --http-01-port 8080 -d games.example.com
```

確認元の IP は決まっていないので、80 への転送は送信元を絞らず、常に有効にしておきます。更新時以外は待ち受けるものがありません。ホスト側の FW を使っている場合は、そのポートも許可してください。公開側の IPv6 は game-share が閉じるため、ドメインに AAAA レコードは付けません。

bot は非 root なので、`/etc/letsencrypt` の秘密鍵を直接は読めません。次の内容を `/etc/letsencrypt/renewal-hooks/deploy/game-share` に置き、`chmod 755` してください。更新のたびに bot が読める場所へコピーします。

```sh
#!/bin/sh
set -eu
[ "${RENEWED_LINEAGE##*/}" = games.example.com ] || exit 0
d=/etc/game-share/tls
install -d -o root -g game-share-bot -m 750 "$d"
install -o root -g game-share-bot -m 640 "$RENEWED_LINEAGE/privkey.pem" "$d/privkey.pem"
install -o root -g game-share-bot -m 640 "$RENEWED_LINEAGE/fullchain.pem" "$d/fullchain.pem"
```

初回は手動で一度実行し、`tls_cert` に `/etc/game-share/tls/fullchain.pem`、`tls_key` に `/etc/game-share/tls/privkey.pem` を指定して bot を再起動します。

```sh
sudo env RENEWED_LINEAGE=/etc/letsencrypt/live/games.example.com /etc/letsencrypt/renewal-hooks/deploy/game-share
sudo certbot renew --dry-run
```

以後の更新では bot の再起動は不要です。新しい証明書は次の接続から使います。読めない場合や、証明書と鍵が合わない場合は、前の証明書を使い続けて警告を出します。

`discord.acme_challenge_dir` は、certbot の webroot モード用に `/.well-known/acme-challenge/` を配信する設定です。配信するのは受け口が開いている間だけで、`tls_cert` を設定すると HTTPS になり確認に使えないため、自動更新には向きません。使う場合は `-w <dir>` に対して `<dir>/.well-known/acme-challenge` を指定します。

### Cloudflare 等のプロキシ経由

`trust_forwarded_for: true` と `client_ip_header: "CF-Connecting-IP"` で実 IP を取得します。

ただしオリジンへ直接到達できると、ヘッダ詐称が可能になります。

オリジンはプロキシの IP レンジに制限してください。またはトンネルや Authenticated Origin Pulls で迂回を塞いでください。

## mode

`mode` は `tailscale`、`public`、`both` で明示切替できます。

Discord 設定は必須ではありません。bot を使わない公開運用（CLI allow や webhook のみ）も可能です。

mode は render に効きます。

- `tailscale`: 公開 allow が無効
- `public`: Tailscale DNAT が無効
- `both`: 両方有効

## 守りのルール（BAN、DoS）

allow ルールには送信元ごとのレート制限が付きます。200pps 超（burst 400）は drop です。

許可されていない公開トラフィックは、登録済みポート宛なら常に明示 drop されます。drop するだけで、未許可というだけでは BAN しません。送信元は詐称できるため、1 発で BAN すると無関係な人を締め出すためです。

forward 方向も明示 deny です。管理対象ポートへの転送は、Tailscale 経路（gate 通過）と DNAT 済み公開経路以外は drop されます。

受け口自体にも送信元 IP 単位のレート制限があります。10 分に 30 回までです。`trust_forwarded_for` 有効時は、プロキシではなく訪問者の IP で数えます。トークンや webhook シークレットの総当たりを抑えます。

OFF や期限切れ時は conntrack エントリも削除します。`conntrack` コマンドがある場合です。古い UDP 疑似セッションが更新され続けないようにします。

### BAN

次の送信元は `ban` セットに入ります。未許可のアクセスは drop だけで、BAN しません。

- 1 つのポートへの新規接続が毎秒 `dosban_rate_pps`（既定 200）件を超えた（allow が有効なゲームポートと `dosban_ports`。ポートごとに数えます）
- allow が有効なゲームポートへの同時接続が 50 を超えた
- 管理者の `/gs revoke`、CLI の `unallow`（IP を指定した場合）

前の 2 つ（自動 BAN）は、LAN（プライベート IP）、ループバック、`ignore_ips`、転送先に登録したグローバル IP には行いません。このホスト内の通信（ループバック）は、BAN と blocklist の対象外です。

BAN 中は 1 時間、Tailscale 経由を除く全 IN を drop します。例外は、このホスト自身が始めた通信への応答だけです。送信元を詐称されて DNS サーバーなどが BAN されても、名前解決は止まりません（blocklist の IP からの応答は drop します）。

管理者が `/gs revoke` か CLI の `unallow` で許可を取り消すと、その IP を 1 時間 BAN します。CLI では `--no-ban` で BAN を省けます。友人が自分で実行する Discord の `/unallow` は、許可を消すだけで BAN しません。`/allow` ですぐ入り直せます。IP を指定しない一括の `unallow` は、`suspend` と同じく BAN しません。

過去 BAN された IP は履歴を保持します。3 回目で永久 BAN になり、[永続ブロックリスト](#永続ブロックリスト)に書き込まれます。

BAN 中の IP も、もう一度許可すれば BAN が解除され、すぐ遊べます。それまでの BAN の回数も消えます。

**友人が自分で解除できるのは、BAN 中でも URL のページを開ける構成だけです。** BAN は全ポートを止めるため、URL のドメインがこのホストを直接指している場合（bot の直接待ち受けや、同じホストのリバースプロキシ）は、ページも開けません。1 時間待つか、管理者が CLI で `allow` または `unban` してください。Cloudflare のプロキシやトンネル経由なら開けます。

| BAN の理由 | 友人が `/allow` の URL を開いてボタンを押す | 管理者が CLI で `allow` |
|---|---|---|
| 自動 BAN（大量の新規接続） | 解除 | 解除 |
| CLI の `unallow` | 解除 | 解除 |
| 管理者の `/gs revoke`、CLI の `unallow --revoke` | 1 時間は解除されない | 解除 |
| 永久 BAN | 解除されない（`unban` か `block --remove` が必要） | 解除されない（`unban` か `block --remove` が必要） |

解除されなかった場合は、ボタンを押した後の画面に「BAN 中」と表示されます。blocklist に載っている場合も同じ表示です（`blocklist-exempt` で外します）。

`discord.ignore_ips` の IP は BAN されません。既に BAN 中の場合は、`sync-config` で解除されます。fail2ban の ignoreip 相当です。

BAN と blocklist の判定は forward フックでも、allow の有無によらず往路と復路の両方で行います。既存接続も切れ、ゲームサーバーから相手への送信も止まります。CrowdSec 相当です。

テーブル再描画時は、BAN と blocklist セットの中身を退避して復元します。永久 BAN も保持します。

### 許可済みでも DoS は弾く

許可済みの送信元でも、違反があれば繋がりません。

- allow 毎 200pps 超（burst 400）は drop
- 同時接続 `ct count` 50 超は BAN 追加（1 時間）＋drop。BAN は revoke 扱いで allow も失効します
- 条件付き BAN（既定で毎秒 200 件超の新規接続で BAN 追加）は許可済みでも発火。確立済み通信のパケット数は数えません

明示 deny として、必要な通信以外は forward と input の両方で drop します。管理対象外ポートの一般転送は妨げません。こちら側から始めた通信への応答は、送信元ポートが登録済みポートと同じ番号でも通します。自動 BAN の判定は、LAN 以外からこのホスト宛に届いた通信だけが対象です。

### 公開ホストでの注意

送信元 IP は詐称できます。未許可の 1 発では BAN しませんが、詐称したパケットを大量に送られると、無関係な IP が自動 BAN されることはあります。3 回で永久 BAN です。詐称による BAN を完全に避けたい場合は、`dosban_profile_ports: false` でゲームポートの判定を減らせます（同時接続 50 超の判定は残ります）。

締め出しを防ぐため、次の IP は必ず `discord.ignore_ips` に入れ、`sync-config` で反映してください。bot を使わない場合も同じキーです。

- 管理用の接続元 IP
- サーバーが使う DNS リゾルバや監視元の IP
- このホストをルーターとして使う LAN 端末がある場合は、その端末が使う外部 DNS の IP（`lan_ban_exempt: true` なら不要。ただし転送先に登録した端末の分は必要）

このホスト自身の名前解決は、DNS サーバーが BAN されても止まりません。一方、このホストを経由する LAN 端末の通信は、BAN 中の IP とは往復とも止まります。送信元を詐称した大量の通信で外部 DNS（例: `1.1.1.1`）が BAN されると、その DNS を直接使う LAN 端末は名前解決できなくなります。config の `lan_ban_exempt: true` で、LAN 端末から始めた通信を BAN と blocklist の対象外にできます（転送先に登録した端末を除く。詳細は CONFIG.md）。

誤って BAN された場合は `sudo game-share unban <IP>` で解除します。Tailscale 経由の接続は BAN の対象外なので、復旧経路として確保しておくと安全です。

game-share は登録済みポート以外を閉じません。使わないポートは「既定 drop のファイアウォール」の設定ですべて drop にしてください。

### blocklist

著名ブラックリスト（Spamhaus DROP、blocklist.de）を `blocklist` セットに読み込みます。初回接続時から drop できます。

自動では更新しません。cron などで 1 日 1 回程度、`game-share update-blocklist` を実行してください。

```text
# /etc/cron.d/game-share-blocklist
30 4 * * * root /usr/local/sbin/game-share update-blocklist >/dev/null
```

更新は単一の nft トランザクション（flush＋add）で原子的に行います。失敗時は旧リストを保持します。フィードは 5MB、件数は 20 万件が上限で、超過や取得失敗では更新しません。

掲載された IP は、許可しても `unban` しても通りません。友人の IP が載っていた場合などは、専用のコマンドで外します。

```bash
sudo game-share blocklist-exempt 203.0.113.5            # 外す。以後の更新や再起動でも載らない
sudo game-share blocklist-exempt                        # 外している IP の一覧
sudo game-share blocklist-exempt 203.0.113.5 --remove   # 取り消す。次の update-blocklist から反映
```

範囲で載っている場合も、指定した 1 つの IP だけを外します。掲載中の IP を `allow` や `unban` すると、このコマンドを案内します。外しても BAN は別に判定します。

### 永続ブロックリスト

管理者が外すまで、全ポートで拒否し続ける IP の一覧です。公開ブラックリストとは別に管理します。

| 種類 | 内容 | 保存先 |
|---|---|---|
| 3 回 BAN | 3 回目の BAN で自動登録 | `/var/lib/game-share/permanent-blocklist.json` |
| 手動 | `block` で登録した IP やネットワーク | 同上 |
| クローラー | 各社が公式に公開しているクローラーの IP。最初から同梱 | `/etc/game-share/crawler-ips.json`（更新分は `/var/lib/game-share/`） |

```bash
sudo game-share block                            # 一覧
sudo game-share block 198.51.100.7               # 登録（198.51.100.0/24 のような範囲も可。例の IP は文書用なので実際の IP に変える）
sudo game-share block 198.51.100.7 --remove      # 外す（3 回 BAN の解除も兼ねる）
```

手動とクローラーの IP とは、往復とも通信を止めます（Tailscale 経由を除く）。3 回 BAN の IP は BAN と同じ判定で、このホスト自身が始めた通信への応答だけは通します。送信元を詐称されて DNS サーバーが載っても、名前解決を止めないためです。

クローラーの対象は Google、Bing、Apple、DuckDuckGo、OpenAI、Anthropic、Mistral、Common Crawl、Ahrefs です。`update-blocklist` のたびに公式の一覧から更新し、取得できない分は前の一覧を使い続けます。公式の一覧が無いもの（Discord のプレビューなど）や、一覧に載らない IP から来るものは対象外です。

このホストで検索に載せたい Web サイトも公開している場合は、config の `block_crawlers` を `false` にして `sync-config` してください。Cloudflare などのプロキシ経由では、接続元がプロキシの IP になるため効きません。プロキシ側の機能で拒否してください。

FireHOL level1 は採用しません。bogon（私設帯、Tailscale 帯）を含むためです。

### DoS BAN の対象ポート

`dosban_ports` で、DoS BAN 対象の追加ポート（管理、web 等）を設定できます。無ければ管理ポートが既定です。

`dosban_profile_ports: false` で、各プロファイルのポートへの DoS BAN を一律無効にできます。

`dosban_rate_pps` で DoS BAN の判定レートを変更できます。既定は 200 pps で、burst はその 2 倍です。サーバー側設定のみで、Discord からは変更できません。変更後は `sync-config` で反映します。

### 著名実装との比較

fail2ban の既定は、10 分に 5 回失敗で 10 分 BAN です。

CrowdSec の既定 BAN は 4 時間です。

本実装は、未許可のアクセスは drop だけにし、大量の新規接続だけを自動 BAN します。

再犯で BAN を延ばす fail2ban の `bantime.increment` 相当は、3 回で永久 BAN として実装しています。

## レート制限の目安

既定は 200pps（burst 400）です。

プロファイルに `rate_pps` を書くと上書きできます。無ければ既定を使います。

目安として、Minecraft 20tick、Valheim、Terraria 等の通常プレイは、1 人あたり数十 pps 程度です。

チャンク読込等のバーストでも数百 pps 程度です。

シューター 64tick は高めです。300〜500 程度を見てください。

同時利用は最大で 1 ゲーム 3 名、または 2 ゲーム各 1 名を想定しています。そのため既定 200pps で十分狭い設定です。

## 状態遷移

| 対象 | 遷移 | 既存接続 |
|---|---|---|
| ルール | OFF → ON（TTL 任意）→ 期限切れ / OFF | gate drop と conntrack 削除で切断 |
| allow | 発行 → 延長（在席、ボイス、通信。最大寿命 24h で打ち切り）→ 失効 / unallow / revoke | forward accept は有効 IP 限定。失効で切断し conntrack 削除 |
| 接続（自然解消） | 確立 → 相手やゲーム側の切断、無通信タイムアウト → conntrack 消滅 → 許可済みに戻る（TTL が残れば再接続可） | コード不要（カーネル任せ）だが遷移として明記 |
| 接続（異常） | 確立 → 失効 / OFF / suspend / del → 強制切断（相手は接続中のつもり。再送 drop の後にタイムアウト） | gate / forward drop と conntrack 削除 |
| ルール削除 | ON → del（予約は残り、プロファイル最後のルールなら allow も削除）→ unreserve でガード解除 | forward drop と conntrack 削除 |
| 不一致 | カーネル改ざん / 手動削除 → mismatch → apply で復旧 / suspend で停止 | allow / unallow も保存状態を再描画する。on などは拒否 |
| bot 再起動 | granted 期限内は復元、期限を跨ぐと失効。トークン未償還は受け口を再起動 | - |
| トークン | 発行 → 5 分以内に 1 回だけ償還（失敗時は消費しない） | - |
| granted | 許可時に期限付きで記録 → 延長で更新 → 失効で削除 | - |
| ワンショット | 最寄り期限に設置 → 発火（`last_expire` 記録）/ 未発火は起動時フックで削除 | - |
| カーネル | fingerprint 照合。詳細は状態遷移図の⑤ | - |

## 既存モデルとの比較

fwknop（Single Packet Authorization）との比較です。

- fwknop は、暗号化 SPA パケット 1 つで送信元 IP に短時間（既定 30 秒）だけポートを開けます。期限後はルールを削除します。既存接続は ESTABLISHED 許可で生き残る設計です。開けるための窓であり、切断は目的ではありません。
- game-share は、Discord 認証とワンタイム URL で許可し、在席と通信で延長します。期限後は既存接続も切断します。forward accept を有効 IP に限定し、conntrack も削除します。ゲームセッションの終了を保証する側に倒しています。
- リプレイ対策は、fwknop がダイジェスト記憶と時刻窓です。game-share は 64 文字×2（各 256 ビット）、1 回限り、ハッシュ保存のトークンです。
- 受け口の露出は、fwknop が無応答スニッフで不可視です。game-share は HTTPS 受け口が見える代わりに、レート制限と短命トークンで抑えます。

## 通信状態遷移図

状態はホスト側の許可と conntrack 疑似セッションです。

UDP 自体に状態は無く、相手の認識とはずれます。切断後も相手は接続中のつもりで再送し、タイムアウトで初めて切断を認識します。

図は 5 枚に分けています。1 つの接続に対して、①〜③は同時に成り立つ別々の状態です。

### ① 公開経路（allow と接続）

```mermaid
stateDiagram-v2
    CLOSED: CLOSED 許可なし
    AUTHORIZED: AUTHORIZED 許可済み・接続なし
    ESTABLISHED: ESTABLISHED 接続中
    DORMANT: DORMANT 許可は残るが転送停止
    CUT: CUT 強制切断（相手は接続中のつもり）
    [*] --> CLOSED
    CLOSED --> AUTHORIZED: allow / URL償還
    CLOSED --> DORMANT: プロファイルOFF中の allow
    CLOSED --> CLOSED: mode=tailscale は allow を拒否
    AUTHORIZED --> ESTABLISHED: 最初のパケット / DNAT
    AUTHORIZED --> AUTHORIZED: 延長 / 再allow
    AUTHORIZED --> CLOSED: 失効・unallow・suspend・del・IP変更時の旧IP
    AUTHORIZED --> DORMANT: off・switch・ルールTTL切れ・mode=tailscale
    ESTABLISHED --> ESTABLISHED: 延長 / 再描画（applyなど）
    ESTABLISHED --> ESTABLISHED: rate_pps 超過分だけ drop
    ESTABLISHED --> AUTHORIZED: 自然解消 / ホスト再起動
    ESTABLISHED --> CUT: 許可の終了（AUTHORIZED から CLOSED と同じ条件）
    ESTABLISHED --> CUT: 転送停止（AUTHORIZED から DORMANT と同じ条件）
    CUT --> CLOSED: 許可が終了していた場合
    CUT --> DORMANT: 許可が残っている場合
    DORMANT --> AUTHORIZED: on・switch・mode 復帰（許可期限内）
    DORMANT --> CLOSED: 失効・unallow・suspend・del
```

- 登録済みポートには、`mode`、ON／OFF、allow の有無によらず、公開側にも常に明示 drop の規則があります（IPv6 も同じ）。allow が付いて初めて、その IP だけを通す規則が加わります。
- **CLOSED は便宜上の状態名で、実態は全て drop です。** ポートを「閉じている」と応答（RST など）することもありません。
- 起動時も同じです。起動時ガード（`game-share-guard`）が、ネットワークの開始前に登録済みポートを全て drop にします。許可の復旧は、Tailscale の起動後に起動時フックが行います。
- 例外は、未登録のポートと `unreserve` したポートです。game-share は関与しません。ホスト側の既定 drop で閉じてください。
- 再起動時は、期限を確認してから許可を復旧します。停止中に期限が切れたルールは削除し、ルールが無くなったプロファイルの allow も削除します。

### ② BAN と blocklist（送信元 IP ごと）

```mermaid
stateDiagram-v2
    NORMAL: NORMAL 制限なし
    BANNED: BANNED 一時BAN（1時間）
    PERMANENT: PERMANENT 永久BAN
    BLOCKLISTED: BLOCKLISTED 公開リスト・クローラー・手動登録
    [*] --> NORMAL
    NORMAL --> NORMAL: 未許可アクセス（詐称を含む）は drop だけ
    NORMAL --> BANNED: 同時接続 50 超
    NORMAL --> BANNED: 1 ポートへの新規接続が毎秒 dosban_rate_pps 超
    NORMAL --> BANNED: /gs revoke・CLI の unallow
    NORMAL --> NORMAL: ignore_ips と LAN は自動 BAN しない（未許可の通信は drop）
    BANNED --> BANNED: 再描画・再起動（残り時間を引き継ぐ）
    BANNED --> NORMAL: 1時間経過 / unban
    BANNED --> NORMAL: 再度 allow（URL は revoke による BAN を除く。BAN の回数も消去）
    BANNED --> PERMANENT: 通算3回目
    PERMANENT --> PERMANENT: 再描画・再起動
    PERMANENT --> NORMAL: unban / block --remove（履歴も削除）
    NORMAL --> BLOCKLISTED: update-blocklist で掲載 / block
    BLOCKLISTED --> BLOCKLISTED: 更新失敗・再起動（旧リストを維持）
    BLOCKLISTED --> NORMAL: update-blocklist で除外 / blocklist-exempt / block --remove（手動登録）
```

- BANNED、PERMANENT、BLOCKLISTED の間は、Tailscale 経由を除く全 IN を drop します（BAN 中でも、このホスト自身が始めた通信への応答は通します。`lan_ban_exempt: true` の場合は LAN の通信も除きます）。接続中でも切れます。BAN と掲載は重なることがあり、両方が解けるまで通信できません。
- BAN より前に得た allow は、BAN と同じ瞬間にカーネルの許可リスト（`allowed` セット）から外れ、①は CLOSED になります（互換モードでは次の `sync-bans` か `expire` の時点）。`ban` セットが壊れたり満杯になったりしても、許可は残りません。BAN 後に取り直した allow は BAN も解除します（revoke による BAN と永久 BAN は上の表のとおり）。blocklist は allow を削除しません。
- 保存ファイル側の allow の削除と回数の集計は、`sync-bans` やルールの再描画時に行います。bot は 5 分ごと、bot が無い場合も有効な allow がある間は 30 分以内ごとに自動で行います。cron は不要です。
- BAN の保存も `sync-bans` やルールの再描画時です。直前に起きた BAN は、保存前に再起動すると失われます。

### ③ ワンタイム URL と bot の許可記録

```mermaid
stateDiagram-v2
    NONE: NONE なし
    TOKEN: TOKEN URL発行済み
    REDEEMING: REDEEMING 償還処理中
    GRANTED: GRANTED bot が許可を記録
    [*] --> NONE
    NONE --> TOKEN: Discord の allow / webhook
    NONE --> NONE: 権限なし・回数制限・mode=tailscale で拒否
    TOKEN --> REDEEMING: ボタンを押す（同時に押しても 1 件だけ）
    TOKEN --> NONE: token_ttl 経過
    TOKEN --> TOKEN: bot 再起動（期限内は有効）
    REDEEMING --> GRANTED: allow 成功 / ①は AUTHORIZED
    REDEEMING --> TOKEN: allow 失敗（URLは消費しない）
    GRANTED --> GRANTED: 在席・ボイス・実通信で延長 / bot 再起動
    GRANTED --> GRANTED: 別IPで償還（旧IPを取り消し）
    GRANTED --> NONE: 期限切れ
    GRANTED --> NONE: /gs revoke・CLI の unallow / ②は BANNED
    GRANTED --> NONE: 本人の /unallow・suspend・del・一括 unallow・unallow --no-ban（BAN なし）
```

- サーバー側で許可を終えた場合、通信はその場で止まります。bot の記録は次の確認時（5 分ごと）に消えます。
- 最初の許可から `max_allow_lifetime`（既定 24 時間）を過ぎた場合と、①が DORMANT の間は延長しません。そのまま期限切れになります。
- 受け口への要求が送信元ごとに 10 分 30 回を超えると、状態を変えずに 429 を返します。

### ④ Tailscale 経路

```mermaid
stateDiagram-v2
    UNMANAGED: UNMANAGED 未登録（game-share は関与しない）
    CLOSED: CLOSED 予約済み・OFF（drop）
    LISTEN: LISTEN ON・接続なし
    ESTABLISHED: ESTABLISHED 接続中
    CUT: CUT 強制切断
    [*] --> UNMANAGED
    UNMANAGED --> CLOSED: add --off・create・import-config・sync-config
    UNMANAGED --> LISTEN: add・create --on
    CLOSED --> LISTEN: on・switch
    CLOSED --> CLOSED: del（ポートの予約は残る）
    CLOSED --> UNMANAGED: unreserve（ルール削除後のみ）
    LISTEN --> ESTABLISHED: パケット / DNAT
    LISTEN --> LISTEN: 再描画・再起動（期限内）
    LISTEN --> CLOSED: off・他への switch・TTL切れ・suspend・del・mode=public
    ESTABLISHED --> ESTABLISHED: 再描画（applyなど）
    ESTABLISHED --> LISTEN: 自然解消 / ホスト再起動
    ESTABLISHED --> CUT: LISTEN から CLOSED と同じ条件
    CUT --> CLOSED: 相手はタイムアウトで切断を認識
```

- ルールは、①の公開経路と④の Tailscale 経路で共通です。`mode` が片方だけの場合、もう片方は ON でも転送しません。
- Tailscale が停止していても、停止側への遷移は行えます。

### ⑤ 保存状態とカーネルの一致

```mermaid
stateDiagram-v2
    NOTABLE: NOTABLE テーブルなし
    GUARD: GUARD 登録済みポートを全て drop（転送なし）
    SYNCED: SYNCED 一致
    MISMATCH: MISMATCH 不一致
    FOREIGN: FOREIGN 同名の他者テーブル
    [*] --> NOTABLE
    NOTABLE --> SYNCED: 最初の変更 / 起動時フックが復旧
    NOTABLE --> GUARD: 再起動（ネットワーク開始前）
    GUARD --> SYNCED: 起動時フックが復旧
    SYNCED --> SYNCED: 通常の変更
    SYNCED --> NOTABLE: 再起動・テーブルの手動削除
    SYNCED --> MISMATCH: 改変・適用失敗・Tailscale IP の変更・版の更新
    MISMATCH --> SYNCED: Tailscale IP の変更だけなら、次の expire・sync-bans などで自動
    MISMATCH --> SYNCED: apply・suspend・allow・unallow・期限到来時の expire
    MISMATCH --> SYNCED: off・del・unreserve（全ルールが OFF になる場合のみ）
    MISMATCH --> MISMATCH: on・switch・add などは拒否
    SYNCED --> FOREIGN: 構成の異なるテーブルに置き換わった
    NOTABLE --> FOREIGN: 他者が同名テーブルを作成
    FOREIGN --> FOREIGN: 変更を拒否（停止だけは保存）
    FOREIGN --> NOTABLE: 手動で削除
```

## テスト

```sh
sh test.sh
```

単体・回帰テストと CLI スモークテストを実行します。必要なのは Python 3 だけです。root は不要です。

結合テストは root が必要です。隔離したネットワーク名前空間に Pi、LAN 側ホスト、友人役、インターネット側ホストを作り、実際の nftables と TCP/UDP 通信で確認します。

確認するのは転送、OFF、TTL 期限切れ、再起動後の復旧、公開 allow、BAN、blocklist の復元です。ホストのネットワークや `/var/lib/game-share`、`/etc/game-share` には触れません。

Tailscale 本体と Node Sharing は再現しません。

```sh
sudo sh tests/integration_netns.sh
# 一部だけ: GSIT_ONLY=core / public / relay / conflict / compat / paths / permanent / lists / matrix / robust / damaged / random（同時に実行できます）
sudo env GSIT_ONLY=public sh tests/integration_netns.sh
```

`random` は、複数プロファイル・公開・Tailscale・BAN・再起動・ホスト側ファイアウォールをランダムに組み合わせ、操作のたびに実際の通信の結果を、仕様だけから書いたモデル（`tests/random_states.py`）と照合します。`GSIT_SEED` で同じ操作を再現し、`GSIT_STEPS` で長くできます。

### 外部からの確認

導入後の最初の確認用です。クラウド側のファイアウォールや実際の回線、bot の動作は、外からしか確かめられません。友人側の端末（Tailscale と VPN は切る）に `tests/external_check.py` を 1 つコピーして実行します。必要なのは Python 3.8 以上だけです。

```sh
python external_check.py games.example.com --game tcp/25565 --game udp/19132 --unallow
```

許可前は閉じている、URL を開いてボタンを押すと繋がる、使っていないポートは閉じている、`/unallow` で再び閉じる、の順に確認します。

- 自分が管理しているサーバーだけに使ってください。
- ドメインが Cloudflare などのプロキシを通る場合は、ドメインの代わりにサーバーのグローバル IP を指定してください。
- UDP は、ゲームが問い合わせに応答しない場合「?」になります。実際のゲームで確認してください。

