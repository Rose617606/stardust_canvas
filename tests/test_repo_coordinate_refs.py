"""自仓坐标引用的机械闸——注释与 docstring 里的 `文件.py:行号` **不许漂**。

## 为什么需要它

行号是**坐标**，不是时间。本仓的注释与 docstring 里写满了 `某文件.py:1234` 这种指向，
它们全都记着"去看那一行"。而**代码一动，那个数就成了假话**——而且是最难发现的一种假话：
注释读起来照样通顺，没有任何东西会报错。2026-09-27 一天里同一类病咬了三次：

| 次 | 形态 | 量 |
|---|---|---|
| 控制者自己的派发简报 | 写错／行漂 | 6 处 |
| 实现者一个提交 | **同一个提交里自己插行、指向它的引用没跟** | **36 处** |
| 文件长大 | 后来的提交把老坐标静静推走（`app.py` 长了一百多行，`2573`→`2706`） | 至少 2 处 |

`tests/server/test_entry_boot.py` 里那道部署文档闸已经在守**两处**这种针了（`_line_of`
写死了 needle、现场算行号），本文件把同一手法推广到**全仓的注释**。

★ **同时它守第二件东西：量具口径。** 2026-09-28 复核裁过一次坐标之争：同一个文件、
同一份字节，**换个量具就数出另一套行号**（`splitlines()` vs `split(chr(10))`，在该区段
系统性偏高 2,142），而**肉眼看不出来**——两边都能读到"像样"的代码。所以本闸**一律**按
本仓钉死的量具数：

    open(path, encoding="utf-8").read().split(chr(10))

`splitlines()` 还会在 `\\x0c` / `\\u2028` 这些字符处断行，口径与编辑器/`git blame` 不一致
（`tests/server/test_entry_boot.py` 的 `_line_of` 就是为这个坑写的）。**坐标的定义包含量具口径**。

## 闸的口径（判什么红、判什么不红）

把"名字对不上"一律判红，闸会天天误报、很快被人加白名单绕过——**等于没有**。所以按
「**这份引用到底能不能机械地判**」分档。★ **下面那张表的「存量」列是 2026-09-29 02:06 的
现测基线**（写法约定批改完之后；命令：`./.venv/Scripts/python.exe tests/test_repo_coordinate_refs.py`）——
**它一定会随时间变：别拿它当门禁、别整段搬用、也别写"每月一核"的班表**。门禁是下面那两条
下限常量，**闸守不住自己散文里的数**（复核 §8.2 的原话；这就是本文件自己的"不覆盖面"；
⚠️ **本文件自己的散文也在这份计数里**——下面「写法约定」那节多写一条坐标，裸行号那一格就会跟着涨）。
历史值一律**划掉不删**（纪律 #35）：~~`74 处可核 / 398 处裸行号 / 47 处段级`~~（首版）、
~~`37 处可核 / 402 处裸行号 / 477 处总数`~~（订正批）、
~~`39 处可核 / 423 处裸行号 / 500 处总数`~~（本件改造前）、
~~`43 处可核 / 415 处裸行号 / 38 处名字在后 / 7 处段级`~~（写法约定批之前，01:17 基线）：

| 档 | 判据 | 处置 | 存量 |
|---|---|---|---|
| **漂了** | 名字紧邻、单行号；那一行不含名字，**但名字在同一文件里离得不远（≤5 行）** | **判红**，报错里给出真行号 | 0 |
| **段级引用** | 名字在目标文件里，但**离得远**（或整个找不到） | 不判红，但**不许自长**：不在清单里 ⇒ 判红（`test_段级引用不许悄悄长出新成员`） | 7 处 / **6 条**键 |
| **判不了·裸行号** | 引用前面没有名字（只有裸行号形式） | 不判红，计数 | ~~415~~ **430** |
| **判不了·名字在后** | 名字**紧邻在引用后面**（`` （`atomic_write_json`） `` 那种"说明词"写法） | 不判红，**逐条列出**（这是订正批那条口径的代价，见下；本批改完剩 15 处，其中 6 处是"就该是名后"，逐条登记在「写法约定」那节） | ~~38~~ **15** |
| **判不了·范围** | `文件.py:520-526` 且名字落在范围内 | 不判红 | — |
| **判不了·作废** | 引用在删除线 `~~…~~` 里（已划掉的历史） | 不判红 | — |
| **判不了·仓外/歧义** | 目标不在仓里，或文件名在仓内不唯一（16 个 basename 不唯一） | 不判红 | ~~28~~ **29** / 66 |

★★ **"判不了"那几档占绝大多数**——**~~415~~ 430 处裸行号 ＋ ~~38~~ 15 处名字在后 /
~~43~~ 66 处可核引用**（同上，2026-09-29 02:06 基线；本批把 23 处名后改成名字在前、
可核因此 43→66）。这是**现状的形状**，不是闸的缺陷，而且它还说明一件更要紧的事：
**2026-09-27 真出事的那 36 处，
恰恰全是裸行号那一类**（`prune.py` 的坐标示例：非活引用、行号已省略——本文件自身也在扫描
范围内，写成 `文件.py:N` 形状会被闸自己当成活引用；`generation_ledger.py` 注释里的 `:278`）——
**没有名字锚，静态闸核不了**。那批是靠 **`git diff` 位移分析**（提交时看"这次改了哪些行、
哪些引用指向那些行"）查出来的，**不是静态核名字**。真正能守住那一类的机制得另建（见下）。

## ★★ 覆盖面与不覆盖面（纪律 #26——没写清覆盖面的闸，会让人以为有它就够了）

**覆盖面**（有牙的，改坏了会红）：

| 守什么 | 牙在哪儿 | 改坏了会怎么红 |
|---|---|---|
| 可核引用（**名前**紧邻）的坐标漂了（差 ≤5 行） | `test_自仓坐标引用没有漂的` | 真身行号不在引文写的行上 ⇒ 断言列出逐条 |
| 段级引用**冒出新的**（没核过就加） | `test_段级引用不许悄悄长出新成员` | 不在清单里的那几条被列出来 |
| 遍历/收名失效（闸空转） | `test_坐标闸确实扫到了引用` | 扫描总数或可核数跌破下限 |
| 分档函数本身（范围/删除线/近远） | `test_分档判据_单行与范围与删除线` | 合成样例的分档变了 |
| 名字按词边界比（`_persist` ⊄ `_persist_index`） | `test_子串同名不作数` | 合成样例命中变了 |
| 点分名按**整名**比（`fs.stat` 不许满足 `os.stat`） | `test_点分名不许被别的点分名借走尾段` | 合成样例命中变了（尾段被别的点分名借走 ⇒ **假绿**；见下「尾名洞」） |
| 报错里的**引用行号是真行号**（不是注释块起始行） | `test_报的是引用那一行不是块首` | 合成样例里块内两处引用 ⇒ 两处被报成同一个块首行号（见下「报的是引用那一行」） |
| 正则那个后顾（**无活样本**，合成钉） | `test_后顾挡住粘在前一处引用尾巴上的伪坐标` | 去掉后顾 ⇒ 合成样例多出假匹配 |
| **同文件**坐标（`名字:行号` / `名字`（`:行号`），名字＝本文件声明名）漂了（差 ≤5 行） | `test_同文件坐标引用没有漂的` ＋合成钉 `test_同文件坐标_名字与行号两头都咬` | 断言列出逐条（名字真行号一并给出） |

**不覆盖面**（明写，不许假装有）：

1. **名字在引用后面**（`` （`atomic_write_json`） ``、`` 的 `NODE_ID_MIGRATION_REASON` ``）⇒
   **一律不守**（订正批的口径）。实测**~~丢掉 38 处~~ 本批改完剩 15 处**（9 处纯说明词按约定
   不动 ＋ 6 处核过语义"就该是名后"、逐条登记在「写法约定」那节），里面既有纯标签
   （`node_errors`），**也有真被改坏过的**：2026-09-28 那 11 处坐标回写里 **5 处**、
   那一轮复核的 6 处真漂里 **2 处**，当年正是靠"名后"那一路才判红的。要用这一路，得先把名字挪到坐标**前**。
2. **裸行号**（没点名名字的）⇒ 全仓 **~~415~~ 430 处**（2026-09-29 02:06
   基线；涨的那 15 处全是本件自己散文里新写的坐标——见上"闸守不住自己散文里的数"），
   静态核不了。真出事的那批（2026-09-27 的 36 处）全在这里。要守它得靠**提交时位移闸**（另建）。
3. **同文件内引用**（`` `:278` `` 形态，全仓 815 处）⇒ **2026-10-11 清账批 B15 建了一半**
   （见下"同文件内引用"那节）：**只**守"名字是本文件声明的 `def`/`class` 名"的那一类
   （现测收进判据 **3 处**、漂 **0**）；**不收**名字不是本文件声明的（变量名／常量／
   关键字锚）、裸坐标（前面没名字／名字在后）——以及最要紧的一条：**名字是真的、坐标也
   落在名字那一支体内、只是差一两行**（行位移之后最常见的形态）**仍然守不住**，
   实例＝乙复核在 `media_edit.py` 逮出的三处偏 1 行，那要**提交时位移闸**。
4. **带前缀的 docstring**（`r` / `u` / `f`）——本轮笔 A 已覆盖（186 块、跨文件 0 处）。
5. **临时工作区 / `web/` / 打包产物 / 普通字符串字面量**里的坐标 ⇒ 不扫（范围外）。
6. **清单键分不出"同文件里两处引文原句完全相同"的引用**（`_Reference.key` 的 docstring 写了）。

## ★ 写法约定：引用一律写成「名字在前、紧挨坐标」（2026-09-29 定）

**约定**：跨文件的坐标引用，**名字写在坐标前面、紧挨着**；
别写「坐标在前、名字在后」那种形态。

**为什么**——三件一起看：

1. **本闸只守两类**：名字**紧邻在坐标前**的（可核那档）与**范围引用**（`文件.py:520-526`，
   名字落在范围内）。其余各档（裸行号、名字在后、同文件内 `:278`、删除线里）**一律不判红**。
2. **「名字在后」＝闸看不见**。这一路**丢掉的里面有真被改坏过的**：2026-09-28 那 11 处坐标
   回写里 5 处、那一轮复核的 6 处真漂里 2 处，当年正是靠"名后"那一路才判红的。
   ⇒ 要用这一路，**先把名字挪到坐标前面**（本批按此把 23 处改成名字在前：可核 43→66）。
3. **代价（不覆盖面照旧，只是量变了）**：历史名后写法**没改的部分仍然不被守**。本批改完
   现测剩 **15 处**，逐类写清（这一档的判据**永远不判红**，所以下面的数是"代价"、不是"欠债"）：
   - **9 处＝纯说明词／局部名 ⇒ 按约定不动**（`Literal`×2、`_rows_by_path`、`prompt`、
     `to_posix_relative`、`model_id`、`anchor_ledgered`、`node_errors`×2）——它们本来就不该被守；
   - **6 处＝「就该是名后」⇒ 刻意留在原地**，逐条登记在下表。

★ **「名字」的界（2026-09-29 Q7 裁）**：上面说的"名字"指两类——**点分名**（`Vault.index_path`、
`os.stat` 这种带点的）**∨ 目标文件里 `def`／`class` 那一行的名字**（模块级／类级**声明**）。
**类级字段不算**：实例 `node_errors`（`comfyui_client.py` 里的类级字段）——它即便写在坐标前面
也不进"该守的名字"那一类（按约定不动，见上面 9 处那一笔）；`Assets` 那种 `class` 声明名才收。
⚠️ 这条是**本批逐处核语义、决定"改哪一处／登记哪一处"时用的尺子**，**不是** `_adjacent_names`
的机械判据（那个函数只按"像标识符"收名字）——把这条口径做成判据＝动判据，本批没授权
（要动得另开一件，并连带重核 15 处名后清单）。

### 报的是「引用那一行」（2026-09-29 修，Q8 授权）

修前：`describe` 与各条清单打的是**注释块的起始行**（`_iter_comment_pieces` 给的那个）——
于是一条写在 docstring 第 13 行的引用被报成第 1 行、一条真身在 654 行的被报成第 641 行，
**照报错去找会找到别处**。这与尾名洞同族：报出来的坐标自己不准，比不报还坏（它的名字叫
"坐标闸"，报的那个数得先是准的）。
修后：报**引用真行号**（`_reference_line` = 块起始行 ＋ 块内该引用之前的换行数；删除线段
整段不含换行，所以剔前剔后这个换算一致）。
牙：`test_报的是引用那一行不是块首`（合成：同一块里两行各一处引用 ⇒ 报的必须是各自那一行）。
★ 仍然**不覆盖**：报出来的**目标**行号在语义上对不对——`_classify` 只核"名字在不在那一行／
那一段里"，"这一行是不是作者想指的那一行"它答不了（那是人的活，见上面"为什么判红的是近"）。

### 留原地并登记的 6 处（不是漏改，是核过语义后决定不改）

尺度：**坐标指的是"那一段／那个现场"，名字只是"这是谁"的标签** ⇒ 硬挪到前面，闸会拿
"名字紧邻"的尺子去量一个本来**不指定义处**的坐标 ⇒ **量出来是假红**。逐条（引用处 | 名字 |
目标坐标 | 为什么留着名后）：

| 引用处 | 名字 | 目标坐标 | 为什么留着名后 |
|---|---|---|---|
| `src/canvas/durable_write.py:13` | `atomic_write_json` | `persistence.py:122` | 表格列头写的是「调用点」——坐标指调用处，定义在 `:100` |
| `src/canvas/durable_write.py:14` | `quarantine_rejected_snapshot` | `backup.py:363` | 同上（调用点；定义在 `:323`） |
| `src/canvas/durable_write.py` 的模块 docstring 调用点表（`plugin_storage.py` 行） | `_persist` | `plugin_storage.py` 的 `_persist` | 同上（调用点；定义在 `plugin_storage.py` 的 `def _persist`） |
| `src/canvas/vault_store/repo.py` 的 `_assert_row_path_is_usable` | （同左） | `src/canvas/vault.py` 的 `Vault._assert_row_path_is_usable` | 坐标指**拒载那一段的现场**，名字只是标签 |
| `src/canvas/vault_store/migrate.py:18` | `Vault.index_path` | `src/canvas/vault.py` 的 `Vault.index_path` | 坐标指**那段 docstring 本身**；行里的名字是 `VaultStore.index_path` |
| `tests/engines/test_canvas_materializer.py:654` | `detect_file_type` | `src/canvas/vault.py` 的 `Vault._enroll` | 坐标是**另一处现场**（那一句是 `file_type_from_mime(mime, verified_path)`）；定义见 `Vault._enroll` 的实现 |

★ 除**表里 `Vault.index_path` 那一条**之外，其余 5 条是 2026-09-29 的裁定（Q2）。
`Vault.index_path` 那一条是**本批修好尾名洞之后新逮出来的**：修前它落「可核·ok」，靠的正是
933 行那个**别的点分名** `VaultStore.index_path` 把尾巴借给了 `Vault.index_path`；修后最近的
可命中处退到 `src/canvas/vault.py` 的 `Vault.index_path`（相近但不精确 ⇒ 判「漂了」）。**坐标没错，错的是闸
看不见"docstring 区域"这个语义** ⇒ 同待遇留原地。

### 尾名洞（2026-09-29 修，本批授权）

`_contains_name` 从**子串**改成**词边界**（2026-09-28）之后还留着一个洞：**点分名的尾段会被
别的点分名借走**——`fs.stat` 里那个 `stat` 满足了 `os.stat` ⇒ 闸报出"名字在第 N 行"，照它改
出来的坐标那一行**根本没有这个名字**（**假绿** ＋ 指错路）。实测：`thumbnail_service.py` 第
366 行是 `fs.stat` 那句，367 那处 `os.stat` 因此"看着核上了"，而真身在 `:371`。
现判据：**整名优先；尾段仍可回退**（类名限定的写法要能认 `def` 那行不带类前缀的裸名字），
**但尾段前一个字符不许是 `.`**（那就说明它属于另一个点分名）。
牙：`test_点分名不许被别的点分名借走尾段`（合成钉，`fs.stat` 不许满足 `os.stat`）。
★ 仍然**不覆盖**：目标文件里若出现的是**同名不同物**的裸名字（非点分），闸分不出来 ⇒
写坐标时人眼核一眼目标行。

## ★ 为什么判红的是"近"、不是"远"

本仓注释里的名字有两种写法，**距离把它们分开了**：

- **近（1~5 行）**＝作者写的是"这个名字就在这儿"，代码一挪就错 ⇒ **这就是漂移**。
  实测抓到的第一处真错正是这个量级：`src/server/routers/misc_ops.py`（该模块现已迁至 `src/canvas/misc_ops.py`）里一处紧邻引用引
  `_HEIC_PREVIEW_RAW_LIMIT_BYTES`（`src/server/app.py` 的 `_HEIC_PREVIEW_RAW_LIMIT_BYTES`；2026-10-11 修复甲后回写——那批新增
  把这几处整体下移了 11 行），**而它当时写的是 `:1924`**（那是
  `_FILES_CONTENT_JSON_LIMIT_BYTES`）。
  ★ **而这一处恰好是 2026-09-27 那批"位移判据自动改号"改错的一格**（它把 `1912` 改成了
  `1924`）——**闸逮住了自动改号改坏的地方**，这是它上线第一天最有说服力的读数。
- **远（十几到几百行）**＝作者写的是"这属于哪个函数/哪一段"，坐标指的是**函数体里的某一行**，
  名字只是标签 ⇒ 判它红就是逼人删掉有用的信息。

## 已建／未建

- **已建**：本文件。跨文件 `文件.py:行号` 里"**名字在引用前面**且紧邻"的那 **43 处**（2026-09-29
  基线），零容差核；段级引用（7 处 / 6 条键）不许自长，逐条在清单里核过。
- **未建（要单独开一件）**：**提交时位移闸**——"你这次改了哪些文件、移动了哪些行、
  哪些注释引用了那些行"。它需要 `git diff`，**不是 pytest 用例的形态**，但那是唯一能
  守住裸行号那一类（也就是真出事那一类）的机制。
- **已建一半（2026-10-11 清账批 B15）**：**同文件内引用**（`:278` 形态，全仓 815 处）
  ——只收"名字是**本文件声明名**（`def`/`class`）"的那一类，判据**复用跨文件那条**
  `_classify`（同名同容差，不另立尺子）。收窄的理由是一条实测：第一版"名字紧邻"的判据
  在**带名字的 51 处上全军覆没**——那里的"名字"多是变量名／常量（`params`、`outputs`），
  它后面那个 `:47` 根本不是指向它的坐标。收窄后现测**收进判据 3 处、漂 0**；牙＝
  `test_同文件坐标引用没有漂的`，无活样本那一半由合成钉 `test_同文件坐标_名字与行号两头都咬`
  顶着（造一个真样本试红也拔过：往 `tests/` 摆一个漂样本 ⇒ 当场红、删掉即绿）。
  ★ 仍**守不住**的（照实）：名字不是本文件声明的（含关键字锚 `` `try` 在 `:3339` ``）、
  裸坐标、**以及"名字是真的、坐标落在名字那一支体内、只是差一两行"**——后者是行位移
  之后最常见的形态（实例＝乙复核在 `media_edit.py` 逮出的三处偏 1 行），机制的答案是
  **提交时位移闸**（下一条），不是把这把尺子拧得更紧。★ 另：本档只认 **ASCII** 标识符
  （名字那两条正则本就是 ASCII），全中文的名字不收。
- **已补（本轮笔 A）**：带前缀 docstring 现进扫描（186 块、跨文件 0 处；口径自证见 §8.2）。

## 范围

- **扫**：`src/` 与 `tests/` 下一切 `.py` 的**注释与三引号 docstring**（含 `r`/`u`/`f` 前缀）。
- **不扫**：普通字符串字面量（报错文案里也会有 `xxx.py:12`，那不是坐标）、临时工作区、
  `web/`、打包产物。
- **已知盲区**：`G:`／`R:` 这类**指向外部打包产物的坐标**——那是外部包的号，本闸核不了
  （它们的量具口径另有一套，见内部调研记录）。

★ 本文件**自身也在扫描范围内**：举例一律写"某文件 第 N 行"、不写 `文件.py:N` 的形状
（写成坐标形状的例子会被闸自己逮住，2026-09-28 已踩过一次）。

想看全量分档（含不判红的那几档），直接跑本文件：
`./.venv/Scripts/python.exe tests/test_repo_coordinate_refs.py`
"""

from __future__ import annotations

import functools
import io
import pathlib
import re
import sys
import tokenize
from dataclasses import dataclass, field

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SCAN_DIRECTORIES = (_ROOT / "src", _ROOT / "tests")

# `文件.py:123` 或 `文件.py:123-456`。末尾那个后顾 `(?<![\w./-])` 的**口径按 2026-09-28 实测订正**
# （实测探针脚本；判别格
# `test_后顾挡住粘在前一处引用尾巴上的伪坐标`）：
#   - 它**不是**为"整条路径"服务的——路径式写法（`a/b.py` 第 1 行）从路径头就整体匹配上了，
#     有没有后顾**都只出 1 处**（旧注释说"免得把尾巴再匹配一次"，那句对不上实测）；
#   - 它真正挡的是**紧贴在前一处引用后面**的伪坐标：前一处尾巴与后一处头之间只隔一个 `/`
#     时，后一处会读成**带 `/` 前缀的假目标**（那一支按路径后缀解析 ⇒ 凭空长出一处"仓外"）；
#     只隔一个词字符时，前一处引用的尾巴会被拆成第二处。
#   - ★ **这条守卫当前没有活样本**（复核 §8.3 的 M8：删掉它，全仓读数与红条数都不变）
#     ⇒ 按纪律 #57 用上面那条合成用例钉住，不许当成"没人报警就删得"。
_REFERENCE_PATTERN = re.compile(r"(?<![\w./-])([\w./-]+\.py):(\d+)(?:-(\d+))?")

# 反引号段：`名字` / `文件.py:12`
_QUOTED_PATTERN = re.compile(r"`([^`\n]+)`")

# 同文件引用的**甲**形态：一个反引号段就是 `名字:行号(-行号)`（名字与坐标挤在同一段里），
# 实例＝`` `layer_decompose:3376-3379` ``（`media_edit.py` 的 `_image_edit` docstring）。
# ★ 只认**整段**就是这个形状的：段里有别的东西（`items[1:2]`、`140:133.value`）都不算。
_SAME_FILE_JOINED_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*):(\d+)(?:-(\d+))?$")

# 同文件引用的**乙**形态：坐标自己一段反引号（`` `:278` ``），名字在**前面**那段
# （`` `名字`（`:278`） ``）——名字一侧的"紧邻"判据与跨文件共用 `_adjacent_names`。
_SAME_FILE_BARE_PATTERN = re.compile(r"(?<![\w./-]):(\d+)(?:-(\d+))?")

# 本文件里 `def` / `class` 那一行的名字（Q7 裁的「名字」两类之一）。同文件引用**只收**
# 名字能在这条上落地的（见 `_same_file_references` 的 Why）。
_DECLARATION_NAME_TEMPLATE = r"^[ \t]*(?:async[ \t]+)?(?:def|class)[ \t]+{name}\b"

# 引用与名字之间允许出现的连接符（紧邻判定用）。括号两侧都要收——
# 形态是 `名字`（`文件.py:行号`），引用【外面】还裹着一层反引号。
_GLUE_CHARACTERS = frozenset("（(【[）)】] 「『」』的：:，,、=→ \t　")

# 看着像"标识符"的名字：字母/下划线开头，可含点（`Vault.move_row_to_path`）。
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")

# 删除线段（Markdown 的 `~~…~~`）：里面的引用是**已作废的历史**，不是今天的坐标。
_STRIKETHROUGH_PATTERN = re.compile(r"~~[^~\n]*~~")

# 名字太长或太短都不像"读代码时用的名字"。
_MINIMUM_NAME_LENGTH = 2

# 「扫到了东西」的下限，**不是目标值**。它防的是遍历逻辑坏掉后闸空转
# （一处引用都没扫到、却全绿——那样子和"没发现问题"长得一模一样）。
#
# 实测（2026-11-27，**src-only**；tests 侧只供漂移/新成员两查，不进本哨）：
#   可核引用（名前紧邻）**3** ＋ 裸行号 **12** ＋ 名字在后（不收）**1** ＝ 扫描总数 **16**。
# ★ 这三个数**一定会变** ⇒ 只当"当时的样子"读，**别拿去当门禁、别整段搬用**；
#   门禁就是下面那两条下限，理由见上。
# ★ 两条下限都要（缺一条就有一半的坏法看不见）：
#   - **总数**那条防"遍历/正则坏掉"（复核的 M4/M6 突变就是这一路：改名/清连接符后总数塌）；
#   - **可核**那条防"收名那一步坏掉"（收名字的逻辑全废时，总数不变、可核归零）。
# 两个值都取明显低于实测的数（留余量），**不许当目标值去凑**。
# ★ 本哨只守 **src**（doc 闸的真实扫描面）；tests 侧仍走全量 `_survey`，只供漂移/新成员两查。
# ★ 自测走**合成夹具**：`test_坐标闸确实扫到了引用` 在 `tmp_path` 下建一棵夹具树
#   （自带可扫引用与可核 `path:line`），下限对着**夹具**计，不再依赖真仓里还剩多少引用。
#   这样真仓引用逐批清零时，本哨不会被迫跟着降数（本轮校准，e1 裁）。
#   **不是目标值、不许拿去凑**——真仓扫描该扫多少还是多少。
_MINIMUM_SCANNED_REFERENCE_COUNT = 12
_MINIMUM_EXPECTED_REFERENCE_COUNT = 2

# 「一处注释/文档串都没读出来」的文件的**冻结清单**——它们由 `_survey` 收进
# `unparsable_files`，**一处引用都不进闸**。
#
# 今天这 3 个全是 **0 字节的 `__init__.py`**（包里占位用，本来就无注释可扫），
# 全仓 365 个 `.py` 里**真解析失败 0**（2026-09-29 01:11 探针实测，命令见下）。
#
# ★ 为什么要有这份清单：这一档原来是**只打印、没有任何断言盯着**的（账 284 §五.6）——
#   一个文件真解析不了（`tokenize` 抛错）时，它的注释在闸眼里**等于不存在**，
#   而那种坏法长得和"扫过、没发现问题"一模一样。冻成清单 ⇒ 冒出一个新的就判红。
# ★ **判据分不开**「真解析失败」与「这文件压根没有注释块」（两者都让
#   `_iter_comment_pieces` 回空）⇒ 所以新冒出来时**人眼核一眼**：
#   是坏文件 ⇒ 修它；是干净的新文件 ⇒ 写进本清单并写明理由。
# ★ 基线命令（冻结值更新必须重跑这条、连时刻一起记）：
#   `./.venv/Scripts/python.exe tests/test_repo_coordinate_refs.py`（看 `unparsable_files` 那行）
_KNOWN_UNPARSABLE_FILES: frozenset[str] = frozenset(
    {
        "src/canvas/__init__.py",
        "src/engines/__init__.py",
        "src/server/__init__.py",
    }
)

# 已核清单：**段级引用**里那些"名字离引用行号有点距离、但写法本就是这个意思"的。
#
# ★★ 这一档**已经有牙了**（2026-09-28 订正批复核确认；更早那句"还没有牙"是**当时**的状态，
# 现已随 `test_段级引用不许悄悄长出新成员` 落地）：
#   - **守什么**：注释里的名字"指向目标文件里另一处"的那一类引用，别在**改名/搬走**之后
#     还留着旧坐标；也**不许悄悄长出新成员**（新冒出来的要先核再进清单）。
#   - **为什么判不了的仍判不了**："名字离得远"有两种成因，**静态分不开**——
#     ① 写的是"这属于哪个函数/哪一段"（名字是标签，**坐标是对的**。实例：`detect_file_type`
#        那处引文 ★【2026-09-29 划掉订正】~~把"调用点"与"定义"两处都写了~~**实测不成立**：
#        它点的**既不是调用点、也不是定义**——那一行逐字是 `file_type_from_mime(mime,
#        verified_path)`，是**另一处现场**（定义在 `:481-504`）——名字只是标签）；
#     ② 真被改名或搬走了。判 ① 红就是假红，而**假红比漏报更坏**——它教人无视闸。
#     ⇒ 这一档靠**人工核过才进清单**这条纪律兜住（清单里每条都写着核出的原句行）。
#   - **收掉的判据**：不在清单里的段级引用 ⇒ `assert == []`（进 CI 红名单）。
#
# 键是 `引用处相对路径::名字→目标文件名::引文原句`（第三段是 **2026-09-28 订正批**加的，
# 理由见 `_Reference.key` 的 docstring）——**不用引用处的行号做键**：行号会漂，
# 而这份清单恰恰是给"行号会漂"这件事兜底的（纪律 #46）。
# 加进来的每一行都要写清「为什么它不该被修」——核过才能进，**不许拿它盖红**。
#
# ★★ **2026-09-28 订正批：本清单从 20 条砍到 6 条**（覆盖 7 处引用——有一对同键，
# 见 `_Reference.key` 的"不覆盖面"）。砍掉的三类，性质完全不同，别混着读：
#   ① **6 条是真漂**（复核 §3.A：坐标确实错、只因键里没有行号而被盖住）⇒ **已回源改对**，
#      它们的引用现在落 `ok` 档、**不该再进本清单**（`repo.py` 的 `Vault`、
#      `comfyui_engine.py` 的 `_resolve_workflow_dir`、`test_nodes_group.py` 的 `_check_optional`、
#      `test_prune_parity.py` 的 `map_error_to_http`、`test_workflow_library.py` 的
#      `_missing_landing_reason`、`test_vault_store_asset_repo.py` 的 `mark_active`）。
#      ★ 复核 §3.C 已核出：它们原来那栏理由（"目标行都落在那个函数的体内"）**6/20 条不成立**
#      ⇒ 本清单的**每条理由都必须回源核过**，下面每条都标了核出的原句行。
#   ② **7 条是"名字取自邻近的另一个符号"**（复核 §3.B1）⇒ 订正批改了收名口径（名后不收），
#      它们**已自动退出判据**，清单里不再需要（其中 `assetId` 那条**没退**，见下面 ★）。
#   ③ **1 条（本清单里 6 条中的 `assetId`）**是"名字取错、坐标没错"：它的名字
#      `assetId` 是**同一句前面的提法**（落"名前"那一路），按订正批的口径**收不掉**
#      ⇒ 只能留在清单里，并在此**明写它名字不对**。★ 这是"名后不收"这条口径的已知缺口。
#   ④ 剩下的 `asset_info.to_asset_info_from_row` / `AssetHandlers.handle_rename` /
#      `is_active_ownership_record`（复核 §3.D）与 `KeyError`（§3.B2）是**判据的能力边界**：
#      坐标指的是"那个函数体内的一段"或"一处会抛 X 的地方"，名字只是标签。
_KNOWN_SECTION_LEVEL_REFERENCES: frozenset[str] = frozenset(
    {
        # ── D 类：坐标指"被点名方法体内的一段"，判据只看字面行 ⇒ 天然够不着 ──────
        # `to_asset_info_from_row`：`def` 在 asset_info.py 第 115 行，引文点的是体内那 5 行
        # （第 130-134 行的 `"type": (...)` 那一格）⇒ 坐标对、名字是"那段属于谁"。
        # ★ 同一处写法在仓里有**三处**（`repo.py` 模块 docstring、`repo.py` 第 640 行、
        #   `test_vault_store_asset_repo.py` 第 1842 行）——前两处**共用一个键**（见 key 的 docstring）。
        "src/canvas/vault_store/repo.py::asset_info.to_asset_info_from_row→asset_info.py::asset_info.py:130-134",
        "tests/canvas/test_vault_store_asset_repo.py::asset_info.to_asset_info_from_row→asset_info.py::asset_info.py:130-134",
        # `handle_rename`：`def` 在 asset_handlers.py 第 699 行，引文点第 715-721 行（体内那段）。
        "tests/canvas/test_vault_store_asset_repo.py::AssetHandlers.handle_rename→asset_handlers.py::asset_handlers.py:715-721",
        # `is_active_ownership_record`：`def` 在 generation_sweep.py 第 328 行，引文点第 344 行（体内）。
        "tests/engines/test_generation_ledger.py::is_active_ownership_record→generation_sweep.py::generation_sweep.py:344",
        # ── B2 类：名字是"后果"，不是锚点 ────────────────────────────────────
        # `KeyError`：原句"缺键比 None 更容易让调用方 `KeyError`（files_import.py 第 344 行
        # 就是下标取 `type`）"——第 344 行**逐字**是
        # `{"id": existing["id"], …, "type": existing["type"]}`（下标取 `type`，核过），
        # 而 `KeyError` 这个词在那个文件里 0 处 ⇒ 它在原理上永远够不着，不是漂。
        "src/canvas/vault_store/repo.py::KeyError→files_import.py::files_import.py:344",
        # ── ★ 已退役：符号化引用不再进入段级档 ────────────────────────────────
        # 原 `assetId` 那一处引用已按符号化改写为 `cold_load.py` 的
        # `NODE_ID_MIGRATION_REASON`，不再是行号坐标；扫描器只收 `文件.py:数字`
        # 形态，因此它不再进入段级档。原 registry 键随之删除——留一个永远不会被
        # 扫到的死键只会让人误以为这里仍有一处免检引用。
    }
)


@dataclass(frozen=True)
class _Reference:
    """一处引用：在哪儿读到它、它指向哪儿、旁边的名字是什么。

    `source_line` 是**引用自己那一行**（不是它所在注释块的起始行）——由 `_reference_line`
    算出来；报错里打的就是它（Q8 修前打的是块起始行，会把人引到别处）。
    """

    source_rel: str
    source_line: int
    source_kind: str  # "comment" | "docstring"
    target_rel: str
    target_file: str
    first_line: int
    last_line: int | None
    name: str
    citation: str
    note: str = ""

    @property
    def cite(self) -> str:
        span = f"-{self.last_line}" if self.last_line else ""
        return f"{self.target_rel}:{self.first_line}{span}"

    @property
    def key(self) -> str:
        """已核清单的键：`引用处路径::名字→目标文件名::引文原句`。

        第三段是**引用处写下的那一串**（`self.citation`，范围含 `-`）。为什么是它（纪律 #46）：
        它是这一处声明的**原句**——不随引用处的行号漂（在别处插一行不会让清单失效），
        但**一改那个数就换成了新键** ⇒ 同一个"文件＋名字→目标"的引用**不会再有永久免检牌**
        （这正是 2026-09-28 复核 §2.4(a) 演示的那个洞：旧的两段键把行号整个漏在键外）。
        ★ 实测口径（实证校验脚本）：被那张免检牌放过去的是
        **段级档**的同键引用——把 `Vault` 那条写成 `vault.py 第 1010 行`（离最近命中 8 行）
        旧键下 **0 红**、改三段键后 **1 红**。★ 但复核演示写的那个数（第 1000 行）在真
        `vault.py` 上其实落"**漂了**"档（第 999 行也含 `Vault`，差 1 行）——那一档**清单从来
        管不着**（新旧键都红），所以那个数复现不出 0 红，别拿它当验收样本。
        ★ 本段的例子一律写"某文件 第 N 行"、不写 `文件.py:N` 的形状：**本文件也在扫描范围里**，
        写成坐标形状的例子会被闸自己逮住（今天已踩过一次）。
        ★ 不覆盖面（纪律 #26）：**同一个文件里两处写了完全相同的引文原句**时，它们仍是同一个键
        ——那时这个键分辨不出是哪一处（实例：`repo.py` 的模块 docstring 与本文件 640 行
        都引 `asset_info` 第 130-134 行）。要分辨到"哪一句"得把源句文本也塞进键，代价是
        改任何一个字都要重核清单（噪声源）。取"引文原句"这一档是**够用即止**。
        """
        return f"{self.source_rel}::{self.name}→{self.target_file}::{self.citation}"

    @property
    def describe(self) -> str:
        body = f"{self.source_rel}:{self.source_line} → `{self.name}` 引 {self.cite}"
        return f"{body}  ｜ {self.note}" if self.note else body


@dataclass
class _CoordinateSurvey:
    """一趟扫描的全部结果。分桶存，是为了能分别定「判不判红」。"""

    reference_count: int
    inline_text_count: int
    # 同文件那一档（名字＝本文件的声明名；判据见 `_same_file_references`）：
    same_file_count: int = 0
    same_file_drifted: list[_SameFileReference] = field(default_factory=list)
    drifted: list[_Reference] = field(default_factory=list)
    section_level: list[_Reference] = field(default_factory=list)
    bare_lines: list[str] = field(default_factory=list)
    name_after_only: list[str] = field(default_factory=list)
    out_of_repo: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    unparsable_files: list[str] = field(default_factory=list)


def _read_lines(path: pathlib.Path) -> list[str]:
    """按**本仓钉死的量具**切行——见模块 docstring「量具口径」那一节。"""
    return path.read_text(encoding="utf-8", errors="replace").split(chr(10))


def _iter_index(
    directories: tuple[pathlib.Path, ...] = _SCAN_DIRECTORIES,
    root: pathlib.Path = _ROOT,
) -> tuple[dict[str, list[pathlib.Path]], dict[str, pathlib.Path]]:
    """仓内 `.py` 的索引：basename → 路径（判歧义用）；相对路径 → 路径。

    `directories`／`root` 只在自测的合成夹具里传（夹具树不是本仓）；默认值保持
    真仓扫描行为不变。
    """
    by_basename: dict[str, list[pathlib.Path]] = {}
    by_relative: dict[str, pathlib.Path] = {}
    for directory in directories:
        for path in directory.rglob("*.py"):
            by_basename.setdefault(path.name, []).append(path)
            by_relative[path.relative_to(root).as_posix()] = path
    return by_basename, by_relative


def _resolve_target(
    reference_name: str,
    by_basename: dict[str, list[pathlib.Path]],
    by_relative: dict[str, pathlib.Path],
) -> tuple[str, pathlib.Path | None]:
    """把引用里的文件名解析成仓内文件 ⇒ `(状态, 路径)`，状态 ∈ ok/ambiguous/missing。

    Why 歧义要单独一档、不许猜：本仓有 16 个 basename 不唯一（`repo.py` 在两个包下
    都有）。猜错的话，闸会拿着 A 文件的行号去核 B 文件的内容——**假红比漏报更坏**，
    它教人无视闸。
    """
    if "/" in reference_name:
        if reference_name in by_relative:
            return "ok", by_relative[reference_name]
        suffix = "/" + reference_name
        hits = [path for rel, path in by_relative.items() if rel.endswith(suffix)]
        if len(hits) == 1:
            return "ok", hits[0]
        return ("ambiguous", None) if hits else ("missing", None)

    hits = by_basename.get(reference_name, [])
    if len(hits) == 1:
        return "ok", hits[0]
    return ("ambiguous", None) if hits else ("missing", None)


# 字符串前缀（r/u/f）：先剥再判三引号，否则带前缀 docstring 整块漏扫（本轮笔 A 修）。
_STRING_PREFIX_PATTERN = re.compile(r"^[rRuUbBfF]{1,2}(?=[\"'])")


def _iter_comment_pieces(path: pathlib.Path) -> list[tuple[int, str, str]]:
    """这个文件里的注释与 docstring ⇒ `[(起始行, 原句, 种类)]`。

    Why 用 tokenize 而不是整行正则：普通字符串字面量里也会有 `xxx.py:12`
    （报错文案、示例），那不是"注释里的坐标"，混进来会污染判据。

    ★ 带前缀的 docstring（`r` / `u` / `f`）从本轮笔 A 起也收：先剥前缀再判三引号。
    """
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(
            path.read_text(encoding="utf-8", errors="replace")
        ).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        return []
    pieces: list[tuple[int, str, str]] = []
    for token in tokens:
        if token.type == tokenize.COMMENT:
            pieces.append((token.start[0], token.string, "comment"))
        elif token.type == tokenize.STRING:
            body = _STRING_PREFIX_PATTERN.sub("", token.string, count=1)
            if body.startswith('"""') or body.startswith("'''"):
                pieces.append((token.start[0], token.string, "docstring"))
    return pieces


def _reference_line(piece_line: int, text: str, match_start: int) -> int:
    """引用的**真行号** = 注释块起始行 ＋ 块内该引用之前的换行数（1 起）。

    Why 要有它（2026-09-29 修，Q8）：`_iter_comment_pieces` 给的是**块起始行**，早先各处
    报的就是它——于是一条写在 docstring 第 13 行的引用被报成第 1 行，**照报错去找会找到别处**。
    这与「尾名洞」同族：报出来的位置把人引向别的地方，比不报还坏（它的名字叫"坐标闸"，
    报的坐标自己得先是准的）。

    ★ 删除线段（`~~…~~`）先被 `_STRIKETHROUGH_PATTERN` 剔掉再传进来：那个正则**不含换行**
      （`[^~\\n]*`），所以"该引用之前的换行数"在剔前剔后**一样**——位置换算不受它影响。
    """
    return piece_line + text[:match_start].count(chr(10))


def _adjacent_names(text: str, start: int, end: int) -> tuple[str | None, str | None]:
    """引用两旁的**紧邻**名字 ⇒ `(前面的, 后面的)`。

    形状是 `` `名字`（`文件.py:行号`） ``——引用**自己也裹着一层反引号**，所以从引用
    边缘往外走时必须**先跳过那一层**，否则读到的是引用自身。
    （第一版就是这么错的：489 处全被判成"裸行号"，闸空转、全绿。）

    跳完自己那层反引号、再吃掉连接符之后，**必须正好撞上一个反引号段**才算挨着；
    撞到别的字符就停——"同一段里别处出现过名字"不算挨着。

    ★★ **只认「名前」那一个；名后的一律不收**（2026-09-28 订正批，纪律 #26 口径）：
    中文的写作习惯是「名字（坐标）」，而**名后**那个位置最常见的恰恰是
    「坐标（这东西是什么）」式的**说明词**——实测吃进来的全是这一族：
    `` `persistence.py 第 122 行`（`atomic_write_json`） ``（表格列头写着"调用点"）、
    `` `cold_load.py` 的 `NODE_ID_MIGRATION_REASON` ``。它们**不是引文点名的那个东西**，
    却会被当成名字，于是清单的键失去身份意义（复核 §3.B1 的 7 条）。
    名后那一路**仍然走**，但只用来**报告代价**（`name_after_only` 桶），不参与判红/清单。

    ★ 不覆盖面（这就是上面那条口径的代价）：`` `坐标`（`名字`） `` 这种写法**从此不被守**
    ——实测**~~丢掉 38 处~~ 写法约定批改完剩 15 处**（2026-09-28 订正批现测：可核 75 → 37；
    2026-09-29 02:06 现测：可核 66 ／ 名后 15；剩的 15 处本批逐条核过、登记在「写法约定」那节），
    里面既有 `node_errors` 这类纯标签（守它价值低），**也有真被改坏过的**：
    今天 11 处坐标回写里有 **5 处**、那一轮复核的 6 处真漂里有 **2 处**，当年正是靠"名后"那一路
    才判红的（实例：`video_stream_service.py 第 641 行` 的 `os.stat`、
    `vault.py 第 767/797 行` 的 `Literal`）。⇒ 这条口径是**用覆盖换信噪**，
    不是"名后写法不重要；要用它，得先把名字挪到坐标前。
    """

    def walk(edge: int, step: int) -> str | None:
        if not (0 <= edge < len(text)) or text[edge] != "`":
            return None  # 引用没被反引号包着 ⇒ 按本闸口径不算"名字挨着"那一类
        cursor = edge + step
        while 0 <= cursor < len(text) and text[cursor] in _GLUE_CHARACTERS:
            cursor += step
        if not (0 <= cursor < len(text)) or text[cursor] != "`":
            return None
        if step == -1:
            opening = text.rfind("`", 0, cursor)  # 名字那段的【起始】反引号
            if opening == -1:
                return None
            candidate = text[opening + 1 : cursor]
        else:
            closing = text.find("`", cursor + 1)  # 名字那段的【结束】反引号
            if closing == -1:
                return None
            candidate = text[cursor + 1 : closing]
        if not _IDENTIFIER_PATTERN.match(candidate):
            return None
        if len(candidate) < _MINIMUM_NAME_LENGTH or candidate.endswith(".py"):
            return None
        return candidate

    return walk(start - 1, -1), walk(end, 1)


def _contains_name(line: str, name: str) -> bool:
    """这一行含不含这个名字——**按词边界**比，不是子串。

    两级判据（★ 顺序与边界都是踩出来的，别合并成一条正则）：

    ① **整名**先试：`os.stat` 只认 `os.stat` 这一串（含那个点）。
    ② 再试**裸尾段**：类名限定的写法要在目标行里认出来——`Vault.move_row_to_path` 要能认
       `    def move_row_to_path(self) -> RowMoveOutcome:`（该行的函数名**不带类前缀**）。
       但尾段的**前一个字符不许是 `.`**：那说明这个尾段是**另一个点分名的一部分**
       （`fs.stat` 里那个 `stat` 属于 `fs.stat`，不属于 `os.stat`）——判它命中就是
       **绿灯下的假坐标**：闸报"名字在第 N 行"，照它改出来的坐标那一行根本没有这个名字
       （2026-09-29 实测：367 那处被 366 行的 `fs.stat` 满足，闸绿而坐标是假的；牙见
       `test_点分名不许被别的点分名借走尾段`）。

    Why 不能用 `in`：实测踩过——`_persist` 是 `_persist_index` 的子串，
    于是引用 `plugin_storage.py` 的 `_persist` 时，闸会把它匹配到
    `Vault._persist_index` 那一行。**子串匹配把闸的判据整个带偏**。
    """
    if re.search(rf"(?<![A-Za-z0-9_])(?:{re.escape(name)})(?![A-Za-z0-9_])", line) is not None:
        return True
    tail = name.rsplit(".", 1)[-1]
    if not tail or tail == name:
        return False
    return (
        re.search(rf"(?<![A-Za-z0-9_.])(?:{re.escape(tail)})(?![A-Za-z0-9_])", line) is not None
    )


def _name_lines(target_lines: list[str], name: str) -> list[int]:
    """这个名字在目标文件里出现在哪几行（1 起）。

    Why 要全找、而不是只答"在不在"：报错信息得能**直接照着改**，所以要知道真行号是
    多少。多个命中时取离引用最近的那个——写作时引的通常就是最近那处。
    """
    return [
        number
        for number, line in enumerate(target_lines, start=1)
        if _contains_name(line, name)
    ]


# 「判红」的距离窗口：名字在目标文件里、但离引用行号差多少行，仍算**漂了**。
#
# ★ 为什么判红的是"近"，不是"远"：本仓注释里的名字有两种写法，**距离把它们分开了**——
#   - **近**（1~5 行）= 作者写的是"这个名字就在这儿"，代码一挪就错 ⇒ **这就是漂移**。
#     账 277 那处真错正是这个量级：`prune.py` 的窗口 `520-526` 应为 `525-531`（差 2）。
#   - **远**（十几到几百行）= 作者写的是"这属于哪个函数/哪一段"，坐标指的是**函数体里的
#     某一行**，名字只是标签。实测最远的一处差 415 行（`detect_file_type` 引
#     `src/canvas/vault.py` 的 `Vault._enroll` ★【2026-09-29 划掉订正】~~是**调用点**~~**实测不成立**：1556 行逐字是
#     `file_type_from_mime(mime, verified_path)` 那一句（`detect_file_type` 在 `vault.py` 里
#     只出现在 481（`def`）/525（函数体内的调用）/1971（`__all__`）三处）——`:481-504` 是定义，
#     原句自己把两处都写了。正确定性是"坐标指**另一处现场**、名字只是标签"，
#     已按这条登记进上面的「写法约定」那节）。
#     ⇒ 判它红就是逼人删掉有用的信息，**假红比漏报更坏**（它教人无视闸）。
#
# 判据必须**小于**要抓的漂移量级：实测比这更大的漂移（文件长大百来行）会退出窗口、
# 落进"段级引用"档——那一档有清单兜底（人工核过才进），不是黑洞。
_MAXIMUM_DRIFT_DISTANCE = 5


def _classify(
    target_lines: list[str],
    *,
    first_line: int,
    last_line: int | None,
    name: str | None,
    ignore_lines: frozenset[int] = frozenset(),
) -> tuple[str, str]:
    """一处引用 → `(档名, 说明)`。分档规则见模块 docstring 那张表。

    `ignore_lines`：算"名字的真身在哪几行"时要**跳过**的行（1 起）。跨文件那条路不传
    （源与目标不是一个文件，引文自己那行不在目标里）。**同文件**那条必须传引用自己那一行
    ——同文件引用的名字**就写在引文里**（`` `helper:2` `` 那一行必然含 `helper`），
    不排掉它，`_name_lines` 会拿引文自身当"真身"、把差 ≤5 行的引用全判成漂
    （**自己给自己作证**的假红）。
    """
    if last_line is not None:
        # 范围引用 + 名字落在范围内 ⇒ **核得上**，直接过。
        # （别把它塞进"待核"档：那档是留给"核不上"的，混进去会让人去核一堆没问题的东西。）
        if any(
            _contains_name(target_lines[n - 1], name or "")
            for n in range(first_line, min(last_line, len(target_lines)) + 1)
            if n >= 1
        ):
            return "ok", ""
    elif 1 <= first_line <= len(target_lines):
        if name and _contains_name(target_lines[first_line - 1], name):
            return "ok", ""

    hits = [
        number
        for number in _name_lines(target_lines, name or "")
        if number not in ignore_lines
    ]
    if not hits:
        # 名字整个不在目标文件里：可能是"改名了"（坐标坏了），也可能是"名字写的是后果/
        # 别的函数"（坐标好的，如 `KeyError` 引一处**会抛 KeyError 的下标**）。
        # 这两种静态分不开 ⇒ 不判红，交给清单人工核（判红会误伤后一种）。
        return "section_level", f"`{name}` 在 {len(target_lines)} 行的目标文件里找不到"
    nearest = min(hits, key=lambda number: abs(number - first_line))
    distance = abs(nearest - first_line)
    if distance <= _MAXIMUM_DRIFT_DISTANCE:
        return "drifted", f"名字在 {nearest} 行（差 {distance} 行）"
    return "section_level", f"名字在 {nearest} 行（差 {distance} 行）"


# ── 同文件内坐标（2026-10-11 清账批 B15 建，见模块 docstring「同文件内引用」）──────


@dataclass(frozen=True)
class _SameFileReference:
    """一处在**同一个文件里**读到的坐标引用：`` `名字:行号` `` / `` `名字`（`:行号`） ``。

    为什么单独一个类型、不复用 `_Reference`：这个没有 `target_rel`（坐标本来就长在
    自己身上），而有 `name_line`（名字在本文件的哪一行＝真身）——报错要能直接照着改。
    """

    source_rel: str
    source_line: int
    name: str
    first_line: int
    last_line: int | None
    citation: str
    name_line: int
    note: str

    @property
    def key(self) -> str:
        """（将来若要清单，键照跨文件那条的规矩来：坐标原句当第三段，不拿行号做键。）"""
        return f"{self.source_rel}::{self.name}::self::{self.citation}"

    @property
    def describe(self) -> str:
        return (
            f"{self.source_rel}:{self.source_line} → `{self.name}` 引 `{self.citation}`"
            f"（名字在本文件 {self.name_line} 行）  ｜ {self.note}"
        )


def _declared_lines(lines: list[str], name: str) -> list[int]:
    """这个名字在本文件里**声明**在哪几行（`def` / `class` 那一行，1 起，可不止一处）。

    点分名取尾段（`Vault.move_row_to_path` → 找 `def move_row_to_path`）：与
    `_contains_name` 的尾段回退同一条理由——类里的方法声明那行不带类名前缀。
    """
    head = name.rsplit(".", 1)[-1]
    pattern = re.compile(_DECLARATION_NAME_TEMPLATE.format(name=re.escape(head)))
    return [number for number, line in enumerate(lines, start=1) if pattern.match(line)]


def _same_file_references(
    source_rel: str, lines: list[str], pieces: list[tuple[int, str, str]]
) -> tuple[int, list[_SameFileReference]]:
    """这个文件里的同文件坐标引用 ⇒ `(收进判据的处数, 漂了的)`。

    ## 收谁（这是本闸**唯一**一处新口径，2026-10-11 定）

    **名字必须是本文件里的一个 `def` / `class` 声明的名字**（点分名取尾段）。理由是一条
    实测：第一版"名字紧邻"判据在**全仓 51 处带名字的同文件引用上全军覆没**——那里的
    "名字"多是变量名／常量（`params`、`outputs`、`position`），它后面那个 `:47` 根本
    不是指向它的坐标（判据要另设计）。收窄到"本文件的声明名"之后，剩下的每一处都是
    **"这个名字与这个行号在说同一件事"**的写法，判据才有意义。

    ## 怎么判

    **复用跨文件那条 `_classify`**——同名同容差（`_MAXIMUM_DRIFT_DISTANCE`），不另立
    一把尺子（两把尺子分头判同一件事，迟早分岔）。只把 `drifted` 那一档收进红名单；
    `section_level`（名字离得远／整个找不到）与跨文件同待遇：不判红。

    ## 不覆盖面（照实，别以为它把同文件那一类全包了）

    1. **名字不是本文件声明的**：变量名／常量名／关键字锚（`` `try` 在 `:3339` `` 这种）
       ——一律不收（上面那条实测就是它）；
    2. **裸坐标**（`` （`:278`） `` 前面没有名字、或名字在后）⇒ 不收，与跨文件同一条口径；
    3. ★ **名字是真的、坐标也确实落在名字那一支体内，只是差一两行**（行位移之后最常见
       的形态：函数被撑长了，引文里的 `:NNN` 没跟着走）⇒ **本判据收不着**：名字不在
       引文那一行、也不在 ±5 行之内（真身是函数头，隔着一整个函数体）。
       实例＝2026-10-11 乙复核在 `media_edit.py` 逮出的那三处（偏 1 行）。要守这一类
       得靠**提交时位移闸**（`git diff` 数改了哪些行），那是模块 docstring「未建」那条，
       不是本文件能做的形态。
    """
    declarations: dict[str, list[int]] = {}
    collected = 0
    drifted: list[_SameFileReference] = []

    def _consider(name: str, first_line: int, last_line: int | None, citation: str, line: int) -> None:
        nonlocal collected
        if len(name) < _MINIMUM_NAME_LENGTH or name.endswith(".py"):
            return
        if first_line < 1:  # `:0` 不是坐标（本仓的行号是 1 起）
            return
        if name not in declarations:
            declarations[name] = _declared_lines(lines, name)
        if not declarations[name]:
            return  # 不是本文件的声明名 ⇒ 不收（见 docstring 不覆盖面 1）
        if not 1 <= first_line <= len(lines):
            return  # 行号越界（文件被删短了）：跨文件那档有"仓外"兜底，这里不猜
        collected += 1
        bucket, note = _classify(
            lines,
            first_line=first_line,
            last_line=last_line,
            name=name,
            # ★ 排掉引文自己那一行：同文件引用的名字就写在引文里，不排掉＝自己给自己作证
            # （`_classify` 的 `ignore_lines` 参数上头写了这条）。
            ignore_lines=frozenset({line}),
        )
        if bucket != "drifted":
            return
        hits = _name_lines(lines, name)
        nearest = min(hits, key=lambda number: abs(number - first_line))
        drifted.append(
            _SameFileReference(
                source_rel=source_rel,
                source_line=line,
                name=name,
                first_line=first_line,
                last_line=last_line,
                citation=citation,
                name_line=nearest,
                note=note,
            )
        )

    for piece_line, raw_text, _kind in pieces:
        text = _STRIKETHROUGH_PATTERN.sub("", raw_text)
        # 甲：`名字:行号` 整段就是坐标（名字与数字挤在一对反引号里）
        for segment in _QUOTED_PATTERN.finditer(text):
            match = _SAME_FILE_JOINED_PATTERN.match(segment.group(1))
            if match is None:
                continue
            _consider(
                match.group(1),
                int(match.group(2)),
                int(match.group(3)) if match.group(3) else None,
                segment.group(1),
                _reference_line(piece_line, text, segment.start()),
            )
        # 乙：坐标自己一段反引号，名字在**前**一段（紧邻判据与跨文件同一条）
        for match in _SAME_FILE_BARE_PATTERN.finditer(text):
            before, _after = _adjacent_names(text, match.start(), match.end())
            if before is None:
                continue
            _consider(
                before,
                int(match.group(1)),
                int(match.group(2)) if match.group(2) else None,
                match.group(0),
                _reference_line(piece_line, text, match.start()),
            )

    return collected, drifted


@functools.lru_cache(maxsize=1)
def _survey(
    directories: tuple[pathlib.Path, ...] = _SCAN_DIRECTORIES,
    *,
    root: pathlib.Path = _ROOT,
) -> _CoordinateSurvey:
    """扫一遍指定目录（默认全仓）。缓存一次：本进程里源码不会变，重复遍历只是白花时间。

    `root` 只在自测的合成夹具里传（夹具树不是本仓）；默认值保持真仓扫描行为不变。
    """
    by_basename, by_relative = _iter_index(directories, root)
    survey = _CoordinateSurvey(reference_count=0, inline_text_count=0)

    for directory in directories:
        for path in sorted(directory.rglob("*.py")):
            source_rel = path.relative_to(root).as_posix()
            pieces = _iter_comment_pieces(path)
            if not pieces:
                survey.unparsable_files.append(source_rel)
                continue
            # 同文件那一档（`名字:行号` / `名字`（`:行号`））：名字必须是**本文件**的声明名。
            collected, same_file_drifted = _same_file_references(
                source_rel, _read_lines(path), pieces
            )
            survey.same_file_count += collected
            survey.same_file_drifted.extend(same_file_drifted)
            for piece_line, raw_text, kind in pieces:
                # 先去掉删除线段：那里面是**已作废**的历史坐标，不该拿来判红。
                text = _STRIKETHROUGH_PATTERN.sub("", raw_text)
                for match in _REFERENCE_PATTERN.finditer(text):
                    # ★ 报的是**引用自己那一行**，不是它所在注释块的起始行（Q8 修，见 `_reference_line`）。
                    reference_line = _reference_line(piece_line, text, match.start())
                    target_name, first_raw = match.group(1), match.group(2)
                    last_raw = match.group(3)
                    status, target = _resolve_target(target_name, by_basename, by_relative)
                    if status == "ambiguous":
                        survey.ambiguous.append(f"{source_rel}:{reference_line} → {match.group(0)}")
                        continue
                    if status == "missing":
                        survey.out_of_repo.append(
                            f"{source_rel}:{reference_line} → {match.group(0)}"
                        )
                        continue

                    before, after = _adjacent_names(text, match.start(), match.end())
                    if before is None:
                        # 名字在后面（或干脆没有名字）⇒ 本闸**判不了**（不进判红名单）。
                        # ★ 两个桶**分开**存：`bare_lines` 只装"压根没名字"的（＝`inline_text_count`），
                        #   名字在后的进 `name_after_only`。（两者混着装过一版，`bare_lines`
                        #   会变成 402＋38 条，名字与内容对不上——**读数不变，但会误后人**。）
                        if after is None:
                            survey.bare_lines.append(
                                f"{source_rel}:{reference_line} → {match.group(0)}"
                            )
                            survey.inline_text_count += 1
                        else:
                            survey.name_after_only.append(
                                f"{source_rel}:{reference_line} → {match.group(0)}"
                                f"（名字在后面：`{after}`）"
                            )
                        continue

                    survey.reference_count += 1
                    target_lines = _read_lines(target)
                    bucket, note = _classify(
                        target_lines,
                        first_line=int(first_raw),
                        last_line=int(last_raw) if last_raw else None,
                        name=before,
                    )
                    if bucket != "ok":
                        getattr(survey, bucket).append(
                            _Reference(
                                source_rel=source_rel,
                                source_line=reference_line,
                                source_kind=kind,
                                target_rel=target.relative_to(root).as_posix(),
                                target_file=target.name,
                                first_line=int(first_raw),
                                last_line=int(last_raw) if last_raw else None,
                                name=before,
                                citation=match.group(0),
                                note=note,
                            )
                        )

    return survey


def test_自仓坐标引用没有漂的():
    """主闸：注释与 docstring 里"名字紧邻 + 单行号"的引用，**行号必须落在名字上**。

    判据零容差（`_classify` 只认"那一行含名字"），因为要抓的正是**差一两行**的漂移。
    段级引用（名字在目标文件别处、差得很远但写法本就是这个意思）另走一档，见清单。
    """
    survey = _survey()
    offenders = [reference.describe for reference in survey.drifted]
    assert offenders == [], (
        "这些注释里的坐标漂了——引文点名的名字**不在**它写的那个行号上。"
        "以代码为准、回写注释（下面每条都给了真行号）：\n  "
        + "\n  ".join(offenders)
    )


def test_同文件坐标引用没有漂的():
    """同文件形态（`` `名字:行号` `` 与 `` `名字`（`:行号`） ``）里**名字＝本文件声明名**的
    那些，行号必须落在名字上——判据**复用跨文件那条 `_classify`**（同名同容差
    `_MAXIMUM_DRIFT_DISTANCE`，不另立尺子），只有 `漂了` 那一档进红名单。

    Why 只收"本文件声明名"这一类（2026-10-11 清账批 B15 建，出处＝账 498 遗留候选
    "坐标闸盲区（同文件坐标不抓，乙复核逮出）"）：第一版"名字紧邻"判据在**全仓 51 处
    带名字的同文件引用上全军覆没**——那里的"名字"是变量名／常量（`params`、`outputs`），
    它后面那个 `:47` 不是指向它的坐标。收窄到声明名之后，每一处都是"名字与行号在说
    同一件事"的写法。

    ★ 不覆盖面（**别以为它把同文件那一类全包了**，判据的完整边界写在
    `_same_file_references` 的 docstring 里）：① 名字不是本文件声明的（变量名／常量／
    关键字锚 `` `try` 在 `:3339` ``）；② 裸坐标（前面没名字／名字在后）；③ ★ **名字是真的、
    坐标落在名字那一支体内、只是差一两行**——那要**提交时位移闸**（`git diff`），本文件
    做不了（实例＝2026-10-11 乙复核在 `media_edit.py` 逮出的三处偏 1 行）。
    """
    survey = _survey()
    offenders = [reference.describe for reference in survey.same_file_drifted]
    assert offenders == [], (
        "这些**同文件**坐标漂了——引文点名的名字不在它写的那个行号上（差 ≤5 行）。"
        "以代码为准、回写注释（下面每条都给了名字的真行号）：\n  " + "\n  ".join(offenders)
    )


def test_同文件坐标_名字与行号两头都咬(tmp_path: pathlib.Path):
    """判别格（合成样本）：同文件那一档的**收谁 / 判谁**两半都钉住。

    Why 合成：本仓当前这一档**零活样本**（收进判据的只有个位数、且全绿），没有报警的
    死判据等于没有——按纪律 #57 用合成样本钉住它，后人删/改坏判据时**必须有测试红**。
    还要钉住**不收**的那几类（它们正是第一版判据全军覆没的原因）：
      - `step` 是本文件的**参数名**、不是声明名 ⇒ 不收（收错这一类＝假红一片）；
      - `` `helper:2` `` 落在名字 ±5 行之外 ⇒ 不判红（"近才是漂"，跨文件同一条）；
      - 名字就在引的那一行上（调用点那行）⇒ 放过。

    改坏了它会怎么红：`_declared_lines` 的门坏了 ⇒ 参数名／越界那几条被收进来
    （`collected` 变大、或 `step` 那条被判红）；判据换成"名字在文件里就算漂"⇒ 远的那条
    被判红；名字在前那条紧邻判据坏了 ⇒ 乙形态两条都不进（`collected` 变小）。
    """
    sample = tmp_path / "sample.py"
    sample.write_text(
        '"""合成样本：同文件坐标。"""\n'
        "\n"
        "\n"
        "def helper(step: int) -> int:\n"
        '    """做点事。"""\n'
        "    return step + 1\n"
        "\n"
        "\n"
        "def caller(step: int) -> int:\n"
        '    """近漂·甲形态：`helper:2`（真身在第 4 行，差 2——判红）。"""\n'
        '    """近漂·乙形态：`helper`（`:2`）（同上——判红）。"""\n'
        '    """参数名不是本文件声明：`step:2`（不收）。"""\n'
        '    """越界：`helper:900`（不收）。"""\n'
        '    """名字就在引的那一行（调用点）：`helper`（`:16`）——不判。"""\n'
        '    """远：`helper:24`（名字在 4/14/16 行，最近的差 8——不判红）。"""\n'
        "    return helper(step)\n"
        "\n"
        "# 尾巴（下面几行没有名字）\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "# 远坐标指到这一行\n",
        encoding="utf-8",
    )
    lines = sample.read_text(encoding="utf-8").split(chr(10))
    collected, drifted = _same_file_references(
        "sample.py", lines, _iter_comment_pieces(sample)
    )

    # 漂的两条：甲形态 `helper:2` 与乙形态 `helper`（`:2`）——真身都在第 4 行的 `def`。
    assert [reference.citation for reference in drifted] == ["helper:2", ":2"], drifted
    reference = drifted[0]
    assert (reference.name, reference.first_line, reference.name_line) == ("helper", 2, 4)
    assert reference.source_line == 10, reference.describe
    # 收进判据的共 4 条（漂 2 ＋ 远 1 ＋ 调用点 1）；不收的 2 条＝`step:2`（不是本文件
    # 的声明名）与 `helper:900`（行号越界）。
    assert collected == 4, collected


def test_段级引用不许悄悄长出新成员():
    """「名字离得远」的那一档**不是黑洞**：冒出一条没核过的，就得有人看一眼。

    这一档不判红（为什么见 `_KNOWN_SECTION_LEVEL_REFERENCES` 上头那段），但**不许自长**——
    新冒出来的一条意味着有人写出了一处"名字离引用很远"的引用，值得 30 秒人眼核：
    是"坐标指某一段、名字是标签"（核过进清单），还是**真被改名/搬走了**（那就得改）。

    ★ 2026-09-28 首次上线时逐处核过 **20 处**，其中**逮住 5 处真漂**——所以这一档不是
    走过场：`EnrollOutcome.kind`/`RowMoveOutcome.kind` 的 `Literal` 坐标各偏 **48 行**、
    `canvas_tags` 三处坐标分别偏 12/35/41 行，**全是靠人眼核这一档核出来的**。
    ★ 同日订正批又从这一档里逮出 **6 处真漂**（复核 §3.A：坐标确实错、**只因键里没有行号
    而被盖住**）——已回源改对、那 6 条已从清单里删掉。**键现在是三段
    （`引用处路径::名字→目标文件名::引文原句`）**，正是为了不再有这种"永久免检牌"。
    """
    survey = _survey()
    unexpected = sorted(
        reference.describe
        for reference in survey.section_level
        if reference.key not in _KNOWN_SECTION_LEVEL_REFERENCES
    )
    assert unexpected == [], (
        "这些引用的名字离它写的行号很远（或整个找不到）——先核它是哪种："
        "① 坐标指的是'那一段'、名字只是标签（核过写进 "
        "`_KNOWN_SECTION_LEVEL_REFERENCES`，用 `引用处路径::名字→目标文件名::引文原句` 做键）"
        "② 真漂了（那就以代码为准回写注释）。**不许直接塞清单盖过去**：\n  "
        + "\n  ".join(unexpected)
    )


def _assert_scanned_floor(scanned: int) -> None:
    assert scanned >= _MINIMUM_SCANNED_REFERENCE_COUNT, (
        f"整趟只扫到 {scanned} 处引用（下限 {_MINIMUM_SCANNED_REFERENCE_COUNT}）"
        "——遍历或正则坏了吗？"
    )


def _assert_expected_floor(expected_count: int) -> None:
    assert expected_count >= _MINIMUM_EXPECTED_REFERENCE_COUNT, (
        f"只扫到 {expected_count} 处可核引用（下限 {_MINIMUM_EXPECTED_REFERENCE_COUNT}）"
        "——收名字那一步（`_adjacent_names`）坏了吗？"
    )


def _write_coordinate_fixture(root: pathlib.Path, *, drift: bool = False) -> None:
    """在 `root` 下写一棵最小扫描树：目标模块 ＋ 引用模块。

    引用模块里放 2 处**可核**引用＋ 12 处裸行号（共 14 处）；**一处可核引用在带 `r`
    前缀的 docstring 里**（剥离坏掉 ⇒ 可核 2→1，下限红）；`drift=True` 时改普通那一处。
    """
    target = root / "pkg" / "target.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        '"""夹具目标模块。"""\n'
        "\n"
        "def fixture_symbol() -> int:\n"
        "    return 1\n",
        encoding="utf-8",
    )
    bad_line = 4 if drift else 3
    bare_refs = "\n".join("另见（`target.py:3`）。" for _ in range(12))
    refs = root / "pkg" / "refs.py"
    refs.write_text(
        '"""夹具引用模块。\n'
        "\n"
        f"可核引用一处（普通 docstring）：`fixture_symbol`（`target.py:{bad_line}`）。\n"
        f"{bare_refs}\n"
        '"""\n'
        "\n"
        "def fixture_helper() -> None:\n"
        '    r"""可核引用另一处（带前缀 docstring）：`fixture_symbol`（`target.py:3`）。"""\n',
        encoding="utf-8",
    )


def test_坐标闸确实扫到了引用(tmp_path: pathlib.Path):
    """防「闸空转」：自测扫**合成夹具**，不依赖真仓里还剩多少引用。

    两条下限各守一半（见常量上头的注释）：**总数**守遍历/正则，**可核**守收名那一步。
    夹具自带 14 处可扫引用（2 处可核 ＋ 12 处裸行号），下限对着夹具计。

    另做一次**变异自检**：把夹具里第一处可核引用改到下一行（名字不在那儿）⇒ 漂移
    判据必须报红；否则说明判据没牙、上面那两条下限再绿也不证明闸能咬人。
    """
    fixture_root = tmp_path / "fixture-repo"
    _write_coordinate_fixture(fixture_root)

    survey = _survey((fixture_root,), root=fixture_root)
    scanned = survey.reference_count + survey.inline_text_count + len(survey.name_after_only)
    _assert_scanned_floor(scanned)
    _assert_expected_floor(survey.reference_count)
    assert survey.drifted == [], [reference.describe for reference in survey.drifted]

    _write_coordinate_fixture(fixture_root, drift=True)
    _survey.cache_clear()  # 同一路径内容变了：缓存键不含文件内容，必须清
    mutated = _survey((fixture_root,), root=fixture_root)
    assert mutated.drifted, "夹具里的行号改错后漂移判据没红——闸没有牙"


def test_下限有牙_计数置0应红() -> None:
    try:
        _assert_scanned_floor(0)
    except AssertionError:
        return
    raise AssertionError("计数 0 没红——scanned 下限哨没有牙")


def test_可核下限有牙_计数置0应红() -> None:
    try:
        _assert_expected_floor(0)
    except AssertionError:
        return
    raise AssertionError("计数 0 没红——可核下限哨没有牙")


def test_不许出现新的不可解析文件():
    """一处注释/文档串都没读出来的文件 ⇒ **冒出一个新的就判红**（原先只打印、没人盯）。

    Why 要有这条：`_survey` 把这类文件收进 `unparsable_files`，而**它们一处引用都不进闸**
    ——一个真解析不了的 `.py`，它的注释在闸眼里等于不存在。这种坏法的样子与"扫过、
    没发现问题"**一模一样**，所以必须有断言盯着（账 284 §五.6）。
    冻结清单与基线（3 个，全是 0 字节 `__init__.py`）见 `_KNOWN_UNPARSABLE_FILES` 上头。

    改坏了它会怎么红：往 `src/`／`tests/` 放一个 tokenize 不了的 `.py`（或把某个 `.py`
    截断成半个语句）⇒ 它落进这一档、又不在清单里 ⇒ 本条把它列出来。
    """
    survey = _survey()
    unexpected = sorted(set(survey.unparsable_files) - _KNOWN_UNPARSABLE_FILES)
    assert unexpected == [], (
        "这些文件这一趟**一处注释/文档串都没读出来**（tokenize 失败，或整个文件没有注释块）"
        "——它们的注释在闸眼里等于不存在：\n  "
        + "\n  ".join(unexpected)
        + "\n人眼核一眼是哪种：① 文件坏了 ⇒ 修它；② 是干净的新文件 ⇒ 写进 "
        "`_KNOWN_UNPARSABLE_FILES` 并写明理由（**别直接塞进去盖红**）。"
    )


def test_不可解析那一档确实收得住坏文件(tmp_path: pathlib.Path):
    """判别格（合成）：`_iter_comment_pieces` 对**坏文件**回空、对**好文件**回非空。

    Why：上面那条断言吃的是 `unparsable_files`，而它由 `_iter_comment_pieces` 回空喂出来
    ——那个函数若坏成"一律回空"或"读什么都回空"，上面那条要么假红一片、要么永远绿（哑）。
    本格把它的两半都钉住（纪律 #57：没有活样本的守卫要用合成用例钉）。

    改坏了它会怎么红：`_iter_comment_pieces` 的 `try` 或判据坏掉 ⇒ 下面两条断言之一变红。
    """
    broken = tmp_path / "broken.py"
    broken.write_text("def broken(:\n", encoding="utf-8")
    assert _iter_comment_pieces(broken) == [], "tokenize 失败的文件必须回空（那才会进这一档）"
    healthy = tmp_path / "healthy.py"
    healthy.write_text('"""有文档串。"""\n', encoding="utf-8")
    assert _iter_comment_pieces(healthy) != [], "好文件的注释/文档串必须读得出来"


def test_分档判据_单行与范围与删除线():
    """**覆盖格**（不是判别格）：直接钉住分档函数本身，不构造真实文件。

    为什么值得单独钉：本仓当前**没有**"范围引用且名字落在范围内"的活样本里被红过，
    也没人显式核过"删除线里的引用不算"。这两条分支的正确性只存在于代码里——
    而它们正是"闸会不会天天误报"的关键。这组断言先把它们钉死。
    """
    lines = ["x = 1", "def target_name():", "    return 1", "", "y = 2"]

    def _bucket(quoted: str, *, first: int, last: int | None, name: str) -> str:
        assert _REFERENCE_PATTERN.search(quoted) is not None, quoted
        bucket, _ = _classify(lines, first_line=first, last_line=last, name=name)
        return bucket

    # 正例：单行号正好落在定义行上
    assert _bucket("`target_name`（`some.py:2`）", first=2, last=None, name="target_name") == "ok"
    # 反例：名字在文件里，但引的行号差 3 行 ⇒ 判红（这一档就是闸的牙）
    assert (
        _bucket("`target_name`（`some.py:5`）", first=5, last=None, name="target_name") == "drifted"
    )
    # 范围引用：名字落在范围内 ⇒ 放过（段级引用的常见写法，**核得上就是核得上**）
    assert (
        _bucket("`target_name`（`some.py:1-3`）", first=1, last=3, name="target_name") == "ok"
    )
    # 名字整个不在文件里 ⇒ 归"段级引用"档（不判红）——因为静态分不开"改名了"与
    # "名字写的是后果/别的函数"（实例：`KeyError` 引一处**会抛 KeyError 的下标**）
    assert (
        _bucket("`gone_name`（`some.py:2`）", first=2, last=None, name="gone_name")
        == "section_level"
    )
    # 名字离得远（>5 行）⇒ 段级引用，不判红
    assert (
        _bucket("`target_name`（`some.py:40`）", first=40, last=None, name="target_name")
        == "section_level"
    )


def test_子串同名不作数():
    """名字要**按词边界**比，不是子串——实测踩过：`_persist` ⊂ `_persist_index`。

    那天闸把 `plugin_storage.py` 的 `_persist` 匹配到 `Vault._persist_index` 那一行
    ——**子串匹配把判据整个带偏**，报出来的"真行号"是假的。
    """
    lines = ["# 与 `Vault._persist_index` 同一把尺子：", "replace_durably(", "def _persist(self):"]
    assert not _contains_name(lines[0], "_persist"), "`_persist` 不该命中 `_persist_index`"
    assert _contains_name(lines[2], "_persist")
    # 带类名前缀的名字，尾段要能命中（`Vault.move_row_to_path` → `def move_row_to_path(`）
    assert _contains_name("    def move_row_to_path(self) -> RowMoveOutcome:", "Vault.move_row_to_path")


def test_点分名不许被别的点分名借走尾段():
    """尾段回退**不许跨到另一个点分名的尾巴上**：`fs.stat` 不是 `os.stat`（合成用例）。

    实测踩过（2026-09-29）：某服务文件的第 366 行是**注释里的** `fs.stat`（那是第三方 API 的
    名字），而另一处引用写的是 `os.stat`——尾段回退（`_contains_name` 曾把 `os.stat` 的尾段
    `stat` 也当候选）让闸把这行算成命中，报出"名字在第 366 行（差 1 行）"。
    照这条提示把坐标改成第 366 行，闸**绿**了，可那一行根本没有 `os.stat`（真身在 371 行）
    ——**绿灯下的假坐标**，比红更坏。

    ★ 与 `test_子串同名不作数` 那条合起来看才是完整的界（两条都不可少）：
      - **裸尾段**（前一个字符不是 `.`）**仍算命中**——类名限定的写法靠它
        （`Vault.move_row_to_path` 认 `def move_row_to_path(`）；
      - **挂在别的点分名里的尾段不算**——`fs.stat` 里那个 `stat` 属于 `fs.stat`，不属于 `os.stat`。
    """
    fs_stat_comment = "        # `fs.stat`：只有 ENOENT 归 404，其它错误照抛"
    os_stat_line = "            mtime_ms = os.stat(file_path).st_mtime * 1000"
    assert not _contains_name(fs_stat_comment, "os.stat"), "`fs.stat` 不是 `os.stat`"
    assert _contains_name(os_stat_line, "os.stat"), "整名必须命中"
    # 同一对合成行里，"谁才是真身"只有一个答案——把行号钉死，别让它再飘回去。
    assert _name_lines([fs_stat_comment, os_stat_line], "os.stat") == [2]


def test_报的是引用那一行不是块首(tmp_path: pathlib.Path):
    """报错与清单里的**引用行号**必须是引用自己那一行，不是它所在注释块的起始行。

    实测踩过的形状（2026-09-29，Q8）：一条写在某 docstring 第 13 行的引用，`describe` 报的是
    第 1 行；另一条真身在 654 行的被报成 641 行——**照报错去找会找到别处**。这与「尾名洞」
    同族：报出来的坐标自己不准，比不报还坏。

    改坏了它会怎么红：`_reference_line` 退回"直接回块起始行"（或那个换行数换算坏掉）
    ⇒ 下面第一条断言当场红（同一块里两处引用被报成同一个行号）。
    """
    sample = tmp_path / "sample.py"
    sample.write_text(
        '"""第一行\n'
        "引用甲 `alpha`（`target.py:1`）\n"
        "第三行引用乙 `beta`（`target.py:2`）\n"
        '"""\n',
        encoding="utf-8",
    )
    pieces = _iter_comment_pieces(sample)
    assert len(pieces) == 1, pieces
    block_line, text, kind = pieces[0]
    assert kind == "docstring" and block_line == 1, (kind, block_line)
    starts = [match.start() for match in _REFERENCE_PATTERN.finditer(text)]
    assert len(starts) == 2, starts
    # ★ 判别点：同一块、两处引用 ⇒ 各报各的那一行（"块首"会让两处都报第 1 行）。
    assert [_reference_line(block_line, text, start) for start in starts] == [2, 3], (
        "报的必须是引用自己那一行：块首是第 1 行，两处引用分别在第 2、第 3 行"
    )
    # `describe` 打的也是这个数（它读 `_Reference.source_line`）。
    reference = _Reference(
        source_rel="demo.py",
        source_line=3,
        source_kind="docstring",
        target_rel="target.py",
        target_file="target.py",
        first_line=2,
        last_line=None,
        name="beta",
        citation="target.py:2",
    )
    assert reference.describe.startswith("demo.py:3 →"), reference.describe


def test_删除线里的引用不参与判红():
    """已划掉的历史坐标**不算今天的坐标**。

    实测样本：`~~`src/canvas/vault.py` 的 `_persist_index`（已退休）~~`——换底之后那段早退休了，
    行号已越界。把作废内容也判红，等于逼人在注释里维护已死的东西。
    """
    raw = "| ~~`vault.py:2070`（`_persist_index`）~~ **2026-09-26 订正：已退休** |"
    assert _STRIKETHROUGH_PATTERN.search(raw) is not None
    stripped = _STRIKETHROUGH_PATTERN.sub("", raw)
    assert "vault.py:2070" not in stripped


def test_后顾挡住粘在前一处引用尾巴上的伪坐标():
    """`_REFERENCE_PATTERN` 里那个后顾 `(?<![\\w./-])` 的**判别格**（合成用例）。

    ★ 为什么要有它：这条守卫**当前没有活样本**——复核 §8.3 的 M8 实测"删掉它，全仓
    读数与红条数都不变"。没有报警的死守卫等于没有；按纪律 #57 补一条合成用例钉住，
    后人删掉它时**必须有测试红**。

    它挡的两种形态（前一处引用的尾巴与后一处的头之间只隔一个字符）：
      ① 只隔一个 `/` ⇒ 后一处会读成**带 `/` 前缀的假目标**（那一支走"按路径后缀解析"，
         凭空长出一处"仓外"）；
      ② 只隔一个词字符 ⇒ **前一处引用的尾巴被拆成第二处**。
    ★ 它**不**是为"整条路径"服务的：路径式写法从路径头整体匹配上，有没有后顾都只出 1 处
    ——旧注释那句口径对不上实测，已按 2026-09-28 的实测订正（表见后顾实测探针脚本）。

    改坏了它会怎么红：去掉后顾 ⇒ 下面①②两条断言各多出一处匹配 ⇒ 本用例红。
    （那正是 M8 的突变；我用同一次突变当场跑过，见报告里的突变台账。）
    """
    glued_by_slash = "见 x.py:1/y.py:2 两处"
    assert [match.group(0) for match in _REFERENCE_PATTERN.finditer(glued_by_slash)] == ["x.py:1"], (
        "去掉后顾后这里会多出 `/y.py:2`——一个带 `/` 前缀的假目标"
    )
    glued_by_word = "见 x.py:1y.py:2 两处"
    assert [match.group(0) for match in _REFERENCE_PATTERN.finditer(glued_by_word)] == ["x.py:1"], (
        "去掉后顾后这里会多出 `y.py:2`——把前一处引用的尾巴拆成了第二处"
    )
    # 反面（后顾**不是**"两个引用不许挨着"）：中间隔了别的字符就是两处，照收。
    separated = "见 `x.py:1`、`y.py:2` 两处"
    assert [match.group(0) for match in _REFERENCE_PATTERN.finditer(separated)] == [
        "x.py:1",
        "y.py:2",
    ]


def _print_summary() -> None:
    survey = _survey()
    print(f"可核引用（名字紧邻）  : {survey.reference_count}")
    print(f"判不了·裸行号         : {survey.inline_text_count}")
    print(f"判不了·名字在后（不收）: {len(survey.name_after_only)}")
    for text in survey.name_after_only:
        print(f"    {text}")
    print(f"★ 漂了（要改）       : {len(survey.drifted)}")
    for reference in survey.drifted:
        print(f"    {reference.describe}")
    print(f"同文件引用（名字＝本文件声明名）: {survey.same_file_count}")
    print(f"★ 同文件漂了（要改）  : {len(survey.same_file_drifted)}")
    for same_file in survey.same_file_drifted:
        print(f"    {same_file.describe}")
    print(f"段级引用（离得远）    : {len(survey.section_level)}")
    for reference in survey.section_level:
        marker = "已核" if reference.key in _KNOWN_SECTION_LEVEL_REFERENCES else "★ 未核"
        print(f"    [{marker}] {reference.describe}")
        print(f"        键：{reference.key}")
    print(f"仓外/歧义            : {len(survey.out_of_repo)} / {len(survey.ambiguous)}")
    print(
        f"未进扫描的文件（无注释块/解析失败）: "
        f"{len(survey.unparsable_files)} {survey.unparsable_files}"
    )


if __name__ == "__main__":
    _print_summary()
    sys.exit(0)
