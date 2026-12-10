# 補正電磁石＋ムーバーの BBA：使い方と確認方法

ブランチ：`atf2-ext-orbit-analysis`（beam-based-alignment と system-identification の両方）
対象：`SysID_corrector_and_mover_GUI.py` → `BBA_corrector_and_mover_GUI.py`

## 全体の流れ

```
1. SysID（統合版）   補正電磁石とムーバーを ± に振って軌道を記録する      → DATA_*.pkl のフォルダ
2. BBA（統合版）     そのフォルダを読み、応答行列を作る                   → 「Check response matrix」で確認
3. BBA（統合版）     START：補正電磁石とムーバーを同時に動かして補正する   → ログに A / µm で毎回表示
```

**ムーバーを BBA で使うには、手順1でムーバーも測っておく必要があります。** 応答行列は SysID のデータからしか作れないため、SysID で測っていないムーバーは BBA で選んでも使えません。

2026-11-19 のデータ（`ATF2_Ext_RFT_20261119_161430_KickerQM_Orbit`）は、`actuators.txt` に補正電磁石7台（ZV1X, ZX1X, ZV2X, ZH1X, ZV3X, ZH2X, ZV4X）しかなく、ムーバーの測定ファイル（`DATA_<四極>_x_p0000.pkl` など）がありません。そのため BBA ではムーバーを選ぶと補正が止まり（以前のエラー：`need at least one array to concatenate`）、補正電磁石だけ選んだときしか動きませんでした。

## 1. SysID（`SysID_corrector_and_mover_GUI.py`）

1. インターフェースを選びます（実機 `ATF2_Ext`、シミュレーション `ATF2_Ext_RFT`）。
2. 一覧から補正電磁石とムーバーを選びます。ムーバーは一覧の最後に並びます（`QM16FF` … `QD0FF` の22台）。
   - **組み合わせファイルを使う場合**：「Load actuators」で読み込みます。読み込み後に、選ばれた補正電磁石とムーバー、選ばれなかった名前とその理由が表示されます（ターミナルにも出ます）。
3. Mover initial X/Y [µm]（最初の振り幅、既定 100 µm）と Max mover range [µm]（上限、既定 1000 µm）を確認します。
4. START。終わるとフォルダに次のファイルができます。
   - 補正電磁石：`DATA_ZH9X_p0000.pkl` / `DATA_ZH9X_m0000.pkl`
   - ムーバー：`DATA_QM15FF_x_p0000.pkl`、`..._x_m0000.pkl`、`..._y_p0000.pkl`、`..._y_m0000.pkl`（x と y の両方が必要）
   - 選択：`actuators.txt`（全部）、`correctors.txt`、`quadrupole_movers.txt`

### 組み合わせファイルの書き方

1行に1つでも、空白やカンマで区切って複数でも構いません。`#` 以降はコメントです。

```text
# 上流の補正電磁石と最終収束系のムーバー
ZH9X, ZV10X, ZH10X, ZV11X
QM15FF QM13FF QD0FF
```

ムーバーは `QM15FF`、`qm15ff`、`QM15FF:x`、`QM15FF_y`、`MQM15FF`（四極に付いた BPM の名前）のどれで書いても `QM15FF` として選ばれます。

**選ばれない名前とその理由：**

| 表示 | 意味 |
|---|---|
| `quadrupole without a usable mover in this interface` | 四極ですが、このインターフェースではムーバーが使えません。ATF2 Ext では最終収束系の22台だけ（`QF1X`〜`QF21X` にはムーバーがありません）。シミュレーション（`ATF2_Ext_RFT`）も実機に合わせて同じ22台です。 |
| `not in this window's list` | 一覧にない名前です（綴り違いなど）。 |

### ターミナルの表示（SysID）

（シミュレーション `ATF2_Ext_RFT` での実際の出力。実機 `ATF2_Ext` では補正電磁石の単位が A になります。）

```
SysID correctors + movers: 6 correctors [gauss*m] (ZV10X, ZH9X, ...), 5 quadrupole movers [um] (QM15FF, ...), 1 iteration(s), 16 excitation(s) to measure
Corrector ZH9X '+' excitation: +0 -> +0.01 gauss*m (step +0.01 gauss*m)
  ZH9X: max|orbit change| in x = 0.02916 mm for +/-0.01 gauss*m; next excitation 0.018 gauss*m
Quadrupole mover QM15FF x '+' excitation: x +0.0 -> +100.0 um (step +100.0 um)
  QD0FF x: setpoint read back +100.0 um, encoder moved -99.9 um (encoder counts opposite to the setpoint)
  QM15FF:x: max|orbit change| x = 2.619, y = 0.002919 mm for +/-100.0 um; next excitation 84.0 um
```

補正電磁石はインターフェースの強度単位（実機 ATF2 Ext は A、シミュレーションは gauss*m）、ムーバーは µm で表示します。ムーバーは動かした後に、読み戻した設定値とエンコーダの移動量を表示します。設定値が要求から 15 µm 以上ずれたとき、またはエンコーダの移動量が要求と 15 µm 以上違うときに `WARNING` を出します。エンコーダは移動量の大きさで比べるので、向きが逆のエンコーダ（下記）で誤って警告することはありません。

## 2. BBA：データの読み込みと応答行列の確認（`BBA_corrector_and_mover_GUI.py`）

1. インターフェースを選びます（SysID と同じもの）。
2. **Trajectory data** のボタンで SysID のフォルダを選びます。
   - フォルダに何が測られているかが表示されます（補正電磁石の一覧、x と y の両方があるムーバーの一覧）。ムーバーが1台もなければ、そう書かれます。
   - 一覧の各項目の右側に、データの有無が出ます：
     - `data`：補正電磁石のデータあり
     - `mover · data x,y`：ムーバーの x と y のデータあり（使える）
     - `mover · x only`：片方だけ（使えない）
     - `no data`：データなし（使えない）
   - BBA で BPM を1台も選んでいなければ、SysID のフォルダの `bpms.txt` の BPM（SysID で使った BPM）を自動で選びます。何も選ばないと全 BPM が対象になり、ビームの来ていない BPM まで入るためです。すでに選んでいれば、その選択を使います。
3. **Load**（補正器の一覧の Load）で組み合わせファイルを読み込むか、一覧から選びます。SysID と同じファイル・同じ規則で読めます。何も選ばないと、一覧の全部が対象になります（データのないものは自動で外れます）。
4. **Corrector max strength (H/V)** と **Mover max range [µm] (X/Y)** を確認します。応答行列の各列はこの最大値で割ってから解くので、ここの値で補正電磁石とムーバーの使われ方の比重が決まります。
5. **Check response matrix**（元の「Compute response matrix」ボタン）を押すと確認画面が開きます。
6. （2026-12-09）R を揺れを差し引いた読みから作るときは、先に Mac か実機の PC で `../venv/bin/python ../system-identification/jitter_subtract_sysid.py <SysID のフォルダ>` を走らせます。できた `<SysID のフォルダ>_jitter_subtracted` を Trajectory data に選び、**R from jitter-subtracted readings** をオンにします。記録の `response_readings` に、どちらで作ったかが残ります。「Subtract jitter」は補正中の軌道の読みに掛ける別のオプションです。

7. （2026-12-10、12/11 から）**R: only responses with S/N >= 3**（既定オン）：R の要素ごとに S/N ＝ \|ΔO\| ÷ σ を計算し（ΔO はその台の ± の組の (O₊ − O₋) ÷ 2、σ はその BPM の雑音）、3 未満の要素を使いません（0 にします。最小二乗の補正では、使わない要素は 0 と同じ）。何も残らない BPM は外れます。σ の表は、右の欄が空なら SysID が使った表（`sysid_settings.json` の `noise_table_file`、無ければフォルダの `bpm_noise_*.csv`）。11/20 のように表の無いフォルダでは、`corrector-mover-bba-notes/bpm-noise/bpm-1450-1500.csv` を選ぶか、オプションを外します。ログに列ごとの残った要素の数、補正のセッションのフォルダ（と「Save matrix」の `BBA_combined_check/`）に全要素の S/N の `combined_response_snr.csv`（切った要素に `*`）が出ます。記録には `response_snr_min`・`response_noise_table`。

### モデルの R のフォルダ（2026-12-09）

- `../venv/bin/python make_model_response.py --like <SysID のフォルダ>` で、そのフォルダの `machine_status.pkl`・`actuators.txt`・`bpms.txt` から、RF-Track のモデル（twiss `Ext_ATF2/atf2_full_twiss.tfs`）の R を SysID と同じ形のフォルダに作ります。`<出力>/orbit` を Trajectory data に選べば、測った R と同じように使えます。
- 使う前に `../venv/bin/python compare_response_folders.py <測ったフォルダ> <出力>/orbit` で比べます。
- 12/9 には、11/20 の実機データで補正電磁石の列の符号が測った R と逆でした（21 台中 20 台）。**12/10 に、模型（machine-interfaces）の補正電磁石の極性を実機に合わせ、模型の乱数のずれ（0.1 mm）を消して R を作るように直しました。** 今は向きが合います（11/20 は 55 列中 54 列）。
- **大きさはまだ合いません。** 測った R はモデルの R の、補正電磁石で x 約 0.57 倍・y 約 0.72 倍、ムーバー x で約 0.7 倍（y は 1.0 倍）です。実機の補正に使う前に `compare_response_folders.py <SysID のフォルダ> <出力>/orbit` で比べてください。手順は `corrector-mover-bba-notes/bba-sim-howto.md` の付録 E。

### 確認画面のタブ

| タブ | 見るもの |
|---|---|
| 上部の要約 | 行列の大きさ（行 = BPM 数 × 2、列 = 補正電磁石数 + ムーバー数 × 2）と、rcond で残る特異値の数。ムーバーが1台も入っていなければその旨。 |
| Actuators | 選んだアクチュエータごとに、データの有無・行列に入ったか・入らなかった理由。 |
| Matrix | 各アクチュエータを最大値まで動かしたときの各 BPM の軌道変化（mm）と、列ごとの強さ（青：補正電磁石、橙：ムーバー）。0 の列は補正に使えません。 |
| Singular values | 特異値と rcond の線。線より下の方向は beta = 0 のときに使われません。 |
| Predicted step | ボタンを押すと BPM を1回読んで、最初の1回で各アクチュエータをどれだけ動かすか、軌道の RMS がどう変わる予定かを表示します。**機械は動かしません。** 上限に当たったアクチュエータも表示します。 |

「Save matrix (CSV + NPZ)」で、データフォルダの `BBA_combined_check/combined_response_matrix.csv` に保存します（行 = `BPM:x` / `BPM:y`、列 = アクチュエータ、値 = 単位あたりの軌道変化）。

## 3. BBA：補正の実行

0. **Orbit metric (plot and log)** で、軌道をどの量で見るかを選びます：`Max |BPM|`（使っている BPM のうち、目的からのずれが最大のもの。既定）、`RMS`、`Norm`（BBA_GUI.py と同じ、二乗和の平方根）。グラフ・ログ・確認画面の予測に使います。補正の解き方（最小二乗）は変わりません。
1. 目的の重みを設定します（QM 版 BBA と同じ）：Trajectory hold weight（初期軌道を保つ）、BPM->0 weight（BPM を0に）、Specific BPM->0 weight（特定の BPM を0に）。DFS / WFS は使いません。
2. Gain、rcond（または beta）、Iterations を設定して START。
3. ターミナル（とログ画面）に、毎回次のように出ます（シミュレーションでの実際の出力）。

```
Combined matrix: 76 rows (38 BPMs) x 16 columns (6 corrector, 10 mover): ZH9X, ..., QM15FF:x, ..., QD0FF:y
  QD8FF: no data in the trajectory folder (a mover needs x and y)      ← 使わなかったものと理由
Iteration 2/4: ||B||=173.276
  ZH9X      corrector  +0.03 -> -0.03 gauss*m  (step -0.06 gauss*m)
  QM15FF:x  mover      -870.3 -> -1000.0 um  (step -129.7 um)  setpoint -1000.0, encoder moved -129.7 um
  QM15FF:y  mover      +36.8 -> +206.6 um  (step +169.8 um)  setpoint +206.6, encoder moved +169.8 um
```

   - ムーバーは動かした後に、読み戻した設定値とエンコーダの移動量を表示します。エンコーダの向きは SysID のデータから判定し、向きが逆のもの（`QF1FF`・`QD0FF` の x）は符号を直して比べます。15 µm 以上ずれていれば `WARNING` を出します（補正は続けます）。
   - どのアクチュエータにも応答しない BPM（ビームが無い、または一定値を返す）は、補正と RMS の指標から外し、`BPMs left out` として名前を出します。
   - ムーバーを選んだのに1台も行列に入らなかったときは、`WARNING: movers are selected but none is in the matrix; only correctors will move` と出ます。
4. **Restore initial settings** は、補正電磁石に加えてムーバーも開始時の位置に戻します（以前は補正電磁石だけでした）。開始時から動いたムーバーだけを動かします。履歴（Iteration history）の Restore も同様です。

### しきい値で止める
Correction タブの「Stop when orbit metric <= [mm]」に値を入れます（0 = off）。毎回、補正の前に軌道を測った時点で判定します。選んだ指標（Max |BPM| など、x と y を合わせた目的に対するずれ）がこの値以下なら、その回は動かさずに止めます。止めた理由はログと `combined_bba_settings.json` の `run.reason` に残ります。例：Max |BPM| を選んで 0.1 にすると、最大のずれが 0.1 mm 以下になった時点で終わります。

### セッションフォルダに保存されるもの

| ファイル | 内容 |
|---|---|
| `combined_response_matrix.csv` / `.npz` | 補正に使った応答行列（列ごとの単位つき） |
| `kicks.txt` | 時刻、回、アクチュエータ、補正前、変化量、補正後、単位、読み戻した設定値（タブ区切り） |
| `combined_bba_settings.json` | その回の設定すべて（下）。START を押した時点、機械を動かす前に書き、終わったら結果を書き足す |
| `bba_log.txt` | ログ画面の内容（1行ずつ、出たときに書き足す） |
| `BBA_states/ITER_*_nominal.pkl` | 各回の補正前の状態 |

START を押すたびに新しいセッションフォルダ（`~/CERN-Flight_Simulator-Data/BBA_<インターフェース><時刻>_session_settings`）ができます。

`combined_bba_settings.json` の中身：
- `run`：開始と終了の時刻、何回補正したか、終わり方
  - `finished`：最後まで済んだ
  - `stopped`：STOP が押された、または透過率がしきい値を下回った（理由は `reason`）
  - `error`：エラーで止まった（エラーの文は `reason`）
  - `running` のまま残っている：プログラムが途中で落ちた
- `settings`：画面の設定すべて
  - SysID フォルダ、選んだアクチュエータと BPM、アクチュエータの重み
  - 3つの目的の重みと Specific BPM、rcond、beta、gain、回数、透過率のしきい値
  - コレクタの上限と単位、ムーバーの上限、指標
  - Remove coupling・ジッター除去・triangular のチェック、BPM samples
  - コレクタの書き方（1 mA の丸め、読み戻しの許容と待ち時間）
  - 動かしたコードのコミット番号（手元に変更があれば `+ local changes`）
- `used`：実際に使った列と BPM、外した BPM、使わなかったアクチュエータとその理由、残した特異値の数

### 前と同じ設定で補正する
Response Matrices タブの「Restore desired session's settings」の「...」で、前のセッションフォルダを選びます。次のものが画面に戻り、そのまま START できます。
- SysID フォルダ、選んだアクチュエータと BPM、アクチュエータの重み
- すべての数値、上限、指標、チェック、BPM samples

戻せなかったもの（SysID フォルダが見つからない、この画面に無いアクチュエータや BPM など）は、表示されるメッセージに書かれます。2026-11-20 より前の統合版のセッションも読めます（重みや rcond などに加え、使った列からアクチュエータを選び直します）。元の BBA / QM BBA のセッションを選んだときは、これまでどおりの読み込みになります。

## 確認結果（RF-Track シミュレーション `ATF2_Ext_RFT`）

- 統合 SysID で補正電磁石6台（ZH9X, ZV10X, ZH10X, ZV11X, ZH1FF, ZV1FF）とムーバー5台（QM15FF, QM13FF, QF9AFF, QD4BFF, QD0FF）を測定 → ムーバーの x/y の DATA ファイルができることを確認。
- `QD8FF` のずれ（x +150 µm, y −120 µm）と ZH7X / ZV8X のキックで軌道を乱し、組み合わせファイルを Load、BPM->0 で4回補正：
  - 行列は 76 行 × 16 列（補正電磁石6列、ムーバー10列）。
  - 毎回ムーバーが µm 単位で動き、読み戻しが要求と一致。軌道の指標 269 → 112。
  - Restore initial settings で、動いた5台のムーバーが 0 µm に戻ることを確認。
- 2026-11-19 のデータ（補正電磁石のみ）でムーバーも選んだ場合：補正は止まらず、補正電磁石だけで実行され、ムーバーが使われない理由がログと確認画面に出ることを確認。
- 実機での動作は確認していません。

### 気をつける点

- 補正電磁石の最大値（Corrector max strength）は、起動時の設定値の 1.15 倍が初期値です。設定値がほぼ 0 だと最大値も小さく、補正電磁石はほとんど使われません（確認画面の Matrix タブで補正電磁石の列がほぼ 0 になります）。実際の上限に合わせて入力してください。
- ムーバーの列は、ムーバーより下流の BPM にしか応答がありません。選んだ BPM がすべて上流だと、その列は 0 になり、確認画面に `response is all zero` と出ます。

## 実機データ（2026-11-19 16:54、`ATF2_Ext_20261119_165411_KickerQM_Orbit`）で見つかったこと

このフォルダには、補正電磁石20台とムーバー21台（x と y、2回ずつ）の測定がそろっています。BBA で使えなかったのは、データが無かったからではなく、次の理由です。

1. **`QF1FF` と `QD0FF` の x エンコーダが、設定値と逆向きに数えている。** 設定値 +100 / −100 µm に対し、エンコーダ（`xact`）は −100 / +100 µm でした（他の19台と y はすべて同じ向き、比 1.00 ± 0.01）。応答行列はエンコーダ基準で計算されていた一方、BBA は設定値でムーバーを動かすため、この2列は補正の向きが逆になっていました。→ 応答行列を設定値（`xdes`/`ydes`）あたりで計算するように変更しました（response-matrix、QM 版 BBA にも効きます）。
2. **応答の無い BPM が軌道の指標を占めていた。** `MFB2FF`・`MIPA`・`MIPB` は x・y とも全ファイルで 9.9999 mm 一定、`MSF6FF` も一定、FF の BPM 12台は常に NaN でした。どのアクチュエータでも動かないので、「BPM→0」では毎回 10 mm 近い残差が残り、補正が効いていないように見えていました。→ 補正と指標から自動で外すようにしました。

この実機データを、新しいコードで機械を動かさずに計算した結果（BBA 開始時 18:27 の軌道を使用）：

| | 結果 |
|---|---|
| 応答行列 | 68 行（34 BPM）× 62 列（補正電磁石20列、ムーバー42列） |
| 外した BPM | 16台（上の2.） |
| 目的の RMS（x, y） | 0.44, 0.61 mm |
| 1回目の予測（gain 0.4） | 0.29, 0.38 mm |
| 1回目の予測（gain 1.0） | 0.16, 0.13 mm |

18:27 の BBA セッションは `ITER_0000` の測定のあとに何も残っておらず、ログも無いため、どこで止まったかはファイルからは分かりません。次に実機で実行するときは、ログ（ターミナル）を保存してください。

## BBA の動きとインターフェースとの対応

### 流れ
START を押すと、BBA は次のことを自動で行います。自分で応答行列を計算したり、解を入力したりする必要はありません。

```
Trajectory data のフォルダ（SysID の DATA_*.pkl）
  → 選んだアクチュエータ・BPM で応答行列 R を作る（補正電磁石の列 + ムーバーの x, y 列）
  → 各回：軌道 O を測る → R·Δ ≈ −(O − 目的) を最小二乗で解く → Δ × gain を補正電磁石とムーバーに設定 → 次の回
```

`ComputeResponseMatrix_GUI.py` は行列を見るための別アプリで、BBA の補正には必要ありません。統合版では「Check response matrix」が同じ役目をします。

### 補正電磁石とムーバーへの設定（実機 `InterfaceATF2_Ext` との対応）

| | 補正電磁石 | ムーバー |
|---|---|---|
| 今の値の読み出し | `get_correctors()` の `bdes`（設定値）。`bact` との差が 0.05 を超えると止める | `get_quadrupoles()` の `xdes` / `ydes` / `rolldes` = PV `<四極>:MAG:DES:X/Y/R`（設定値） |
| 新しい値の設定 | `set_correctors(names, values)`。A の場合は書く値を 1 mA 単位に丸める（電源の読み戻しが 1 mA 刻みのため）。インターフェースが `False` を返しても、10 秒以内に読み戻しが目標の 1 mA 以内に入れば続ける。入らなければ、その補正電磁石の目標・設定値・読み戻しを出して止まる | `apply_qmag_xyroll(names, x, y, roll, wait=True)` が同じ `MAG:DES:X/Y/R` に書き、`DOTRIM` で動かし、`MAG:X/Y/R` が 15 µm 以内になるまで最大5回待つ |
| 単位 | インターフェースの強度単位（実機 A） | µm（roll は読み出した値をそのまま書き戻す） |
| 応答行列の単位 | 軌道変化 / 強度変化（`bact` の差） | 軌道変化 / 設定値の変化（`xdes` の差） |
| 設定後の確認 | `set_correctors` の結果 | 読み戻した設定値と、エンコーダの移動量（ずれれば WARNING） |
| 透過率がしきい値を下回ったとき | 1つ前の値に戻す | 1つ前の値に戻す |
| Restore initial settings / 履歴の Restore | `restore_correctors_state` | 開始時から動いたムーバーだけ `apply_qmag_xyroll` で戻す |

SysID も、ムーバーの基準位置を `xdes` / `ydes` / `rolldes` から取り、`apply_qmag_xyroll` で動かします。読み出し・応答行列・設定がすべて同じ設定値（`MAG:DES`）でつながっています。

### なぜ各列を最大値（Corrector max strength / Mover max range）で割るのか
- 補正電磁石は「A」、ムーバーは「µm」と、変数の単位が違います。応答行列の値も、補正電磁石は「mm / A」、ムーバーは「mm / µm」です。
- 補正電磁石とムーバーを合わせると、BPM の数より変数が多くなります（実機データでは 38 行に対して 62 列）。この場合、軌道を同じだけ直せる解が無数にあり、解き方（SVD の最小ノルム解、または beta の正則化）は「変数の二乗和が最も小さい解」を選びます。
- そのまま解くと、二乗和が「A² + µm²」になります。1 A と 1 µm が同じ重さになるので、数値が大きくなりがちなムーバー（100 µm）が強く抑えられ、補正電磁石ばかりが使われる、といった偏りが単位の選び方だけで決まってしまいます。rcond の打ち切りも列の大きさで変わります。
- 各列を最大値で割ると、変数は「最大値に対する割合」（−1〜+1）になり、補正電磁石もムーバーも「どれだけ上限に近づくか」で同じように比べられます。解いた後に最大値を掛けて元の単位に戻します。
- このため、**最大値は「実際に使ってよい範囲」を入れてください。** 小さくするとそのアクチュエータは使われにくくなり（上限も同じ値）、大きくすると使われやすくなります。補正電磁石の最大値の初期値は起動時の設定値の 1.15 倍なので、設定値が小さいと補正電磁石がほとんど使われません。

### エンコーダとは
- ムーバーには2種類の値があります：**設定値**（`MAG:DES:X`、こちらが指令する位置、`xdes`）と、**エンコーダ**（`ENC:X`、ムーバーに付いた位置センサが測った位置、`xact`）。
- 普通は2つが同じ向き・同じ量で動きます（2026-11-19 の実機データでは19台と y 方向で比 1.00 ± 0.01）。
- `QF1FF` と `QD0FF`（最終ダブレット）の x だけは、設定値 +100 µm でエンコーダが −100 µm と、逆向きに数えていました。理由はデータからは分かりません。センサの取り付けの向きか、EPICS 側の符号の設定の違いと思われます。最終ダブレットは他とムーバーの種類・取り付けが違う可能性があり、ATF2 の担当者に確認が必要です。
- **今のロジックはこの符号に影響されません。** 応答行列も、設定も、確認も設定値を基準にしているので、エンコーダは「動いたかどうか」の確認（移動量の大きさ）にしか使っていません。
- エンコーダの符号を揃える（インターフェースで `QF1FF`・`QD0FF` の `xact` の符号を反転する）ことはできますが、次の点に注意が必要です。
  - BBA と SysID の計算には影響しません（設定値基準のため）。
  - `get_qf1ff_qd0ff_state()`（BeamTuning GUI の QF1FF/QD0FF の位置表示）はエンコーダを表示しているので、表示の符号が変わります。
  - 以前に保存したデータ（State の pkl）は生の値のままなので、新旧で符号が混ざります。
  - どちらの向きが物理的に正しいか（ムーバーが設定値どおりの向きに動いているか）は、このデータだけでは決められません。設定値の向きが逆だった場合は、エンコーダではなく設定値の側を直す必要があります。
  - そのため、担当者に確認できるまでは揃えずにおくことを勧めます。

### BPM の選び方
- BBA で BPM を選ばないと、全 BPM（実機で 67台）が対象になります。その中には、ビームが来ていない、または一定値（9.9999 mm）を返す BPM が含まれます。統合版では、どのアクチュエータにも応答しない BPM を自動で外し、さらに BPM が未選択なら SysID の `bpms.txt` の BPM を自動で選びます。
- ムーバーの列は、そのムーバーより下流の BPM にしか応答がありません。2026-11-19 の SysID の BPM（`MQD2X` 〜 `MQD2AFF` の20台）では、`QD2AFF`・`QF1FF`・`QD0FF` より下流に BPM が無く、この3台は補正に使えません（確認画面に `response is all zero` と出ます）。これらを使うには、下流の BPM（`MPREIP` など）を SysID と BBA の両方で選んでください。

### 2026-11-19 の実機データで、SysID の BPM 20台を使ったときの予測（機械は動かさず計算）

| | x | y |
|---|---|---|
| 行列 | 38 行（19 BPM）× 62 列 | |
| Max \|BPM\| 今 | 0.80 mm（MQF6X） | 1.58 mm（MQD4BFF） |
| 1回後（gain 0.4） | 0.48 mm（MQF6X） | 0.95 mm（MQD4BFF） |
| 1回後（gain 1.0） | 0.074 mm（MQD16X） | 0.075 mm（MQF9X） |
| RMS 今 → gain 0.4 | 0.26 → 0.16 mm | 0.68 → 0.41 mm |
