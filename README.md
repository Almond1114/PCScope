# PCScope

PCScopeは、自分のWindowsデスクトップPCをスマホとPCの両方から確認するための、セルフホスト型モニタリングアプリです。画面はレスポンシブPWAなので、スマホではホーム画面へ追加でき、PCでは普通のWebダッシュボードとして使えます。

## できること

- PCの起動回数、起動日時、現在の連続起動時間
- 操作中だけを数える日別・14日間のスクリーンタイム
- CPU、GPU、メモリ使用率
- GPU温度とGPUメモリ（NVIDIAドライバーの`nvidia-smi`を利用）
- ディスク読み込み・書き込み速度
- Wi-Fi受信・送信速度、SSID、信号強度
- 過去60分の性能グラフ
- オンライン中の画面確認（明示許可、PC側の赤い共有表示、ローカル停止ボタン付き）
- スマホ/PC共通ログイン、PWA、リアルタイムWebSocket更新

起動回数はエージェント導入後から記録します。Windowsの過去の全起動履歴をさかのぼって数える機能ではありません。

```mermaid
flowchart TD
    A["Windows Agent<br/>性能・使用時間"] -->|"認証付き HTTPS / WSS"| B["PCScope Server"]
    B --> C["SQLite<br/>履歴"]
    B -->|"同一画面"| D["スマホ / PC PWA"]
```

## 最短セットアップ

必要なものは、サーバー側のDocker Desktopと、監視するWindows PC側のPython 3.11以降です。

1. サーバー設定を生成します。

   ```powershell
   PowerShell -ExecutionPolicy Bypass -File .\scripts\setup-server.ps1
   ```

2. サーバーを起動します。

   ```powershell
   docker compose up -d --build
   ```

3. スマホまたはPCで`http://サーバーPCのIP:8787`を開きます。これは信頼できる家庭内LANでのテスト専用です。ホーム画面への完全なPWA導入にはHTTPSが必要です。

4. Windows PCへエージェントを導入します。

   ```powershell
   cd agent
   PowerShell -ExecutionPolicy Bypass -File .\install-agent.ps1 `
     -ServerUrl "http://サーバーPCのIP:8787" `
     -AgentKey "手順1で表示されたキー" `
     -DeviceName "Desktop PC" `
     -AllowInsecureHttp
   ```

5. 画面確認も使う場合だけ、最後に次の2オプションを追加します。

   ```powershell
   -AllowScreenStream -IUnderstandScreenIsShared
   ```

詳しいLAN・HTTPS・スマホ導入は[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)、安全設計は[docs/SECURITY.md](docs/SECURITY.md)を参照してください。

## Renderへワンクリック導入

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https%3A%2F%2Fgithub.com%2FAlmond1114%2FPCScope)

ボタンを押してRenderへログインし、`PCSCOPE_VIEWER_PASSWORD`に10文字以上の強い閲覧パスワードを入力すると、HTTPS対応のPCScopeサーバーを作成できます。`PCSCOPE_AGENT_KEY`と`PCSCOPE_SESSION_SECRET`はRenderが自動生成します。デプロイ後はRenderのEnvironment画面で`PCSCOPE_AGENT_KEY`を確認し、Windowsエージェントの`-ServerUrl`を発行された`https://...onrender.com` URLへ変更してください。

無料Webサービスのローカルファイルは一時保存です。再デプロイ、再起動、スピンダウン時にSQLite履歴が消えるため、無料構成は外出先接続の動作テスト用です。継続利用では永続ディスクまたは外部データベースへ移行してください。

## 更新しやすい構成

- `backend/`、`agent/`、`static/`を分離し、片側だけ更新可能
- SQLiteスキーマはバージョン管理し、起動時に自動マイグレーション
- `.env`とDocker Volumeをコード更新から分離
- `scripts/update-server.ps1`は`git pull --ff-only`後に安全に再ビルド
- `agent/update-agent.ps1`はGitHub ReleaseとSHA-256を照合して更新
- バージョン番号はルートの`VERSION`だけで一元管理
- Gitタグを付けるとWindowsエージェントZIPをGitHub Actionsが自動作成
- PWAはオンライン時に常に最新版を取得し、オフライン時だけキャッシュを使用

## 開発

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements-dev.txt
export PCSCOPE_VIEWER_PASSWORD='development-password'
export PCSCOPE_AGENT_KEY='development-agent-key-123456789'
export PCSCOPE_SESSION_SECRET='development-session-secret-123456789012345'
uvicorn backend.app:app --reload --port 8787
```

検証コマンド：

```bash
pytest -q
node --check backend/static/app.js
python -m compileall -q backend agent tests
```

## プライバシー上の制限

PCScopeは隠密監視ツールではありません。他人のPCへ無断で導入しないでください。画面共有中は対象PCに必ず赤い停止パネルが表示されます。画面フレームは保存せず、音声・キー入力・Webカメラ・クリップボード・遠隔操作には対応しません。

## ライセンス

MIT License
