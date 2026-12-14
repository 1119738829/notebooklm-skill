# Six-Module Zero-Omission Prompt Standard & Domain Templates

## 1. Dependency Chain & Seven-Facet Standard

Strict per-source execution order (`batch_modules.py`):
1. **`01 报告` (`01_报告.md`)** -> must finish first using `ReportFormat.CUSTOM` + `language="zh_Hans"`.
2. **Extract `<完整章节与知识点清单>`** from all Markdown headings (`##`..`####`) and index items in `01_报告.md`.
3. **Inject checklist** into **`02 演示文稿` (`02_演示文稿.pdf`)**, **`03 思维导图` (`03_思维导图.json`)**, **`04 闪卡` (`04_闪卡.json`)**, **`05 测验` (`05_测验.json`)**, and **`06 信息图` (`06_信息图/`)**.

### Seven Required Facets per Knowledge Point (七维全覆盖)
1. **定义与概念**：精确定义、核心内涵、保留原始专业术语与英文缩写。
2. **分类与分型**：全部子类型、分级标准、包含/排除边界及对比判别表。
3. **结构与机制**：组成结构、作用/生理/逻辑机制、A→B→C 因果链条与演变规律。
4. **数值与计量单位**：所有数字、阈值、参考范围、比例、长度、角度、时间、剂量及单位（严禁模糊概括）。
5. **应用与实战场景**：对应学科的核心应用（临床体表标志/操作规范；考公高频题型与答题模板；通用实战场景）。
6. **易错点与鉴别要点**：常见混淆点、命题陷阱、反向干扰项及横向对比。
7. **记忆口诀与图示关联**：完整保留口诀/助记词，附拆解与字符结构图或表格。

### Coverage Contract (防漏覆盖合同)
- **报告先建总账**：`01_报告.md` 必须包含 `## 全文知识点索引清单`，用 Markdown 表格逐微考点列出 `KP-ID | 来源定位 | 章节路径 | 知识点/微考点 | 七维标签`，再输出 `## 覆盖统计`。无法确认来源的条目标 `来源待核`，不得删除。
- **批次生成台账**：`batch_modules.py` 从报告标题与索引表提取全集，写入每源 `_coverage_ledger.json`。模块提示词使用带编号的完整清单，不再使用 `160` 条或 `1500` 字符的静默截断。
- **超出容量必须拆分**：超过 `2000` 条或 `120000` 字符时直接报错，要求按主题拆分来源；禁止截断后假装覆盖。
- **模块共用同一总账**：`02–06` 必须复用 `01` 的章节名与知识点路径；长度不够只能拆页/拆节点/拆卡/拆题，不能删章。
- **独立覆盖审计**：生成后运行 `coverage_audit.py`，检查导图标题命中率、闪卡与测验数量是否支撑总账规模；`--strict` 可让告警变成失败。

## 2. Domain Adaptation (`--domain medical | civil | general`)

Select via `batch_modules.py --domain <mode>`:
- **`medical`（医学/检验/临床）**: 保留医学专名与英文缩写（支持中文主干+英文括注如 `吉海反应（Jarisch-Herxheimer reaction）`），强化体表标志、穿刺定位、数值阈值、适应证/禁忌证与临床鉴别。
- **`civil`（考公考编/行测/申论/公基/事编）**: 严格贯彻先说人话本质再给标准表述，按“是什么 → 为什么 → 怎么用”组织知识模块；测验与闪卡解析必须按“考点定位 → 破题切入点 → 逐项分析 → 易错点与技巧迁移”展开，严禁跳步或直接丢答案。
- **`general`（通用专业学科）**: 保留七维零遗漏、完整数字单位与对比表，用通用专业术语与实战场景替换医学措辞。

## 3. Canonical Prompt Templates (Modules 1–6)

### Module 1 — Custom Report (`01_报告.md`)
Pass `report_format=ReportFormat.CUSTOM` (`--format custom`) + `language="zh_Hans"`:
- 逐章、逐节、逐小节、逐知识点覆盖来源全部内容，整合跨页表格，保留全部口诀与示意图要点。
- 强制“写前盘点→写中销账→写后复核”：每个微考点从 `KP-0001` 编号；严禁“等、略、其余同前、代表性内容、篇幅所限”。
- 严格按七维结构展开；使用三级及以上中文主干 Markdown 标题（禁用裸数字与纯英文标题）。
- 每大章开头写“本章覆盖清单”，结尾写“本章要点回顾”，文末附机器可解析的“全文知识点索引清单”表格与“覆盖统计”。
- 全部简体中文，禁用 LaTeX 源码语法（直接输出 Unicode `α、β、→、×、⁺、⁻、≥、≤`）。

### Module 2 — Detailed Slide Deck (`02_演示文稿.pdf`)
`deck_format="detailed"`, `deck_length="default"`, `language="zh_Hans"`, timeout `900`–`1200`s (add `9:16 竖屏排版` inside prompt only if requested):
- 必须逐条覆盖 `<完整章节与知识点清单>`，全简体中文，页内信息密度适中，复杂多维对比做分层表格或对比卡。
- 最后一页追加《覆盖核对表》，按一级章列出二级章及页码；页数不足只能加页，不能删章。
- 禁用 LaTeX 语法（直接用 Unicode）；清晰标注重要定义、公式、阈值与口诀。

### Module 3 — Interactive Mind Map (`03_思维导图.json`)
`kind=MindMapKind.INTERACTIVE`, `language="zh_Hans"`:
- 全简体中文节点，必须 100% 覆盖 `<完整章节与知识点清单>`，至少 4–5 层深度（一级主题 → 核心子章 → 知识点 → 关键参数/口诀/易错点），严禁仅生成两层空泛框架，禁用 LaTeX。
- 每个清单项至少落到一个末级节点，禁止“略/其他/同前”占位节点。

### Module 4 — Flashcards (`04_闪卡.json`)
`quantity="more"`, `difficulty="hard"`:
- 每个知识点至少 1 张卡；数值阈值、分类分型、对比鉴别、易错陷阱至少各 1 张。
- 卡片接近上限时先保证每章/每知识点有卡，再回头加密重点，禁止只做前几章。
- 正面聚焦“精确提问/鉴别对比/关键阈值”；背面给出完整精确答案与解析；全简体中文，禁用 LaTeX。

### Module 5 — Quiz (`05_测验.json`)
`quantity="more"`, `difficulty="hard"`:
- 每个知识点至少 1 题；每个一级章至少 1 题；每个关键数值/分型/对比/易错点至少 1 题；最后一道为跨章综合题。
- 覆盖全部章节与重点难点，包含单选、多选、填空/简答；题干与选项逻辑自洽（“不包括/错误”类否定题干不得配正面肯定式误判）。
- **所有选项必须附逐项中文解析**（明确说明正确项依据与干扰项错因），不得出现 `Correct`/`Incorrect`/空解析/占位符；全简体中文，禁用 LaTeX。

### Module 6 — Infographic (`06_信息图/`)
- **云端原版信息图**（可选 `--cloud-infographic`）：`style="scientific"`, `orientation="landscape"`, `detail="detailed"`, `language="zh_Hans"`，保存为 `06_信息图/00_原版_01.png`。
- **本地信息图卡**（`generate_clean_infographic.py`）：按报告章节生成高清晰度中文信息图（供本地核验留存；合并 HTML/PDF 的 `信息图` 模块仅保留 `06_信息图/00_原版_*.png`，严禁混入 `第NN组.png` 与 `07_图解/fig_*.png`）。
- **定位**：信息图是章节导航图，不是微考点全集。必须覆盖全部一级/二级章并标注各章知识点数量；完整清单以 `01_报告.md` 的索引表与 `_coverage_ledger.json` 为准。

## 4. Coverage Audit (`scripts/coverage_audit.py`)

```powershell
D:\ai\apps\Python314\python.exe scripts/coverage_audit.py --root <batch_dir> --json-out _coverage_audit.json
D:\ai\apps\Python314\python.exe scripts/coverage_audit.py --root <batch_dir> --strict --json-out _coverage_audit.json
```

- 读取 `_coverage_ledger.json`、`03_思维导图.json`、`04_闪卡.json`、`05_测验.json`。
- 检查报告标题进入导图的比例，以及卡片/题目数量是否支撑总账规模。
- 只读取已生成文本与 JSON，不读取源 PDF，不调用 OCR。

## 5. Language & Purity Rules

- 全部正文章节标题、导图节点、闪卡正反面、测验题干/选项/解析均使用**简体中文**（保留必要专业英文缩写与中文括注）。
- **严禁出现 LaTeX 源码**（`$...$`、`$$...$$`、`\alpha`、`\rightarrow` 等），写入磁盘前必须经 `latex_guard` / `fix_latex_residue` 实时归一化并通过中文+数字指纹校验。

## 6. Max-Tier Profile Persistence (重新登录不需要重设)

六模块最高档设置固化在 `references/six-module-max-profile.json`，每次 `batch_modules.py` 启动都会读取并**显式传参**给 NotebookLM API：

- 报告：`custom` + `zh_Hans` + 零遗漏 KP 索引提示词
- 演示文稿：`detailed_deck` + `default`（最长）+ `zh_Hans`
- 思维导图：`interactive` + `zh_Hans`
- 闪卡：`more` + `hard` + 图片（提示词强制）
- 测验：`more` + `hard` + 单选/多选/填空/简答（提示词强制）+ 图片（提示词强制）
- 信息图：`detailed` + `landscape` + `scientific` + `zh_Hans`

因此**重新登录、切换 Google 账号、新建会话后都不需要回网页重设**；只要运行同一脚本，参数会重新注入。可用以下命令自检：

```powershell
D:\ai\apps\Python314\python.exe scripts/verify_six_module_profile.py
```

若需临时覆盖，复制该 JSON 后修改，并用 `--profile-file <path>` 指定；脚本启动时会打印 `[six-module] ...` 生效配置。
