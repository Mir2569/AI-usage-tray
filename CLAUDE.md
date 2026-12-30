@AGENTS.md

# AI Usage Tray — 引き継ぎ／開発メモ

Claude Code / Codex / Antigravity の残り使用量を Windows のタスクトレイにまとめて常駐表示する Python アプリ。
このファイルは作業を引き継ぐ人（およびコーディングエージェント）向けの設計・仕様・実装メモ。

## AI エージェント向け共通ルール

作業開始時の Git 確認、秘密情報の扱い、検証コマンド、PR/Issue 運用、MCP 明示委任は `AGENTS.md` を参照してください。
この `CLAUDE.md` は、調査済み仕様や実装上の注意を残す引き継ぎメモとして扱います。

## 何をするアプリか
- バックグラウンドスレッドで既定 5 分ごと（`config.json` の `refresh_seconds`、最小 30 秒）に有効なプロバイダの残量を取得。
- トレイアイコンに「最も余裕のない枠の残り%」を数字＋色（標準 `classic`: 緑≥50 / 黄≥20 / 赤<20、色弱対応 `colorblind`: 青≥50 / 黄≥20 / 赤<20、取得不可は灰）で表示。
- アイコンは Windows のライト/ダークテーマを検出（レジストリ `SystemUsesLightTheme`、3 秒周期で監視）して縁取りを反転し、文字色は地色の明度から自動選択。
- 初回起動時（`config.json` 不在かつ通常トレイ起動時）は常駐前に設定ダイアログを自動表示（キャンセル時は既定設定で常駐し、次回起動で再表示）。
- 右クリックメニューに各サービスの枠ごとの残り%・リセット時刻、「ヘルプ」（配色凡例・使い方要約・GitHub / 作者 X リンク）、「設定...」、「今すぐ更新」、「終了」。
- 常駐起動は名前付き mutex（`AIUsageTray.SingleInstance`）で単一インスタンスに排他制御（`--once` / `--probe` / `--probe-raw` / `--settings` は排他対象外）。

## ファイル構成
- `ai_usage_tray.py` … 薄いランチャ（`from ai_usage_tray.__main__ import main`）。配布・起動スクリプトのエントリ参照を維持するための入口。
- `ai_usage_tray/` … 本体パッケージ（Issue #55 で責務ごとに分割）。
  - `__init__.py`（`__version__`）, `__main__.py`（CLI/argparse・初回設定誘導・単一常駐ガード）, `config.py`（既定設定・load/save・凍結パス・旧設定移行）, `windows.py`（単一インスタンス mutex・HKCU `Run` 自動起動登録）, `redact.py`（秘匿・マスク）, `utils.py`（日時整形・`run_cmd`/`resolve_cmd`）, `state.py`（共有ロック/90秒キャッシュ）, `wsl.py`（WSL ヘルパー・サイクル内メモ化・UTF-16 デコード）, `collect.py`（集約・`summarize_text`）, `tray.py`（トレイ UI・単一フライト更新）, `gui.py`（tkinter 設定ダイアログ・DPI Aware・非同期 WSL distro 候補取得）, `probe.py`（`--probe` / `--probe-raw` 診断）, `constants.py`。
  - `providers/`（`codex.py` / `claude.py` / `antigravity.py` / `types.py`、`PROVIDERS` レジストリは `__init__.py`）。
  - **凍結/非凍結の config パス**: `config.py` の `SCRIPT_DIR` は凍結時 `dirname(sys.executable)`、非凍結時 **パッケージの親**（`dirname(dirname(__file__))`）= リポジトリ/配布ルート。`CONFIG_PATH` は凍結 EXE 版が `%APPDATA%\AIUsageTray\config.json`（インストーラー版・ポータブル版で共有、初回のみ EXE 同階層の旧 `config.json` を自動移行）、非凍結 Python 版がランチャと同階層。
  - **設定再起動**: `tray.py` の `_settings_launcher_cmd()` は凍結 EXE / `ai_usage_tray.py` / `python -m ai_usage_tray` の起動経路を判別して `--settings` サブプロセスを起動する。
- `requirements.txt`（`pystray`, `Pillow`） / `requirements-build.txt`（`pyinstaller` 等）。
- `config.example.json` / `config.json` … 設定（`config.json` は `.gitignore` 済み）。
- `build_exe.bat`, `scripts/build.py`, `scripts/setup.iss` … Python 3.12 x64 専用 `.venv312` 上で PyInstaller onedir ビルドを行い、同一ペイロードからポータブル ZIP と日本語セットアップ（Inno Setup 6）を `dist/` に生成。
- `tests/test_app.py` … `unittest` 単体テスト。
- `run.bat`, `start_hidden.vbs`, `setup.bat` … Python ソース実行補助。
- `app.ico` … exe 埋め込み・設定ウィンドウ用アイコン。

## データ取得方式（重要・調査済みの確定仕様）

### Claude Code — 公式 OAuth 使用量 API
- エンドポイント: `GET https://api.anthropic.com/api/oauth/usage`
- 必須ヘッダ:
  - `Authorization: Bearer <accessToken>`
  - `anthropic-beta: oauth-2025-04-20`
  - `User-Agent: claude-code/<version>`（**これが無いと 429 多発**。version は `claude --version` から取得、無ければ `"2.0.0"`）
  - `Content-Type: application/json`
- 認証情報: `~/.claude/.credentials.json` の `claudeAiOauth.accessToken`（`expiresAt` は epoch ms、無ければ環境変数 `CLAUDE_CODE_OAUTH_TOKEN`）。期限切れは API 呼び出し前に判定して 429 誘発を防ぎ、Claude Code の起動を促す。
- レスポンス: `five_hour.utilization`(0–100) と `.resets_at`(ISO)、`seven_day.*`、`seven_day_opus/sonnet`。残り% = 100 − utilization。
- レート制限回避のため API 応答を `source`（`Windows` / `WSL:<distro>`）別に 90 秒キャッシュ（`_claude_cache`）。
- 出典: https://github.com/Maciek-roboblog/Claude-Code-Usage-Monitor/issues/202

### Codex — セッションログ直読み（追加インストール不要）
- `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` を `os.scandir` で列挙し、更新日時（`mtime`）の新しい順に `codex_max_days`（既定 10 日）分を走査。
- Free プランの月次 100% 到達直後に出る終端イベント（`primary` / `secondary` が `null`）を掴まないよう、有効な枠 dict を持つ最新イベント（`best_usable`）を優先し、無ければ全イベント最新（`best_any`）へフォールバック。
- `window_minutes` から表示ラベルを導出（`300`→`5時間`、`10080`→`週`、`43200`→`月`、未知値は日/時間/分へ換算）。リセット時刻は相対秒・相対分・絶対時刻（ISO / epoch）の複数形式に対応。
- 出典: https://github.com/xiangz19/codex-ratelimit

### Antigravity — Cloud Code クォータ集計 API + `antigravity-usage` CLI
- **重要制約（`agy` 非呼び出し）**: 公式 `agy usage --json` は `--noconsole` 常駐時に `agy` 内部の子プロセスが `CREATE_NO_WINDOW` なしで起動し、Windows Terminal が一瞬開く問題があるため自動呼び出ししない（PR #98 → PR #100 で撤去）。
- **週間枠＋5時間枠の取得（優先経路）**:
  - `antigravity-usage --json`（npm 最新 `0.2.9`）単体は `GetUserStatus` / `v1internal:fetchAvailableModels` しか参照せず 5時間枠のみを返すため、`antigravity-usage login` が保存した OAuth トークン（Windows: `%APPDATA%\antigravity-usage\`、WSL: `~/.config/antigravity-usage/` の `config.json` → `accounts/<active>/tokens.json` または `tokens.json`）を**読み取り専用**で参照し、Python の `urllib.request` で `POST https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary`（予備 `daily-cloudcode-pa.googleapis.com`）を直接叩く。
  - **必須ヘッダ `User-Agent: antigravity/hub/2.43.1`**: 旧 `antigravity` や `antigravity/<ver>` だと Google バックエンド側のゲートにより `Gemini Models` グループが省略され `Claude and GPT models` しか返らないため、`antigravity/hub/<ver>` 形式を使う。
  - Google OAuth の `client_secret` は本アプリに持たず、保存済みトークンが期限切れまたは `projectId` 未保存の場合は先に `antigravity-usage --json` を 1 回実行して `antigravity-usage` 側のトークンリフレッシュを走らせてから再読込する。応答は `source` 別に 90 秒キャッシュ（`_antigravity_cache`）。
  - `groups[].buckets[]`（`gemini-5h`, `gemini-weekly`, `3p-5h`, `3p-weekly`）から `Gemini (5時間)` / `Gemini (週間)` / `Claude / GPT-OSS (5時間)` / `Claude / GPT-OSS (週間)` の固定 4 枠順で生成。
  - 未使用枠の `1970-01-01T00:00:00Z`（epoch 初期値）は `reset_at=None` に正規化し、Protobuf JSON の `0.0` 省略（有効な `resetTime` または `isExhausted` を持つ場合）は残 `0%` として扱う。
- **フォールバック経路（`antigravity-usage --json`）**:
  - `antigravity-usage login` 未実施（IDE ローカル接続のみ）や集計 API エラー時は、`antigravity-usage --json` の出力から `Gemini (共通枠)` / `Claude / GPT-OSS (共通枠)` の固定 2 枠へフォールバックする。
  - `antigravity_npx_fallback` は既定 `false`（opt-in）。有効時のみ未導入環境で `npx -y antigravity-usage@<antigravity_usage_version>`（既定 `"0.2.9"`）を実行。
- **除外モデル**:
  - `isAutocompleteOnly: true` のオートコンプリート専用モデルは常に除外（Issue #63）。
  - **NanoBanana 系（`Nano Banana 3` / `gemini-nano-banana-3` 等）は Gemini 枠と同一クォータを共有するため常に除外**し、独立行として重複表示しない。`_antigravity_pool_of` は表示名だけでなく `modelId` も併せてファミリ判定する。
- 出典: https://github.com/skainguyen1412/antigravity-usage

### WSL データソース切替（Issue #51 / PR #52・#53・#54）
- provider ごとに WSL 側の認証情報・セッションログ・CLI を参照できる。設定 `wsl.distro`（空欄=既定 distro）と `wsl.enabled.{claude,codex,antigravity}`（既定すべて `false`）。設定しない限り従来どおり Windows 側を使う。
- 実行は `wsl.exe` 経由（`build_wsl_cmd` → `run_wsl_sh`/`run_wsl_cmd`、`shell=False`・`CREATE_NO_WINDOW`）。1 取得サイクル内の起動状態・コマンドパス解決は `_wsl_cycle_cache` でメモ化済み（Issue #53 対応済み）。`wsl -l` 系出力も `_wsl_decode_list_output` で UTF-16 / UTF-16LE 明示デコード対応済み（Issue #54 対応済み）。設定 GUI の distro 候補取得は別スレッド＋`queue.Queue` ポーリングで GUI ブロックを回避。
- **停止中 distro を自動起動しない**: 実行前に `_wsl_running_status`（`wsl --list --running --quiet`）で確認し、未起動なら `wsl -d <distro>` を促して早期終了。
- **Windows shim の誤実行回避**: `_wsl_linux_command_path` が `/mnt/<drive>/...` を除外し、interop 経由の Windows バイナリ誤実行を防ぐ。
- **パスマスク**: `mask_path` で Windows ユーザーパスに加え `/home/<user>` と `/mnt/<drive>/Users/<user>` をマスク。

## Windows 固有の注意（ハマりどころ・対処済み）
- **バッチファイル (`.bat`) は必ず ASCII のみで書く**。日本語を入れると cp932 コンソールで文字化けし、壊れたバイトをコマンドとして実行してしまう。
- **`.bat` の `echo` 内の `>` は必ず `^>` でエスケープする**（リダイレクト誤解釈による exe 上書き事故防止）。
- `subprocess` の出力（`run_cmd` / `_decode_best`）は **UTF-8 優先 → CP932 フォールバック → UTF-8 (`errors="replace"`)** の順でデコードする。JSON 出力は UTF-8 で通り、日本語 Windows ネイティブの `npm`/`npx` エラー文も文字化けしない。Windows では `CREATE_NO_WINDOW` を付与し、`.bat`/`.cmd` shim のみ `shell=True`、それ以外は `shell=False` で実行する。
- PowerShell の実行ポリシーで `npx.ps1`/`npm.ps1` がブロックされることがあるが、`resolve_cmd` は `.cmd` / `.exe` / `.bat` を優先解決するためアプリ内部実行では回避済み。
- EXE 版は `%APPDATA%\AIUsageTray\config.json` を共有し、初回起動時に共有設定が無ければ EXE 隣の旧 `config.json` を移行（元ファイルは保持）。自動起動は `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` の `AIUsageTray` 値で管理する。

## 配布物の作成

`.\build_exe.bat`（内部で `scripts/build.py` と `scripts/setup.iss` を実行）により Python 3.12 x64 専用 `.venv312` と PyInstaller onedir でビルドする。Inno Setup 6 の `ISCC.exe`（日本語言語ファイル含む）が PATH にあれば日本語セットアップ `AIUsageTray-Setup.exe` とポータブル ZIP を同一ビルドから `dist/` に出力し、`--portable-only` 指定時は ZIP のみを生成する。GitHub Releases が各アセットの SHA-256 を標準表示するため、`SHA256SUMS.txt` 等のチェックサムファイルは生成・添付しない。版番号は `ai_usage_tray/__init__.py` の `__version__` で一元管理し、個人用 `config.json` 混入時はビルドスクリプトが例外で中止する。

## 動作確認・テストの早道
- `python -X utf8 ai_usage_tray.py --once` … 1 回だけ取得してテキスト表示。
- `python -X utf8 ai_usage_tray.py --probe` … 各データソースの検出状況・正規化結果を表示（生出力は非表示）。
- `python -X utf8 ai_usage_tray.py --probe-raw` … 上記に加え秘匿済みの生出力も表示（外部共有前は必ず目視確認）。
- `python -m compileall -q ai_usage_tray.py ai_usage_tray scripts tests` … パッケージ全体の構文検査。
- `python -m unittest discover -s tests -v` … 単体テスト実行。
