# NeoHeart SEO VPS上位版

初期版は管理者向けのGoogle Search Console収集機能です。クライアントごとにプロパティ、検索語ファイル、OAuth認証、SQLiteデータを分けます。VPSからGoogle公式APIにHTTPSで接続し、平均掲載順位・表示回数・クリック数を保存します。Googleが実績を返さない語は欠測のままです。

## 取得頻度と制限

- サイトごとに1,000語まで。Googleの上限とは別の初期運用枠です。検索語を分割して順次照会します。
- 初回と検索語の変更後は35日分。通常は直近7日分で、停止後は経過日数に応じて最大90日分を再取得します。特定サイトの再取得は collect --site サイトID --days 期間 を使用します。
- スケジュールは日本時間9時17分、13時17分、17時17分。日本時間で同日に成功済みのサイトは再取得を省略し、失敗したサイトを次の枠で再試行します。
- Googleには呼び出し枠と負荷枠があります。詳しくは https://developers.google.com/webmaster-tools/limits を参照してください。APIの検索実績は米国太平洋時間の日付で、確定済みデータを保存します。

## VPSの導入

1. Linux VPSに Python 3.10以上、タイムゾーンデータ（tzdata）、CA証明書を用意します。専用システムユーザー neoheartseo を用意し、配布したソースを /opt/neoheart-seo に展開します。
2. Google Cloudで Search Console API を有効にし、デスクトップアプリ用OAuth JSONを準備します。管理する各サイトについて、Search Consoleの検索パフォーマンスを閲覧できるGoogleアカウントから承認を得ます。Google Workspaceの組織内利用や本番用OAuthが適用できるか確認してください。外部テスト公開では通常7日で再認証が必要です。
3. ブラウザーのある管理PC上で、展開先から python vps.py authorize CLIENT_JSON SITE_OAUTH_JSON を実行してGoogleの読み取りを承認します。生成ファイルは更新トークンです。SSHによる暗号化転送でVPSに移し、/etc/neoheart-seo/credentials/ 下に所有者 neoheartseo、権限0600で保存します。管理PCでの保管・削除は認証情報の取り扱いに従います。
4. vps-deploy/sites.example.json を /etc/neoheart-seo/sites.json としてコピーし、各サイトの実際のプロパティを指定します。例示の取引先は実際の承認済みサイトに置き換えてください。検索語ファイルはUTF-8、1行1語です。設定と検索語を専用ユーザーのみが読める権限で配置します。
5. vps-deploy 内の .service と .timer を /etc/systemd/system/ に配置します。sudo systemctl daemon-reload で登録し、sudo systemctl start neoheart-seo.service で試験取得します。ログは sudo journalctl -u neoheart-seo.service -n 50 で確認します。動作確認後に sudo systemctl enable --now neoheart-seo.timer を実行します。

VPSのデータベースは /var/lib/neoheart-seo/サイトID/seo.sqlite3 です。同じサイトIDを異なるプロパティに転用すると収集を拒否します。利用者別ログインや公開画面は順次追加します。

## 当日の平均掲載順位を確認する

VPS上で python3 /opt/neoheart-seo/vps.py --config /etc/neoheart-seo/sites.json today neoheart を実行します。Search Consoleの時間別データから、日本時間の午前0時以降を当日分として速報表示します。表示回数で重み付けし、端末をまたいだキーワード別平均順位を計算します。速報の行は確定履歴に保存しません。Googleから当日分が返らなければ、未取得を表示します。

## Yahoo! JAPAN・Bingの定点順位

serp neoheart で照会数だけを確認できます。実測にはReefAPIのAPI鍵を用意し、serp neoheart --key-file /etc/neoheart-seo/credentials/reef.key --max-requests 1032 --max-credits 1548 を実行します。鍵ファイルは所有者だけに読み取りを許可します。ReefAPIの開始時の無料枠は1,000クレジットです。日本のYahoo! JAPANは2、Bingは1クレジットを使うため、516語を両方で1回測るには1,548クレジットです。初回は少数語分の上限を指定して応答を確認してください。--engine bing または --engine yahoo-japan で絞り込めます。定期収集は実測と利用枠を確認してから設定します。コードは定期課金を自動で開始しません。

検索結果は日本の自然検索、上位10件を対象にし、計測した順位・10位以内の未掲載・取得範囲不足・取得失敗を区別します。snapshot で既存のGoogle実績と合わせ、Windows版 v0.4.5 以降への起動時同期データとして配信できます。

## Windows版への自動同期

VPSの検索実績収集後に snapshot SITE OUTPUT を専用サービスユーザーで実行します。確定実績90日分と当日の速報を単一のJSONに書き、完了時に置き換えます。共有出力ディレクトリには収集ユーザーだけが書き込み、読み取り専用SSHユーザーは指定のスナップショットだけを強制コマンドで返します。SSHの許可範囲は管理PCの接続元IPに限定します。

Windowsのデータ保存先に vps-sync.json を配置します。項目は host、port、user、identity、known_hosts、property です。identity と known_hosts は設定ファイルからの相対パスまたは絶対パスです。known_hosts にはVPSコンソールで照合したサーバーの公開ホスト鍵を登録します。首尾一貫したデータ管理のため、同期先プロパティと同じGoogleプロパティをWindows版でも設定します。Windows OpenSSHが必要です。

起動時（定期実行が有効なら1日1回も）に最新のスナップショットを受け取り、既存履歴へ追加または同じキーの実績値を更新します。通信や照合に失敗した場合は、保存済み内訳を保持し、画面下部に同期エラーを表示します。VPSのデータが2日以上更新されていない場合は、ダッシュボードとレポートメールに注意を表示します。鍵ファイルや認証情報は配布ZIPに含まれません。

## Windowsで見る方法

VPS上で権限を持つ運用者が、例えば python3 /opt/neoheart-seo/vps.py --config /etc/neoheart-seo/sites.json --data-dir /var/lib/neoheart-seo export neoheart /保存先/neoheart.csv を実行します。CSVをSFTPで管理PCへ取得し、NeoHeart SEO の「順位と検索実績」→「CSV取込」からサイト単位で読み込みます。別会社のCSVを同一のWindowsデータフォルダーに混ぜず、各社用の別データフォルダーを --data-dir で指定して起動してください。保存先の実データや資格情報は配布物に含めません。定期メールは将来追加します。

Googleに対する収集はVPSの外向きHTTPSです。データ転送や運用管理にはXServer VPSのSSHを使い、取得用の公開Webポートは必要ありません。SSHの設定は https://vps.xserver.ne.jp/support/manual/man_server_ssh_connect.php を参照してください。
