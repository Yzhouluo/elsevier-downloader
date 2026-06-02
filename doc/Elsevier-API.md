# Elsevier API 使用说明

## API Key 申请

1. 前往 [dev.elsevier.com](https://dev.elsevier.com/) 注册账号
2. 创建应用，申请 API Key
3. **重要**：Key 需绑定机构网络（IP 认证）或配合机构 Insttoken（`X-ELS-Insttoken`）使用，才能获取全文 PDF

多个 Key 各自独立计算配额，配合本工具的轮询机制可成倍提升总配额。

## 认证方式

```http
# Header 方式（推荐）
X-ELS-APIKey: your_api_key

# URL 参数方式
?apiKey=your_api_key
```

如有机构 Insttoken，同时传入：

```http
X-ELS-Insttoken: your_insttoken
```

## 主要 API 端点

### Article Retrieval API — 全文检索（本脚本使用）

```
GET https://api.elsevier.com/content/article/doi/{DOI}
```

通过 `Accept` Header 指定返回格式：

| 格式 | 说明 |
|------|------|
| `application/pdf` | 全文 PDF（二进制） |
| `text/xml` | 全文 XML（结构最完整） |
| `application/json` | 元数据 + 摘要（全文不完整） |
| `text/plain` | 纯文本 |

`view` 参数：`META` / `META_ABS` / `META_ABS_REF` / `FULL` / `ENTITLED`

**配额：50,000 次/周，10 次/秒**

### Abstract Retrieval API — 摘要与元数据

```
GET https://api.elsevier.com/content/abstract/doi/{DOI}
GET https://api.elsevier.com/content/abstract/scopus_id/{ID}
GET https://api.elsevier.com/content/abstract/pubmed_id/{PMID}
```

| `view` | 返回内容 |
|--------|---------|
| `META` | 基础元数据（默认） |
| `META_ABS` | 元数据 + 摘要 |
| `FULL` | 完整文档 |
| `REF` | 参考文献列表 |

**配额：10,000 次/周，9 次/秒**

### Scopus Search API — 文献检索

```
GET https://api.elsevier.com/content/search/scopus?query=...
```

支持布尔查询语法，示例：

```
TITLE-ABS-KEY(deep learning) AND PUBYEAR > 2020
AU-ID(123456789) AND DOCTYPE(ar)
ISSN(0034-4257) AND VOLUME(100)
```

常用字段：`TITLE`、`ABS`、`KEY`、`AU`、`AF`、`ISSN`、`DOI`、`PUBYEAR`、`DOCTYPE`

**配额：20,000 次/周，9 次/秒**

### ScienceDirect Search API v2 — 全文内容检索

```
GET https://api.elsevier.com/content/search/sciencedirect?query=...
```

支持在正文全文中检索（而非仅摘要）：

```
query=deep learning AND text(remote sensing)
```

参数：`count`（10/25/50/100）、`start`（偏移，最大 6000）、`sort`（`coverDate` / `relevance`）、`date`（如 `2020-2024`）

**配额：20,000 次/周，2 次/秒**

## 速率限制汇总

| API | 每周配额 | 速率上限 |
|-----|---------|---------|
| Article Retrieval | 50,000 | 10 次/秒 |
| ScienceDirect Search | 20,000 | 2 次/秒 |
| Scopus Search | 20,000 | 9 次/秒 |
| Abstract Retrieval | 10,000 | 9 次/秒 |
| Author/Affiliation | 5,000 | 2–9 次/秒 |

配额每 7 天重置，超限返回 HTTP 429。多个 Key 各自独立计算，3 个 Key 可将 Article Retrieval 总配额提升至 150,000 次/周。

