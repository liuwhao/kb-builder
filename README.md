# <img src="src/ragflow_kb_builder/workbench-mark.png" width="36" alt=""> KB Builder

**简体中文** · [English](README.en.md)　 [![CI](https://github.com/liuwhao/kb-builder/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/liuwhao/kb-builder/actions/workflows/check.yml) [![Release](https://img.shields.io/github/v/release/liuwhao/kb-builder?color=873454&label=release)](https://github.com/liuwhao/kb-builder/releases/latest)

把一个文件夹里的 Excel、Word、PDF 等资料批量导入知识库。**导入前逐表预览，更新时只选改动过的文件，入库后用问题核对出处。**

[下载源码](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-source.zip) · [下载离线示例](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-demo.zip) · [支持的 10 个目标](#选择目标) · [使用手册](docs/guide.md) · [更新说明](https://github.com/liuwhao/kb-builder/releases/tag/v0.9.6)

![KB Builder 桌面工作台，左侧是本批资料，右侧预览所选工作表的行列](docs/workbench.png)

## 先跑一次离线示例

[《外采任务.xlsx》](examples/handbook/外采任务.xlsx) 里有三张表。第一张是场次清单，第二张写着录音质检要求，第三张还没排期。把它们一起导入，会得到什么？

| 工作表 | 处理结果 | 可以核对的内容 |
| --- | --- | --- |
| 采集场次 | 独立的 XLSX | 6 条记录，场次编号、地点、采集类型和时长各占一列 |
| 质检说明 | Markdown | “需要保留现场底噪吗？”和对应的处理说明在同一行 |
| 待排期 | 跳过 | 报告中保留工作表名和空表原因 |

**只看结果**　解压[离线示例](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-demo.zip)，打开 `preprocess_report.html`，搜索「外采任务」。不需要 Python、账号或 API 密钥。[查看批次截图](docs/batch-results.png)

**在 Windows 上运行**　安装带 Tk 的 Python 3.10 或更高版本，解压[完整源码](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-source.zip)。首次启动会联网安装依赖。

- 双击 `start-demo.cmd` 载入四份示例资料，选「跳过连接，离线打包」，再点「开始离线打包」。本批共生成五份文件。
- 双击 `start.cmd` 直接处理自己的文件。连接信息可以手动填写，桌面使用无需编辑 YAML。

<details>
<summary>用命令行运行同一批示例（Windows / macOS / Linux）</summary>

在解压后的项目根目录运行，建议使用独立的 Python 虚拟环境。

```bash
python -m pip install -r requirements.txt
python build_kb.py --config examples/demo.yaml --bundle
```

打开 `examples/.runs/reports/preprocess_report.html`。同目录的 `documents.zip` 包含处理后的文件和 `manifest.jsonl`，每行记录一个文件的来源和工作表。安装依赖后，离线打包只在本机处理资料。[示例配置](examples/demo.yaml) · [LangChain / LlamaIndex 读取示例](docs/frameworks.md)

</details>

## 选择目标

| 已有的服务 | 桌面「目标平台」 | 还需要什么 |
| --- | --- | --- |
| 知识库平台 | RAGFlow、Dify Classic、WeKnora、FastGPT | 服务地址、API 密钥、目标知识库。解析和索引由平台处理。[RAGFlow](docs/guide.md#选择目标) · [其他平台](docs/providers.md) |
| 搜索引擎 | Elasticsearch、OpenSearch | 索引名、读写与脚本查询权限、嵌入服务。[连接方法](docs/vector-stores.md) |
| 向量存储 | PostgreSQL（pgvector）、Qdrant、Milvus、ChromaDB | 数据库或集合、读写权限、嵌入服务。[连接方法](docs/vector-stores.md) |

直连存储时，工具在本机提取正文、切分片段，再把片段和查询发给指定的嵌入服务。扫描版 PDF 需要先做 OCR。FastGPT 和 Milvus 目前仅用模拟接口验证，建议先在自己的部署上试一份小文件。[各平台验证范围](docs/guide.md#验证与复现)

## 桌面入库

1. **资料工作区**　拖入文件夹或粘贴文本。选中 Excel，按 Enter 看原表，点「直连分块预览」看切分后的片段。[预览截图](docs/vector-chunks.png)
2. **平台连接**　选目标，填地址和凭据。直连数据库时分开测试存储和嵌入服务。首次使用请给一个新集合名或索引名。[连接截图](docs/vector-connection.png)
3. **运行批次**　先做运行前检查，再选「正式入库」。在「批次历史」中按文件名查找失败的工作表。[查看历史](docs/batch-history.png)

**怎样知道入库成功？** 把示例正式导入后，在「试查知识库」问「归还录音设备前需要做什么？」。打开命中片段，看看是否来自[设备借用手册](examples/handbook/设备借用手册.md)，有没有提到备份素材、核对文件数量。也可以一次提交一组问题，按预期来源统计 Hit@k 和 MRR@k。[检索评测](docs/evaluation.md)

**下周再导一次呢？** 用「对比入库变更」筛选新增和修改过的资料。直连存储会在同一来源与模型下复用未变的片段。用三段测试文档只改第一段中的一个字，第二轮只需重新计算一段，另外两段复用原向量。[变更截图](docs/source-changes.png) · [六轮更新记录](docs/vector-stores.md#用三段文档验证重复入库)

## 开发与反馈

[命令行配置](docs/guide.md#用命令行接入自己的知识库) · [中断后继续](docs/guide.md#重复构建与失败恢复) · [报告与退出码](docs/guide.md#运行产物) · [构建 Windows EXE](docs/guide.md#windows-可执行文件) · [参与开发](CONTRIBUTING.md)

遇到导入问题，可以[提交一份最小示例](https://github.com/liuwhao/kb-builder/issues/new/choose)，附上平台版本和出错的工作表。请先移除密钥、私人路径和业务正文。

[MIT 许可证](LICENSE) · [第三方组件](docs/third-party.md)
