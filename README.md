# Elsevier PDF 批量下载工具

从 Elsevier Article Retrieval API 批量下载论文全文 PDF，支持多 API Key 轮询、断点续传、实时进度显示。

## 目录结构

```
elsevier-downloader/
├── input/                         # 输入文件（需自行放入）
│   └── elsevier-doi.csv           #   两列：序号, DOI，UTF-8 编码
├── output/
│   └── elsevier-pdf/              # 输出 PDF（自动创建，以序号命名）
├── log/
│   └── download-results.jsonl     # 下载日志（自动创建）
├── doc/
│   └── Elsevier-API.md            # API 申请与端点说明
├── download_elsevier_pdf.py       # 主脚本
├── requirements.txt
├── .env.example                   # API Key 配置模板
└── .env                           # 本地配置（不提交）
```

## 快速开始

```powershell
# 创建并激活虚拟环境
python -m venv .venv
.venv\Scripts\Activate.ps1

# 安装依赖
pip install -r requirements.txt

# 配置 API Key
Copy-Item .env.example .env
# 编辑 .env，填入你的 Elsevier API Key

# 将 elsevier-doi.csv 放入 input/ 后运行
python download_elsevier_pdf.py
```

## 配置 API Key

复制模板后编辑 `.env`：

```ini
# 每行一个（多 Key 轮询），或逗号分隔
ELSEVIER_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
ELSEVIER_API_KEY=yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy
# ELSEVIER_API_KEYS=key1,key2,key3
```

API Key 申请步骤、认证方式与各端点详细说明：[doc/Elsevier-API.md](doc/Elsevier-API.md)

## 下载日志

`log/download-results.jsonl` 每行一条 JSON 记录：

```jsonc
// 成功
{"seq": 1, "doi": "10.1016/j.xxx", "status": "ok", "path": "...1.pdf", "size_kb": 3181.0, "duration_s": 2.1, "http_status": 200, "ts": "2026-06-01 10:23:45"}
// 失败
{"seq": 5, "doi": "10.1016/j.yyy", "status": "error", "reason": "HTTP 403", "http_status": 403, "duration_s": 0.8, "ts": "2026-06-01 10:23:48"}
// 跳过
{"seq": 3, "doi": "10.1016/j.zzz", "status": "skipped", "reason": "already exists", "ts": "2026-06-01 10:23:44"}
```

查询失败条目：

```powershell
Select-String '"status":"error"' .\log\download-results.jsonl
```

## 断点续传

直接重新运行即可，已存在的 PDF 文件自动跳过。

## 可调参数

脚本顶部：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `CONCURRENCY` | 9 | 并发线程数 |
| `RETRY_DELAY` | 6 s | 429 限速后等待时间 |
| `MAX_RETRIES` | 2 | 最大重试次数 |
| `REQUEST_TIMEOUT` | 90 s | 单次请求超时 |
