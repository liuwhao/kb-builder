# <img src="src/ragflow_kb_builder/workbench-mark.png" width="32" height="32" alt=""> KB Builder · 知识库批量入库与检索评测

**简体中文** · [English](README.en.md)　 |　[支持的目标](#选择目标) · [验证与复现](#验证与复现) · [参与贡献](CONTRIBUTING.md)

KB Builder 把本地文件夹变成可以追溯来源的知识库。可以让 RAGFlow、Dify Classic、WeKnora 或 FastGPT 负责解析，也可以在本机分段后写入 PostgreSQL（pgvector）、Elasticsearch、OpenSearch、Qdrant、Milvus 或 ChromaDB。桌面工作台和命令行共用同一套处理流程。

一份 Excel 里可能同时有设备清单和操作说明。KB Builder 将它们分别整理成结构化表格和 Markdown，保留原工作表名。入库后，可以用一道已知出处的问题检索，查看命中原文及排名。

当前源码新增 FastGPT、Elasticsearch、OpenSearch、Milvus 和 ChromaDB。下方的 v0.9.2 历史下载包不包含这五项。验证范围见[验证与复现](#验证与复现)。

## 先跑一次离线示例

Windows 日常使用时双击 [`start.cmd`](start.cmd) 打开空白工作台，添加自己的文件。想先看一批示例数据，可以按下面的步骤操作。

**Windows 桌面体验**　安装带 Tk 的 Python 3.10 或以上版本，将源码包解压到一个文件夹，双击 **[start-demo.cmd](start-demo.cmd)**。首次启动需要联网安装依赖。工作台会载入四份「声音档案馆」资料，选择「跳过连接，离线打包」，再点击「开始离线打包」即可生成报告。[下载 v0.9.2 完整源码包](https://github.com/liuwhao/kb-builder/releases/download/v0.9.2/kb-builder-v0.9.2-source.zip)

**只看报告**　解压演示包后，用浏览器打开 `preprocess_report.html`，无需安装 Python。[下载 v0.9.2 离线演示包](https://github.com/liuwhao/kb-builder/releases/download/v0.9.2/kb-builder-v0.9.2-demo.zip)

**命令行体验**　在项目根目录运行以下两条命令。安装依赖后，打包示例只读本地文件，无需平台账号、数据库或模型。[公开示例资料](examples/handbook/) · [示例配置](examples/demo.yaml)

```bash
python -m pip install -r requirements.txt
python build_kb.py --config examples/demo.yaml --bundle
```

打开 **`examples/.runs/reports/preprocess_report.html`**，搜索「外采任务」。这批四份资料会生成 **五份产物，一张空表跳过**。《外采任务.xlsx》的三个页签各有一条结果。

| 工作表 | 在报告中可以核对的内容 |
| --- | --- |
| 采集场次 | 场次编号、地点、时长保留在独立的 XLSX 表格中 |
| 质检说明 | 操作说明生成 Markdown，原工作表名仍可追溯 |
| 待排期 | 空工作表被跳过，报告保留原因 |

同目录的 `documents.zip` 含五份产物和一份 `manifest.jsonl` 来源清单。已安装依赖时，运行 `python build_kb.py --gui-demo` 也可打开桌面示例。[真实离线批次明细](docs/batch-results.png) · [LangChain / LlamaIndex 读取示例](docs/frameworks.md)

## 桌面入库

![工作区中选中外采任务工作簿，可查看样例行和处理规则](docs/workbench.png)

从源码运行 `python build_kb.py --gui` 可打开空白工作台。需要独立 Windows 可执行文件时，可使用仓库内的构建脚本。[自行构建 EXE](#windows-可执行文件)

1. 在「资料工作区」添加文件或文件夹，Windows 也支持拖放。临时补写的问答可以直接粘贴。选中文件看摘录，按 Enter 展开预览。要留到下次处理，用「项目 → 保存项目…」保存清单。
2. 在「平台连接」填写地址、密钥和目标知识库。「选择已有…」可以查找可访问的库。Windows 上勾选「记住密钥」并保存后，密钥由当前用户的 DPAPI 加密保存。已有 YAML 配置可以从高级设置导入。
3. 在「运行批次」选择「离线打包」或「正式入库」。前者在本机生成文档包，后者会提交到所选目标。运行前可检查文件、调整 Word 和 Excel 的处理方式，或查找内容相同的文件。

每次运行都有独立目录，位于 `%LOCALAPPDATA%\KB Builder\batches\`。可以从「批次历史」按日期、目标或状态找回报告。选择有问题的工作表，就能看到失败原因和对应文件。Dify、WeKnora 和 FastGPT 会保存已确认的回执，供下次恢复任务。

### 检查一次入库的质量

| 想确认什么 | 在哪里看 |
| --- | --- |
| 一份 Excel 会被怎样切分？ | 选中《外采任务.xlsx》，点「直连分块预览」，切换场次表和质检说明。每份产物可看前八段和总段数。预览使用直连存储的本地切分规则。上传到知识库平台时，最终分块由平台决定。[工作表分块示例](docs/vector-chunks.png) |
| 再次导入时改了哪些资料？ | 「对比入库变更」按目标比较本机确认过的内容和处理设置。可以把新增和变更项另存为项目。向量库的批次报告还会列出新算和复用的片段数。[变更示例](docs/source-changes.png) · [复用测试](docs/vector-stores.md#用三段文档验证重复入库) |
| 正文和出处对得上吗？ | 在「平台连接 → 试查知识库」输入问题，打开返回的片段核对原文。填入预期文档名或 ID，还能看到正确来源第一次出现的排名。[评测指标](docs/evaluation.md) |

同一内容有多个副本时，可从「运行前检查」选择要保留的文件。工具按原始字节的 SHA-256 比较，只调整本次清单。移动来源文件会改变它的来源标识。项目草稿包含文件路径和粘贴的正文。

快捷键：Ctrl+F 筛选资料，Enter 预览；下拉框用 F4 展开、方向键选择、Esc 取消。[平台选择器](docs/platform-selector.png) · [桌面设计](docs/PRODUCT.md) · [相近的开源项目](docs/product-research.md)

<details>
<summary>查看批次历史与结果示例</summary>

下图使用虚构的批次摘要，展示同一工作台中的多平台任务。

![按日期、目标和状态浏览批次历史](docs/batch-history.png)

下面是一份真实离线示例的工作表明细，以及由「质检说明」生成的 Markdown 产物。

![同一工作簿的工作表明细与生成的 Markdown 产物](docs/batch-results.png)

</details>

## 选择目标

| 目标 | 知识库准备 | 本工具负责 |
| --- | --- | --- |
| RAGFlow | 配置嵌入模型；可使用已有数据集或按名称创建 | 设置文档级解析参数、批量触发解析、跟踪切片数、检索 |
| Dify Classic | 已有高质量索引经典知识库及知识库 API Key | 以文件创建文档、保存批次回执、查询索引状态、检索 |
| WeKnora | 已有文档知识库及可写入和查询的 API Key | 上传知识文件、跟踪解析与后处理、混合检索 |
| FastGPT | 已有普通知识库、系统 API 密钥 | 选择知识库、上传文件、跟踪训练进度、试查片段 |
| Elasticsearch | 可创建索引、执行脚本查询的服务及嵌入服务 | 按文档替换嵌套片段，精确余弦检索 |
| OpenSearch | 启用 k-NN 插件的服务及嵌入服务 | 写入嵌套向量，通过评分脚本查询片段 |
| Milvus | REST v2 接口、默认数据库及嵌入服务 | 分批写入、按已发布版本检索 |
| ChromaDB | 自托管 HTTP v2 服务、默认租户与数据库、嵌入服务 | 创建余弦集合、复用片段、返回命中原文 |
| PostgreSQL + pgvector | 已启用 vector 扩展的数据库、可写账号、嵌入服务 | 建立工具数据表、按文档事务更新向量、按集合做余弦检索，可选 HNSW |
| Qdrant | 可创建集合的 Qdrant 服务、嵌入服务 | 创建余弦向量集合、发布文档新版本、按当前版本检索并返回来源 |
| LangChain / LlamaIndex | 使用离线 ZIP；按需安装对应的 Python 包 | 将正文和来源元数据读成框架原生的 `Document`，后续切分与索引由应用配置 |
| 自建解析或向量管线 | 读取 ZIP 中的 `manifest.jsonl` | 每行关联文档路径、来源、工作表和建议的切分方法 |

RAGFlow 默认沿用原工具的 0.x 接口。使用 1.0 内置解析器时，将 `ragflow.api_version` 设为 `"1.0"`。四个文档平台各自管理解析、嵌入和索引。[RAGFlow 0.19 接口](https://github.com/infiniflow/ragflow/blob/v0.19.0/docs/references/http_api_reference.md) · [RAGFlow 当前接口](https://ragflow.io/docs/http_api_reference) · [Dify、WeKnora 与 FastGPT 配置](docs/providers.md) · [框架文档读取示例](docs/frameworks.md)

### 直连数据库和搜索引擎

打开「平台连接」，选择要写入的数据库或搜索引擎。PostgreSQL 可点「分项填写…」输入主机、端口、库名和用户名。填好集合名或索引名，再填写嵌入服务和模型，分别点击「测试存储连接」和「测试嵌入」，再到「运行批次」选择正式入库。PostgreSQL 需在目标数据库启用 pgvector，Qdrant 可填写新集合名。选择本机嵌入服务时，片段正文和查询问题在本机计算向量。[连接示例、权限与常见问题](docs/vector-stores.md) · [大集合的 PostgreSQL 索引](docs/pgvector-index.md)

![工作台中分别配置 PostgreSQL 与嵌入模型](docs/vector-connection.png)

## 用命令行接入自己的知识库

1. 首次安装时复制配置模板。已有配置可直接沿用。下面使用 PowerShell，macOS / Linux 将 `Copy-Item` 换成 `cp`。
2. 在 `.env` 中填写目标平台的密钥和服务地址。Dify、WeKnora 和 FastGPT 还需要知识库 ID。使用 RAGFlow 时，在 YAML 中填写数据集名称与平台显示的嵌入模型全名，例如 `bge-m3@Ollama`。
3. 将原始资料放入 `input_files/`。先用 `--dry-run` 检查分类与文档数量，再执行正式入库。

```powershell
Copy-Item config.yaml.example config.yaml
Copy-Item .env.example .env
```

```bash
python build_kb.py --config config.yaml --dry-run
python build_kb.py --config config.yaml --provider ragflow --wait
```

用 `--provider elasticsearch` 切换到 Elasticsearch，其他平台的参数名见 `python build_kb.py --help`。也可以在 YAML 中设置 `provider`。系统环境变量优先于配置文件同目录的 `.env`，随后才使用 YAML 的值。所有相对数据目录都相对于 YAML 所在目录解析。

## 文件如何变成可追踪的处理单元

```mermaid
flowchart LR
    A[扫描原始目录] --> B{文件类型}
    B -->|Excel / CSV| C[清洗并逐工作表分类]
    C --> D[结构化 XLSX 或说明型 Markdown]
    B -->|Word| E[保留 DOCX 或转换 Markdown]
    B -->|PDF / PPTX / MD / TXT| F[保留原文件格式]
    D --> G[产物与来源清单]
    E --> G
    F --> G
    G --> H[平台上传与异步索引]
    G --> I[ZIP + JSONL]
    G --> K[正文提取与分段]
    K --> L[嵌入模型]
    L --> M[向量数据库或搜索引擎]
    M --> J
    H --> J[检索与来源评测]
```

想从一张工作表追踪到检索结果，可以先看预处理，再按目标检查平台回执或直连向量的复用逻辑，最后看返回来源如何计分。[工作表预处理](src/ragflow_kb_builder/excel_processor.py) · [平台回执](src/ragflow_kb_builder/remote_build.py) · [直连嵌入与复用](src/ragflow_kb_builder/vector_ingestion.py) · [召回评测](src/ragflow_kb_builder/evaluation.py)

- **表格处理**依据行列数、密度、表头和长文本特征区分结构化数据与说明文字。支持 XLSX、XLS 和 CSV，可填充 XLSX 合并单元格。报告保留工作表名和分类依据。CSV 中的前导零和 `NA` 等文本值会按原义保留。
- **Word 与通用文档**默认保留 DOCX 原文件，也支持将正文段落、标题和表格按出现顺序转成 Markdown。旧式 DOC 会记录跳过原因，可先使用 Office 或 LibreOffice 转成 DOCX。PDF 与幻灯片原样提交给目标平台。
- **扫描与来源**支持递归目录、排除模式及单文件大小限制。相同文件名位于不同子目录时会生成带来源标识的产物名。每份正式报告都可以从处理状态追溯到文件或工作表。

## 重复构建与失败恢复

| 操作 | 行为 |
| --- | --- |
| 默认运行 | RAGFlow 按远端文件名检查重复。Dify / WeKnora / FastGPT 根据目标地址、知识库 ID、产物名和内容指纹复用本地回执。 |
| `--no-wait` 后再 `--wait` | 先提交任务，之后重新运行查询状态。Dify / WeKnora / FastGPT 读取持久化回执，轮流查询待完成的文档。 |
| `--rebuild` | 直连存储为选中资料的每个片段重新计算向量。Dify / WeKnora / FastGPT 重新提交选中的文件。RAGFlow 按配置的重名策略处理，其中 `overwrite` 会先删除同名远端文档。 |
| `--skip-preprocess` | 从 `processed/` 的受支持分组中读取已有产物。匹配清单时恢复来源与工作表信息，手动放入的文件使用当前路径。 |
| `--bundle` | 仅做本地处理，生成含文档和 JSONL 清单的 ZIP，以及三种格式的预处理报告。 |
| `--retrieval-test --wait` | 解析后执行配置中的问题，导出有序证据，可按来源标注计算 Hit@k 与 MRR@k。 |

Dify / WeKnora / FastGPT 的回执保存在 `reports/receipts.sqlite3`。如果服务端可能已经接收上传、客户端却没拿到文档 ID，工具会记录这次不确定的提交。下次运行会提示先核对目标库，避免静默创建第二份文档。保留回执才能续查；已完成的回执表示上一次确认过的状态。目标库里的手动删除或修改需要另行核对。内容变化会产生新的上传，不会替你清理远端旧版本。

本地清理依据 `processed/.kb-manifest.json`。默认只清理工具创建且内容仍匹配的旧产物。手动准备的文件和人工修改的产物可以保留。多个构建共用同一处理目录或报告目录时会受到文件锁保护。若要并行处理独立批次，为每批分别配置输入、处理、报告和日志目录。

## 从“完成索引”检查到“检索到正确来源”

将示例正式导入目标库后，可以在「试查知识库」输入 **归还录音设备前需要做什么？** 预期来源是《设备借用手册》。用报告记录的远端文档名或 ID 填写来源标注，再打开命中片段，核对里面是否有「先把素材备份到项目目录，再核对备份文件数量」。[示例原文](examples/handbook/设备借用手册.md)

在 `retrieval_test.questions` 中填写业务问题，在 `expected_sources` 标注一个或多个可回答该问题的远端文档名或 ID。一条期望来源都没进前 k 个分块时计为未命中；排在第 2 位命中时，该题对 MRR@k 贡献 0.5。检索报告保留返回的片段正文、分数和排名，便于检查归因和比较分块策略。[评测配置与指标口径](docs/evaluation.md)

## 运行产物

![模拟在线批次报告，展示完成、等待、失败与跳过的文档](docs/report-preview.png)

| 路径 | 用途 |
| --- | --- |
| `processed/{word,excel_table,excel_text,documents}/` | 可检查、复用或导出的文档 |
| `reports/preprocess_report.*` / `reports/build_report.*` | HTML 可搜索和筛选，JSON 用于自动化，XLSX 便于交付复核 |
| `reports/retrieval_report.json` | 配置检索时生成的逐题证据和汇总指标 |
| `reports/documents.zip` | 使用 `--bundle` 时生成的可移植文档包 |
| `logs/build.log` | 按时间追加的本地运行日志 |

同名报告会被本次结果替换。需要保留实验历史时，为每组实验指定独立的报告目录。正式运行可用退出码对接脚本，`0` 表示所请求的阶段成功，`1` 表示有失败、超时或运行错误，`2` 表示配置或目录锁问题，`3` 表示 RAGFlow 关键连接或配置错误，`130` 表示手动中断。使用 `--no-wait` 时，完成条件是提交解析。完整参数见 `python build_kb.py --help`，原有下划线形式的参数继续有效。

## 验证与复现

```bash
python -m unittest discover -s tests -v
python scripts/benchmark_local.py
```

| 验证范围 | 可复现的证据 |
| --- | --- |
| RAGFlow、Dify Classic、WeKnora、FastGPT | 回环 HTTP 服务和离线响应样本覆盖上传请求、身份验证、异步状态、失败及检索响应。部署版本、权限和服务端解析质量需要在目标实例用一份样本核对。[RAGFlow CLI 测试](tests/test_ragflow_cli.py) · [Dify / WeKnora / FastGPT 接口用例](tests/test_remote_build.py) |
| Elasticsearch、OpenSearch、ChromaDB | 使用本机真实服务和固定输出的嵌入测试接口，验证首次导入、修改、重复、强制重建、回退及缩短原文后的检索结果。[测试环境](docs/vector-stores.md) |
| Milvus | 已用模拟接口检查版本发布、写入失败和检索。真实实例测试可通过环境变量启用。[接口测试](tests/test_additional_stores.py) |
| pgvector、Qdrant | 集成测试连接临时数据库，对同一文档六次写入并检索，核对修改、回退和文档缩短后的片段。CI 配置中有独立的数据库服务任务。[增量入库用例](tests/test_vector_incremental_cli.py) · [向量复用与模型检索记录](docs/vector-stores.md) |
| 桌面与离线构建 | 真实 Tk 测试通过按钮添加资料、编辑和打包，打开生成的 ZIP 检查正文。命令行用例还检查清理归属、报告及退出码。[桌面端到端测试](tests/test_desktop_workbench.py) · [CLI 用例](tests/test_local_workflow.py) · [Windows / Ubuntu 工作流](.github/workflows/check.yml) |

桌面响应时间在同一台 Windows 电脑上用 0.9.0 和 0.9.1 对测。载入 1,500 份测试资料，来回切换已打开的页面 21 次，从点击到 Tk 处理完布局与重绘的中位耗时从 697 毫秒降到 19 毫秒。另用 360 份资料测试，重复打开同一文件到显示正文的中位耗时从 1,114 毫秒降到 7 毫秒。

默认基准生成 **1,000 份 Markdown 与 100 份 CSV**，每份 CSV 有 20 行数据。它计时本地 CLI 的预处理、打包和报告写入，再逐份校验导出的文件内容和来源清单。脚本会输出当前机器的实测耗时。平台上传、模型推理与远端索引应在目标服务上单独测量。

0.6.0 在一台 Windows 开发机（Python 3.12.5）上的一次实测为 **5.456 秒**，随后通过全部 1,100 份产物校验。计时范围是 CLI 的本地构建，输入均由脚本生成。

单个超大工作簿的内存开销受工作表大小和合并单元格展开影响。可通过 `scan.max_file_mb` 限制单文件大小；无需展开合并单元格时，`excel.fill_merged_cells: false` 会使用 XLSX 只读模式逐表读取。平台上传按文件提交，RAGFlow 的 `parse_batch_size` 控制每次触发解析的文档数。

## Windows 可执行文件

```powershell
.\build_exe.ps1 -InstallDeps -Clean
.\dist\ragflow-kb-builder.exe --config examples/demo.yaml --bundle
```

CMD 可使用 `build_exe.cmd -InstallDeps -Clean`。无参数双击会打开图形工作台，运行日志直接显示在窗口内。测试连接和选择已有知识库会读取目标平台，点击开始正式入库才会提交批次资料。命令行参数可继续用于自动化运行。

仓库的忽略规则覆盖本机密钥、私有配置、原始资料、处理产物、回执、日志与构建目录。公开示例单独放在 `examples/handbook/`。正式报告可能包含本机路径和业务内容，公开展示请使用演示资料生成的报告。

反馈处理结果时，请说明目标版本、复现步骤和报告中的文件状态。欢迎附上能复现问题的合成工作簿，或提交新的平台适配。[贡献与反馈指南](CONTRIBUTING.md)

项目代码采用 MIT 许可证。Windows 可执行文件包含独立授权的第三方组件。[项目许可证](LICENSE) · [第三方组件说明](docs/third-party.md)

