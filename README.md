<p align="center">
  <img src="src/ragflow_kb_builder/workbench-mark.png" width="68" height="68" alt="">
</p>

<h1 align="center">KB Builder</h1>

<p align="center"><strong>把文件夹里的资料批量导入知识库，再用实际问题核对出处。</strong></p>

<p align="center">
  <a href="https://github.com/liuwhao/kb-builder/releases/tag/v0.9.6"><img alt="Release v0.9.6" src="https://img.shields.io/badge/release-v0.9.6-873454"></a>
  <a href="https://github.com/liuwhao/kb-builder/actions/workflows/check.yml"><img alt="CI" src="https://github.com/liuwhao/kb-builder/actions/workflows/check.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-49675b"></a>
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README.en.md">English</a> &nbsp;·&nbsp;
  <a href="https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-source.zip">下载源码</a> &nbsp;·&nbsp;
  <a href="https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-demo.zip">离线示例</a> &nbsp;·&nbsp;
  <a href="web/README.md">网页工作台</a> &nbsp;·&nbsp; <a href="#检索实测">看检索结果</a>
</p>

KB Builder 最早是一个给 RAGFlow 批量上传文件、触发解析的小工具。文件多了，核对结果也要花时间。一份 Excel 里既有库存表又有操作说明，拆开后还能追到原表吗？手册更新了，搜到的还是旧内容吗？

KB Builder 提供桌面工作台和 Python 命令行。你可以先在本地预览每张表的处理结果，再批量导入 RAGFlow、Dify 等平台，或用自己的嵌入模型写入 PostgreSQL、Elasticsearch 等存储。入库后，选几道知道答案的问题，检查排在前面的片段能不能回答。

![KB Builder 工作台，左侧是四份示例资料，右侧显示外采任务的六条场次记录](docs/workbench.png)

[快速开始](#先跑一次离线示例)　·　[支持的 10 个目标](#选择目标)　·　[更新与重试](#更新与重试)　·　[命令行](#命令行)　·　[使用手册](docs/guide.md)

## 先跑一次离线示例

仓库里有一组虚构的[声音档案馆资料](examples/handbook/)，包括一份外采工作簿、一份借用手册和两份 CSV。**离线打包不需要知识库、模型或 API 密钥。**

- **只看结果**　解压[离线示例包](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-demo.zip)，用浏览器打开 `preprocess_report.html`，搜索「外采任务」。
- **在 Windows 上试用**　安装带 Tk 的 Python 3.10 或更高版本，解压[完整源码](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-source.zip)，双击 `start-demo.cmd`。首次启动会联网安装依赖。选择「跳过连接，离线打包」，再点「开始离线打包」。
- **换成你的文件**　双击 `start.cmd` 打开空白工作台，拖入文件夹，也可以直接粘贴文本。地址和密钥都能在窗口里填写。

### 一本 Excel，三种处理结果

[外采任务.xlsx](examples/handbook/外采任务.xlsx) 有三张工作表。工具逐张判断内容，在报告中保留表名和分类依据。

| 工作表 | 处理结果 | 打开文件后能看到什么 |
| --- | --- | --- |
| 采集场次 | XLSX | 六条场次记录保留列名和行列关系，能查到码头安排了 35 分钟 |
| 质检说明 | Markdown | “需要保留现场底噪吗？”和对应的处理说明在同一行 |
| 待排期 | 跳过 | 空表仍有一条记录，可以核对跳过原因 |

连同手册和两份 CSV，**4 份输入生成 5 份文件**。下图有 6 条记录，多出来的一条就是空表。

![离线批次的六条明细，选中质检说明后可查看分类原因和生成的 Markdown 文件名](docs/batch-results.png)

## 桌面入库

### 先看模型会收到什么

选中工作簿，点「直连分块预览」。切换「处理产物」就能检查某一张表切分后的正文。比如在「采集场次」中，码头、轮船靠泊和 35 分钟应该留在同一行。

![直连分块预览，六条场次和表头保留在同一段中](docs/vector-chunks.png)

可导入带文字层的 PDF、DOCX、PPTX、XLSX、XLS、CSV、Markdown 和 TXT。表格文件在本地先转成 XLSX 或 Markdown。扫描版 PDF 请先做 OCR。预览在本机完成，上传给知识库平台的文件由平台自行分块。

### 选择目标

**已有知识库平台**　选择 RAGFlow、Dify Classic、WeKnora 或 FastGPT，填写服务地址和密钥，点「选择已有…」。平台负责解析、向量化和索引，工作台记录每份文件的处理状态。

**已有数据库或搜索引擎**　选择下面的直连目标，填写集合名或索引名，再分别测试存储连接和嵌入服务。首次试用建议使用新名称。

| 目标 | 写入方式 | 部署条件 |
| --- | --- | --- |
| PostgreSQL + pgvector | 按文档在事务中替换片段 | PostgreSQL 启用 `vector` 扩展 |
| Elasticsearch、OpenSearch | 每份资料存成一条文档，按嵌套片段做余弦检索 | 索引和脚本查询权限，OpenSearch 需 k-NN 插件 |
| Qdrant、Milvus、ChromaDB | 新片段全部写入后再切换文档版本 | 可写集合，Milvus 使用 REST v2，ChromaDB 使用自托管 HTTP v2 |

![PostgreSQL 连接页，左边填写数据库地址和集合，右边填写嵌入接口和模型](docs/vector-connection.png)

直连时，文档片段和问题会发送到指定的嵌入服务。资料不能外发时，请使用本地服务。FastGPT 和 Milvus 目前只用模拟接口验证过，批量导入前请先在自己的部署上试一份文件。

[平台设置](docs/guide.md#选择目标) · [数据库连接示例](docs/vector-stores.md) · [各平台验证范围](docs/guide.md#验证与复现)

### 运行批次

在「运行批次」中检查重复文件和处理选项，选择「正式入库」。从「批次历史」按日期或目标找回一次任务，打开结果后可按文件名和工作表定位失败记录。

![批次历史示例，不同日期、目标和状态的任务分别列出](docs/batch-history.png)

## 检索实测

把上面的五份文件写入本机 ChromaDB 后，在「平台连接 → 试查知识库」中输入一个问题，并填写预期来源 `设备借用手册.md`。

> **归还录音设备前需要做什么？**
>
> 归还录音设备前，先把素材备份到项目目录，再核对备份文件数量。

这是[手册里的原话](examples/handbook/设备借用手册.md#归还)。工作台会显示原文、来源和排名，方便逐条核对。

![ChromaDB 实际试查结果，预期来源设备借用手册位于第一条，正文包含归还步骤](docs/retrieval.png)

**监听耳机放在哪儿？** 这次排第一的仍是借用手册，写有「二层编辑室」的库存表排在第二。如果应用只把第一个片段交给模型，它就看不到存放位置。

| 用同一批资料提问 | 预期来源 | 首次命中 |
| --- | --- | ---: |
| 归还录音设备前需要做什么？ | 设备借用手册 | 1 |
| 录音中有异常声音，交接时要记哪些信息？ | 外采任务 · 质检说明 | 2 |
| 监听耳机放在哪儿？ | 馆藏设备 | 2 |
| 如果到期还想继续借，应该怎么办？ | 预约问答 | 1 |
| 码头的采集安排了多少分钟？ | 外采任务 · 采集场次 | 1 |

这次用 `bge-small-zh-v1.5` 的量化版编码，5 道题中，3 道的预期来源排第一，另外 2 道排第二。**Hit@3 为 5/5，MRR@3 为 0.80**。这组结果只描述这批示例的来源排名，不能推算业务问答准确率。

[查看逐题原文与分数](docs/retrieval-example.json) · [用同一组问题复测](docs/evaluation.md#复测声音档案馆示例)

## 更新与重试

**下次只导入改过的文件。** 工作台按目标对比上次确认入库的版本。在「对比入库变更」里，可以把新增和修改过的文件另存为项目。无法读取的资料会单独列出。

![对比入库变更，借用手册已修改、预约问答未变、馆藏设备为新增文件](docs/source-changes.png)

**一篇文档只改了一段。** 直连存储会在来源、嵌入接口和模型一致时复用相同正文的向量。下面是同一份三段文档的[增量测试](docs/vector-stores.md#用三段文档验证重复入库)，修改时保持分段边界不变。

| 操作 | 重新计算 | 复用 |
| --- | ---: | ---: |
| 首次导入 | 3 段 | 0 段 |
| 第一段改一个字 | 1 段 | 2 段 |
| 原样再次导入 | 0 段 | 3 段 |

**上传中断了。** 工作台在本地保存 Dify、WeKnora 和 FastGPT 的上传回执，再次运行时可以续查进度。如果连接在收到文档 ID 前断开，请先核对远端是否已收到文件。RAGFlow 按配置的同名策略处理。[重试与重建规则](docs/guide.md#重复构建与失败恢复)

## 命令行

在项目根目录运行下面两条命令，即可在 Windows、macOS 或 Linux 上生成同一份离线报告。建议使用独立的 Python 环境。

```bash
python -m pip install -r requirements.txt
python build_kb.py --config examples/demo.yaml --bundle
```

打开 `examples/.runs/reports/preprocess_report.html` 查看处理明细。同目录的 `documents.zip` 里有五份文件和一份 `manifest.jsonl`。其中「质检说明」对应的记录如下。

```json
{
  "path": "documents/000002/外采任务_质检说明.md",
  "source": "外采任务.xlsx",
  "source_type": "excel_text",
  "sheet": "质检说明",
  "chunk_method": "naive"
}
```

已有自己的 RAG 应用时，可以直接用清单关联片段和工作表。[LangChain 与 LlamaIndex 读取示例](docs/frameworks.md)

配置好[目标和凭据](docs/guide.md#用命令行接入自己的知识库)后，将文件放入 `input_files/`。第一条命令只做本地检查，第二条会上传并等待 RAGFlow 完成解析。

```bash
python build_kb.py --config config.yaml --dry-run
python build_kb.py --config config.yaml --provider ragflow --wait
```

## 开发与反馈

从一张工作表跟到检索结果，可以按这个顺序读代码。

[工作表分类与导出](src/ragflow_kb_builder/excel_processor.py) → [平台上传与回执](src/ragflow_kb_builder/remote_build.py) 或 [直连向量写入](src/ragflow_kb_builder/vector_ingestion.py) → [来源匹配与排名](src/ragflow_kb_builder/evaluation.py)

发现问题时，请附上平台版本、复现步骤和一份脱敏的最小样例。批次报告可能含有本机路径和业务正文，请勿直接上传完整报告或密钥。

[提交问题](https://github.com/liuwhao/kb-builder/issues/new/choose) · [参与开发](CONTRIBUTING.md) · [构建 Windows EXE](docs/guide.md#windows-可执行文件) · [MIT 许可证](LICENSE) · [第三方组件](docs/third-party.md)
