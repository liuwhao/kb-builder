# 接入 Dify、WeKnora 与 FastGPT

工具会向已有知识库写入文档。先在目标平台完成模型配置，并用一份小文件确认该知识库可以正常生成可检索的分块。向量计算和存储由目标平台负责。批处理工具负责准备文件、提交上传和记录解析结果。

## Dify Classic Knowledge Base

1. 在 Dify 的「知识库」中创建或选择经典文档知识库，配置可用的文本嵌入模型，并启用 API 访问。选用高质量索引以生成向量。
2. 从知识库页面 URL 的 `/datasets/` 后复制 ID。在「服务 API」页创建有权访问该库的知识库 API Key，并复制 API 地址。
3. 在 `config.yaml` 设置 `provider: dify`，在同目录的 `.env` 填入下列三项。自托管实例的地址应包含服务 API 前缀。

```dotenv
DIFY_BASE_URL=https://api.dify.ai/v1
DIFY_DATASET_ID=your-dataset-id
DIFY_API_KEY=your-knowledge-base-api-key
```

适配器按文件发送 `POST /datasets/{dataset_id}/document/create-by-file`，使用 `high_quality` 索引和自动分段。每次上传都会返回文档 ID 和批次号。轮询通过 `GET /datasets/{dataset_id}/documents/{batch}/indexing-status` 查询该文档，直到其状态为 `completed`。经济型索引、需运行自定义工作流的知识流水线与 Agent Knowledge Base 使用其他配置或接口。 [知识库类型与密钥](https://docs.dify.ai/en/api-reference/guides/knowledge-base-api) · [文件上传](https://docs.dify.ai/en/api-reference/documents/create-document-by-file) · [索引状态](https://docs.dify.ai/en/api-reference/documents/get-document-indexing-status)

## WeKnora 文档知识库

1. 在 WeKnora 创建文档知识库，启用向量索引，配置嵌入模型和文档解析服务。
2. 复制知识库 ID，创建能向该库写入文件并读取状态的 API Key。启用权限范围管理的版本需要 `ingest` 和 `retrieve`，并将目标库纳入可访问范围。
3. 在 `config.yaml` 设置 `provider: weknora`，在同目录的 `.env` 填写以下配置。地址填写后端入口，适配器会追加 `/api/v1`。

```dotenv
WEKNORA_BASE_URL=http://localhost:8080
WEKNORA_DATASET_ID=your-knowledge-base-id
WEKNORA_API_KEY=your-api-key
```

适配器使用 `X-API-Key` 调用 `POST /api/v1/knowledge-bases/{id}/knowledge/file`。WeKnora 按知识库自己的分块与索引设置处理文件，适配器通过 `GET /api/v1/knowledge/{id}` 追踪状态。`finalizing` 表示后处理仍在运行，`completed` 才计为完成。 [上传接口与权限](https://github.com/Tencent/WeKnora/blob/main/website-docs/04-api/02-api-knowledge.md) · [文档解析状态机](https://github.com/Tencent/WeKnora/blob/main/website-docs/02-architecture/03-document-pipeline.md)

## FastGPT 普通知识库

在「平台连接」选择 FastGPT，填写服务根地址（例如 `http://localhost:3000`，不加 `/api`）和系统 API 密钥。「选择已有…」显示根目录中的普通知识库。若目标在文件夹内，可直接粘贴知识库 ID。先点「测试连接」确认读取权限，再用一份小文件检查上传和分块。

命令行使用 `--provider fastgpt`，在 `.env` 中填写 `FASTGPT_BASE_URL`、`FASTGPT_DATASET_ID` 和 `FASTGPT_API_KEY`。工具以 `chunk` 模式上传，按返回的集合 ID 查询训练状态。暂停、训练出错或结束后索引数为零时，先检查平台的处理记录。已用本地模拟服务测试上传、续查和检索，部署时请核对[知识库 API](https://doc.fastgpt.io/openapi/dataset) 和[集合详情](https://doc.fastgpt.io/openapi/reference/dataset-collection/detail)。

## Excel 入库与检索抽检

分类为表格的工作表会上传为独立的 XLSX，分类为文本的工作表会上传为 Markdown。Dify 经典知识库支持解析 XLSX，并受实例的单文件大小限制。WeKnora 的文档上传接口接受 XLSX，解析取决于部署时启用的引擎。预处理后的工作表用于内容检索，原工作簿中的样式、图表与宏等版面信息请从原件查看。 [Dify 本地文件](https://docs.dify.ai/en/self-host/use-dify/knowledge/create-knowledge/import-text-data/readme) · [WeKnora 文件类型及解析引擎](https://github.com/Tencent/WeKnora/blob/main/website-docs/02-architecture/03-document-pipeline.md)

开启 `retrieval_test.enabled`，在 `retrieval_test.questions` 填写能定位到文档具体内容的问题。例如，导入值班手册后可以询问「夜间值班交接需要登记哪些字段？」。每条命中记录给出分块正文、平台提供的分数、文档 ID、文档名和分块 ID。将返回段落与已知答案核对，可以同时检查表格清洗、分块和索引是否保留了信息。

- Dify 调用目标库的 `/datasets/{dataset_id}/retrieve` 并沿用该库的检索和重排配置。报告保留前 `top_k` 条，实际返回数量也受库内召回上限和分数阈值影响。 [Dify 检索接口](https://docs.dify.ai/en/api-reference/knowledge-bases/retrieve-chunks-from-a-knowledge-base-test-retrieval)
- WeKnora 使用目标库的 `POST /api/v1/knowledge-bases/{id}/hybrid-search`，将 `top_k` 作为 `match_count`，按返回顺序记录混合召回结果。部署版本需支持该 POST 路由。请求限定目标知识库，从中检索所有可见文档，包括先前上传的内容。 [WeKnora 混合检索](https://github.com/Tencent/WeKnora/blob/main/website-docs/04-api/02-api-knowledge.md)

## 排查一次导入

| 现象 | 核对项 |
| --- | --- |
| 401、403 | 检查知识库 ID、密钥类型、知识库权限范围，以及平台配额。 |
| 404、重定向或返回 HTML | 检查后端地址。Dify 的地址包含 `/v1`，WeKnora 的地址由工具追加 `/api/v1`。 |
| WeKnora 返回 409 | 服务端发现重复文件。核对已有文档的来源和解析状态，再决定是否重新导入。 |
| 上传连接中断或服务端 5xx | 根据文件名在目标知识库核对远端是否已接收。此时自动重发可能生成第二份文档。 |
| 已提交，长期等待或索引报错 | 在平台控制台检查对应文档、解析任务、模型凭据和配额。获取状态遇到连接错误、429 或 5xx 时，工具会再次查询，连续三次失败后返回错误。 |

平台接口测试使用离线响应样本和本地模拟服务。它们检查了实际生成的 multipart 请求、鉴权头、回执字段、解析状态和失败分支。部署时应使用你的服务版本验证单文件入库和一次检索，再扩大批量规模。
