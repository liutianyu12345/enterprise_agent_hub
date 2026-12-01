"""可选 BGE 精排，默认使用结巴分词后的关键词重合度。"""

import logging
import os

import jieba


logger = logging.getLogger(__name__)


class DocumentReranker:
    def __init__(self):
        self.reranker = None
        model_path = os.getenv("BGE_RERANKER_PATH")
        if model_path:
            try:
                from FlagEmbedding import FlagReranker

                self.reranker = FlagReranker(model_path, use_fp16=False)
            except Exception:
                logger.warning("BGE reranker initialization failed, using keyword scores.", exc_info=True)

    def rerank(self, query: str, candidates: list[dict], top_n: int = 2) -> list[dict]:
        if not candidates:
            return []

        if self.reranker is not None:
            try:
                scores = self.reranker.compute_score([[query, doc["text"]] for doc in candidates])
                if len(candidates) == 1:
                    return candidates[:top_n]
                ranked = sorted(zip(candidates, scores), key=lambda item: item[1], reverse=True)
                return [doc for doc, _ in ranked[:top_n]]
            except Exception:
                logger.warning("BGE reranking failed, using keyword scores.", exc_info=True)

        words = {word for word in jieba.cut(query.lower()) if word.strip()}
        ranked = sorted(
            candidates,
            key=lambda doc: len(words.intersection(jieba.cut(f"{doc['title']} {doc['text']}".lower()))),
            reverse=True,
        )
        return ranked[:top_n]
