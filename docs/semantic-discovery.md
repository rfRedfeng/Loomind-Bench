# 语义发现与关联审阅

这是 R2 的第一条交付链路。SQLite 保存项目、想法和待办的原始业务记录。可选的 sqlite-vec 组件为这些记录保存可重建的向量，检索只返回标题、短片段、排序和带版本的来源。联想提案另存理由、限制、验证步骤和人工审阅状态。相关排序只用于发现资料。

## 启用

基础安装继续使用 `pip install .`。需要向量组件时安装 `pip install '.[semantic]'`，并提供已部署且得到授权的 OpenAI 兼容 Embedding 端点。Bench 不启动模型进程。

在实例自己的 `site.json` 中加上以下配置，并把模型名、维度、资源范围换成实际值。

```json
{
  "semantic_search": {
    "enabled": true,
    "endpoint": "http://127.0.0.1:11434/v1/embeddings",
    "model": "your-embedding-model",
    "dimensions": 384,
    "resources": ["projects", "ideas", "actions"],
    "allow_external": false
  }
}
```

默认只接受回环端点。远端端点需要 HTTPS、`allow_external: true` 以及明确授权的 `resources`。检索文字和选中资源的有界文本投影会发往该地址。如果端点需要凭据，通过 `token_env` 指定环境变量名。使用需要输入前缀的模型时可配置 `document_prefix` 和 `query_prefix`。修改模型或端点后重启服务并重建索引。同名模型就地更换权重时也需要显式重建。

```bash
loomind semantic sync --config instance/site.json
loomind semantic sync --config instance/site.json --resource ideas --id idea-id
loomind semantic purge --config instance/site.json --resource ideas --id idea-id
loomind semantic rebuild --config instance/site.json
```

`sync` 按记录版本及内容 Hash 补建，默认每次处理 32 条，最多 64 条。重复运行直到 `remaining` 为 0。只改状态等非投影字段时可沿用已有向量。当前实现每个资源最多扫描 2,000 条，超过上限会显示覆盖不完整。`rebuild` 清理范围内的派生索引，然后补建第一批。向量行不存标题和正文，删除索引不删除业务记录。基础功能在端点故障或扩展缺失时继续运行，语义请求返回明确的不可用原因。

## 使用

Dashboard 在设置中提供「发现与联想」。登录后输入检索词，或从检索结果点「查找相似」。可打开来源查看项目、想法或待办。结果区域显示索引覆盖，来源被修改、归档、删除或撤权后，旧向量不再作为当前候选返回。

Agent 通过现有 `loomind_data` 调用以下操作。HTTP 对应 `POST /api/v1/data/context/operations`，Python SDK 对应 `Client.search()` 和 `Client.similar()`。这些操作使用读取权限，搜索范围同时受实例配置与调用者权限约束。

```json
{"resource_id":"context","operation":"search","data":{"query":"如何定位偶发的遥测丢帧","resources":["projects","ideas","actions"],"limit":5}}
```

```json
{"resource_id":"context","operation":"similar","data":{"source":{"resource":"ideas","id":"idea-id"},"resources":["projects","actions"],"limit":5}}
```

Agent 读取来源后可提出关联。以下 ID 和版本是示例，应替换为业务读取或检索返回的来源。HTTP 对应 `POST /api/v1/data/associations/operations`，读取用 `GET /api/v1/data/associations`。

```json
{
  "resource_id": "associations",
  "operation": "create",
  "request_id": "hypothesis-001",
  "data": {
    "source": {"resource": "ideas", "id": "idea-id", "revision": 1},
    "target": {"resource": "actions", "id": "action-id", "revision": 2},
    "rationale": "确定性回放可能重现偶发的采样丢帧。",
    "limitations": "需要保留原始输入顺序。",
    "verification": "回放同一份样例两次，对比丢帧位置。"
  }
}
```

登录后的用户可在「关联提案」里写意见并确认或驳回。确认针对关联本身。原项目、想法和待办仍由各自入口维护。普通 Agent 凭据不能以文本代替人的确认。定向读取旧关联时可能看到 `freshness: stale`，当前提案列表不会把它作为有效关联。语义检索关停后仍可读取和审阅已有候选。按 ID 和版本去重及写入回执使用现有操作机制。

本阶段覆盖手动批次、语义排序和有版本的联想审阅。定期整理、外部资料游标和全量质量评估继续按 R2 验收推进。

实现参考 [sqlite-vec Python 指南](https://alexgarcia.xyz/sqlite-vec/python.html)、[余弦距离函数](https://alexgarcia.xyz/sqlite-vec/api-reference.html#vec_distance_cosine)及 [Ollama 兼容接口](https://docs.ollama.com/api/openai-compatibility#v1-embeddings)。

## 合成样本验收

可另选一个新演示实例，用 `loomind seed --config <site.json> --file examples/semantic/seed.json` 加入跨项目样本。一次本机 CPU 实验用 MiniLM-L3 的量化 ONNX 权重查询 13 条虚构记录。三条英文改写的参考目标均排第 1，从回放能力记录查询跨项目待办时，参考待办也排第 1。一条探索性中文查询的目标排第 3。本轮多语模型下载未完成，中文质量仍需用多语模型和独立标注样本验证。模型仅用于本机临时验收，发行包没有这些依赖或权重。[模型资料](https://huggingface.co/sentence-transformers/paraphrase-MiniLM-L3-v2)

这 13 条 384 维向量占 19,968 字节，未计入 SQLite 页及索引元数据。本机首次构建约 0.40 秒，三个英文 MCP 查询的延迟中位数约 12 毫秒。数字来自小型样本，不作为资源预算或生产性能保证。正式 Agent 的上下文成本及外部来源覆盖仍需另行验收。
