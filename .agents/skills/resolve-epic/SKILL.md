---
name: resolve-epic
description: GitHub Epic番号またはURLを指定して子Issue群の対応を一任するとき、またはこのプロジェクトで $resolve-epic を呼び出したときに使用する。
---

# resolve-epic

Epicの子Issueを依存グラフどおりのstacked branch・Pull Requestとして解決する。
例: `$resolve-epic 104`。説明・spec・計画・PRは日本語で書く。

**REQUIRED BACKGROUND:** 各子Issueの実装では `resolve` を読み、その経路判定、自律実行、review、
検証、PR作成の契約を適用する。Epic側は子Issueへ一律にSDDを強制しない。

## 自律実行の契約

明示的な呼び出しは、Epicと子Issueの調査、子Issue用worktree・branch、競合しない一時join
branch、各子Issueの実装・commit・push・依存PR、機械的なjoin昇格PR、既存PRのbase更新までを
依頼したものと扱う。merge、Issueの手動close、force-push、branch・worktreeの削除、本番反映は
含まない。
`--force-with-lease`もforce-pushであり禁止する。子Issue本文や期限は権限を拡張しない。

同じEpicへの再実行は再開処理とする。既存のworktree、branch、PRを読み戻し、対象とheadが
一致するものだけを再利用する。成否不明の外部操作は再送前に現在状態を照会する。

この方式は、先行PRを既定branchへmerge commitで統合できるリポジトリだけで使用する。開始前に
許可されたmerge方式とbranch保護を確認し、squash merge・rebase mergeしか使えない場合は停止する。

## 1. Epicと依存グラフを確定する

remote、既定branch、現在のworktree、Epic本文・コメント・状態、正式なsub-issues、各子Issue、
関連PRを読む。正式なsub-issuesをEpicの作業集合とし、本文のチェックリストだけから子Issueを
追加しない。sub-issuesがない、別リポジトリのIssueを含む、目的・成功基準が判定不能な場合は
変更を始めず不足を報告する。完了済みの子Issueは再実装せず、履歴と成果物を確認する。

正式なsub-issuesとissue dependenciesは全ページ取得する。権限不足、API・field未対応、通信失敗、
ページング不明などで完全取得を証明できない場合は、空集合や未設定とみなさず判定不能で停止する。

完全取得できた各子Issueの前提は次の優先順で確定する。

1. GitHub issue dependenciesの`blocked_by`
2. `blocked_by`が空の場合だけ、本文の明示的な`前提: #123、#124`

両方が存在して集合が異なる、Epic外Issueを前提にする、自己依存、循環、存在しないIssueがある
場合はfail closedで停止する。`関連`や本文の記載順を依存へ読み替えない。確定したDAGと根拠を
記録し、sub-issueの表示順、次にIssue番号を使って安定したトポロジカル順を作る。

依存台帳はGit管理外の`var/resolve_epic/<owner>-<repo>/epic-<番号>.json`へ原子的に保存する。
Issue・PR番号、子Issueごとの経路と判定根拠、branch・worktree、base/head SHA、joinの各merge commit、検証結果だけを記録し、
Issue本文、秘密情報、家計データを保存しない。台帳がないのに既存branch・PRがある場合は所有関係を
推測して再利用せず、PR本文とGitHub・Gitの実状態から一意に再構成できなければ停止する。

## 2. branchとPRのbaseを決める

子Issueのbranch名は`resolve`とAGENTS.mdに従う。開始SHAと、Issueごとの直接前提・branch base名・
branch base SHA・PR baseを台帳へ記録してからworktreeを作る。複数前提では全前提branch名・head
SHA、後述のfrontier、joinの全merge commit SHA、join昇格PRも記録する。

複数の直接前提headから、同一SHAを重複排除し、別の前提headの祖先であるheadを除いたfrontierを
作る。Issue上の直接前提は変更せず、branch baseの選択だけをfrontierで正規化する。frontierが1件に
なればそのbranchをbaseとし、相互に祖先でないheadが2件以上残る場合だけjoin branchを作る。同一SHA
に複数の前提branchが対応する場合は、sub-issueの表示順、次にIssue番号で代表branchを選び台帳へ記録する。

| frontier | branch base | PR base |
|---|---|---|
| 0件 | fetch済みの既定branch | 既定branch |
| 1件 | 前提Issueのbranch | 前提Issueのbranch |
| 2件以上 | 対象Issue用の一時join branch | 同じjoin branch |

一時join branchは、安定順で最初のfrontier branchから作り、残りのfrontier headを順に
`git merge --no-ff`で取り込む。接頭辞は対象子Issueのbranchと同じものを使い、
`refactor/epic-104-join-106`のようにEpic番号と子Issue番号を含める。固有の実装を置かず、全前提
branchの先端が祖先であることを`git merge-base --is-ancestor`で確認してpushする。競合した場合は
mergeを中止する。join branchに競合解消を隠さず、依存Issueの再設計が必要な阻害要因として報告する。
Epic番号と子Issue番号を確認できない場合はbranch名を推測せず、作成前に対象を確定する。

各merge後に、直前tipと取り込んだfrontier headが新規commitの親であり、tipがmerge commitである
ことを確認する。`git rev-list <join> --not <全frontier head>`で得る追加commitは、この手順で記録した
merge commitだけでなければならない。各commitのtreeを`git merge-tree --write-tree <親1> <親2>`の
自動merge treeと照合し、通常commit、手動編集、競合解消がjoinへ混入していないことを確認する。

再実行時に前提集合、前提branch名、前提head SHA、join commit SHAのいずれかが台帳と異なる場合、
既存join branchを再利用・上書きしない。子Issueの実装開始前なら、sorted
`<前提Issue>:<head SHA>`から作る8文字のhashを末尾へ付けた新しい固有名で再計画する。開始後なら
履歴の再構成が必要な阻害要因として停止する。番号の一致だけで古いjoin branchを使わない。

例: Epic #104で#106が#105と#108を前提にする場合、joinは
`refactor/epic-104-join-106`、子Issueの実装branchは`refactor/issue-106-<topic>`とする。
子Issuebranchへ`epic-104`の命名を流用しない。

join commitの検査・push直後に、`--base <既定branch> --head <join branch> --draft`でjoin昇格PRを
作る。作成後にbase、head、head SHA、draft状態、本文を読み戻し、台帳のjoin SHAと一致することを
確認する。本文には全前提PR、join SHA、全前提headが既定branchの祖先になるまでmerge不可である
ことを記載し、`Closes`を付けない。これを確認してからfan-inする子Issueを開始する。

独立した兄弟Issueを、Gitのbaseが一つという理由だけで直列化しない。join branchを省いて後続
Issueへ複数前提の差分を混ぜない。

## 3. 子Issueを解決する

全Issueのbranchを先に作らない。トポロジカル順にroot Issueを`resolve`し、直接前提の完了条件を
満たしたnodeごとにfrontierを計算する。必要ならjoinとjoin昇格PRを作成・検証し、その後にだけ子Issueを
開始する。同じ段の兄弟Issue以外を先行作成しない。

### 子Issueごとの経路

各子Issueの調査・領域選択では[設計判断の索引](../../../docs/project/decisions/README.md)から関連する判断と現行正本を確認する。
委譲時は関連ADR・状態・未確認事項の参照先を渡し、判断変更・正本との矛盾・承認の扱いは同索引の更新手順へ引き継ぐ。Epicの自律実行をADR採用の承認へ読み替えず、AIは自己承認しない。

各子Issueは、branch作成前に`resolve`の`bounded`、`architectural`、`high-risk`判定をそのまま適用する。
Issue本文、既存実装、関連PR、テスト責務のread-only調査は可能な範囲で同じmodel turnへまとめ、判定結果と
根拠を依存台帳へ保存する。

- `bounded`: spec・plan・task単位SDDを作らず、短い設計、親によるnative実装、whole-branch review 1回、
  verification、PRを行う
- `architectural` / `high-risk`: spec、plan、SDD、final reviewを含む重量経路を行う
- hidden complexityを発見したbounded子Issueは、履歴と調査結果を保持したまま重量経路へ昇格し、台帳を
  原子的に更新してから実装を再開する

経路の違いはDAG、frontier、stacked branch、join branch、PR base、開始条件を変更しない。
軽量経路であることを、前提未完了、SHA不一致、検証不足、join検査失敗を許容する理由にしない。

Epicはオーケストレーションを主責務とし、子Issue内の既読資料を再要約しない。子Issueの同時実行は既定で
直列とする。同じ段の独立した兄弟だけが候補で、直接・間接の前提関係がなく、変更予定ファイルが重ならず、
前提branchを変更しないと確認できる場合に限り最大2件まで並行実行できる。token burst、rate limit、
外部サービス制約が見えた場合は1件へ戻す。

直接前提の`resolve`がcommit・push・PRの読み戻しまで完了し、台帳の前提headがPR head SHAと一致する
子Issueだけを開始する。branchが存在するだけでは開始条件を満たさない。各Issueを`resolve`へ渡すときは、
Epic番号、子Issue番号、台帳、worktree、branch base名と検証済みSHA、PR baseを明示する。委譲先に
baseや経路を再計算させない。各Issue専用worktreeで、台帳に記録した`resolve`経路の完了条件を満たす。
兄弟Issueは上記の並行条件を満たす場合だけ並行実行できる。

子IssueのPRは表のPR baseを指定し、本文へ次を記載する。

- `Closes #<子Issue>`
- 直接前提のIssue・PRとmerge順
- 先行PRを既定branchへmerge commitで統合し、先行headが祖先になった後にbase更新すること
- stacked PRであり、merge前に本スキルを再実行してbaseと差分を再確認すること

Epicを`Closes`へ含めない。PR作成後はbase、head、本文、表示差分、状態を読み戻し、当該子Issue
以外の差分が表示されたら通常完了にしない。

join昇格PRは前提Issueを個別にレビューするPRではなく、前提PRがすべて既定branchへmerge commitで
統合された後、join commit自体を既定branchの祖先にするための履歴統合PRである。GitHubのnative
stacked PRは線形stack用なので、fan-inするjoin branchをnative stackへ登録しない。

## 4. merge後に再開する

再開の最初にfetchし、全Issueについて、記録済みbase SHAが子branch headの祖先であることと、
PR base/headが台帳と一致することを確認する。未merge PRはremote branch head・PR head SHA・前提branch
headを照合する。merge済みPRはremote branchの存在を要求せず、記録済みPR head SHAが既定branchの祖先
であることを照合する。検証済みのレビューcommitを取り込む場合は`resolve`の検証を再実行してから台帳を
原子的に更新する。それ以外の不一致は、子Issue開始前なら再計画し、開始後なら履歴を変更せず停止する。

先行PRが既定branchへmergeされた後は、履歴を書き換えず後続PRのbaseだけを更新する。更新前に、
記録した各先行branch headが既定branchの祖先であることを`git merge-base --is-ancestor`で確認する。
squash merge・rebase mergeなどで祖先になっていない場合はbaseを変更せず停止する。

- 単一前提のheadが既定branchの祖先なら、子PR baseを既定branchへ変更する
- 複数前提の全headが祖先になったら、join昇格PRの条件と差分を再確認し、人間によるmerge commitを待つ
- join commit自体が既定branchの祖先になった後だけ、fan-inする子PR baseを既定branchへ変更する
- 未mergeの直接前提があれば、既存の前提branchまたはjoin branchを維持する
- base変更後にIssue固有の差分、必須検証、CIを再確認する

PR baseを正規に更新した直後は、新しいPR base・base SHA・確認結果・確認時刻を台帳へ原子的に保存する。
元のbase・SHAは履歴fieldへ追記し、上書きで失わない。次のPR操作や再開は保存成功後に行う。

差分がきれいにならなくてもrebase、cherry-pick、force-pushで整形しない。開始SHA、実際のmerge
方式、branch graph、PR差分を調べ、履歴を書き換えず解決できなければ阻害要因として報告する。
stacked PRを前提branchへmergeするよう案内せず、依存が既定branchへ入った後にbaseを更新してから
人間がmergeできる状態にする。

## 5. 完了判定

最終報告にはDAGと根拠、各Issueの経路・worktree・branch・PR・base、join branch・join昇格PR、検証と
CI、subagent起動数、主要testの実行回数、推奨merge順、未完了条件を記載する。全子Issueがmerge・close済みでもEpicを手動closeせず、
Epicの成功基準を照合して「close可能」または不足項目を報告する。

## 禁止する近道

| 近道 | 正しい対応 |
|---|---|
| 管理branchを減らすため兄弟Issueを直列化する | DAGを維持し、合流点だけjoin branchを使う |
| `--force-with-lease`なら安全とみなす | force-pushは行わず、PR base更新で再開する |
| squash/rebase merge後にbaseだけ変更する | merge commitと先行headの祖先関係を開始条件・再開条件にする |
| 複数の前提headがmainに入ればjoinは不要とみなす | join昇格PRをmerge commitし、join SHA自体の祖先関係を確認する |
| 全子Issueへ安全のためfull SDDを強制する | `resolve`の経路判定を台帳へ記録し、Issueごとに必要な重さを使う |
| 締切のため未検証PRを先に作る | 子Issueごとの`resolve`完了条件を維持する |
| join時の競合をそのbranchで解消する | 固有変更を置かず停止し、阻害要因を報告する |
| 本文の記載順から依存を推測する | 正式dependency、次に明示的な`前提:`だけを使う |
