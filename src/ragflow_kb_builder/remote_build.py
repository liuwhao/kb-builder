"""Submit documents to knowledge APIs and resume polling from persisted receipts."""

import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from tqdm import tqdm

from .artifacts import fingerprint
from .config import AppConfig, VECTOR_PROVIDERS
from .providers import IndexingFailed, UploadOutcomeUnknown, create_provider
from .report import BuildReport, save_retrieval_report
from .utils import ProcessedItem


logger = logging.getLogger(__name__)


def build_remote(config: AppConfig, report: BuildReport, candidates: list[tuple[int, ProcessedItem]], rebuild: bool) -> None:
    target = getattr(config, config.provider)
    report.set_dataset({"id": target.dataset_id, "provider": config.provider})
    with closing(create_provider(config, logger)) as client:
        if config.provider in VECTOR_PROVIDERS:
            # Versioned document receipts cannot prove what a mutable vector store contains today.
            # Replace each selected logical document, including reverts and runs after remote deletion.
            for index, item in tqdm(candidates, desc="Upload", unit="doc"):
                name = Path(item.processed_path).name
                try:
                    ticket = client.upload_item(item, target.dataset_id, rebuild=rebuild)
                    report.update_record(index, document_name=name, upload_status="uploaded", parse_status="DONE", **ticket)
                except Exception as exc:
                    logger.error("Vector ingestion failed for %s: %s", name, exc)
                    report.update_record(index, upload_status="upload_failed", error_message=str(exc))
        else:
            _upload_documents(client, config, report, candidates, rebuild)
        if config.retrieval_test.enabled:
            checks = config.retrieval_test
            results = []
            for question in checks.questions:
                try:
                    hits = client.retrieve(target.dataset_id, question, checks.top_k)
                    results.append({"question": question, "status": "success", "hits": hits})
                except Exception as exc:
                    results.append({"question": question, "status": "failed", "error_message": str(exc)})
                    report.run_error = "部分检索请求失败，详见 retrieval_report.json"
            save_retrieval_report(config.paths.report_dir, results, checks.expected_sources, checks.top_k)


def _upload_documents(client, config, report, candidates, rebuild):
    target = getattr(config, config.provider)
    # Desktop batches have independent reports and a shared, locked receipt directory.
    receipts = (config.paths.state_dir or config.paths.report_dir) / "receipts.sqlite3"
    with closing(sqlite3.connect(receipts)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (
            target TEXT, name TEXT, digest TEXT, ticket TEXT NOT NULL, done INTEGER NOT NULL,
            PRIMARY KEY(target, name, digest))""")
        scope = json.dumps([config.provider, target.base_url.rstrip("/"), target.dataset_id])
        pending = []
        for index, item in tqdm(candidates, desc="Upload", unit="doc"):
            path = Path(item.processed_path)
            try:
                key = (scope, path.name, fingerprint(path, item.source_type))
                saved = db.execute("SELECT ticket, done FROM receipts WHERE target=? AND name=? AND digest=?", key).fetchone()
                if saved and saved[1] == -1 and not rebuild:
                    raise UploadOutcomeUnknown("Previous upload has no confirmed receipt. Check the target knowledge base before using --rebuild.")
                if saved and not rebuild:
                    ticket, done = json.loads(saved[0]), saved[1]
                    status = "skipped_duplicate" if done else "resumed"
                else:
                    # A process can die after the server accepts the file but
                    # before SQLite receives its ID. Preserve that uncertainty.
                    with db:
                        db.execute("INSERT OR REPLACE INTO receipts VALUES (?, ?, ?, '{}', -1)", key)
                    try:
                        ticket = client.upload(path, target.dataset_id)
                    except UploadOutcomeUnknown:
                        raise
                    except Exception:
                        with db:
                            if saved:
                                db.execute("INSERT OR REPLACE INTO receipts VALUES (?, ?, ?, ?, ?)", (*key, *saved))
                            else:
                                db.execute("DELETE FROM receipts WHERE target=? AND name=? AND digest=?", key)
                        raise
                    done, status = False, "uploaded"
                    with db:
                        db.execute("INSERT OR REPLACE INTO receipts VALUES (?, ?, ?, ?, 0)", (*key, json.dumps(ticket)))
                report.update_record(index, document_id=ticket["document_id"], document_name=path.name,
                                     upload_status=status, parse_status="DONE" if done else "TRIGGERED")
                if not done and config.upload.wait_until_finished:
                    pending.append((index, key, ticket))
            except Exception as exc:
                logger.error("Upload failed for %s: %s", path.name, exc)
                report.update_record(index, upload_status="upload_failed", error_message=str(exc))

        outcomes = client.wait_many([entry[2] for entry in pending], target.dataset_id)
        for position, exc in tqdm(outcomes, total=len(pending), desc="Index", unit="doc"):
            index, key, ticket = pending[position]
            if exc is not None:
                status = "FAIL" if isinstance(exc, IndexingFailed) else "poll_failed"
                if isinstance(exc, TimeoutError):
                    status = "TIMEOUT"
                report.update_record(index, parse_status=status, error_message=str(exc))
                logger.error("Indexing %s: %s", ticket["document_id"], exc)
                continue
            with db:
                db.execute("UPDATE receipts SET done=1 WHERE target=? AND name=? AND digest=?", key)
            report.update_record(index, parse_status="DONE")

