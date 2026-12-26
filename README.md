# game-share 6.7.3

Raspberry Pi の既存 Tailscale Subnet Router に IPv4 TCP/UDP 転送を追加するツール。

## テスト

```sh
sh test.sh
```

106件の単体・回帰テストとCLIスモークテストを実行します。Python 3のみ必要です。

結合テスト（root必要・iproute2/nftables/python3）は、隔離したネットワーク名前空間に Pi・LAN 側ホスト・友人役を作り、実際の nftables と TCP/UDP 通信で転送・OFF・TTL 期限切れ・再起動後のガードを確認します。ホストのネットワークと /var/lib/game-share・/etc/game-share には触れません。Tailscale 本体と Node Sharing は再現しません。

```sh
sudo sh tests/integration_netns.sh
```

## 新規導入

```sh
sudo apt install python3 nftables iproute2
sudo install -m 755 game-share /usr/local/sbin/game-share
sudo install -d -m 755 /etc/game-share
sudo install -m 644 game-presets.json /etc/game-share/game-presets.json
# config.json が存在しない場合だけ実行
sudo install -m 600 game-share-config.example.json /etc/game-share/config.json
sudoedit /etc/game-share/config.json
sudo game-share validate-config
sudo game-share doctor
```

### Alpine Linux（OpenRC）の場合

systemdの代わりにOpenRC用スクリプトを使います。`sudo` が無い環境では `doas` かrootで実行してください。

```sh
apk add python3 nftables iproute2 tailscale-openrc
install -m 755 game-share /usr/local/sbin/game-share
install -d -m 755 /etc/game-share
install -m 644 game-presets.json /etc/game-share/game-presets.json
[ -e /etc/game-share/config.json ] || install -m 600 game-share-config.example.json /etc/game-share/config.json
vi /etc/game-share/config.json
echo 'net.ipv4.ip_forward=1' > /etc/sysctl.d/game-share.conf
sysctl -p /etc/sysctl.d/game-share.conf
rc-update add tailscale default
rc-service tailscale start
tailscale up --advertise-routes=192.168.1.0/24   # 既存Subnet Routerなら不要。LANに合わせて変更
game-share validate-config
game-share doctor
# 起動時フック（TTL・ガード再設置用）
install -m 755 game-share-expire.openrc /etc/init.d/game-share-expire
rc-update add game-share-expire default
```

- TTLはポーリングしません。期限にワンショット（sleepプロセス）を設置し、起動時フックが発火しなかった期限切れルールを削除してガードを再設置します。`doctor` はワンショットの有無・boot runlevel登録・最終expire時刻を確認し、欠けていれば再設置します。
- `nftables-openrc` のサービス（`/etc/nftables.nft` を読み込む）を有効化している場合、その内容でgame-shareのテーブルを消さないよう注意してください。game-share自体はそのサービスを必要としません。
- TUIはpython3同梱のcursesを使います。表示が崩れる場合は `apk add ncurses-terminfo-base` を入れてください。

既存版から更新する場合は先に `sudo game-share suspend` を実行し、/var/lib/game-share と /etc/game-share をバックアップしてください。既存 config.json を上書きせず、本体・カタログ・systemd unitを更新して `sudo systemctl daemon-reload` 後、再度 suspend で同期してください。旧版の `game-share-expire.timer` は不要になったので `sudo systemctl disable --now game-share-expire.timer` で止めて削除し、新しい起動時フックを `sudo systemctl enable game-share-expire.service` で有効化してください。Alpineではinitスクリプトを差し替えて `rc-update add game-share-expire default` し直してください（旧常駐ループ版が残ると旧挙動のままです）。suspend は全ルールをOFFにするため、更新後に必要なプロファイルだけ `on` し直してください。更新前に `sudo game-share validate-config` で既存configの静的チェック（エイリアス循環・公開IP宛先・カタログ上書き警告）を通しておくと安全です。

`--config` で明示したファイルが存在しない場合は、設定を使う操作ではエラーになります（タイプミスで空設定として動くことはありません）。緊急停止系（off/del/suspend/expire/unreserve）と list/preview/doctor は、タイプミスしたconfigに引きずられないよう存在しない明示configを無視します。`validate-config` は既定パスでも config.json の存在を必須とします。config.json が600のため、通常ユーザーで `presets` を実行するとカスタムプリセットは表示されず警告が出ます（カタログ検索自体は可能）。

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

転送先は実際のLAN IPに変更してください。Tailscale管理画面でPiをNode Sharingし、Grantsで必要なゲーム用ポートのみ許可してください。友人はPiのTailscale IPとポートを指定します。既存の広範な許可設定にも注意してください。

ホストエイリアスは連鎖できます（`a`→`b`→IP）。IPリテラルを直接指定した場合は同名エイリアスより優先されます（同名エイリアスは無効で、validate-configが警告します）。相対パスの `preset_file` はconfigファイルのあるディレクトリ基準で解決されます（カレントディレクトリ基準ではありません）。カスタムプリセットがカタログと同名の場合はカスタム側が優先され、validate-configが警告します。

## TTL（任意）

```sh
sudo install -m 644 game-share-expire.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable game-share-expire.service
sudo game-share on --profile minecraft-java --ttl 3h
```

ポーリングはしません。一番近い期限にワンショットタイマー（systemd-run／Alpineはsleepプロセス）を設置し、発火時に期限到来分を止めて次の期限へ張り替えます。厳密な期限保証ではなく、Node Sharingの解除も行いません。

- TTL付きでONのルールに再度 `on`（`--ttl` なし）を実行しても期限は消えません。恒常化する場合は `on --no-ttl` を明示してください。`switch` でも選択プロファイルの期限は保持されます。
- ワンショット設置に失敗した場合は警告と終了コード1で知らせます（期限はDBに残るため、起動時フックか手動 `expire` で止まります）。`doctor` は欠けたワンショットを再設置します。期限が既に過ぎたルールを再度 `on` する場合は `--ttl` か `--no-ttl` の明示が必要です（黙って恒常化しません）。
- 状態不一致のとき、expireは期限到来分だけを止め、恒常ルールを巻き添えで止めません。保存状態が全OFFなのにカーネルが転送し続けている場合（停止保存後の失敗・強制終了）は、expire／起動時フックがガードのみへ整合します。再起動後に恒常ルールを勝手に再開することもありません（ガードのみ設置）。再開するには `sudo game-share apply` を実行してください。不一致のまま期限が来ていない場合はexpireが終了コード1で知らせます。対象を絞った `off`／`del`／`unreserve` は、全OFFになる場合に限り不一致状態でも行えます。
- 期限切れ時にnftテーブルが手動削除されていても、遮断用ガードテーブルを再設置して古いDNAT conntrackの復帰を防ぎます。再起動直後（期限未到来）は転送を再開しません。
- Tailscaleが停止していても、最後に使ったTailscale IPで `off`／`del`／`suspend`／期限切れ停止が行えます。

## 予約ポートの解放・アンインストール

登録したポートはOFF・削除後も遮断用に予約され、Pi自身の同ポートのサービスへTailscale経由で到達できなくなります（管理ポート22等の登録時は警告が出ます）。ルールを削除したうえで解放できます。

```sh
sudo game-share del --profile minecraft-java
sudo game-share unreserve tcp 25565
```

解放すると、残っているconntrackやPiローカルのリスナーがTailscale経由で到達可能になる場合があります。`list` にガード専用予約ポートが表示されます。確認プロンプトでキャンセルした場合は終了コード1を返します。確認中に状態が変わった場合は何もせずエラーになります。

アンインストール時は先に `sudo game-share suspend` し、起動時フックを止めてからテーブルと状態を削除してください。古いconntrackが残っている間は転送が復帰する可能性があるため、緊急時はNode Sharingの解除が確実です。

```sh
sudo game-share suspend
sudo systemctl disable game-share-expire.service || true
sudo systemctl stop 'game-share-expire-oneshot-*.timer' || true
# Alpine: kill $(cat /var/lib/game-share/expire-oneshot.pid) 2>/dev/null || true
# Alpine: rc-update del game-share-expire default
# Alpine残骸: /etc/sysctl.d/game-share.conf（ip_forward有効化）
sudo nft delete table ip game_share_managed || true
sudo nft delete table ip6 game_share_managed || true
sudo rm -rf /var/lib/game-share /etc/game-share /usr/local/sbin/game-share
sudo rm -f /etc/systemd/system/game-share-expire.service /etc/systemd/system/game-share-expire.timer /etc/init.d/game-share-expire
sudo systemctl daemon-reload || true
```

## 制約・検証

- 54ゲームのカタログは候補値を含み（referenceはValheimのみ）、全件の公式ポート照合は未完了です。candidateは `create --on` では有効化できず、作成・有効化時に警告が出ます。例示configのカスタムプリセットを加えると `validate-config` は55件と表示します。
- 転送はIPv4のみ。転送先はRFC1918かつ直接到達可能なLANに限定。Pi自身のIPやゲートウェイ経由の転送先は拒否します。予約ポートについては、Tailscale IPv6アドレス経由でPiローカルの同ポートへ到達できないよう ip6 テーブルでも遮断します。
- 既存Tailscaleルールを変更しませんが、他のファイアウォールとの相互作用は実機確認が必要です。flush ruleset は実行しないでください。同名でもgame-shareのリビジョンチェーンを持たないnftテーブルは上書き・削除しません（旧版テーブルで止まる場合は内容を確認のうえ手動削除）。
- カーネル状態の照合はリビジョンチェーンだけでなく、チェーン構成・フック/優先度/ポリシー・ルール数・各ルールの終端判定まで確認します。テーブルが手動でflush・同数改変されると不一致として検出されます。fingerprintはカーネルに関係する状態（有効ルール・予約ポート・Tailscale IP）のみで計算するため、名前やTTLだけの変更は不一致になりません。
- OFF/削除後もconntrackは残り、再ON時に既存接続が復帰する可能性があります。
- `doctor` は問題があると終了コード1を返します（ワンショット欠落・起動時フック未enableの期限付きルール、期限切れのままON、設定・カタログ不正、状態不一致、状態/設定ファイルの権限、ローカルリスナー競合など）。外部NATルールの手動確認警告だけでは失敗しません。新規導入直後（テーブル未設置・ルールなし）は正常として扱います。
- 単体テストは実カーネルを使用しません。PiでのTCP/UDP、Node Sharing、TTL、TUIの統合試験は未実施です。緊急時はNode Sharingを解除してください。
