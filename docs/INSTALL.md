# 導入・更新・アンインストール

game-share の導入手順です。概要は [README.md](../README.md) を参照してください。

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
install -m 644 data/game-presets.json /etc/game-share/game-presets.json
install -m 644 data/crawler-ips.json /etc/game-share/crawler-ips.json
[ -e /etc/game-share/config.json ] || install -m 600 examples/game-share-config.example.json /etc/game-share/config.json
vi /etc/game-share/config.json
game-share validate-config
```

サービスを配置した後（systemd か OpenRC の節）で、設定を反映します。

```sh
sudo game-share sync-config   # config のプロファイルと ignore_ips などを登録
sudo game-share doctor
```

### systemd

Debian／Ubuntu 系の例です。他のディストリビューションでは、パッケージ名とインストール方法を読み替えてください。

```sh
sudo apt install python3 nftables iproute2 conntrack
(cd services/systemd && sudo install -m 644 game-share-expire.service game-share-guard.service game-share-relay.service /etc/systemd/system/)
sudo systemctl daemon-reload
sudo systemctl enable game-share-expire.service game-share-guard.service
# IPv4 の転送。Subnet Router として設定済みなら不要
echo 'net.ipv4.ip_forward=1' | sudo tee /etc/sysctl.d/game-share.conf
sudo sysctl -p /etc/sysctl.d/game-share.conf
```

`game-share-relay.service` は [IPv6 を IPv4 に変換する](NETWORK.md#ipv6-で遊ぶ)ときだけ、game-share が自分で起動します。`enable` は不要です。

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
# 起動時フック（期限の確認と、ルールの復旧）
install -m 755 services/openrc/game-share-expire.openrc /etc/init.d/game-share-expire
rc-update add game-share-expire default
# 起動時ガード（ネットワーク開始前に登録済みポートを閉じる）
install -m 755 services/openrc/game-share-guard.openrc /etc/init.d/game-share-guard
rc-update add game-share-guard boot
# IPv6 を IPv4 に変換するとき用（game-share が起動する。rc-update は不要）
install -m 755 services/openrc/game-share-relay.openrc /etc/init.d/game-share-relay
```

TTL はポーリングしません。期限にワンショット（sleep プロセス）を設置します。

起動時フックは、期限切れのルールを削除し、残りのルールと許可を復旧します。

`doctor` はワンショットの有無、boot runlevel 登録、最終 expire 時刻を確認します。欠けていれば再設置します。

`nftables-openrc` サービスを有効化している場合は注意してください。その設定で game-share のテーブルを消さないようにしてください。game-share 自体はそのサービスを必要としません。

TUI は python3 同梱の curses を使います。表示が崩れる場合は `apk add ncurses-terminfo-base` を入れてください。

## 既定 drop のファイアウォール（公開ホストでは必須）

**使っていないポートは、既定ですべて drop にしてください。** game-share が閉じるのは登録済みポートだけです（IPv4 の場合。`public`／`both` の IPv6 は、未登録のポートや転送も閉じます）。それ以外のポートは管理外なので、ホスト側で閉じる必要があります。クラウドのファイアウォールがある場合も、両方で閉じることを推奨します。

| 担当 | テーブル | 優先度 | 役割 |
|---|---|---|---|
| game-share | `ip` / `ip6` `game_share_managed` | -5（先） | 登録済みポートの drop、allow、BAN |
| ホスト | `inet host_firewall` | 100（最後） | 許可していない通信をすべて drop |

以前の見本を使っていて `"ipv6": "to-v4"` を使う場合は、見本の input にある `61001-65000` の行を、今のファイルにも足してください。変換する通信はこのホスト宛に届くため、この行が無いと閉じたままです。

見本は `examples/host-firewall.example.nft` です。IPv4 と IPv6 の両方に効きます。テーブルを分けてあるため、game-share がルールを再描画しても影響しません。nftables では、どこかで drop された通信は確定で、別テーブルの accept では復活しません。そのため、最後の既定 drop を通るには両方の許可が必要です。

1. 見本をコピーし、`SSH_ADMIN`（管理元 IP）と `SSH_PORT` を必ず書き換えます。bot を使う場合は、リバースプロキシの 80／443 の行も有効にします。

   ```sh
   sudo install -d -m 755 /etc/nftables.d
   sudo install -m 600 examples/host-firewall.example.nft /etc/nftables.d/host-firewall.nft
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
   After=local-fs.target nftables.service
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

逆に、他ツールの drop も game-share の許可では覆りません。Docker や ufw が転送を既定 drop にしている環境では、allow しても通らないことがあります。その場合は、そのツール側でも転送を許可してください（Docker の例: `iptables -I DOCKER-USER -m conntrack --ctstate DNAT -j ACCEPT`）。`"ipv6": "on"` を使う場合は、IPv6 側にも同じ許可が必要です（`ip6tables -I DOCKER-USER -m conntrack --ctstate DNAT -j ACCEPT`）。

- Alpine に `systemd-run` はありません。手順 2 は `(sleep 120; nft delete table inet host_firewall) &` で代用し、確認後にそのプロセスを止めます。起動時の読み込みは OpenRC のサービスで行ってください。
- ディストリビューション標準の `nftables` サービスは、設定の先頭に `flush ruleset` があることが多く、再起動すると game-share と Tailscale のルールまで消えます。消えた場合は、Tailscale を再起動し、`sudo game-share apply` と `sudo systemctl restart host-firewall.service`（上の手順 4 で作った場合）で戻してください。
- ufw や firewalld を使っている場合は、それを既定 drop にし、転送側で `ct status dnat` を許可してください（`"ipv6": "on"` を使う場合は IPv6 でも）。`"ipv6": "to-v4"` を使う場合は、受信側でも IPv6 の TCP/UDP 61001〜65000 を、同じく `ct status dnat` の条件付きで許可します。この見本との併用は不要です。
- Subnet Router を兼ねるホストでは、見本の forward にある `tailscale0` の行を有効にしてください。
- 見本は、このホストを経由する通信も既定で止めます。Docker のコンテナーや、このホストをルーターにしている LAN の端末が外へ出られなくなる場合は、見本の forward にある該当の行を有効にしてください。
- 見本の SSH の許可は IPv4 だけです。IPv6 で SSH する場合の行も見本にありますが、`public`／`both` では game-share が IPv6 を閉じるため使えません。

## 既存版からの更新

`sudo sh install.sh`（bot を使う場合は `--bot`）で更新したら、`sudo game-share apply` でルールを新しい版のものに入れ替えます。適用するまでは前の版のルールが動き続け、`list` は不一致と表示します。設定ファイルも変えた場合は、続けて `sudo game-share sync-config` を実行します。

- 7.0 で配布物のファイルをフォルダに分けました。導入先の場所は変わらないので、古いファイルの片付けは不要です。手順やスクリプトで配布物のファイル名を直接指定している場合だけ、[README のフォルダ一覧](../README.md#フォルダ)に合わせて直してください。
- `ipv6` を書いていないプロファイルの動作は変わりません。設定ファイルと状態ファイルもそのまま使えます。
- 前の版に戻す場合は、次の順で行います。IPv6 の許可が残っていると前の版は状態ファイルを読めず、7.0 のルールは前の版では置き換えられないためです。先に `config.json` から、7.0 で増えた項目（各プロファイルの `ipv6` と `target6`、トップレベルの `default_target6`、`discord.ignore_ips` に書いた IPv6）を消してください。残っていると前の版は設定全体を受け付けず、bot も動きません。

  ```sh
  sudo game-share suspend
  sudo cp /etc/game-share/game-share.previous /usr/local/sbin/game-share
  sudo nft delete table ip game_share_managed; sudo nft delete table ip6 game_share_managed; sudo game-share apply
  ```

  その後、使うプロファイルを `on` し直し、bot を使っている場合は再起動します。

手動で更新する場合の手順です。

1. `sudo game-share validate-config` で既存 config を確認する。22 などの管理ポートを登録済みの場合は、更新前に旧版で `del` と `unreserve` を行う（登録済みポートは LAN と公開側からも閉じるため、SSH が切れます）
2. `sudo game-share suspend` で全ルールを OFF にする
3. `/var/lib/game-share` と `/etc/game-share` をバックアップする
4. 本体とカタログを更新する。既存の `config.json` は上書きしない
5. systemd の場合は unit を更新し（`game-share-relay.service` も追加）、`sudo systemctl daemon-reload` する
6. 旧版の `game-share-expire.timer` があれば `sudo systemctl disable --now game-share-expire.timer` で止めて削除する
7. `sudo systemctl enable game-share-expire.service game-share-guard.service` で起動時フックと起動時ガードを有効化する
8. Alpine の場合は init スクリプトを差し替え、`rc-update add game-share-expire default` と `rc-update add game-share-guard boot` を実行する
9. 再度 `sudo game-share suspend` で同期する
10. 必要なプロファイルだけ `on` し直す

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
# IPv4 の転送を他で使っていなければ: sudo rm /etc/sysctl.d/game-share.conf
sudo nft delete table ip game_share_managed || true
sudo nft delete table ip6 game_share_managed || true
sudo systemctl stop game-share-relay.service || true   # Alpine: rc-service game-share-relay stop
sudo rm -rf /run/game-share
sudo rm -rf /var/lib/game-share /etc/game-share /usr/local/sbin/game-share
sudo rm -f /etc/systemd/system/game-share-expire.service /etc/systemd/system/game-share-expire.timer /etc/init.d/game-share-expire /etc/systemd/system/game-share-guard.service /etc/init.d/game-share-guard /etc/systemd/system/game-share-relay.service /etc/init.d/game-share-relay
# IPv6 の転送を有効にしていた場合: /etc/sysctl.d/game-share-ipv6.conf
# bot を使っていた場合
sudo rm -rf /var/lib/game-share-bot /opt/game-share-bot
sudo rm -f /etc/sudoers.d/game-share-bot /etc/systemd/system/game-share-bot.service /etc/init.d/game-share-bot /etc/conf.d/game-share-bot /etc/doas.d/game-share-bot.conf /etc/cron.d/game-share-blocklist
sudo userdel game-share-bot || true
sudo systemctl daemon-reload || true
```
