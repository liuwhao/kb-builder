# <img src="src/ragflow_kb_builder/workbench-mark.png" width="32" height="32" alt=""> KB Builder · Document ingestion and retrieval evaluation

[简体中文](README.md) · **English**　 |　[Supported targets](#supported-targets) · [Verification](#verification) · [Contributing](CONTRIBUTING.md)

KB Builder imports local files into RAGFlow, Dify Classic, WeKnora or FastGPT. For direct ingestion it chunks documents locally and writes to PostgreSQL with pgvector, Qdrant, Elasticsearch, OpenSearch, Milvus or ChromaDB. The workbench and CLI share the same preparation pipeline.

A single workbook can contain both inventory rows and written instructions. KB Builder prepares each sheet separately, records its source, and lets you inspect the result. After indexing, ask a question with a known source to see whether the expected document actually appears in the retrieved passages.

FastGPT, Elasticsearch, OpenSearch, Milvus and ChromaDB are available in this source tree. The v0.9.2 downloads below predate these additions. See [verification](#verification) for test coverage.

## Try the offline example

Use [`start.cmd`](start.cmd) on Windows to open an empty workbench for your own files.

**For the Windows demo**, install Python 3.10 or later with Tk support, extract the source archive, then double-click **[start-demo.cmd](start-demo.cmd)**. The first launch requires internet access to install dependencies. The workbench opens with four sound-archive files. Click **跳过连接，离线打包** (skip connection), then **开始离线打包** (build the local bundle). [Download the v0.9.2 source archive](https://github.com/liuwhao/kb-builder/releases/download/v0.9.2/kb-builder-v0.9.2-source.zip)

**To inspect the report**, extract the demo archive and open `preprocess_report.html` in your browser. No Python installation is required. [Download the v0.9.2 offline demo](https://github.com/liuwhao/kb-builder/releases/download/v0.9.2/kb-builder-v0.9.2-demo.zip)

**From the command line**, run the following from the repository root. Once the dependencies are installed, the demo runs locally without a database, model, or platform account.

```bash
python -m pip install -r requirements.txt
python build_kb.py --config examples/demo.yaml --bundle
```

Open **`examples/.runs/reports/preprocess_report.html`**. The four fictional sound-archive files produce **five documents and one skipped sheet**. Search for `外采任务` to see how three sheets from the same workbook were handled. [Demo files](examples/handbook/) · [Demo configuration](examples/demo.yaml) · [Actual offline batch result](docs/batch-results.png)

| Sheet | Result |
| --- | --- |
| 采集场次 (field sessions) | A separate XLSX preserves session IDs, locations, and durations in columns. |
| 质检说明 (quality checks) | The instructions become Markdown with the original sheet name in the manifest. |
| 待排期 (awaiting scheduling) | The report records the empty sheet and why it was skipped. |

The same directory contains `documents.zip` with the five artifacts and their relative paths in `manifest.jsonl`. To launch the Chinese-language desktop sample from an existing Python environment, run `python build_kb.py --gui-demo`.

![Chinese desktop workbench showing an Excel source, its original rows, and its processing settings](docs/workbench.png)

## Supported targets

| Destination | What to prepare | What KB Builder does |
| --- | --- | --- |
| RAGFlow | A service URL, an API key, a dataset name, and a configured embedding model | Reuses or creates a dataset, applies document-level parser settings, starts batch parsing, polls status, and retrieves passages |
| Dify Classic | An existing classic knowledge base with high-quality indexing and a knowledge-base API key | Uploads documents, stores indexing receipts, polls each batch, and retrieves from the selected dataset |
| WeKnora | A document knowledge base and an API key with ingest and retrieval access | Uploads files, follows parsing and post-processing, and runs hybrid search |
| FastGPT | A standard dataset and a system API key | Lists datasets, uploads local files, checks training progress and retrieves passages |
| Elasticsearch | Index creation and script access, plus an embeddings endpoint | Replaces all nested chunks in a single document write and ranks them by cosine similarity |
| OpenSearch | The k-NN plugin and an embeddings endpoint | Stores nested vectors and ranks passages with a scoring script |
| Milvus | REST v2, the default database and an embeddings endpoint | Publishes a revision after all chunk batches succeed |
| ChromaDB | Self-hosted HTTP v2, default tenant and database, and an embeddings endpoint | Creates a cosine collection, reuses embeddings and returns source passages |
| PostgreSQL + pgvector | A writable database with the `vector` extension and an embeddings endpoint | Extracts and chunks text, publishes each document in a transaction, and searches by cosine distance |
| Qdrant | A Qdrant service with collection access and an embeddings endpoint | Writes versioned chunks, publishes the current document revision, and returns source-linked hits |
| LangChain / LlamaIndex | A generated ZIP and the corresponding optional Python library | Reads the bundle as native `Document` objects. Your application then handles chunking, embedding, and indexing |

RAGFlow defaults to the 0.x API. Set `ragflow.api_version: "1.0"` when using the supported 1.0 built-in parser configuration. Dify Classic, WeKnora and FastGPT use the parsing and indexing settings on their respective servers. Other applications can consume the bundle directly. [Dify / WeKnora / FastGPT configuration (Chinese)](docs/providers.md) · [Framework reader examples](docs/frameworks.md)

## Import your own documents

**Desktop.** Run `python build_kb.py --gui` for an empty workbench. To create a standalone Windows executable, use the build script included in this repository. [Build instructions](#build-the-windows-executable)

1. **资料工作区 — Sources.** Add files, a folder, or pasted text. Select a row to inspect it, or press Enter for a larger preview. The project menu can save source references and pasted notes for later.
2. **平台连接 — Connection.** Choose a platform and enter its endpoint and target. For pgvector, **分项填写…** builds the connection URI from host, port, database, and user. Store and embedding credentials have separate fields. Windows can save credentials with user-scoped DPAPI when explicitly requested.
3. **运行批次 — Run.** Choose **离线打包** to prepare a local bundle or **正式入库** to submit documents. The workbench keeps each run in its own folder. In **批次历史** (batch history), open a run to follow a report row back to its source sheet and output artifact.

Direct vector targets send extracted passages and queries to the configured OpenAI-compatible embeddings service. **测试存储连接** checks the store with a read-only probe. **测试嵌入** sends a short test string to the model and reports its dimension. Use a local model endpoint to keep embedding calls on your machine. Text-layer PDFs are supported for direct ingestion. Scanned pages need OCR first. [Vector-store setup and limits (Chinese)](docs/vector-stores.md) · [PostgreSQL connection screenshot](docs/vector-connection.png)

**CLI.** To create your first configuration, copy the two templates. On macOS or Linux use `cp` in place of `Copy-Item`.

```powershell
Copy-Item config.yaml.example config.yaml
Copy-Item .env.example .env
```

Set credentials and endpoints in `.env`, configure a target dataset or collection, then place files in `input_files/`. Paths are resolved relative to the YAML file. A process environment variable overrides a value in the adjacent `.env`, which in turn overrides YAML.

```bash
python build_kb.py --config config.yaml --dry-run
python build_kb.py --config config.yaml --provider ragflow --wait
```

Use `--provider elasticsearch` for Elasticsearch. Run `python build_kb.py --help` to see all supported targets. Direct vector backends also need the `embedding` section in the configuration. To evaluate retrieval after indexing, add labeled questions under `retrieval_test` and run with `--wait --retrieval-test`. [Configuration template](config.yaml.example) · [Environment template](.env.example) · [Evaluation examples](docs/evaluation.md)

## What to inspect after a run

Once the demo has been indexed on a target, try the question **归还录音设备前需要做什么？** (“What should I do before returning the recorder?”). The expected source is the equipment loan handbook. Use its indexed document name or ID from the batch report, then open the matching passage and check whether it says to back up the recordings and verify the number of files. The CLI demo configuration includes this question and its expected filename. [Original passage](examples/handbook/设备借用手册.md)

| Question | Where to look |
| --- | --- |
| What exactly would my vector store receive? | **直连分块预览** previews up to eight actual chunks per prepared artifact and reports the total count. It uses the same chunker as direct ingestion. [Excel chunk preview](docs/vector-chunks.png) |
| Which sources need attention? | **对比入库变更** compares the current queue against locally confirmed publications for the chosen target. Save all new and changed items as a separate project. [Source comparison](docs/source-changes.png) |
| Did my question retrieve the right document? | **试查知识库** returns ranked passages, scores, and sources. The CLI writes per-question evidence and aggregate Hit@k and MRR@k to `reports/retrieval_report.json` for labeled questions. [Scoring details](docs/evaluation.md) |
| Can I resume after an interrupted upload? | Dify, WeKnora and FastGPT keep confirmed receipts in `reports/receipts.sqlite3`. If the server might have received an upload but no document ID was returned, inspect the remote knowledge base before resubmitting. [Failure and recovery examples](docs/providers.md) |

The CLI writes HTML, JSON, and XLSX reports. Reuse `--skip-preprocess` for already prepared artifacts. RAGFlow checks remote filenames for duplicates. With `--rebuild`, its configured `overwrite` strategy deletes an existing document of the same name first. Direct vector stores reuse unchanged chunks for the same source and model configuration, or re-embed all selected chunks with `--rebuild`. Separate the output directories when retaining several CLI runs. [Sample HTML report](docs/report-preview.png) · [Three-chunk incremental update](docs/vector-stores.md#用三段文档验证重复入库)

## Verification

To follow a document through the code, start with sheet preparation, then follow the appropriate destination and inspect how each question is scored. [Workbook preparation](src/ragflow_kb_builder/excel_processor.py) · [Remote jobs and receipts](src/ragflow_kb_builder/remote_build.py) · [Vector ingestion and reuse](src/ragflow_kb_builder/vector_ingestion.py) · [Retrieval scoring](src/ragflow_kb_builder/evaluation.py)

```bash
python -m unittest discover -s tests -v
python scripts/benchmark_local.py
```

| Scope | Evidence |
| --- | --- |
| Managed knowledge APIs | Loopback HTTP services and recorded response shapes exercise multipart upload, polling, partial failure, and retrieval. Check one document on your deployment to validate its version, permissions, and parser settings. [RAGFlow CLI test](tests/test_ragflow_cli.py) · [Dify / WeKnora adapter tests](tests/test_providers.py) |
| Direct vector stores | The six-step CLI test has run against pgvector, Qdrant, Elasticsearch, OpenSearch and ChromaDB using deterministic local embeddings. Milvus has [mock service tests](tests/test_additional_stores.py) and an optional live test. A three-chunk document yields three new chunks on first import, one new and two reused after a controlled edit, and three reused on an unchanged import. A separate smoke check used a real embedding model with two English documents. [Incremental CLI test](tests/test_vector_incremental_cli.py) · [Database and model verification](docs/vector-stores.md) |
| Local pipeline and desktop | The benchmark creates 1,000 Markdown files and 100 CSVs, times local preparation, ZIP export, and report writing, then verifies the exported content. Tk tests drive the actual workbench controls. The configured CI matrix includes Windows and Ubuntu. [Benchmark script](scripts/benchmark_local.py) · [Desktop tests](tests/test_desktop_workbench.py) · [Workflow](.github/workflows/check.yml) |

## Build the Windows executable

```powershell
.\build_exe.ps1 -InstallDeps -Clean
.\dist\ragflow-kb-builder.exe --config examples/demo.yaml --bundle
```

Use the public sample files for screenshots and issue reports. Local projects can contain absolute paths and pasted text. Batch reports can contain filenames, retrieved passages, and business data. [Contributing and reporting issues](CONTRIBUTING.md)

The project code is available under the MIT License. The Windows distribution includes third-party components with their own terms. [Project license](LICENSE) · [Third-party notices](docs/third-party.md)
