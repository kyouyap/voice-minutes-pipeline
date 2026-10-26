# Python 共通規約

`src/`、`test/`、`bin/`、`notebook/category_data_audit/`、`notebook/category_classifier_comparison/` の Python コードに適用する。
新規・変更する関数から適用し、変更と無関係な一括改名や docstring の一括移行はしない。
実装配置は [src/AGENTS.md](../../src/AGENTS.md)、テストの振る舞いの説明は
[test/AGENTS.md](../../test/AGENTS.md)、共通の作業指示は [AGENTS.md](../../AGENTS.md) を参照する。

変更後はRuff、mypy、pytestと`make python-conventions`を実行します。
検査器は規約の形とdoctestの結果を確認し、説明の意味や関数・ファイル分割の妥当性はレビューで確認します。
検証入口の選択は[成果物横断の検証戦略](testing_strategy.md)を参照してください。

## 命名と整形

- 関数・メソッド・変数・引数・テスト・fixture は英語の ASCII `snake_case` にする。
  例: `decode_category_pair`、`test_decode_category_pair_preserves_order`。
- クラスは英語の PascalCase、定数は英語の UPPER_SNAKE_CASE、非公開の名前は先頭に `_` を付ける。
- 日本語で伝える業務条件や期待結果は docstring に書く。日本語をローマ字へ置換しただけの名前は避ける。
- 外部 API やフレームワークが名前を指定するものは契約を優先する。
  外部の列名・JSON キー・カテゴリ値・利用者向け日本語文字列は識別子の英語化の対象にしない。
- 改名時は import、呼出、fixture の参照、文字列での参照、pytest の選択条件も追随させる。
  公開 API の互換性変更は単なる命名修正として扱わない。
- 整形は Ruff に従う。import は標準ライブラリ、第三者ライブラリ、プロジェクト内の順とする。

## 読み手の理解から設計する

新規・変更する公開API、業務手順、補助関数と型に適用する。
対象読者がその場所で何を理解・判断するかを先に決め、必要な知識、推論、参照先を減らす。
行数、クラス数、依存規則への適合だけを、読みやすさの代わりにしない。

1. **業務の概念を呼出式に残す。** 名前、引数、結果型と周囲の文脈から、
   対象データと操作の目的が分かるようにする。`source`、`result`、`df`などの役割・形式だけの
   名前は、対象がその場で明らかな場合に使う。離れた定義を読まないと中身が分からない場合は、
   `unclassified_transactions`のように業務上の対象・状態を表す。
   全識別子を長くしたり、同じ接頭辞を繰り返したりすることを目的にしない。
2. **重要な意味を残し、実現方法を内部に閉じる。** 母集団、除外・採否、結果の状態、
   外部への変更は呼出側の判断に必要な契約である。SDK、DOM、内部の配線を隠す際に、
   これらの意味まで一般的な操作名へ薄めない。
   [対象と副作用の例](#対象と副作用を残す例)のように、読取・ファイル保存・外部更新の違いを
   公開契約へ残す。時間制御値も、一連の処理で共有する上限か、一回の読取の待機秒数かを区別する。
   詳細条件や失敗時の動作はdocstringへ記載し、
   呼出側が内部実装を読んで復元する必要をなくす。
3. **一つの場所では同じ説明の粒度を使う。** 業務手順には、同じ水準の業務操作を並べる。
   実行単位・月単位などの対象範囲と、接続の寿命は見せる。部品の内部設定や配線を理解しないと
   業務順序を追えない場合は、準備をその能力を提供する部品へ閉じる。
   業務手順を組み立てる側（Service）が使う能力を選び、確定済み設定で準備することと、
   能力を提供する側（Component）が内部でSDK・Clientを組み立てることは区別する。
   [準備を分ける例](#業務能力の準備と内部配線を分ける例)で、その境界を確認する。
   別関数へ移しただけで、同じ知識と準備順を呼出側に要求する構造を完成としない。
4. **分割の成果を、呼出側が知らなくてよくなったことで評価する。** 関連する条件と判断の
   所有者を決め、利用側で内部部品を組み立て直させない。設定値のまとまりも、項目数を減らすため
   ではなく、同じ能力が解釈する値を集めるために使う。短いクラスや委譲を増やす前に、
   新しい概念と部品間の関係を覚える負担が減るかを確認する。
5. **読者の予想と公開契約を一致させる。** 操作名は対象と結果の意味に合わせる。
   例えば、除外・採否を経た保存候補を返す処理を、全入力に対応する予測一覧として扱わせない。
   データ取得、候補生成、外部保存の違いを明確にし、`with`は何を開始・終了し、
   その範囲で何を使えるかが分かる契約にする。後始末・停止条件・安全検証は省略しない。

既存ライブラリを参考にする場合は、その語彙が持つ契約を確認する。
例えば[scikit-learnのAPI設計](https://arxiv.org/html/1309.0238)からは、設定と対象データの分離、
一貫した操作契約、不要なクラスを増やさない原則を取り入れる。
メソッド名を似せるために結果の意味を変えたり、使わない互換機能を追加したりしない。

### 業務からコードへ落とす例

架空の「仕入先の商品一覧を取得し、価格を補正して商品台帳を更新する」業務で考える。
以下のAPIとコードは設計の比較用の概念例であり、このプロジェクトの実装ではない。
実装では開始条件・入力検証・時間制限・例外処理・後始末を別途定め、省略しない。

#### 業務フローと公開操作の対応

最初に対象データ・操作・変更先を整理し、その対応から公開APIを決める。
箱ごとにクラスを作る必要はない。

```mermaid
flowchart LR
    SUPPLIER["仕入先APIの商品一覧を読む"] --> PRICE["商品の価格を補正する"]
    PRICE --> CATALOG["商品台帳へ商品を更新・追加する"]
```

| 図の操作 | 公開操作と契約 |
| --- | --- |
| 仕入先APIの商品一覧を読む | `SupplierProducts.fetch_products()`。商品一覧を返し、ファイル保存や仕入先の更新は行わない |
| 商品の価格を補正する | `ProductPriceAdjuster.transform(products)`。価格規則を適用した商品一覧を返す |
| 商品台帳へ商品を更新・追加する | `ProductCatalog.upsert_products(products)`。商品台帳を変更し、入力にない既存商品は削除しない |

#### 対象と副作用を残す例

**悪い例:**

```python
data = source.read()
records = transform(data)
store.save(records)
```

商品を読むのか、`save`がファイル保存か商品台帳更新かを復元するために、内部実装が必要になる。
`source`を`ApiReader`へ変えるだけでも、対象と変更先は分からない。

**改善例:**

```python
supplier_products = supplier_api.fetch_products()
adjusted_products = price_adjuster.transform(supplier_products)
product_catalog.upsert_products(adjusted_products)
```

対象と操作が図の順に読める。表に示した公開契約も合わせて読めば、取得は読取専用であり、
台帳更新は既存商品の削除を含まないと分かる。詳細条件はdocstringに残し、名前へ詰め込まない。

#### 業務能力の準備と内部配線を分ける例

**悪い例（Service内）:**

```python
http_client = HttpClient(auth=api_credentials)
database_client = DatabaseClient(database_url)
rows = http_client.get("/products").json()
products = decode_product_rows(rows)
# この後、価格補正とSQLによる台帳更新を行う。
```

業務順序を読む側が、HTTP応答の復号やDB接続の作り方まで知る必要がある。
これを別関数へ移しても、ServiceにHTTP・SQLの準備順を要求するなら負担は残る。

**改善例（上の3操作に必要な能力を準備する）:**

```python
supplier_api = SupplierProducts(api_credentials)
price_adjuster = ProductPriceAdjuster(price_rules)
with ProductCatalog(database_url) as product_catalog:
    supplier_products = supplier_api.fetch_products()
    adjusted_products = price_adjuster.transform(supplier_products)
    product_catalog.upsert_products(adjusted_products)
```

Serviceは取得・補正・台帳更新の能力を確定済み設定で準備する。
HTTPの接続・応答処理は`SupplierProducts`、DB接続・SQLは`ProductCatalog`の内部が担う。
この例の公開契約では、取得操作内でHTTP接続を閉じ、`with`終了時に台帳のDB接続を閉じる。
準備をすべてServiceから消すことではなく、業務能力の選択と内部配線を分けることが目的である。

一般名、集約型、`request`、factoryを一律に禁止しない。
対象が周囲から明らかで、内部配線を復元せずに目的と影響を判断できるかで選ぶ。

### 設計・レビューの確認手順

1. **業務を整理してから、実装前に呼出側を書く。** 対象データ、操作、変更先を対応付けてから、
   必要な部品と公開APIの入力・結果・副作用を決める。
   [業務からコードへ落とす例](#業務からコードへ落とす例)のように、データの流れと変更先を
   整理してから呼出式へ対応付ける。
   既存の層や型へ当てはめることから始めず、全機能に新しい分析表や文書を要求しない。
   読者になじみのある操作を使う場合は、その予想と実際の契約を一致させる。
   既存の内部構造を残すために、呼出側へ独自の概念や準備順を要求しない。
2. **指摘を設計判断と関連APIへ適用する。** 指摘された一行だけでなく、今回変更する入口・補助関数・型の
   同じ問題を確認する。繰り返しの指摘は、原文・当時のコード・差分・判断理由・レビュー結果を照合し、
   「何を問題と理解したか、何を変えたか、何が残ったか」を記録する。原因を改名不足などへ先に固定しない。
   既存型や分割を守るために読者の予想を変えていないか、公開API・責務・設定・依存・寿命を一緒に見直す。
   対象と直す理由を記録し、無関係な一括移行は行わない。
3. **設計の解説を渡す前に読んでもらう。** レビュアーは入口と公開API・型の契約を読み、
   対象データ、順序、結果、外部への変更、開始・終了する資源を自分の言葉で説明する。
   解釈と推測・理解が止まった点を記録してから、設計理由と内部実装を確認する。
4. **解釈のずれを直して再確認する。** 呼出側と公開契約で業務の意味を説明できることを確認する。
   推測や不明点が残る項目は未完了とし、呼出側・公開API・docstringを直して再確認する。
   内部配線を読まないと意味を復元できない場合は、説明の追加だけでなくAPIを見直す。
   詳細条件はdocstringで補い、安全性・回帰のレビューとテストも別に行う。

PRには対象API、読み手がどう解釈したか、見つかったずれと修正・再確認の根拠を短く記録する。
「読みやすい」「テスト成功」だけを可読性確認の完了根拠にしない。
継続作業では基準commit、レビュー原文、観測した事実、原因仮説、決定と採否理由、未確認事項、
検証したcommitと結果を作業記録へ残す。新しい指摘で過去の評価が崩れたら、当時の検証事実を消さず評価の範囲を訂正する。
引継ぎの短い修正リストを、利用者の目的や原文の代わりにしない。

専門的な条件をすべて名前へ詰め込むことは求めない。コメントとdocstringは契約・理由・注意を
補い、曖昧な対象名や準備の混在を説明だけで補修しない。
可読性は人のレビューで確認し、文言・名前の出現回数や独自の構文検査を保証にしない。
複雑さを読み手が経験する知識負担から評価する考え方は、
[Ousterhoutの講義](https://web.stanford.edu/~ouster/cgi-bin/cs190-winter18/lecture.php?topic=complexity)も参照する。

## 関数の目的・分割・共有値

新規・変更する関数に適用し、入口の `main()` と補助関数も同じ基準でレビューする。
入口固有の実行順序・準備・後始末は [実装規約](../../src/AGENTS.md#実行入口の書き方) を参照する。

1. **大きな手順と細かい作業を混ぜない。** 同じ関数には、同じ粒度の目的を並べる。
   例えば「当月を処理する」と「APIキーを取得して接続を作る」を並べず、細かい準備を
   目的が分かる補助関数にまとめる。呼出順だけで手順を追えるかを判断基準にする。
2. **目的が分かる単位で分ける。** 名前と既存のdocstring規約に沿った説明から、
   呼出先を開かずに目的・結果・データ更新などの影響・失敗時の動作が分かるようにする。
   補助関数の中も同じ基準で確認し、準備と業務手順の混在を移しただけで完了にしない。
   既存の副作用・例外の説明は [docstring規約](#日本語の-google-style-docstring) に従う。
3. **共有する値は一度作って渡す。** 同じ実行で共有するカテゴリ一覧などは一度生成し、
   分類器と提案処理へ同じ値を渡す。利用側で安全のために再検証する場合は、生成の重複と
   区別し、再検証する理由と責任を説明する。設定の一回確定と既存の安全検証は維持する。

行数だけで合否を決めない。一つの目的を同じ粒度で追え、影響と失敗時の動作が分かる関数は
分割しなくてよい。一行を包むだけの関数や、今回不要な共通基盤を増やさない。
既存の公開契約を保つための委譲は認める。

可読性はレビューで確認する。PRには適用した入口・補助関数、見つかった問題と整理先、
または分割不要とした根拠を記録する。文言の存在だけのpytestや独自の構文解析検査を
可読性の保証にせず、この規約のためのCI jobも追加しない。既存コードの一括移行は行わない。

## ファイルの長さ・責務・分割判断

新規・変更するPythonファイルは、**1ファイル200行程度を目安に、一つの責務を追える長さ**にする。
行数は空行・コメント・docstringを含む総行数とし、200行は合否を決める上限ではない。
200行以内でも複数の責務が混在していれば整理する。超える場合は、原則として次の基準で分割し、
分割しない場合に限って下記の例外条件をレビューする。

| 対象 | 整理する単位 |
| --- | --- |
| 実装（`src/`） | アーキテクチャの責務・依存方向に沿って分け、公開契約と処理順序を保つ |
| テスト（`test/`） | 検証する振る舞い・責務ごとにまとめ、正常系・異常系・境界値と必要なfixtureを保つ |
| 補助スクリプト（`bin/`） | 起動入口と目的のある補助処理を分け、入力検証・終了code・後始末を保つ |
| Notebook関連Python（`notebook/category_data_audit/`、`notebook/category_classifier_comparison/`） | 集計・変換・外部I/Oなどの責務で分け、Notebookから利用する契約を保つ |

この目安は上記の`.py`ファイルに適用し、`.ipynb`のJSON全体やcellの行数には適用しない。
分割先は[アーキテクチャ](../project/architecture.md)と領域別規約に従う。
行数を減らすために説明・安全検証・例外処理・テストケースを削ったり、複数の処理を一行へ詰めたりしない。
行数だけを理由に小さなファイルや一行の委譲、不要な共通基盤を増やさない。

### 200行を超える場合

**200行を超える場合は原則として分割し、例外は重大な不利益がある場合に限る。**
同じ機能・責務に属する型や処理でも、入力検証・変換・外部I/Oなど、役割と名前で理解できる単位への分割を先に検討する。
「一つの責務に必要」「同じ場所にあると便利」「参照先やimportが増える」だけでは、例外を認めない。

例外にできるのは、具体的な分割案を比較しても、公開契約や安全検証を損なう、処理順序や失敗時の動作の確認を
著しく難しくするなど、200行程度に整理する利益を上回る重大な不利益が残る場合だけである。
分割先や受け渡す値を見直して、その不利益を避けられないかも確認する。
説明・安全検証・例外処理・テストケースを保つことは、分割する場合も変わらない。

PRの設計・実装上のポイントには、対象ファイルと変更後の総行数、検討した具体的な分割案、
各案の重大な不利益とそれを避けられない理由を短く記載する。
レビュアーが「責務が同じだから」以外の根拠を確認できない場合は、例外とせず分割案を見直す。

既存コードには変更時に段階的に適用する。変更ファイル全体の責務と長さを確認し、今回の変更に関係する範囲で
整理する。無関係な分割が必要ならPRに理由と後続の整理範囲を記録し、この規約の追加だけで一括変更を要求しない。
既存コードの整理は[#291](https://github.com/kyouyap/account_me/issues/291)で別に扱う。
この目安のための行数によるCI合否判定や、文言の存在だけを確かめるpytestは追加しない。

## 型ヒントと検査範囲

- 対応下限はPython 3.11とする。実行時の依存・公開入口・主要ロジックの検証範囲は
  [Python対応範囲の検証](testing_strategy.md#python対応範囲の検証)に従う。
- Python 3.11互換構文の型ヒントを必ず使用する。Python 3.12 以上専用の PEP 695 構文は使用しない。
- `src/`、`notebook/category_data_audit/`、`notebook/category_classifier_comparison/`にstrictを適用する。
- `test/`と`bin/`の完全型検査は後続段階へ延期する。
  新規・変更するコードには型を付け、既存の型エラーを `ignore_errors` や広いエラーコード無効化で隠さない。
- `pyproject.toml`を設定正本とし、三入口はmypyへ対象パスを渡さない。
  `make typecheck` と pre-commit は `uv run mypy`、GitHub Actions は
  lock 不整合と既定groupの導入を拒否する
  `uv run --locked --no-default-groups --group ci-mypy mypy` を実行する。
  対象パスや strict 設定を各入口で追加しない。
- 外部型例外は型情報がない第三者 module に限定する。
  プロジェクト module への例外や全体の `ignore_missing_imports` は追加しない。
- 型・設定モデルの例は [models.py](../../src/account_me/config/models.py) を参照する。

## 日本語の Google Style docstring

三重のダブルクォートを使い、先頭は「何をするか」が分かる日本語の一文にする。
詳細を続ける場合は空行を入れる。見出し・引数名・型名は英語、説明は日本語で記述する。
日本語の文末は `。` とし、英文の句点や命令形を機械的に要求しない。

| 見出し | 記載する内容 |
| --- | --- |
| `Args:` | 引数の意味、単位、制約、省略時の動作。`self` / `cls` は省略する |
| `Returns:` | 戻り値の意味、順序、空の場合の扱い。単に `None` を返すだけなら不要 |
| `Yields:` | generator が順次返す値の意味。`Returns:` と用途を区別する |
| `Raises:` | 呼出側が対処する例外と発生条件 |
| `Attributes:` | クラスの利用者が知るべき属性 |
| `Examples:` | 利用方法を明確にする、再現可能な doctest 形式の入出力 |

型の正本はシグネチャと型ヒントとし、同じ型を説明へ機械的に重複記載しない。
公開 API、業務判断、複雑な内部処理では、呼出条件・結果・副作用が実装を読まずに分かるようにする。
ファイル更新や渡された値の変更などの副作用は、要約後の説明で明示する。
単純な非公開委譲関数などは一文でよく、空の節や自明な名前の言い換えを増やさない。
モジュールは役割、クラスは責務と利用条件を説明する。
NumPy 形式の `Parameters` と下線で区切る書式は新規・変更する docstring には使わない。

既存の `encode_category_pair` に適用する docstring の例:

```python
"""カテゴリペアを保存用の JSON 文字列へ変換する。

Args:
    pair: 大項目と中項目の組。

Returns:
    大項目、中項目の順に格納した、区切り文字の後に空白を含まない JSON 文字列。

Examples:
    >>> from account_me.models.label_management.category_pair_codec import encode_category_pair
    >>> from account_me.models.label_management.review import CategoryPair
    >>> encode_category_pair(CategoryPair("食費", "食料品"))
    '["食費","食料品"]'
"""
```

既存の `decode_category_pair` の例。内部で捕捉する JSON 解析例外ではなく、
呼出側へ公開する `CategoryPairCodecError` の条件を記載する。

```python
"""JSON 文字列からカテゴリペアを復元する。

Args:
    value: 空でない二つの文字列を持つ JSON 配列の文字列表現。

Returns:
    入力の順序を保持した大項目と中項目の組。

Raises:
    CategoryPairCodecError: 入力が文字列でない、JSON として不正、
        または配列の要素数・要素の型・空文字の条件を満たさない場合。

Examples:
    >>> from account_me.models.label_management.category_pair_codec import decode_category_pair
    >>> from account_me.models.label_management.review import CategoryPair
    >>> decode_category_pair('["食費","食料品"]') == CategoryPair("食費", "食料品")
    True
"""
```

## doctest の対象と書き方

- 純粋関数、決定的な変換や値オブジェクトなど、外部環境なしで実行できる例を対象にする。
  すべての関数へ例を強制しない。例が理解を助ける関数に、代表的な入力と結果を書く。
- `Examples:` に `>>>`、継続行には `...` を使い、その直後に実際の期待出力を書く。
  前提となる import と値を例内で用意し、別の docstring の実行順序に依存させない。
- 合成データと固定値を使う。外部通信、ブラウザ、認証情報、実際の家計データ、
  現在時刻、乱数、機械固有の絶対パスに依存させない。
- 辞書・集合や浮動小数点の表現が不安定になる例は、並び順や比較対象を明示する。
  `ELLIPSIS` や `SKIP` を一律に付けて例の失敗を隠さない。
- 例外例では `Traceback (most recent call last):`、`...`、実際の例外名・メッセージを書く。
  doctest の traceback 記法の `...` と、比較を緩める ELLIPSIS オプションを混同しない。
- 外部 I/O を伴う関数は Args / Returns / Raises と通常の pytest で契約を示す。
  実行できない疑似コードを doctest 形式にしない。

### 分類データ監査でのdoctest判断

`notebook/category_data_audit/business_rules/metrics.py` のように、固定した合成値だけで
決まり、外部接続や保存先を必要としない集計・変換には `Examples:` のdoctestを採用する。
既存の `_named_counts` と `audit_structure` の例はこの対象であり、実行可能な利用例として
維持する。

BigQueryのdry-run・取得、YAML読込、DataFrameやCSVへの変換、snapshot・CSV・Markdown・SVGの
ファイル保存、Notebook entrypointの環境変数・認証を伴う処理にはdoctestを追加しない。これらは
認証情報、実データ、時刻、OS上のファイルや可視化環境に依存し得るため、Args / Returns / Raisesで
契約を説明し、固定入力・一時保存先を使うpytestで確認する。

## 自動検査の実行

対象pathの正本は `pyproject.toml` の
`[tool.account_me.python_conventions]` である。検査器は設定されたPythonファイルだけを、
ファイルごとに一度だけASTとして解析する。モジュール、class、関数、async関数のすべての
docstringを検査対象にし、private名、dunder名、Protocol、fixture、fake、入れ子の定義も
省略しない。テスト関数だけはGiven / When / Thenを検査し、fixtureは通常のdocstring規約を
適用する。

静的検査が成功した場合だけ、モジュール・class・関数・async関数のいずれかのdocstringに
`>>>` を含むファイルを自動で収集してdoctestを実行する。収集結果はpath文字列順に重複を
除き、対象がない場合はimportもpytest起動もしない。対象がある場合もpytest subprocessは
一回だけ起動する。手動のdoctest allowlistは持たず、リポジトリ全体を無差別にimportしない。

ローカル、Make、pre-commit、CIは同じ検査器と `pyproject.toml` の設定正本を使う。対象pathや
doctest一覧をMakefile、hook、workflowへ複製せず、この規約だけのCI jobも追加しない。

| 実行場所 | コマンドまたは設定 |
| --- | --- |
| 直接実行 | `uv run --locked python bin/check_python_conventions.py` |
| Make | `make python-conventions` |
| pre-commit | `pre-commit run python-conventions --all-files` |
| CI | `.github/workflows/python-conventions.yaml` が `uv run --locked --no-default-groups --group ci-conventions python bin/check_python_conventions.py` を実行 |

検査器の終了codeは、成功時が終了code 0、命名・docstring・BDD・doctestの違反時が終了code 1、
設定不正またはPython構文解析不能時が終了code 2である。doctest失敗も終了code 1として扱う。

RuffのpydocstyleはD101、D102、D103、D105、D106、D107、D205、D209、D301、D211、D212、
D214、D215、D405、D406、D407、D408、D409、D410、D411、D412、D414、D417を選択する。
このうちD101、D102、D103、D105、D106、D107は定義のdocstring欠落を検査する。previewの
pydoclintはDOC201、DOC202、DOC402、DOC403、DOC501でReturns / Yields / Raisesの実装との
整合を検査する。DOC502は選択しない。引数説明の必要性は一律には判定できないため、既存の
D417とレビューで確認する。

自動検査が保証するのは、名前とdocstringの構造、明示例の実行結果である。名前が業務概念を
適切に表すか、Given / When / ThenやGoogle Styleの各節の説明と実装の意味が一致するか、
必要な説明が十分かは保証しない。これらはレビューで確認する。doctestは利用例の検証であり、
異常系・境界値の通常pytestを置き換えない。

## エラーの説明

エラーメッセージには問題の値・条件、処理の文脈、修正方法を必要に応じて含める。
例外を包み直すときは `raise ... from exc` で原因を保持する。
秘密情報や個別取引をメッセージ・ログへ出さない。

```python
if count <= 0:
    raise ValueError(f"count には正の整数を指定してください。受け取った値: {count}")
```

## 参考

- [Google Style の関数 docstring](https://google.github.io/styleguide/pyguide.html#383-functions-and-methods)
- [Python doctest](https://docs.python.org/3/library/doctest.html)
- [pytest での doctest 実行](https://docs.pytest.org/en/stable/how-to/doctest.html)
- [Ruff の docstring convention](https://docs.astral.sh/ruff/settings/#lint_pydocstyle_convention)
