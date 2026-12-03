"""Check one real retrieval query against the connection chosen in the workbench."""

import logging
from contextlib import closing

from .config import KnowledgeAPIConfig, VECTOR_PROVIDERS
from .desktop_profiles import Profile, ProfileError, validate_profile
from .evaluation import evaluate_retrieval
from .providers import DifyProvider, WeKnoraProvider
from .ragflow_client import RAGFlowClient


def check_search_profile(profile: Profile) -> None:
    if profile.provider in VECTOR_PROVIDERS:
        validate_profile(profile)
        return
    validate_profile(profile, offline=True)
    p = profile.normalized()
    if not p.base_url or not p.api_key or p.api_key == "replace_with_your_api_key" or not p.dataset:
        raise ProfileError("请先填写服务地址、API 密钥和目标知识库，再试查。")


def search_knowledge(profile: Profile, question: str, limit: int, expected: str = "") -> dict:
    check_search_profile(profile)
    p = profile.normalized()
    question, expected = question.strip(), expected.strip()
    if not question:
        raise ValueError("请输入要查询的问题。")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("返回片段数须在 1 至 20 之间。")

    record = {"question": question, "status": "success"}
    if p.provider == "ragflow":
        client = RAGFlowClient(p.base_url, p.api_key, api_version=p.api_version)
        with closing(client.session):
            matches = client.list_datasets(name=p.dataset)
            if len(matches) != 1 or not matches[0].get("id"):
                raise ProfileError("请确认该名称对应一个可读取的已有知识库。")
            record["response"] = client.retrieve(matches[0]["id"], question,
                                                 {"top_k": limit, "page_size": limit, "highlight": False})
    elif p.provider in VECTOR_PROVIDERS:
        from .vector_ingestion import VectorProvider
        with closing(VectorProvider(p.provider, p.target_config(), p.embedding_config(), logging.getLogger(__name__))) as client:
            record["hits"] = client.retrieve(p.dataset, question, limit)
    else:
        target = KnowledgeAPIConfig(p.base_url, p.api_key, p.dataset)
        adapter = {"dify": DifyProvider, "weknora": WeKnoraProvider}[p.provider]
        with closing(adapter(target, logging.getLogger(__name__))) as client:
            record["hits"] = client.retrieve(p.dataset, question, limit)

    labels = {question: [expected]} if expected else {}
    result = evaluate_retrieval([record], labels, limit)["results"][0]
    if result["status"] != "success":
        raise ValueError(result["error_message"])
    return result
