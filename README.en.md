<p align="center">
  <img src="src/ragflow_kb_builder/workbench-mark.png" width="68" height="68" alt="">
</p>

<h1 align="center">KB Builder</h1>

<p align="center"><strong>Batch-import local files into a knowledge base and check what a search actually returns.</strong></p>

<p align="center">
  <a href="https://github.com/liuwhao/kb-builder/releases/tag/v0.9.6"><img alt="Release v0.9.6" src="https://img.shields.io/badge/release-v0.9.6-873454"></a>
  <a href="https://github.com/liuwhao/kb-builder/actions/workflows/check.yml"><img alt="CI" src="https://github.com/liuwhao/kb-builder/actions/workflows/check.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-49675b"></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong> &nbsp;·&nbsp;
  <a href="https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-source.zip">Download source</a> &nbsp;·&nbsp;
  <a href="https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-demo.zip">Offline demo</a> &nbsp;·&nbsp;
  <a href="#retrieval-check">Retrieval results</a>
</p>

KB Builder started as a way to track hundreds of files waiting for RAGFlow to finish parsing. It now handles a common problem with mixed folders of office documents. A workbook may contain inventory rows, instructions and an empty sheet. Each sheet needs its own treatment, and each search hit needs a source you can check.

Use the Chinese-language desktop app to inspect a batch or run the same pipeline from the CLI. Send files to a managed knowledge base, write chunks to your own store, or export a local ZIP with a source manifest.

![The desktop workbench shows the four sample files and six recording sessions in the selected Excel sheet](docs/workbench.png)

[Quickstart](#try-the-offline-example) · [10 destinations](#supported-targets) · [Updates and retries](#updates-and-retries) · [CLI](#command-line) · [Verification](#verification)

## Try the offline example

The [sound archive](examples/handbook/) has four synthetic files. No account, database or model is required for offline preparation.

- **Inspect the output.** Unzip the [offline demo](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-demo.zip), open `preprocess_report.html` in a browser and search for `外采任务`.
- **Run the Windows demo.** Install Python 3.10 or later with Tk, extract the [source ZIP](https://github.com/liuwhao/kb-builder/releases/download/v0.9.6/kb-builder-v0.9.6-source.zip) and double-click `start-demo.cmd`. The first launch downloads dependencies. Click **跳过连接，离线打包**, then **开始离线打包**.
- **Use your own files.** Double-click `start.cmd` to open an empty workbench. Drop in a folder or paste text. You can enter all connection details in the app.

### One workbook, three outcomes

| Sheet in [外采任务.xlsx](examples/handbook/外采任务.xlsx) | Output | What to check |
| --- | --- | --- |
| 采集场次 · Recording schedule | XLSX | Six rows retain their headings. The harbour session lasts 35 minutes. |
| 质检说明 · Quality checks | Markdown | Each question stays next to its instructions. |
| 待排期 · Pending | Skipped | The report records the sheet name and why it was skipped. |

The workbook, two CSV files and a handbook produce **five documents**. The sixth report row accounts for the empty sheet.

![Batch results show each sheet separately and explain why the quality checks became Markdown](docs/batch-results.png)

## Import your own documents

Select a workbook in **资料工作区** and open **直连分块预览** to see the local chunks. In this example, the harbour, the type of recording and its duration stay together in the same row.

![Local chunk preview with the original column headings and all six sessions](docs/vector-chunks.png)

You can import text PDFs, DOCX, PPTX, XLSX, XLS, CSV, Markdown and TXT. Spreadsheets are first prepared locally as XLSX or Markdown. Scans need OCR first. Managed knowledge platforms apply their own chunking rules.

### Supported targets

**Managed knowledge bases.** Select RAGFlow, Dify Classic, WeKnora or FastGPT under **平台连接**. Enter the endpoint and API key, then select a dataset. The platform handles parsing and indexing. KB Builder tracks each upload.

**Direct stores.** Supply a collection or index name and an OpenAI-compatible embedding endpoint. Test storage and embeddings separately. Use a fresh name for your first run.

| Destination | How updates work | Requirements |
| --- | --- | --- |
| PostgreSQL with pgvector | Replaces a document in one transaction | The `vector` extension |
| Elasticsearch, OpenSearch | Replaces one document with nested passages and scores them by cosine similarity | Index and script permissions, plus k-NN for OpenSearch |
| Qdrant, Milvus, ChromaDB | Publishes a new revision after writing its chunks | Writable collections, REST v2 for Milvus, self-hosted HTTP v2 for ChromaDB |

![The connection form separates PostgreSQL and embedding credentials](docs/vector-connection.png)

Direct ingestion sends text and queries to the embedding service you select. Use a local endpoint if the documents must stay on your machine. FastGPT and Milvus have only been tested with simulated APIs. Check one file on your deployment before uploading a full batch.

Under **运行批次**, check duplicates and select **正式入库** to write to your destination. **批次历史** opens prior runs, their files and any failed sheets.

![Batch history with target, date and run status](docs/batch-history.png)

## Retrieval check

After indexing the five documents in a local ChromaDB collection, we asked **归还录音设备前需要做什么？** (“What should I do before returning the recorder?”). The first hit was the [loan handbook](examples/handbook/设备借用手册.md). It says to back up the recordings and verify the file count.

![A real query showing the loan handbook as the first hit, its score and the original passage](docs/retrieval.png)

For **“Where are the monitoring headphones?”**, the same handbook ranked first. The inventory row with the actual location, the second-floor editing room, ranked second. A system that passes only the top hit to a model would miss that row.

| Question translated from the Chinese test set | Expected source | First matching rank |
| --- | --- | ---: |
| What should I do before returning the recorder? | Loan handbook | 1 |
| What should I record when handing over audio with anomalies? | Quality checks | 2 |
| Where are the monitoring headphones? | Inventory | 2 |
| How can I keep the equipment past the due date? | Booking FAQ | 1 |
| How long is the harbour session? | Recording schedule | 1 |

Using quantized `bge-small-zh-v1.5` and ChromaDB 1.5.9, three expected sources ranked first and two ranked second. **Hit@3 was 5/5 and MRR@3 was 0.80** on these five examples. These metrics measure source retrieval only. [Full report with scores and text](docs/retrieval-example.json) · [Test questions and configuration](examples/chroma.yaml)

## Updates and retries

**对比入库变更** compares files with previously confirmed imports for the selected target. Save new and changed files as a separate project. Unreadable sources are flagged separately.

![Comparison showing a changed handbook, a new file, an unchanged file and a missing file](docs/source-changes.png)

Direct stores can reuse unchanged passages from the same source and embedding configuration. With a three-chunk document, a single edit inside chunk one resulted in one new embedding and two reused vectors. The unchanged rerun reused all three. [Six-step test](docs/vector-stores.md#用三段文档验证重复入库)

Dify, WeKnora and FastGPT keep confirmed upload receipts. If the connection dropped before the document ID arrived, check the remote dataset before retrying. RAGFlow follows the configured filename policy.

## Command line

From the project root in a Python virtual environment, run the offline example on Windows, macOS or Linux.

```bash
python -m pip install -r requirements.txt
python build_kb.py --config examples/demo.yaml --bundle
```

Open `examples/.runs/reports/preprocess_report.html`. Inside the adjacent `documents.zip`, a line in `manifest.jsonl` links each output back to its source file and sheet.

```json
{"path":"documents/000002/外采任务_质检说明.md","source":"外采任务.xlsx","source_type":"excel_text","sheet":"质检说明","chunk_method":"naive"}
```

[Read the bundle in LangChain or LlamaIndex](docs/frameworks.md). To use a remote target, copy [config.yaml.example](config.yaml.example) to `config.yaml` and [.env.example](.env.example) to `.env`. Configure the target and put documents in `input_files/`. The second command below uploads them.

```bash
python build_kb.py --config config.yaml --dry-run
python build_kb.py --config config.yaml --provider ragflow --wait
```

To run the five-question check, configure [examples/chroma.yaml](examples/chroma.yaml) from the main branch with your ChromaDB v2 server, an empty collection and a running embedding endpoint. Run `python build_kb.py --config examples/chroma.yaml --wait --retrieval-test` and open `examples/.runs/chroma/reports/retrieval_report.json`. Model weights and services are separate from the source package.

## Verification

To follow a document through the code, start with sheet preparation, then follow the appropriate destination and inspect how each question is scored. [Workbook preparation](src/ragflow_kb_builder/excel_processor.py) · [Remote jobs and receipts](src/ragflow_kb_builder/remote_build.py) · [Vector ingestion and reuse](src/ragflow_kb_builder/vector_ingestion.py) · [Retrieval scoring](src/ragflow_kb_builder/evaluation.py)

```bash
python -m unittest discover -s tests -v
python scripts/benchmark_local.py
```

| Scope | Evidence |
| --- | --- |
| Managed knowledge APIs | Loopback HTTP services and recorded response shapes exercise multipart upload, polling, partial failure, and retrieval. Check one document on your deployment to validate its version, permissions, and parser settings. [RAGFlow CLI test](tests/test_ragflow_cli.py) · [Dify / WeKnora / FastGPT tests](tests/test_remote_build.py) |
| Direct vector stores | The six-step CLI test has run against pgvector, Qdrant, Elasticsearch, OpenSearch and ChromaDB using deterministic local embeddings. Milvus has [mock service tests](tests/test_additional_stores.py) and an optional live test. A three-chunk document yields three new chunks on first import, one new and two reused after a controlled edit, and three reused on an unchanged import. A separate smoke check used a real embedding model with two English documents. [Incremental CLI test](tests/test_vector_incremental_cli.py) · [Database and model verification](docs/vector-stores.md) |
| Local pipeline and desktop | The benchmark creates 1,000 Markdown files and 100 CSVs, times local preparation, ZIP export, and report writing, then verifies the exported content. Tk tests drive the actual workbench controls. The configured CI matrix includes Windows and Ubuntu. [Benchmark script](scripts/benchmark_local.py) · [Desktop tests](tests/test_desktop_workbench.py) · [Workflow](.github/workflows/check.yml) |

## Build the Windows executable

```powershell
.\build_exe.ps1 -InstallDeps -Clean
.\dist\ragflow-kb-builder.exe --config examples/demo.yaml --bundle
```

Use the public sample files for screenshots and issue reports. Local projects can contain absolute paths and pasted text. Batch reports can contain filenames, retrieved passages, and business data. [Contributing and reporting issues](CONTRIBUTING.md)

The project code is available under the MIT License. The Windows distribution includes third-party components with their own terms. [Project license](LICENSE) · [Third-party notices](docs/third-party.md)
