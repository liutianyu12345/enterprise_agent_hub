"""以 BM25 和业务标签检索规约，再通过 RRF 融合两个候选列表。"""

import jieba
from rank_bm25 import BM25Okapi


ENTERPRISE_KNOWLEDGE_BASE = [
    {
        "id": "OPS-PAY-01",
        "title": "支付对账作业规范",
        "tags": ("支付对账", "对账", "流水", "实收", "金额不符", "reconciliation"),
        "text": "按订单号匹配已支付订单与支付流水，分别记录金额不符和流水缺失。保留应收、实收和差异供运营复核。",
    },
    {
        "id": "OPS-ORD-02",
        "title": "超期订单关单评估规范",
        "tags": ("关单", "待支付", "超期", "滞留", "关闭订单"),
        "text": "筛选滞留至少 7 天的待支付订单，列出订单号和滞留时长。先审批，再出具限定在样本范围内的评估报告。",
    },
    {
        "id": "OPS-CHG-03",
        "title": "批量变更复核规范",
        "tags": ("关单", "系统重启", "删除", "变更", "审批", "复核", "关闭订单"),
        "text": "批量关单、数据删除等操作应由负责人复核影响范围。提交前应核对样本、变更条件和业务影响。",
    },
    {
        "id": "OPS-PAY-04",
        "title": "支付异常日报规范",
        "tags": ("支付异常", "异常日报", "渠道超时", "失败原因", "签名失败"),
        "text": "按支付失败原因聚合异常记录，按频次排序，优先排查高频异常并安排跟进。",
    },
    {
        "id": "OPS-DEV-05",
        "title": "自动化脚本评审规范",
        "tags": ("脚本", "python", "校验", "修复", "预览"),
        "text": "脚本须先通过静态校验并交由负责人审阅。评估过程只使用内置样本数据。",
    },
]


class HybridRetriever:
    def __init__(self, docs: list[dict] | None = None):
        self.docs = ENTERPRISE_KNOWLEDGE_BASE if docs is None else docs
        self.bm25 = BM25Okapi([
            list(jieba.cut(f"{doc['title']} {doc['text']}".lower())) for doc in self.docs
        ]) if self.docs else None

    def retrieve(self, query: str, top_k: int = 3) -> list[dict]:
        if self.bm25 is None:
            return []

        query = query.lower()
        text_scores = self.bm25.get_scores(list(jieba.cut(query)))
        tag_scores = [sum(tag in query for tag in doc.get("tags", ())) for doc in self.docs]
        scores: dict[int, float] = {}
        for ranking in (text_scores, tag_scores):
            candidates = sorted(range(len(self.docs)), key=lambda i: ranking[i], reverse=True)
            relevant = [index for index in candidates if ranking[index] > 0]
            for rank, index in enumerate(relevant[:top_k], start=1):
                scores[index] = scores.get(index, 0) + 1 / (60 + rank)

        ranked = sorted(scores, key=scores.__getitem__, reverse=True)
        return [self.docs[index] for index in ranked[:top_k]]
