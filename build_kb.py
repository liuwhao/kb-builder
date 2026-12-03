"""Command-line entrypoint for one-click RAGFlow knowledge base builds."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Iterable

from tqdm import tqdm
from filelock import FileLock, Timeout


PROJECT_ROOT = Path(__file__).resolve().parent
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ragflow_kb_builder import __version__
from ragflow_kb_builder.config import PROVIDER_NAMES, VECTOR_PROVIDERS, AppConfig, ConfigError, load_config
from ragflow_kb_builder.preparation import prepare_source
from ragflow_kb_builder.file_scanner import DOCUMENT_SUFFIXES, scan_files
from ragflow_kb_builder.logger import setup_logger
from ragflow_kb_builder.ragflow_client import RAGFlowClient, RAGFlowCriticalError
from ragflow_kb_builder.report import BuildReport, save_retrieval_report
from ragflow_kb_builder.utils import ProcessedItem, ambiguous_remote_names, ensure_dir
from ragflow_kb_builder.artifacts import export_bundle
from ragflow_kb_builder.manifest import PreparedManifest
from ragflow_kb_builder.remote_build import build_remote


logger = logging.getLogger("ragflow_kb_builder.build")


def _runtime_base_dir() -> Path:
    """Return the executable directory when frozen, otherwise the project root."""

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return PROJECT_ROOT


def _resolve_config_path(config_arg: str) -> Path:
    """Resolve config path, supporting double-click exe runs from dist/."""

    raw = Path(config_arg)
    if raw.is_absolute() or raw.exists() or config_arg not in {"./config.yaml", ".\\config.yaml", "config.yaml"}:
        return raw

    runtime_dir = _runtime_base_dir()
    candidates = [
        Path.cwd() / "config.yaml",
        runtime_dir / "config.yaml",
        runtime_dir.parent / "config.yaml",
        PROJECT_ROOT / "config.yaml",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return raw


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KB Builder · 文档批量入库与检索（RAGFlow、Dify、WeKnora、PostgreSQL、Qdrant）")
    parser.add_argument("--version", action="version", version=f"KB Builder {__version__}")
    parser.add_argument("--source-manifest", type=Path, help=argparse.SUPPRESS)
    desktop = parser.add_mutually_exclusive_group()
    desktop.add_argument("--gui", action="store_true", help="打开桌面工作台，可用 --provider 直接打开目标连接页")
    desktop.add_argument("--gui-demo", action="store_true", help="在工作台中载入演示资料，默认离线打包")
    parser.add_argument("--provider", choices=PROVIDER_NAMES, help="选择知识库平台或直接写入向量数据库")
    parser.add_argument("--bundle", action="store_true", help="离线导出 ZIP 文档包及 JSONL 清单，输出至报告目录")
    parser.add_argument("--input_dir", "--input-dir", type=str, default=None, help="Raw input directory.")
    parser.add_argument("--config", type=str, default="./config.yaml", help="Path to config.yaml.")
    parser.add_argument("--dry_run", "--dry-run", action="store_true", help="只运行本地预处理和报告")
    parser.add_argument("--rebuild", action="store_true", help="直连向量库重新计算全部选中片段，Dify 和 WeKnora 重新提交，RAGFlow 按配置处理重名")
    parser.add_argument("--skip_preprocess", "--skip-preprocess", action="store_true", help="直接读取已处理目录")
    parser.add_argument("--parse_batch_size", "--parse-batch-size", type=int, help="每批触发 RAGFlow 解析的文档数")
    poll = parser.add_mutually_exclusive_group()
    poll.add_argument("--wait", action="store_true", help="等待远端解析结束")
    poll.add_argument("--no-wait", action="store_true", help="提交解析后立即生成报告")
    parser.add_argument("--retrieval_test", "--retrieval-test", action="store_true", help="解析后执行检索验证并导出证据")
    args = parser.parse_args()
    if args.gui or args.gui_demo:
        switches = {arg.split("=")[0] for arg in sys.argv[1:] if arg.startswith("-")}
        if switches - {"--gui", "--gui-demo", "--provider"}:
            parser.error("桌面模式可搭配 --provider 选择目标，其他运行选项请在工作台内填写。")
    return args


def _batch(items: list[str], size: int) -> Iterable[list[str]]:
    size = max(1, size)
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _ensure_runtime_dirs(config: AppConfig) -> None:
    root = config.paths.processed_dir.resolve()
    for group in ("documents", "word", "excel_table", "excel_text", "skipped"):
        directory = root / group
        if directory.resolve() != directory:
            raise ConfigError(f"Processed group points outside its designated directory: {directory}")
        ensure_dir(directory)
    ensure_dir(config.paths.report_dir)
    ensure_dir(config.paths.log_dir)


def _processed_item_from_file(path: Path, config: AppConfig) -> ProcessedItem | None:
    if path.name.startswith(".") or path.name.startswith("~$") or not path.is_file() or path.resolve() != path:
        return None

    try:
        relative = path.relative_to(config.paths.processed_dir).as_posix()
    except ValueError:
        relative = path.name

    group = Path(relative).parts[0]
    if group == "excel_table" and path.suffix.lower() == ".xlsx":
        source_type = "excel_table"
        chunk_method = config.excel.table_chunk_method
        parser_config = config.excel.parser_config_table
    elif group == "excel_text" and path.suffix.lower() == ".md":
        source_type = "excel_text"
        chunk_method = config.excel.text_chunk_method
        parser_config = config.excel.parser_config_text
    elif group == "word" and path.suffix.lower() in {".docx", ".md"}:
        source_type = "word"
        chunk_method = config.word.chunk_method
        parser_config = config.word.parser_config
    elif group == "documents" and path.suffix.lower() in DOCUMENT_SUFFIXES:
        source_type = "document"
        chunk_method = "presentation" if path.suffix.lower() == ".pptx" else config.ragflow.default_chunk_method
        parser_config = {}
    else:
        return None

    return ProcessedItem(
        original_path=str(path),
        processed_path=str(path),
        source_type=source_type,
        classification=source_type,
        classification_reason="Loaded from processed directory because --skip_preprocess was used",
        chunk_method=chunk_method,
        parser_config=parser_config,
        status="processed",
        meta_fields={
            "original_path": relative,
            "processed_path": str(path),
            "source_type": source_type,
        },
    )


def collect_processed_files(config: AppConfig) -> list[ProcessedItem]:
    """Collect files already prepared in processed/ for direct upload."""

    items: list[ProcessedItem] = []
    for subdir in ("word", "excel_table", "excel_text", "documents"):
        root = config.paths.processed_dir / subdir
        if not root.exists():
            continue
        scanned, _ = scan_files(root)
        for file in scanned:
            item = _processed_item_from_file(file.path, config)
            if item:
                items.append(item)
    return items


def preprocess_inputs(config: AppConfig, report: BuildReport, manifest: PreparedManifest,
                      origins: dict) -> list[tuple[int, ProcessedItem]]:
    """Scan and preprocess input files, returning report indexes for upload candidates."""

    limit = config.scan.max_file_mb
    scanned_files, skipped_files = scan_files(config.paths.input_dir, max_file_bytes=int(limit * 1024**2) if limit else None,
                                             exclude_patterns=config.scan.exclude_patterns)
    if scanned_files and config.upload.clean_processed_before_run:
        manifest.clean()
    report.set_scan_summary(
        {
            "total_file_count": len(scanned_files) + len(skipped_files),
            "word_file_count": sum(1 for item in scanned_files if item.file_type == "word"),
            "excel_file_count": sum(1 for item in scanned_files if item.file_type == "excel"),
            "csv_file_count": sum(1 for item in scanned_files if item.file_type == "csv"),
            "document_file_count": sum(1 for item in scanned_files if item.file_type == "document"),
            "skipped_scan_count": len(skipped_files),
        }
    )
    for skipped in skipped_files:
        report.add_skipped_scanned_file(skipped)

    candidates: list[tuple[int, ProcessedItem]] = []
    logger.info("Scanned %s supported files and %s skipped files.", len(scanned_files), len(skipped_files))

    for scanned in tqdm(scanned_files, desc="Preprocess", unit="file"):
        origin = origins.get(scanned.relative_path, {})
        try:
            results = prepare_source(scanned, config.paths.processed_dir, config.word, config.excel,
                                     config.ragflow.default_chunk_method)

            for item in results:
                if origin:
                    item.original_path = origin["original_path"]
                    item.meta_fields["original_path"] = origin["source"]
                    item.meta_fields["original_file"] = origin["name"]
                record = item.to_record()
                if origin:
                    record["display_source"] = origin.get("display_source", origin["name"])
                index = report.add_record(record)
                if item.status == "processed" and item.processed_path:
                    candidates.append((index, item))
        except Exception as exc:
            logger.exception("Unexpected preprocess failure for %s", scanned.path)
            item = ProcessedItem(
                original_path=origin.get("original_path", str(scanned.path)),
                processed_path=None,
                source_type=scanned.file_type,
                status="failed",
                error_message=str(exc),
            )
            report.add_record(item.to_record())

    manifest.save(candidates)
    return candidates


def load_or_preprocess(config: AppConfig, report: BuildReport, skip_preprocess: bool,
                       origins: dict | None = None) -> list[tuple[int, ProcessedItem]]:
    manifest = PreparedManifest(config.paths.processed_dir)
    if not skip_preprocess:
        return preprocess_inputs(config, report, manifest, origins or {})

    items = [manifest.restore(item) for item in collect_processed_files(config)]
    report.set_scan_summary(
        {
            "total_file_count": len(items),
            "word_file_count": sum(1 for item in items if item.source_type == "word"),
            "excel_file_count": sum(1 for item in items if item.source_type in {"excel_table", "excel_text"}),
            "csv_file_count": 0,
            "skipped_scan_count": 0,
        }
    )
    candidates: list[tuple[int, ProcessedItem]] = []
    for item in items:
        index = report.add_record(item.to_record())
        candidates.append((index, item))
    logger.info("Loaded %s preprocessed files from %s.", len(items), config.paths.processed_dir)
    return candidates


def _dataset_id(dataset: dict[str, Any]) -> str:
    value = dataset.get("id") or dataset.get("dataset_id") or dataset.get("kb_id")
    if not value:
        raise RAGFlowCriticalError(f"Cannot determine dataset id from response: {dataset}")
    return str(value)


def check_upload_names(candidates: list[tuple[int, ProcessedItem]], report: BuildReport) -> list[tuple[int, ProcessedItem]]:
    ambiguous = ambiguous_remote_names(item for _, item in candidates)
    accepted = []
    for index, item in candidates:
        if Path(item.processed_path).name.casefold() in ambiguous:
            report.update_record(index, upload_status="upload_failed", error_message="多个产物使用同一远端文件名，请重命名源文件再导入。")
        else:
            accepted.append((index, item))
    return accepted


def upload_and_parse(
    config: AppConfig,
    report: BuildReport,
    candidates: list[tuple[int, ProcessedItem]],
    rebuild: bool,
) -> tuple[str, list[str]]:
    """Upload processed files, configure documents, and trigger parsing."""

    client = RAGFlowClient(config.ragflow.base_url, config.ragflow.api_key, api_version=config.ragflow.api_version)
    with client.session:
        return _build_ragflow(client, config, report, candidates, rebuild)


def _build_ragflow(client: RAGFlowClient, config: AppConfig, report: BuildReport,
                   candidates: list[tuple[int, ProcessedItem]], rebuild: bool) -> tuple[str, list[str]]:
    client.health_check()
    dataset = client.get_or_create_dataset(
        name=config.ragflow.dataset_name,
        embedding_model=config.ragflow.embedding_model,
        language=config.ragflow.language,
        permission=config.ragflow.permission,
        chunk_method=config.ragflow.default_chunk_method,
        parser_config=config.word.parser_config,
    )
    report.set_dataset(dataset)
    dataset_id = _dataset_id(dataset)
    logger.info("Using RAGFlow dataset %s (%s).", config.ragflow.dataset_name, dataset_id)

    duplicate_strategy = config.upload.duplicate_strategy if rebuild else "skip"
    document_ids_to_parse: list[str] = []
    already_running: list[str] = []

    for index, item in tqdm(candidates, desc="Upload", unit="doc"):
        if not item.processed_path:
            continue
        try:
            upload_result = client.upload_document(
                dataset_id,
                item.processed_path,
                duplicate_strategy=duplicate_strategy,
            )
            document_id = upload_result.get("document_id")
            document_name = upload_result.get("document_name")
            report.update_record(
                index,
                upload_status=upload_result.get("upload_status"),
                document_id=document_id,
                document_name=document_name,
            )

            if upload_result.get("upload_status") == "skipped_duplicate":
                existing = upload_result.get("raw", {})
                state = str(existing.get("run") or "UNKNOWN").upper()
                report.update_record(index, parse_status=state, chunk_count=existing.get("chunk_count"))
                if state in {"RUNNING", "SCHEDULE"} and document_id:
                    already_running.append(str(document_id))
                elif config.upload.wait_until_finished and state not in {"DONE", "FAIL", "CANCEL"}:
                    report.update_record(index, parse_status="not_indexed",
                                         error_message=f"同名文档的远端状态为 {state}。请在知识库中核对并启动解析。")
                continue
            if not document_id:
                raise RuntimeError(f"Upload response did not contain document_id: {upload_result}")

            client.update_document(
                dataset_id,
                str(document_id),
                item.chunk_method or config.ragflow.default_chunk_method,
                item.parser_config,
                {**item.meta_fields, "processed_path": Path(item.processed_path).relative_to(config.paths.processed_dir).as_posix()},
            )
            document_ids_to_parse.append(str(document_id))
        except RAGFlowCriticalError as exc:
            report.update_record(index, upload_status="upload_failed", error_message=str(exc))
            raise
        except Exception as exc:
            logger.exception("Upload/update failed for %s", item.processed_path)
            report.update_record(index, upload_status="upload_failed", error_message=str(exc))

    triggered_ids: list[str] = []
    for batch in tqdm(list(_batch(document_ids_to_parse, config.upload.parse_batch_size)), desc="Parse", unit="batch"):
        try:
            client.parse_documents(dataset_id, batch)
            triggered_ids.extend(batch)
            for document_id in batch:
                report.update_by_document_id(document_id, parse_status="TRIGGERED")
        except Exception as exc:
            logger.exception("parse_documents failed for batch: %s", batch)
            for document_id in batch:
                report.update_by_document_id(document_id, parse_status="parse_trigger_failed", error_message=str(exc))

    waiting = list(dict.fromkeys(triggered_ids + already_running))
    if waiting and config.upload.wait_until_finished:
        statuses = client.wait_until_finished(
            dataset_id,
            waiting,
            config.upload.poll_interval_seconds,
            config.upload.max_wait_minutes,
        )
        for document_id, doc in statuses.items():
            report.update_by_document_id(
                document_id,
                parse_status=doc.get("run"),
                progress=doc.get("progress"),
                progress_msg=doc.get("progress_msg"),
                chunk_count=doc.get("chunk_count"),
                token_count=doc.get("token_count"),
            )

    if config.retrieval_test.enabled:
        retrieval_results = client.retrieval_test(
            dataset_id,
            config.retrieval_test.questions,
            {
                "similarity_threshold": config.retrieval_test.similarity_threshold,
                "vector_similarity_weight": config.retrieval_test.vector_similarity_weight,
                "top_k": config.retrieval_test.top_k,
                "page_size": config.retrieval_test.page_size,
            },
        )
        retrieval_path = save_retrieval_report(config.paths.report_dir, retrieval_results,
                                               config.retrieval_test.expected_sources, config.retrieval_test.top_k)
        if any(row["status"] == "failed" for row in retrieval_results):
            report.run_error = "部分检索请求失败，详见 retrieval_report.json"
        logger.info("Retrieval report saved to %s", retrieval_path)

    return dataset_id, triggered_ids


def main() -> int:
    if os.environ.get("KB_BUILDER_DESKTOP_JOB") == "1":
        for stream in (sys.stdout, sys.stderr):
            if stream and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    args = parse_args()
    if args.gui or args.gui_demo or (getattr(sys, "frozen", False) and len(sys.argv) == 1):
        from ragflow_kb_builder.desktop import run_desktop
        from ragflow_kb_builder.desktop_runner import desktop_project
        return run_desktop(desktop_project(PROJECT_ROOT), demo=args.gui_demo, provider=args.provider)
    try:
        config_path = _resolve_config_path(args.config)
        offline = args.dry_run or args.bundle
        config = load_config(config_path, input_dir_override=args.input_dir, require_ragflow=not offline,
                             provider_override=args.provider)
        if args.parse_batch_size is not None:
            if args.parse_batch_size < 1:
                raise ConfigError("--parse-batch-size must be positive")
            config.upload.parse_batch_size = args.parse_batch_size
        if args.wait:
            config.upload.wait_until_finished = True
        elif args.no_wait:
            config.upload.wait_until_finished = False
        if args.retrieval_test:
            config.retrieval_test.enabled = True
        if not offline and config.retrieval_test.enabled and not config.retrieval_test.questions:
            raise ConfigError("Configure at least one retrieval_test question")

        if not offline and config.provider not in VECTOR_PROVIDERS and config.retrieval_test.enabled and not config.upload.wait_until_finished:
            raise ConfigError("Retrieval checks require waiting for indexing. Use --wait.")
        source = config.paths.processed_dir if args.skip_preprocess else config.paths.input_dir
        if not source.is_dir():
            raise ConfigError(f"Input directory does not exist: {source}")
        _ensure_runtime_dirs(config)
        with ExitStack() as locks:
            directories = [config.paths.processed_dir, config.paths.report_dir]
            if not offline and config.provider != "ragflow" and config.paths.state_dir:
                directories.append(ensure_dir(config.paths.state_dir))
            for directory in sorted(directories):
                locks.enter_context(FileLock(directory / ".kb-build.lock", timeout=0))
            setup_logger(config.paths.log_dir, config.logging.level)
            base_name = "preprocess_report" if offline else "build_report"
            report = BuildReport(config.paths.report_dir, config.provider, "dry_run" if offline else "build")
            try:
                origins = json.loads(args.source_manifest.read_text(encoding="utf-8"))["sources"] if args.source_manifest else {}
                candidates = load_or_preprocess(config, report, args.skip_preprocess, origins)
                logger.info("Prepared %s documents. Target: %s", len(candidates), config.provider)
                if args.bundle:
                    bundle = config.paths.report_dir / "documents.zip"
                    export_bundle(bundle, [item for _, item in candidates])
                    logger.info("Portable bundle: %s", bundle)
                if not offline and config.provider not in VECTOR_PROVIDERS:
                    candidates = check_upload_names(candidates, report)
                if not offline and candidates:
                    if config.provider == "ragflow":
                        upload_and_parse(config, report, candidates, args.rebuild)
                    else:
                        build_remote(config, report, candidates, args.rebuild)
            except (Exception, KeyboardInterrupt) as exc:
                report.run_error = str(exc) or "Interrupted by user"
                raise
            finally:
                report.save(base_name)
                logger.info("Report: %s", config.paths.report_dir / f"{base_name}.html")
            counts = report.summary()
            failed = any(counts[key] for key in (
                "failed_file_count", "upload_failed_count", "parse_fail_count", "parse_timeout_count"
            ))
            return int(bool(report.run_error or failed))
    except Timeout:
        print("Another build is using these processed or report directories.", file=sys.stderr)
        return 2
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    except RAGFlowCriticalError as exc:
        logger.error("Critical RAGFlow error: %s", exc)
        return 3
    except KeyboardInterrupt:
        logger.warning("Interrupted by user.")
        return 130
    except Exception as exc:
        logger.exception("Unexpected fatal error: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
