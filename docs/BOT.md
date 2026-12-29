# Discord bot と受け口

友人が自分で IP を許可するための bot、webhook、HTTPS の説明です。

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

# root 操作の入口を 1 つだけ許可（sudo が無い Alpine では auth/game-share-bot.doas を使う）
install -m 440 auth/game-share-bot.sudoers /etc/sudoers.d/game-share-bot
visudo -c
```

systemd の場合:

```sh
install -m 600 /dev/null /etc/game-share/bot.env
vi /etc/game-share/bot.env          # DISCORD_TOKEN=... を 1 行書く
install -m 644 services/systemd/game-share-bot.service /etc/systemd/system/
systemctl edit --full game-share-bot.service   # venv を使う場合は ExecStart を変更
systemctl enable --now game-share-bot.service
```

OpenRC の場合:

```sh
install -m 755 services/openrc/game-share-bot.openrc /etc/init.d/game-share-bot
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

許可されるのは、ボタンを押したときのグローバル IP だけです。既定では IPv4 で、プロファイルの `ipv6` が有効なら IPv6（`/64` 単位）も許可します。その場合、もう片方の種類の IP もブラウザが調べて一緒に許可し、通知に自己申告と表示します（[設定](CONFIG.md#接続先と受け口)）。開いた画面の「このIPを許可する」ボタンで確定します。チャットのリンクプレビューやセキュリティ製品の自動検査が URL を読み込んだだけでは、許可も消費もされません。`/allow` の返信では、Discord のリンクプレビューも抑制しています。著名なクローラーは IP でも拒否します（[永続ブロックリスト](PROTECTION.md#永続ブロックリスト)）。webhook で受け取った URL を Discord に貼る場合は、`<URL>` のように山括弧で囲むとプレビューされません。

URL 付きの返信は、結果が決まると自動で削除され、代わりに次の案内が届きます。どちらも本人へのメンション付きで、本人にしか見えません。

- 承認: `承認されました（Minecraft） IP: 203.0.113.5`。許可が切れる条件も添えます
- 期限切れ: `期限切れになりました（Minecraft）。IPは許可されていません。…`
- `/unallow` や管理者の `/gs revoke` で URL を無効にした場合: `URLは取り消されました（Minecraft）`

Discord の仕様で、返信を操作できるのはコマンドから 15 分間です。`token_ttl` を 900 秒以上にすると、それより後の削除と案内はできません。開く前に bot を再起動した場合も同じです（URL 自体は使えます）。

- 友人には「ゲームをする端末で、VPN を切って開く」よう伝えてください。
- URL のドメインは IPv4 専用（A レコードのみ）にしてください。

Cloudflare、IPoE、共有 IP などの詳細は [NETWORK.md](NETWORK.md) を参照してください。

Discord でログイン中は 5 分ごと（`allow_ttl` が 15 分より短い場合はその 3 分の 1 ごと）に TTL が延長されます。ログアウト後は `allow_ttl`（既定 1 時間）で失効します。最大寿命は 24 時間です。許可が切れると、1 分以内を目安に `discord.expiry_channel_id` のチャンネルへ本人へのメンション付きで知らせます（IP は載せません）。未設定なら `notify_channel_id` に送り、どちらも未設定なら知らせません。取り消しや `suspend` で終わった場合は知らせません。

延長条件は次のいずれかです。

- Discord プレゼンスがオフラインでない
- 設定したボイスチャンネル（`discord.voice_channel_ids`）に参加している
- 実際のゲーム通信がある（allow の accept ルールの nft カウンタが増えている。転送は forward、IPv6 の変換は input）

URL 公開先はリバースプロキシ想定です。`trust_forwarded_for` 有効時は、`client_ip_header` で指定したヘッダ（既定は `X-Forwarded-For`）を実 IP として使います。

プロキシ以外から直接届く構成では、`trust_forwarded_for` を無効にしてください。

bot には Presence Intent の有効化が必要です。Server Members Intent と Message Content Intent は使いません。

### bot のメモリ

bot は、使うものだけを Discord から受け取ります。設定は不要です。

| 対象 | 動作 |
|---|---|
| メッセージ | 受信も保存もしない（`max_messages=None`） |
| メンバー一覧 | 保存しない（`MemberCacheFlags.none()`）。サーバーの人数が増えても、メモリはほとんど増えない |
| 在席 | 許可中の人だけを、5 分ごとに Discord へ問い合わせる |
| ボイス | `voice_channel_ids` のチャンネルにいる人だけを見る |
| 起動時 | 読み込みで使い終わったメモリを OS へ返す（glibc の環境のみ） |

目安は、起動直後で約 55MB です（discord.py 2.7.1、Python 3.14、x86_64、Discord には未接続で測定）。ほかに、許可や 5 分ごとの確認のたびに、約 33MB の補助コマンドが短い時間だけ動きます。

実際の使用量は次で確認できます。

```sh
systemctl status game-share-bot                     # Memory: の行（systemd）
grep VmRSS /proc/$(pgrep -of 'game-share bot')/status   # systemd 以外
```

さらに減らしたい場合:

- `discord.py[voice]` や `[speed]` は入れません。音声も高速化も使っていないためです。
- 上限を付けたい場合は、`sudo systemctl edit game-share-bot` で `[Service]` に `MemoryHigh=150M` と `MemoryMax=250M` を書きます。補助コマンドの分も含むので、余裕を持たせてください。超えると強制終了され、10 秒後に再起動します。
- `MALLOC_ARENA_MAX=1`、`PYTHONMALLOC=malloc`、`PYTHONOPTIMIZE=2` は、起動直後の測定では 1MB 程度しか変わらず、効果がありませんでした。

参考リンク:

- [discord.py: A Primer to Gateway Intents](https://discordpy.readthedocs.io/en/stable/intents.html)（Intent とメンバーのキャッシュ）
- [discord.py: Client](https://discordpy.readthedocs.io/en/stable/api.html#discord.Client)（`max_messages`、`member_cache_flags`、`chunk_guilds_at_startup`）
- [discord.py: MemberCacheFlags](https://discordpy.readthedocs.io/en/stable/api.html#discord.MemberCacheFlags)
- [Discord: Request Guild Members](https://docs.discord.com/developers/events/gateway-events#request-guild-members)（ID を指定した問い合わせ）
- [HostingVibe: How much RAM does a Discord bot need?](https://hosting-vibe.com/guides/discord-bot-ram)（人数ごとの測定例: 1,000 人で 47MB、10 万人で 139MB）
- [systemd: resource control](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html)（`MemoryHigh`、`MemoryMax`）

### bot の参加方法（初期設定）

1. https://discord.com/developers/applications で「New Application」を作成します。
2. 左メニュー「Bot」→「Add Bot」を選びます。同じ画面の「Privileged Gateway Intents」で Presence Intent だけを ON にして保存します。「Reset Token」でトークンを取得してください。トークンはサーバー側でのみ保持し、公開しないでください。他人が自分のサーバーへ bot を追加できないよう、「Installation」の Install Link を None にしてから「Public Bot」を OFF にします。`guild_id` か `allowed_user_ids` の設定も推奨します。
3. 左メニュー「OAuth2」→「URL Generator」で、スコープ `bot` と `applications.commands` にチェックします。Bot Permissions は最小限（Send Messages 程度）でよいです。生成された URL を開き、参加させたい Discord サーバーを選んで「認証」します。サーバー管理権限が必要です。
4. bot がサーバーに参加し、オンライン表示になれば参加完了です。スラッシュコマンド `/allow` が候補に出ることを確認してください。グローバル同期は反映まで数分かかる場合があります。`discord.guild_id` を設定すると、そのサーバーへ即時同期されます。
5. サーバー側 config の `discord` 節に `public_base_url` を設定し、`sudo game-share discord-setup` で自分を管理者に登録します（[名前で選んで設定する](#名前で選んで設定する)）。上の「bot の導入」の手順で起動してください。
6. 以後の日常設定と運用は Discord コマンドで実施します。

### 名前で選んで設定する

config には Discord の名前ではなく ID を書きます。`discord-setup` は、名前の候補から番号で選ぶと、ID を調べて `config.json` に書き込みます。

```sh
sudo game-share discord-setup
```

```text
Who may administer the bot (/gs, /gs-config)?
  now: none
Beginning of a username or nickname (Enter: done, -: clear the list): ali
    1  Ali (@alice)
    2  Alicia A (@alicia)
Numbers, separated by commas (Enter: skip, -: none): 1
```

管理者、`/allow` を使える人・ロール・チャンネル、通知先、期限切れの通知先、在席判定のボイスチャンネル、サーバーの順に聞きます。最後に書き込む内容を表示し、`y` と答えたときだけ保存します。

- トークンは `bot.env`（OpenRC は `/etc/conf.d/game-share-bot`）から読みます。書かれていなければ入力を求め、そのファイルに保存します。
- bot がまだどのサーバーにもいなければ招待用の URL を、Presence Intent が OFF なら警告を表示します。
- bot の起動前でも、動作中でも使えます。discord.py は不要です。
- メンバーはユーザー名かサーバー内ニックネームの先頭で探します。Discord の仕様で、表示名では見つかりません。

名前や ID をオプションで直接指定することもできます。人、チャンネルは追加、ロールと通知先は置き換えです。確認なしで書き込むため、人はユーザー名（`@alice` の形）か ID だけを受け付けます。ニックネームと表示名は誰でも同じものを名乗れるためです。対話で選ぶときも、かっこ内のユーザー名で本人か確かめてください。

```sh
sudo game-share discord-setup --admin alice --user bob --user carol --notify '#game-log'
sudo game-share discord-setup --list                          # 名前と ID の一覧だけ表示
```

Discord 側では、管理者が `/gs-config setup` を実行すると、設定状況と次の手順が表示されます。`user` や `channel` を選ぶと、サーバーで実行するコマンドと、config に貼り付けられる ID を表示します。`/allow` を使える人と管理者は、Discord からは変更できません。

### 利用者と管理者の制限

`/allow` の利用者は、サーバー側 config の `discord.allowed_user_ids` で制限できます。空なら全員です。ロール制限と併用できます。

試行回数制限は `discord.rate_limit` です。既定は 600 秒に 5 回です。

どちらも Discord からは変更できません。

初期設定で `discord.allowed_channel_ids` にチャンネル ID を入れると、そのチャンネルでのみ `/allow` が使えます。空なら制限なしです。

管理者判定は Discord の管理者権限ではありません。サーバー側 config の `discord.admin_user_ids` が正です。

このリスト自体は Discord から変更できません。

未登録者が設定コマンドを使うと、自分のユーザー ID と、サーバーで実行する登録用コマンドが表示されます。

### Discord コマンドでの設定と運用

設定は Discord コマンドでも変更できます。`admin_user_ids` への登録が必要です。変更は config へ永続化されます。

```text
/gs-config setup|voice-add|voice-remove|ttl|profile-toggle|show|role|notify-channel|expiry-channel|public-ip|token-ttl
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

IPv6 では `discord.public_ip6` が同じ役割です。Discord からは `/gs-config public-ip` に IPv6 アドレスを書くと設定できます。

`discord.guild_id` を設定すると、コマンドはそのサーバーへ即時同期されます。

`/profiles` では、プロファイル一覧（ON/OFF、ポート）と接続先（global IP:port）を表示します。`ipv6` が有効なら IPv6 の接続先も表示します。有効な alias がある場合は `alias: MC, マイクラ -> Minecraft` の形でも表示します。

プロファイル定義とレート制限（`rate_pps`）はサーバー側設定のみです。Discord 側では変更できません。

HTTP 受け口は、ループバックに bind してリバースプロキシの背後に置くことを推奨します。

ワンタイム URL の形式は次のとおりです。

`https://games.example.com/<起動時ランダム値>/allow/<64文字ランダム>?token=<64文字ランダム>`

起動時ランダム値は初回起動時に生成され、`bot-tokens.json` に保存されます。再起動しても同じ値が使われ、発行済み URL は自身の有効期限まで有効です。パス側と `token` 側の 64 文字ランダム値は毎回別々に生成され、両方が保存されたハッシュと一致しなければ許可されません。

同じユーザー・プロファイルで IP が変わって再許可された場合、旧 IP の許可は取り消されます。IPv4 と IPv6 の両方を許可していた場合も、新しく許可した組に入れ替わります。プロファイルが OFF（DORMANT）の間、bot は許可を延長しません。

## webhook

Discord の Webhook は送信専用で、コマンド受信はできません。

bot の代わりに汎用 webhook で受ける場合は、`discord.webhook_secret` を設定してください。

`POST /webhook` にヘッダ `X-Game-Share-Secret` と JSON `{"user":"...","profile":"..."}` を送ると、ワンタイム URL を返します。`user` は 80 文字以内で、`:` は使えません。`profile` には alias も書けます。`profile` を省略すると、その `user` が前回指定したプロファイルを使います。応答 JSON には解決後の正規プロファイル名 `profile` も含まれます。

シークレット保持者は、任意の許可ユーザー名義で発行できる前提です。シークレットは 16 文字以上が必須です。

この場合は受け口が常駐します。プレゼンス判定とボイス判定は使えません。ゲーム通信カウンタ判定は有効です。

## 受け口の単体待ち受けと HTTPS

受け口は単体でも待ち受けられます。

`discord.http_bind: "0.0.0.0"` で全インターフェースに bind します。`"::"` は IPv4 と IPv6 の両方です（公開側の IPv6 は game-share が閉じます）。

`discord.tls_cert` と `tls_key` を設定すると、HTTPS で直接待ち受けます。証明書は Let's Encrypt 等を使ってください。

その場合は `trust_forwarded_for: false` にしてください。有効なまま非ループバックに bind すると IP 詐称が可能になるため、起動時にエラーにします。

### 応答するパス

次のパス以外は、何も返さずに接続を切ります。`robots.txt` もありません。

| パス | 応答する条件 |
|---|---|
| `/<起動時ランダム値>/allow/...` | 起動時ランダム値が正しい（期限切れの URL には、その旨を表示） |
| `POST /webhook` | `webhook_secret` を設定している |
| `/.well-known/acme-challenge/<ファイル名>` | `acme_challenge_dir` にそのファイルがある |

パスは TCP と TLS の接続後に初めて分かるため、ポート自体は開いて見えます。

接続を溜めて bot を止める攻撃を防ぐため、20 秒以内にリクエストを送り終えない接続は切ります。同時接続は全体で 200、1 つの IP（IPv6 は `/64`）から 10 までです（`trust_forwarded_for` 有効時は全体の上限だけ）。

リバースプロキシの背後では、bot が切ってもプロキシが訪問者へ 502 などを返します。訪問者との接続も切るには、プロキシ側でもパスを絞ってください。nginx の例です（`444` は応答せずに切る指定）。webhook などを使う場合は、そのパスの `location` も足します。

```nginx
location ~ "^/[0-9a-f]{32}/allow/" {
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header X-Real-IP $remote_addr;   # client_ip_header: "X-Real-IP"
}
location / { return 444; }
```

プロキシのヘルスチェックで `/` を開くと失敗扱いになります。使う場合は TCP の確認にしてください。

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

確認元の IP は決まっていないので、80 への転送は送信元を絞らず、常に有効にしておきます。更新時以外は待ち受けるものがありません。ホスト側の FW を使っている場合は、そのポートも許可してください。公開側の IPv6 は、`ipv6` が有効なプロファイルがあってもゲームのポート以外を閉じるため、このドメインに AAAA レコードは付けません。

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

`trust_forwarded_for: true` と `client_ip_header: "CF-Connecting-IP"` で実 IP を取得します。他のプロキシでは、そのプロキシが実 IP を入れるヘッダ名を指定します。

ただしオリジンへ直接到達できると、ヘッダ詐称が可能になります。

オリジンはプロキシの IP レンジに制限してください。またはトンネルや Authenticated Origin Pulls で迂回を塞いでください。

### Cloudflare Tunnel（cloudflared）

基本の手順は [README.md](../README.md#構成例-cloudflare-tunnel-を-bot-の前段に置く) にあります。`cloudflared` は bot と同じホストで動かしてください。

- `cloudflared` からは外へ接続するだけなので、受信ポートの開放は不要です。外向きを制限している場合は、7844 番の TCP と UDP を許可します（[公式の一覧](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/)）。
- BAN 中の友人もページを開けるので、対象の BAN なら自分で解除できます（[BAN](PROTECTION.md#ban)）。
- 発行済みの URL が無い間は受け口が閉じているため、開くと 502 になります。異常ではありません。

管理画面の代わりに、設定ファイルでも管理できます。`path` で公開するパスを絞ると、それ以外は `cloudflared` が 404 を返し、bot には届きません。

```yaml
# /etc/cloudflared/config.yml
tunnel: <Tunnel の UUID>
credentials-file: /etc/cloudflared/<Tunnel の UUID>.json
ingress:
  - hostname: games.example.com
    path: ^/[0-9a-f]{32}/allow/
    service: http://127.0.0.1:8765
  - service: http_status:404
```

```sh
cloudflared tunnel login
cloudflared tunnel create game-share      # UUID と認証情報ファイルの場所が表示される
sudo install -d -m 755 /etc/cloudflared
sudo install -m 600 ~/.cloudflared/<Tunnel の UUID>.json /etc/cloudflared/
sudo vi /etc/cloudflared/config.yml       # 上の内容
cloudflared tunnel route dns game-share games.example.com
sudo cloudflared --config /etc/cloudflared/config.yml tunnel ingress validate
sudo cloudflared --config /etc/cloudflared/config.yml service install
```

`cloudflared` と bot の間に nginx などを挟む場合も、`client_ip_header` は `CF-Connecting-IP` のままにします。nginx の `$remote_addr` は `cloudflared` のアドレスになるので、`X-Real-IP` には使えません。

公式資料: [インストール](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/)、[CLI での作成](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/)、[設定ファイル](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/configuration-file/)、[サービス化](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/as-a-service/linux/)、[CF-Connecting-IP](https://developers.cloudflare.com/fundamentals/reference/http-headers/)
