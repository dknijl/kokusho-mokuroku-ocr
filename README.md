# 『国書総目録』の PDF から OCR データベースを作成する

## 1. PDF と OCR モデルを取得する

Git、make、uv、Swift コンパイラ、PDFKit・AppKit が必要。リポジトリのルートで実行する。

```sh
make setup
```

- [ocr/download.py](ocr/download.py) が[国文学研究資料館の配布ページ](https://kokusho.nijl.ac.jp/page/kokusho.html)から第 1〜8 巻と著者別索引を取得する。全巻版の SHA-256 を [ocr/sources.json](ocr/sources.json) と照合し、`pdf/kokusho1.pdf` 〜 `pdf/kokusho9.pdf` に保存する。取得済みの巻は検証して再利用する。
- uv が Python 3.12 と [OCR の依存パッケージ](ocr/requirements.txt)を用意する。Makefile の `MODEL_REV` で指定した [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite) のモデルとコードを `.tools/ndlocr-lite/` に展開し、PDF 処理用の Swift プログラムをコンパイルする。

## 2. 埋め込み文字の抽出と OCR を実行する

```sh
make batch
```

巻ごとに `extract-volume.swift` が埋め込み文字を抽出し、`kokusho-db.py` が SQLite ファイル `ocr/kokusho-search.sqlite3` の `pages` に保存する。ページ番号は各巻の PDF の先頭を 1 とする。

1. `page-extract.swift` で長辺を 3,200 ピクセルに指定し、各ページを PNG に変換する。
2. `run.py` が `sources.json` のページ範囲に従って `ndl-batch*.py` を選ぶ。OpenCV のハフ変換で横罫線を検出し、段ごとに画像を切り出す。目視で段境界を補正した 35 ページには [ocr/layouts.json](ocr/layouts.json) の座標を使う。
3. NDLOCR-Lite の DEIM で行を検出し、縦書きの列を右から左、列内を上から下に並べる。推定文字数に応じて PARSEQ の 30・50・100 文字モデルを使い分け、注記とルビは独立した行にする。
4. `kokusho-db.py` が画像寸法・段境界・モデル情報を `ndl_pages` に、段番号・行順・座標・認識文字列・検出信頼度を `ndl_lines` に保存する。埋め込み文字と OCR 文字列はそれぞれ原文を保持し、検索用に NFKC 正規化して空白を除く。

中断した場合は同じコマンドで未処理ページから再開できる。

## 3. PostgreSQL に取り込んで件数を確認する

PostgreSQL 19 に PGroonga 4.1.0 をインストールし、データベースと拡張機能を作成できるユーザーで実行する。

```sh
createdb -E UTF8 kokusho_ocr
make import-pg DB=kokusho_ocr
psql -d kokusho_ocr -c '
  SELECT (SELECT count(*) FROM kokusho.source_page) AS pdf_pages,
         (SELECT count(DISTINCT page_id) FROM kokusho.page_ocr) AS ocr_pages,
         (SELECT count(*) FROM kokusho.ocr_line) AS ocr_lines;'
```

`import-pg.py` は [ocr/schema.sql](ocr/schema.sql) で新規の `kokusho` スキーマを作り、SQLite から巻・ページ・認識条件・ページ別 OCR 結果・認識行を `COPY` で転送する。元の処理結果は PDF と OCR が各 **7,796 ページ**、認識行が **2,141,435 行**。

## 国書データベースとの照合を行う場合

`make links` と `make full` には、画像確認済みの著作・所蔵データを含む DB（`DATABASE_URL`）と、`work_t` などを含む国書 DB（`WORK_DATABASE_URL`）が別途必要。各変数には `psql` の接続文字列または DB 名を指定する。接続先や認証情報は環境変数か PostgreSQL の接続設定に置く。

## ライセンス

### プログラム

[MIT License](LICENSE)  
Copyright (c) 2026 Daichi Kuriki @nijl.ac.jp

### 原本 PDF

[『国書総目録』補訂版](https://kokusho.nijl.ac.jp/page/kokusho.html)（岩波書店発行・国文学研究資料館提供）  
[CC BY-SA 4.0（表示・継承）](https://creativecommons.org/licenses/by-sa/4.0/deed.ja)

配布 PDF から文字を抽出し、OCR 処理・段境界の補正・検索用の文字正規化を行った。
