# 導入とネットワーク構成

## 最初のテスト：家庭内LAN

サーバーPCで次を実行します。

```powershell
PowerShell -ExecutionPolicy Bypass -File .\scripts\setup-server.ps1
docker compose up -d --build
```

Windows Defender ファイアウォールでは、プライベートネットワークに限ってTCP 8787番の受信を許可します。サーバーPCのIPv4アドレスが`192.168.1.20`なら、スマホで`http://192.168.1.20:8787`を開きます。

HTTPでは通信が暗号化されません。この方法は信頼できる自宅LANでのテストだけに使ってください。ルーターのポート開放はしません。また、PWAのオフラインキャッシュと完全なインストール機能にはHTTPSが必要です。

## 継続利用：HTTPS

推奨構成は、PCScopeサーバーの前にHTTPSとWebSocket転送に対応したリバースプロキシ、またはプライベートVPNを置く形です。

- `/api/`と通常ページをHTTPでPCScopeの8787番へ転送
- `/ws/`をWebSocketとして同じ8787番へ転送
- 公開URLはHTTPSのみ
- `.env`の`PCSCOPE_COOKIE_SECURE=true`
- 強い閲覧パスワードを使用

変更後は`docker compose up -d`でサーバーを再作成します。

## Renderで外出先接続を試す

リポジトリのREADMEにある「Deploy to Render」ボタンから、`render.yaml`を使って無料Webサービスを作成できます。初回作成時に`PCSCOPE_VIEWER_PASSWORD`へ10文字以上の強いパスワードを設定してください。エージェントキーとセッション秘密値はRenderが自動生成します。

デプロイ完了後、RenderのEnvironment画面で`PCSCOPE_AGENT_KEY`を確認します。監視するPCで`install-agent.ps1`をもう一度実行し、`-ServerUrl`をRenderのHTTPS URL、`-AgentKey`をRenderの値へ変更します。公開URLでは`-AllowInsecureHttp`を付けません。

Renderの無料Webサービスはローカルファイルが一時保存です。再デプロイ、再起動、スピンダウンでSQLite履歴が消えるため、この構成は動作テスト用です。無料サービスは15分間HTTPリクエストまたはWebSocketメッセージがないと停止し、次の接続時に再起動します。本運用では永続ディスクまたは外部データベースを使用してください。

## Windowsエージェント

ダウンロードした`agent`フォルダーでPowerShellを開きます。画面共有なしなら次の形です。

```powershell
PowerShell -ExecutionPolicy Bypass -File .\install-agent.ps1 `
  -ServerUrl "https://あなたのPCScope URL" `
  -AgentKey "setup-serverが表示したキー" `
  -DeviceName "Desktop PC"
```

画面共有も有効にする場合だけ、所有者が内容を確認した上で次を追加します。

```powershell
-AllowScreenStream -IUnderstandScreenIsShared
```

家庭内LANのHTTPテストでは`-AllowInsecureHttp`も追加します。

## スマホへの追加

HTTPSのPCScope URLをSafariまたはChromeで開き、共有メニューの「ホーム画面に追加」を選びます。対応ブラウザーでは画面内にも「スマホに追加」が表示されます。PWAはサーバー更新時に新しいファイルを自動取得します。

## 更新

- サーバー：`scripts/update-server.ps1`。`.env`とDocker Volume内のDBは維持されます。
- Windowsエージェント：インストール先の`update-agent.ps1`。GitHub ReleaseのZIPを取得し、SHA-256一致後だけ更新します。
- DB：起動時にバージョンを確認し、必要なマイグレーションを自動適用します。

重要な更新前はDocker Volumeをバックアップしてください。安定版は`v0.1.0`のようなGitタグとReleaseで管理します。
