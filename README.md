# gh-zip-backup

GitHub アカウント(ユーザー or 組織)を指定すると、全リポジトリのソースコードを取得して **1 つの Zip アーカイブ**にまとめる CLI ツールです。

- 各リポジトリの **デフォルトブランチのスナップショット**(GitHub の tarball エンドポイントを使用)
- Zip 内は `<リポジトリ名>/...` 構造 + メタデータ入りの `manifest.json`
- レート制限・5xx・ネットワークエラーの**自動リトライ**(`Retry-After` を尊重 + 指数バックオフ)
- フィルタ: `--skip-forks` / `--skip-archived` / `--language` / `--exclude`
- `--token` で非公開リポジトリも取得可能
- 実行可能ビット(shell スクリプトなど)を Zip エントリに保持

## インストール

```bash
pip install .          # gh-zip-backup コマンドが使えるようになる
# または、依存関係だけ入れてモジュールとして直接実行
pip install requests
python -m gh_zip_backup --help
```

Python 3.9 以上。実行時の依存は `requests` のみです。

## 使い方

```bash
# 公開リポジトリだけ(認証なし)
gh-zip-backup octocat

# 出力先指定・フォーク除外・アーカイブ済み除外
gh-zip-backup my-org --skip-forks --skip-archived -o backup.zip

# トークン指定(GITHUB_TOKEN / GH_TOKEN 環境変数でも可)
gh-zip-backup octocat --token ghp_xxx

# 自分の非公開リポジトリも含める(トークン所有者自身のアカウントのみ)
gh-zip-backup myself --token ghp_xxx --include-private

# 言語で絞り込み / 特定リポジトリを除外 / ダウンロード間隔を空ける
gh-zip-backup my-org --language Python --exclude huge-repo --delay 1
```

### オプション

| オプション | 説明 |
|---|---|
| `account` | ユーザー名または組織名(必須) |
| `-o, --out PATH` | 出力 Zip パス(既定: `<account>-backup.zip`) |
| `--token TOKEN` | 個人アクセストークン。既定は `GITHUB_TOKEN` / `GH_TOKEN` |
| `--include-private` | 非公開リポジトリも含める(要トークン) |
| `--skip-forks` | フォークを除外 |
| `--skip-archived` | アーカイブ済みリポジトリを除外 |
| `--language LANG` | 主要言語で絞り込み(大文字小文字を区別しない) |
| `--exclude NAME` | リポジトリ名で除外(繰り返し指定可) |
| `--max-retries N` | リクエストごとの最大リトライ回数(既定 5) |
| `--delay SECONDS` | リポジトリ間の待機秒数(既定 0) |
| `--compresslevel 0-9` | Zip 圧縮レベル(既定 9) |
| `-q, --quiet` | 進捗出力を抑制 |

## 動作の仕組み

1. `GET /users/{account}` で User / Organization を判定
2. `GET /users|orgs/{account}/repos`(100 件ずつページング)でリポジトリ一覧を取得
3. リポジトリごとに `GET /repos/{owner}/{repo}/tarball/{branch}` でスナップショットを取得(404/409 の空リポジトリはスキップして `manifest.json` に記録)
4. tarball を展開しながら 1 つの Zip に書き込み(パストラバーサル防御付き)、最後に `manifest.json` を追加

## 注意事項

- 取得できるのは**デフォルトブランチの最新スナップショット**のみです。Git 履歴は含まれません(履歴が必要な場合は `git clone --mirror` 系のツールを使ってください)
- **Git LFS** のファイルは実体ではなくポインタファイルになります
- 未認証では API レート制限が 60 リクエスト/時間です。トークン推奨(5,000 リクエスト/時間)。一次的なレート制限(429 / secondary rate limit)は `Retry-After` に従って自動で待機・リトライします
- 組織アカウントの場合、トークンが見える範囲の非公開リポジトリは `--include-private` を付けなくても `GET /orgs/{org}/repos` に含まれます

## GitHub Actions で定期バックアップ

```yaml
name: github-backup
on:
  schedule:
    - cron: "0 18 * * *"   # 毎日 03:00 JST
  workflow_dispatch:
jobs:
  backup:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install .
      - run: gh-zip-backup "$ACCOUNT" --token "${{ secrets.BACKUP_TOKEN }}" --skip-forks -o backup.zip
        env:
          ACCOUNT: your-account
      - uses: actions/upload-artifact@v4
        with:
          name: github-backup
          path: backup.zip
```

## 開発

```bash
python -m unittest discover -v
```

テストは HTTP 層を `tests/fakes.py` のスタブで置き換えているため、ネットワーク不要で動作します。
