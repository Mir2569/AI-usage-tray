---
name: github-release
description: AI Usage Tray で GitHub Releases にバイナリ配布を追加するときに使う。タグ命名（vX.Y.Z）、Python 3.12 venv での PyInstaller onedir ビルド、config.json 非同梱、AIUsageTray-vX.Y.Z-windows-x64.zip の添付、絵文字なしのリリースノート書式を含む。
---

# GitHub Release Skill

## 使う場面

GitHub Releases へバイナリ配布（日本語セットアップとポータブル ZIP）を追加するときに使います。
リリースノートは日本語で、既存リリース（v1.0.0〜v1.3.0）の形式に合わせます。

## 基本方針

- タグは `vX.Y.Z`（SemVer）。`main` の最新コミットを対象にする。
- **個人の `config.json` をリリースに同梱しない**（WSL distro 名などローカル設定が漏れる）。
- exe は **Python 3.12 x64 専用 venv**（`.venv312`）でビルドする（**3.14 は不可**。起動しない exe ができる）。
- リリースノートに絵文字は使わず、既存リリースと同じ構成にする。
- **`SHA256SUMS.txt` 等のチェックサムファイルは生成・添付しない**。GitHub Releases が各添付アセットに SHA-256 ダイジェストを標準で自動表示するため、チェックサムファイルの配置やリリースノート本文へのハッシュ記載は二重表示になり不要（添付アセットは `AIUsageTray-Setup.exe` と `AIUsageTray-vX.Y.Z-windows-x64.zip` のみとする）。
- 公開はユーザーの確認・依頼に基づいて行う。

## バージョン番号

- MAJOR: 互換性を壊す変更 / MINOR: 後方互換の新機能 / PATCH: 後方互換の不具合修正。
- 直前リリースからの変更を確認する。

```powershell
git tag --sort=-v:refname
git log v<直前>..main --oneline --merges
```

## ビルドと配布確認

1. `ai_usage_tray/__init__.py` の `__version__` とタグの一致を確認します。Python 3.12 x64 と Inno Setup 6（日本語言語ファイル `Languages\Japanese.isl` を含む）を用意し、`ISCC.exe` を PATH に追加します。
2. `.\build_exe.bat` を実行し、`dist` の `AIUsageTray-Setup.exe` と `AIUsageTray-vX.Y.Z-windows-x64.zip` を確認します。`--portable-only` で作成した場合は ZIP だけを扱います。
3. ZIP 内の `AIUsageTray.exe`、`_internal`、`app.ico`、`LICENSE` を確認し、個人用 `config.json` がないことを検査します。起動、設定引き継ぎ（`%APPDATA%\AIUsageTray\config.json`）、上書き、アンインストール、常駐の重複防止、定期取得中に黒い端末が表示されないことを検証します。
4. 公開が依頼された場合に限り、確認した版の成果物を指定して `gh release create` を実行します。

## リリースノートの書式

絵文字は使わず、既存リリースと同じ構成にします（本文は `scratch/` に置いて `--notes-file` で渡す）。

```markdown
## AI Usage Tray vX.Y.Z

<!-- 1-2文の概要 -->

### 主な変更

- <!-- ユーザー視点の変更を平易な箇条書きで。外部貢献は「（@user さんによる貢献）」を付ける -->

### インストール方法

起動中の旧版はトレイの「終了」で閉じてください。

- **インストーラー版（推奨）**　`AIUsageTray-Setup.exe` を実行します。更新時は前回と同じ場所を選んでください。
- **ポータブル版**　`AIUsageTray-vX.Y.Z-windows-x64.zip` をすべて展開し、フォルダー内の `AIUsageTray.exe` を開きます。

### 動作要件

<!-- v1.3.0 と同じ Windows 10/11 x64・各サービスの認証情報の節 -->

### 設定

<!-- 初回起動ダイアログ・トレイの「設定...」・%APPDATA%\AIUsageTray\config.json 共有の案内 -->
```

末尾に `**Full Changelog**: https://github.com/Mir2569/ai-usage-tray/compare/v<直前>...vX.Y.Z` を付けます。

## 公開後チェック

```powershell
gh release view vX.Y.Z --json tagName,name,isDraft,assets
```

- 添付が今回生成した配布物（`AIUsageTray-Setup.exe` と `AIUsageTray-vX.Y.Z-windows-x64.zip`）のみと一致し、`config.json` や `SHA256SUMS.txt` 等の不要ファイルが混ざっていないこと、最新（Latest）になっていることを確認します。
