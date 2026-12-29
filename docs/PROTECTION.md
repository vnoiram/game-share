# BAN・ブロックリスト・状態遷移

公開ホストを守るルールと、その状態遷移の説明です。

## 守りのルール（BAN、DoS）

allow ルールには送信元ごとのレート制限が付きます。200pps 超（burst 400）は drop です。

許可されていない公開トラフィックは、登録済みポート宛なら常に明示 drop されます。drop するだけで、未許可というだけでは BAN しません。送信元は詐称できるため、1 発で BAN すると無関係な人を締め出すためです。

IPv6 も同じ考え方です。`public`／`both` では、登録していないポートも含めて、許可した相手のゲーム通信以外をすべて drop します。以下の説明で「送信元」「IP」とあるものは、IPv6 では `/64` 単位です。

forward 方向も明示 deny です。管理対象ポートへの転送は、Tailscale 経路（gate 通過）と DNAT 済み公開経路以外は drop されます。

受け口自体にも送信元 IP 単位のレート制限があります。10 分に 30 回までです。`trust_forwarded_for` 有効時は、プロキシではなく訪問者の IP で数えます。IPv6 の訪問者は `/64` ごとに数えます。トークンや webhook シークレットの総当たりを抑えます。

OFF や期限切れ時は conntrack エントリも削除します。`conntrack` コマンドがある場合です。古い UDP 疑似セッションが更新され続けないようにします。

### BAN

次の送信元は `ban` セットに入ります。未許可のアクセスは drop だけで、BAN しません。

- 1 つのポートへの新規接続が毎秒 `dosban_rate_pps`（既定 200）件を超えた（IPv4 では IPv4 の allow が有効なゲームポートと `dosban_ports`、IPv6 では IPv6 の allow が有効なゲームポート。ポートごとに数えます）
- 同じく allow が有効なゲームポートへの同時接続が 50 を超えた
- 管理者の `/gs revoke`、CLI の `unallow`（IP を指定した場合）

前の 2 つ（自動 BAN）は、LAN（プライベート IP）、ループバック、`ignore_ips`、転送先に登録したグローバル IP（IPv6 はその `/64`）には行いません。IPv6 では、許可済みの相手だけを判定します。許可のない IPv6 は全ポートで drop 済みで、判定すると詐称で他人を BAN させられるだけだからです。このホスト内の通信（ループバック）は、BAN と blocklist の対象外です。

BAN 中は 1 時間、Tailscale 経由を除く全 IN を drop します。例外は、このホスト自身が始めた通信への応答だけです。送信元を詐称されて DNS サーバーなどが BAN されても、名前解決は止まりません（blocklist の IP からの応答は drop します）。IPv6 の BAN と blocklist は、このホスト宛の ICMPv6 のうち近隣探索（同じネットワークの相手を見つける仕組み）などは止めません。新しい ping は止まります。

IPv4 と IPv6 の両方を許可している友人の場合、BAN は片方の IP だけにかかります。`/gs revoke` は両方を取り消し、自己申告でない方だけを BAN します（自己申告の側は他人の IP かもしれないためです。同じ IP で遊んでいる人がほかにいれば、その許可も消しません）。CLI の `unallow` は IP ごとに指定してください。自己申告の IP も区別せずに BAN するので、避けたい場合は `--no-ban` を付けます。

`/gs revoke` の後は、別の IP（IPv4 に対する IPv6 など）から入り直せないように、1 時間は同じ人に新しい URL を出しません。許可が残っていなかった場合も同じです。途中で戻す方法はありません。急ぐ場合は CLI の `allow` で許可してください（その許可は bot では延長されません）。

管理者が `/gs revoke` か CLI の `unallow` で許可を取り消すと、その IP を 1 時間 BAN します。CLI では `--no-ban` で BAN を省けます。友人が自分で実行する Discord の `/unallow` は、許可を消すだけで BAN しません。`/allow` ですぐ入り直せます。IP を指定しない一括の `unallow` は、`suspend` と同じく BAN しません。

過去 BAN された IP は履歴を保持します。3 回目で永久 BAN になり、[永続ブロックリスト](#永続ブロックリスト)に書き込まれます。

BAN 中の IP も、もう一度許可すれば BAN が解除され、すぐ遊べます。それまでの BAN の回数も消えます。

**友人が自分で解除できるのは、BAN 中でも URL のページを開ける構成だけです。** BAN は全ポートを止めるため、URL のドメインがこのホストを直接指している場合（bot の直接待ち受けや、同じホストのリバースプロキシ）は、ページも開けません。1 時間待つか、管理者が CLI で `allow` または `unban` してください。Cloudflare のプロキシやトンネル経由なら開けます。

| BAN の理由 | 友人が `/allow` の URL を開いてボタンを押す | 管理者が CLI で `allow` |
|---|---|---|
| 自動 BAN（大量の新規接続） | 解除 | 解除 |
| CLI の `unallow` | 解除 | 解除 |
| 管理者の `/gs revoke`、CLI の `unallow --revoke` | 1 時間は解除されない（`/gs revoke` では URL も 1 時間もらえない） | 解除 |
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

このホスト自身の名前解決は、DNS サーバーが BAN されても止まりません。一方、このホストを経由する LAN 端末の通信は、BAN 中の IP とは往復とも止まります。送信元を詐称した大量の通信で外部 DNS（例: `1.1.1.1`）が BAN されると、その DNS を直接使う LAN 端末は名前解決できなくなります。config の `lan_ban_exempt: true` で、LAN 端末から始めた通信を BAN と blocklist の対象外にできます（転送先に登録した端末を除く。詳細は [CONFIG.md](CONFIG.md#lan_ban_exempt)）。

誤って BAN された場合は `sudo game-share unban <IP>` で解除します。Tailscale 経由の接続は BAN の対象外なので、復旧経路として確保しておくと安全です。

game-share は登録済みポート以外を閉じません（IPv4 の場合。`public`／`both` の IPv6 は、未登録のポートや転送も game-share がすべて drop します）。使わないポートは[既定 drop のファイアウォール](INSTALL.md#既定-drop-のファイアウォール公開ホストでは必須)の設定ですべて drop にしてください。

### blocklist

著名ブラックリスト（Spamhaus DROP、blocklist.de）を `blocklist` セットに読み込みます。IPv6 の一覧（Spamhaus DROPv6 など）も対象です。初回接続時から drop できます。

自動では更新しません。cron などで 1 日 1 回程度、`game-share update-blocklist` を実行してください。

```text
# /etc/cron.d/game-share-blocklist
30 4 * * * root /usr/local/sbin/game-share update-blocklist >/dev/null
```

更新は単一の nft トランザクション（flush＋add）で原子的に行います。失敗時は旧リストを保持します。フィードは 5MB、件数は 20 万件が上限で、超過や取得失敗では更新しません。IPv6 専用の一覧だけが取れない場合は、IPv6 の分だけ前の内容を使います。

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
sudo game-share block 198.51.100.7               # 登録（198.51.100.0/24 のような範囲も可。例の IP は文書用なので実際の IP に変える。IPv6 は 1 つ書くと /64）
sudo game-share block 198.51.100.7 --remove      # 外す（3 回 BAN の解除も兼ねる）
```

手動とクローラーの IP とは、往復とも通信を止めます（Tailscale 経由を除く）。3 回 BAN の IP は BAN と同じ判定で、このホスト自身が始めた通信への応答だけは通します。送信元を詐称されて DNS サーバーが載っても、名前解決を止めないためです。

クローラーの対象は Google、Bing、Apple、DuckDuckGo、OpenAI、Anthropic、Mistral、Common Crawl、Ahrefs です。`update-blocklist` のたびに公式の一覧から更新し、取得できない分は前の一覧を使い続けます。同梱の一覧は IPv4 だけで、IPv6 の範囲は最初の `update-blocklist` から入ります。公式の一覧が無いもの（Discord のプレビューなど）や、一覧に載らない IP から来るものは対象外です。

このホストで検索に載せたい Web サイトも公開している場合は、config の `block_crawlers` を `false` にして `sync-config` してください。Cloudflare などのプロキシ経由では、接続元がプロキシの IP になるため効きません。プロキシ側の機能で拒否してください。

FireHOL level1 は採用しません。bogon（私設帯、Tailscale 帯）を含むためです。

### DoS BAN の対象ポート

`dosban_ports` で、DoS BAN 対象の追加ポート（管理、web 等）を設定できます。無ければ管理ポートが既定です。IPv4 だけが対象です。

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
| ルールの IPv6 | `off` ⇄ `on` ⇄ `to-v4`（ON のまま切り替え可）。`off` にすると IPv6 の allow も削除 | 切り替えで IPv6 の接続だけ切断。IPv4 は続く |
| IPv6 変換（relay） | 停止 → `to-v4` のルールが ON で起動 → 全部なくなると停止。異常終了は自動で再起動 | relay の停止で変換中の接続は切れる。状態遷移図の⑥ |
| allow（IPv4 と IPv6 `/64` で別々） | 発行 → 延長（在席、ボイス、通信。最大寿命 24h で打ち切り）→ 失効 / unallow / revoke | forward accept は有効 IP 限定。失効で切断し conntrack 削除 |
| 接続（自然解消） | 確立 → 相手やゲーム側の切断、無通信タイムアウト → conntrack 消滅 → 許可済みに戻る（TTL が残れば再接続可） | コード不要（カーネル任せ）だが遷移として明記 |
| 接続（異常） | 確立 → 失効 / OFF / suspend / del → 強制切断（相手は接続中のつもり。再送 drop の後にタイムアウト） | gate / forward drop と conntrack 削除 |
| ルール削除 | ON → del（予約は残り、プロファイル最後のルールなら allow も削除）→ unreserve でガード解除 | forward drop と conntrack 削除 |
| 不一致 | カーネル改ざん → mismatch → apply で復旧 / suspend で停止 | allow / unallow も保存状態を再描画する。on などは拒否 |
| テーブルの削除 | IPv4・IPv6 の表の両方か片方が消える → `expire` か `sync-bans` が復旧（bot は 5 分ごと、有効な allow がある間は 30 分以内ごと） | 復旧まで登録済みポートは閉じていない |
| bot 再起動 | granted 期限内は復元、期限を跨ぐと失効。トークン未償還は受け口を再起動 | - |
| トークン | 発行 → 5 分以内に 1 回だけ償還（失敗時は消費しない） | - |
| granted（1 人・1 プロファイルに IPv4 と IPv6 の最大 2 つ） | 許可時に期限付きで記録 → 延長で更新 → 片方だけ失効・BAN なら残りを保持 → 全部失効で削除 | - |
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

図は 6 枚に分けています。1 つの接続に対して、①〜③は同時に成り立つ別々の状態です。⑥は `ipv6` が `to-v4` の場合だけ関係します。

①〜④は IPv4 と IPv6 で共通です。同じ友人でも、IPv4 の IP と IPv6 の `/64` は、それぞれ別に①と②の状態を持ちます。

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
    CLOSED --> CLOSED: ipv6=off は IPv6 の allow を拒否
    AUTHORIZED --> ESTABLISHED: 最初のパケット / DNAT
    AUTHORIZED --> AUTHORIZED: 延長 / 再allow
    AUTHORIZED --> CLOSED: 失効・unallow・BAN・suspend・del・IP変更時の旧IP・ipv6=off（IPv6のみ）
    AUTHORIZED --> DORMANT: off・switch・ルールTTL切れ・mode=tailscale
    ESTABLISHED --> ESTABLISHED: 延長 / 再描画（applyなど）
    ESTABLISHED --> ESTABLISHED: rate_pps 超過分だけ drop
    ESTABLISHED --> AUTHORIZED: ipv6 の on と to-v4 の切り替え・refresh で target6 が変化（IPv6のみ。つなぎ直し）
    ESTABLISHED --> AUTHORIZED: 自然解消 / ホスト再起動
    ESTABLISHED --> CUT: 許可の終了（AUTHORIZED から CLOSED と同じ条件）
    ESTABLISHED --> CUT: 転送停止（AUTHORIZED から DORMANT と同じ条件）
    CUT --> CLOSED: 許可が終了していた場合
    CUT --> DORMANT: 許可が残っている場合
    DORMANT --> AUTHORIZED: on・switch・mode 復帰（許可期限内）
    DORMANT --> CLOSED: 失効・unallow・BAN・suspend・del・ipv6=off（IPv6のみ）
```

- 登録済みポートには、`mode`、ON／OFF、allow の有無によらず、公開側にも常に明示 drop の規則があります（IPv6 も同じ）。`public`／`both` の IPv6 は、登録していないポートもすべて drop します。allow が付いて初めて、その IP だけを通す規則が加わります。
- **CLOSED は便宜上の状態名で、実態は全て drop です。** ポートを「閉じている」と応答（RST など）することもありません。
- 起動時も同じです。起動時ガード（`game-share-guard`）が、ネットワークの開始前に登録済みポートを全て drop にします。許可の復旧は、Tailscale の起動後に起動時フックが行います。
- 例外は、未登録のポートと `unreserve` したポートです。IPv4 では game-share は関与しません（`public`／`both` の IPv6 は閉じます）。ホスト側の既定 drop で閉じてください。
- 再起動時は、期限を確認してから許可を復旧します。停止中に期限が切れたルールは削除し、ルールが無くなったプロファイルの allow も削除します。

### ② BAN と blocklist（送信元 IP ごと。IPv6 は `/64` ごと）

```mermaid
stateDiagram-v2
    NORMAL: NORMAL 制限なし
    BANNED: BANNED 一時BAN（1時間）
    PERMANENT: PERMANENT 永久BAN
    BLOCKLISTED: BLOCKLISTED 公開リスト・クローラー・手動登録
    [*] --> NORMAL
    NORMAL --> NORMAL: 未許可アクセス（詐称を含む）は drop だけ
    NORMAL --> BANNED: allow が有効なポートへの同時接続 50 超（IPv4とIPv6は別。IPv6は許可済みのみ）
    NORMAL --> BANNED: allow が有効なポートか dosban_ports への新規接続が毎秒 dosban_rate_pps 超（IPv4とIPv6は別。IPv6は許可済みのみ）
    NORMAL --> BANNED: /gs revoke・CLI の unallow
    NORMAL --> NORMAL: ignore_ips と LAN は自動 BAN しない（未許可の通信は drop）
    BANNED --> BANNED: 再描画・再起動（残り時間を引き継ぐ）
    BANNED --> NORMAL: 1時間経過 / unban
    BANNED --> NORMAL: 再度 allow（URL は revoke による BAN を除く。BAN の回数も消去）
    BANNED --> PERMANENT: 通算3回目
    BANNED --> NORMAL: ignore_ips か転送先に登録して反映
    PERMANENT --> NORMAL: ignore_ips か転送先に登録して反映
    PERMANENT --> PERMANENT: 再描画・再起動
    PERMANENT --> NORMAL: unban / block --remove（履歴も削除）
    NORMAL --> BLOCKLISTED: update-blocklist で掲載 / block
    BLOCKLISTED --> BLOCKLISTED: 更新失敗・再起動（旧リストを維持）
    BLOCKLISTED --> NORMAL: update-blocklist で除外 / blocklist-exempt / block --remove（手動登録）
    BLOCKLISTED --> NORMAL: block_crawlers=false と sync-config（クローラーのみ）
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
    NONE --> NONE: 権限なし・回数制限・mode=tailscale・/gs revoke 後1時間で拒否
    TOKEN --> REDEEMING: ボタンを押す（同時に押しても 1 件だけ）
    TOKEN --> NONE: token_ttl 経過
    TOKEN --> NONE: /gs revoke・本人の /unallow（URLを無効にする）
    TOKEN --> TOKEN: bot 再起動（期限内は有効）
    REDEEMING --> GRANTED: allow 成功（IPv4とIPv6の片方だけでも） / ①は AUTHORIZED（OFF中は DORMANT）
    REDEEMING --> TOKEN: allow 失敗（URLは消費しない）
    REDEEMING --> NONE: 処理中の /gs revoke・本人の /unallow（処理が終わるのを待って取り消す）
    GRANTED --> GRANTED: 在席・ボイス・実通信で延長 / bot 再起動
    GRANTED --> GRANTED: 別IPで償還（旧IPを取り消し）
    GRANTED --> GRANTED: 2つのうち片方のIPだけ失効・BAN（残りを保持）
    GRANTED --> NONE: すべてのIPが期限切れ
    GRANTED --> NONE: /gs revoke / ②は BANNED（自己申告のIPを除く）
    GRANTED --> NONE: CLI の unallow / ②は BANNED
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
    LISTEN --> CLOSED: off・他への switch・TTL切れ・suspend・del・mode=public・ipv6=off（IPv6のみ）
    ESTABLISHED --> ESTABLISHED: 再描画（applyなど）
    ESTABLISHED --> LISTEN: 自然解消 / ホスト再起動
    ESTABLISHED --> LISTEN: ipv6 の on と to-v4 の切り替え・refresh で target6 が変化（IPv6のみ。つなぎ直し）
    ESTABLISHED --> CUT: LISTEN から CLOSED と同じ条件
    CUT --> CLOSED: 相手はタイムアウトで切断を認識
```

- ルールは、①の公開経路と④の Tailscale 経路で共通です。`mode` が片方だけの場合、もう片方は ON でも転送しません。
- Tailscale が停止していても、停止側への遷移は行えます。
- Tailscale の IPv6 アドレスでの接続も同じ図です。ただし `ipv6` が `off` のルールは、ON でも IPv6 側だけ CLOSED のままです。
- 転送先が Tailscale の IP のルールは、ON でも Tailscale 側は CLOSED のままです（友人は転送先へ直接つなげるためです）。

### ⑤ 保存状態とカーネルの一致

```mermaid
stateDiagram-v2
    NOTABLE: NOTABLE テーブルなし（IPv4とIPv6の片方だけ無い場合も）
    GUARD: GUARD 登録済みポートを全て drop（転送なし）
    SYNCED: SYNCED 一致
    MISMATCH: MISMATCH 不一致
    FOREIGN: FOREIGN 同名の他者テーブル
    [*] --> NOTABLE
    NOTABLE --> SYNCED: 新規導入後の最初の変更
    NOTABLE --> SYNCED: 起動時フック・expire・sync-bans・apply・suspend・allow・unallow が復旧
    NOTABLE --> NOTABLE: ルールがある場合の on・switch・add などは拒否
    NOTABLE --> GUARD: 再起動（ネットワーク開始前）
    GUARD --> SYNCED: 起動時フックが復旧
    SYNCED --> SYNCED: 通常の変更
    SYNCED --> NOTABLE: 再起動・テーブルの手動削除
    SYNCED --> MISMATCH: 改変・適用失敗・Tailscale IP の変更・版の更新（IPv6の表も含む）
    SYNCED --> MISMATCH: 停止はできたが保存に失敗（ディスク満杯など。apply すると停止前に戻るので suspend を使う）
    MISMATCH --> SYNCED: Tailscale IP の変更だけなら、次の expire・sync-bans などで自動
    MISMATCH --> SYNCED: apply・suspend・allow・unallow・期限到来時の expire・BAN で allow が消えたときの sync-bans
    MISMATCH --> SYNCED: off・del・unreserve（全ルールが OFF になる場合のみ）
    MISMATCH --> MISMATCH: on・switch・add などは拒否
    SYNCED --> FOREIGN: 構成の異なるテーブルに置き換わった・前の版に戻した（前の版は7.0の表を扱えない）
    NOTABLE --> FOREIGN: 他者が同名テーブルを作成
    FOREIGN --> FOREIGN: 変更を拒否（停止だけは保存）
    FOREIGN --> NOTABLE: 手動で削除
```

- NOTABLE の間は、登録済みポートも閉じていません。bot は 5 分ごと、bot が無い場合も有効な allow がある間は 30 分以内ごとに自動で復旧します。どちらも無い場合は、ルールの期限か再起動、手動の `apply` まで戻りません。既定 drop のファイアウォールを別に入れておいてください。
- MISMATCH は自動では直しません（期限到来時、許可中の IP が BAN されたとき、Tailscale IP の変更を除く）。手で変更した内容を、黙って上書きしないためです。

### ⑥ IPv6 から IPv4 への変換（relay）

```mermaid
stateDiagram-v2
    STOPPED: STOPPED 停止（プロセスなし）
    RUNNING: RUNNING 動作中
    UNGUARDED: UNGUARDED 動作中・ルールなし（⑤が NOTABLE）
    DOWN: DOWN 異常停止（IPv6 だけ不通）
    [*] --> STOPPED
    STOPPED --> RUNNING: to-v4 のルールが ON になる / 起動時フックが復旧
    RUNNING --> RUNNING: ルールの追加・変更（関係のない接続は続く）
    RUNNING --> STOPPED: to-v4 で ON のルールが無くなる
    RUNNING --> DOWN: 異常終了・手動で停止
    RUNNING --> UNGUARDED: テーブルの手動削除
    UNGUARDED --> RUNNING: ⑤が SYNCED に復旧
    UNGUARDED --> RUNNING: 起動時ガード（relay の待ち受けポートも drop）
    STOPPED --> DOWN: 起動に失敗
    DOWN --> STOPPED: to-v4 で ON のルールが無くなる
    DOWN --> RUNNING: サービス管理が再起動（2秒後。OpenRC は 30 分に 5 回まで）
    DOWN --> RUNNING: 次の expire（⑤が MISMATCH の間を除く）・doctor・ルールの変更
```

- 許可、BAN、レート制限は、IPv6 の `input` と `output` で 1 パケットずつ判定します。relay は判定をせず、許可の無い通信は relay に届きません。relay の待ち受けポート（61001〜65000 のうちルールごとに 1 つ）に直接送られた通信も drop します。
- relay は、`lo` だけにある専用アドレスで待ち受けます。アドレスは導入ごとに `fd00::/8` から無作為に決め、`rules.json` の `relay_ip` に保存します。`nft flush ruleset` などで game-share の表が消えても、インターネットから relay を経由してゲームサーバーに届くことはありません（インターネットに経路の無いアドレスだからです。同じネットワークに直接つながった機器も、アドレスを知らなければ届きません。知られないように、このアドレスを送信元にした通信はこのホストから外へ出しません。既定 drop のファイアウォールが残っていれば、知っていても防げます）。このアドレスは game-share が足し、`to-v4` のルールが無くなると消します。
- 許可の終了や BAN の後は、relay からその相手への送信も止まります。relay に残った接続は、TCP は約 2 分、UDP は 3 分で片付きます。
- 許可が続いていても、相手かゲームサーバーが TCP のデータを 2 分間受け取らない場合（フリーズなど）は、その接続を切ります。
- ゲームサーバーから見た接続元は、IPv4 の転送と同じく、このホストの IPv4 アドレスです。
- DOWN でも IPv4 と `"ipv6": "on"` のルールには影響しません。
