"""Read one page of compatible knowledge bases using a manually entered API key."""

from dataclasses import dataclass, replace

from .desktop_profiles import Profile, ProfileError, read_profile_json, validate_profile


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    model: str = ""


def list_targets(profile: Profile, page: int = 1, page_size: int = 25) -> tuple[list[Target], bool]:
    p = replace(profile, dataset="", model="").normalized()
    validate_profile(p, offline=True)
    if not p.base_url or not p.api_key or p.api_key == "replace_with_your_api_key":
        raise ProfileError("请先填写服务地址和 API 密钥，再读取知识库。")
    if type(page_size) is not int or type(page) is not int or not 1 <= page_size <= 100 or page < 1:
        raise ValueError("无效的分页参数")
    route, params = {
        "fastgpt": ("/api/core/dataset/listV2", {"pageNum": page, "pageSize": page_size}),
        "ragflow": ("/api/v1/datasets", {"page": page, "page_size": page_size}),
        "dify": ("/datasets", {"page": page, "limit": page_size}),
        "weknora": ("/api/v1/knowledge-bases", {"page": page, "page_size": page_size}),
    }[p.provider]
    if p.provider == "fastgpt":
        data = read_profile_json(p, route, params, post=True)
        body = data.get("data") if isinstance(data, dict) and data.get("code") == 200 else None
        if not isinstance(body, dict) or not isinstance(body.get("list"), list):
            raise ProfileError("FastGPT 未返回知识库列表，请核对服务地址和系统 API 密钥。")
        data = {"total": body.get("total"), "data": [
            dict(row, id=row.get("_id")) if isinstance(row, dict) and row.get("type") == "dataset" else None
            for row in body["list"]
        ]}
    else:
        data = read_profile_json(p, route, params)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ProfileError("服务未返回知识库列表，请检查 API 地址和密钥的读取权限。")
    if data.get("success") is False or str(data.get("code", 0)) not in {"0", "200"}:
        raise ProfileError("服务拒绝读取知识库列表。你也可以手动填写目标知识库。")
    rows = data["data"]
    if isinstance(data.get("has_more"), bool):
        more = data["has_more"]
    elif type(data.get("total")) is int:
        more = page * page_size < data["total"]
    elif p.provider == "weknora" and "page" not in data:
        # Unpaginated servers return the full authorized list on every request.
        more = page * page_size < len(rows)
        rows = rows[(page - 1) * page_size:page * page_size]
    else:
        more = len(rows) >= page_size

    targets = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id") or not row.get("name"):
            continue
        if p.provider == "ragflow" and str(row.get("parse_type")) == "2":
            continue
        if p.provider == "weknora" and row.get("type") == "faq":
            continue
        if p.provider == "dify" and (row.get("provider") == "external" or row.get("indexing_technique") == "economy"
                                      or row.get("runtime_mode") == "rag_pipeline"):
            continue
        model = row.get("embedding_model") or row.get("embd_id") or ""
        targets.append(Target(str(row["id"]), str(row["name"]), str(model)))
    return targets, more
