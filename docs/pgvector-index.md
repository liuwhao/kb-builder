# 为单个 pgvector 集合加速检索

KB Builder 默认在指定集合中按余弦距离执行精确检索。先观察常用问题的响应时间和返回来源。较大的集合可以由数据库管理员建立 HNSW 索引，以近似最近邻搜索降低延迟。建索引会占用磁盘和内存，之后的写入也需要维护索引，返回的前 K 个片段可能与精确搜索不同。[pgvector 的索引与召回说明](https://github.com/pgvector/pgvector#indexing)

## 核对维度，创建索引

首次成功导入后，在目标数据库内执行以下查询。示例使用集合 `knowledge`。记录集合的实际维度，以及安装 `vector` 扩展的模式名。

```sql
SELECT name, dimensions
FROM kb_builder.collections
WHERE name = 'knowledge';

SELECT n.nspname AS extension_schema
FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
WHERE e.extname = 'vector';
```

下例假设模型为 **1,536 维**，扩展安装在 **public**。将两处集合相关名称、向量维度和扩展模式改成实际值。在自动提交模式下单独执行 `CREATE INDEX CONCURRENTLY`，待建完后再执行 `ANALYZE`。并发建索引允许继续写入，也会增加建索引耗时。[PostgreSQL 并发建索引](https://www.postgresql.org/docs/current/sql-createindex.html#SQL-CREATEINDEX-CONCURRENTLY)

```sql
CREATE INDEX CONCURRENTLY kb_knowledge_cos_1536
ON kb_builder.chunks USING hnsw
((embedding::public.vector(1536)) public.vector_cosine_ops)
WHERE collection = 'knowledge';

ANALYZE kb_builder.chunks;
```

每个索引只覆盖指定集合。适配器查询中的维度转换与索引表达式匹配，其他集合可以使用不同维度。普通 `vector` 可以存储最多 16,000 维，普通 `vector` HNSW 索引最多支持 2,000 维。2,001 至 16,000 维的集合可以继续使用默认精确检索。[pgvector 支持的类型与维度](https://github.com/pgvector/pgvector#hnsw) · [不同维度的部分表达式索引](https://github.com/pgvector/pgvector#can-i-store-vectors-with-different-dimensions-in-the-same-column)

## 检查实际执行计划

下面从现有资料取一条向量作为可重复的探针。`EXPLAIN (ANALYZE, BUFFERS)` 会真实执行查询。查看按距离排序的那个节点是否显示 `Index Scan using kb_knowledge_cos_1536`。小集合上 PostgreSQL 有时会选择直接扫描。

```sql
BEGIN READ ONLY;
SET LOCAL search_path = pg_catalog, public;

EXPLAIN (ANALYZE, BUFFERS)
SELECT chunk_id, document_name, content
FROM kb_builder.chunks
WHERE collection = 'knowledge'
ORDER BY embedding::vector(1536) <=> (
    SELECT c.embedding FROM kb_builder.chunks c
    WHERE c.collection = 'knowledge' LIMIT 1
)
LIMIT 5;

COMMIT;
```

在留出的真实问题上比较建索引前后的延迟、返回数量及命中来源。想在同一份数据上取得精确基线，可在独立只读事务内设置 `SET LOCAL enable_indexscan = off` 后重跑查询。若 HNSW 召回不足，可在测试会话内调高 `hnsw.ef_search`，观察增加的耗时。参数按数据库会话生效，验证后再决定是否由管理员为应用角色设置。pgvector 的默认搜索候选数为 40，较大的 K 值也需要考虑这一限制。[pgvector 查询与监测](https://github.com/pgvector/pgvector#monitoring) · [HNSW 查询参数](https://github.com/pgvector/pgvector#query-options)
