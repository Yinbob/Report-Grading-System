import re
import time
from typing import List, Optional

import jieba
import mmh3
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError

from app.config import settings
from app.models.paper_fingerprint import PaperFingerprint
from app.plagiarism.exceptions import FingerprintIndexError
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer
from app.plagiarism.preprocess.models import Sentence

logger = get_plagiarism_logger("fingerprint")


def _hamming(a: int, b: int) -> int:
    """
    计算 64 位整数的汉明距离。
    兼容低版本 Python（不依赖 int.bit_count）。
    """
    x = (int(a) ^ int(b)) & ((1 << 64) - 1)
    cnt = 0
    while x:
        x &= x - 1
        cnt += 1
    return cnt


_STOPWORDS = frozenset({
    "的", "是", "在", "了", "和", "与", "等", "或", "及", "而", "但", "就", "都", "也", "又", "还",
    "这", "那", "它", "他", "她", "我", "你", "我们", "它们", "他们",
    "有", "无", "不", "没", "很", "非常", "可以", "能够", "会", "要", "将", "被",
    "一个", "一种", "一些", "之", "中", "上", "下", "为", "以", "到", "从",
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could", "should",
})


def _tokenize(text: str) -> List[str]:
    text = text.strip()
    if not text:
        return []
    return [w for w in jieba.lcut(text) if w.strip() and w not in _STOPWORDS and len(w) > 1]


def text_for_word_level_similarity(raw: str) -> str:
    tokens = _tokenize(raw or "")
    if not tokens:
        return (raw or "").strip()
    return " ".join(tokens)


def _text_to_simhash(text: str) -> int:
    """
    基于 jieba + TF 加权 + MurmurHash + 64 位加权投票生成 SimHash。
    为兼容 SQLite 的有符号 64 位 INTEGER，这里只保留 63 位有效位，
    避免生成超过 2^63-1 的正整数，防止 “Python int too large to convert to SQLite INTEGER”。
    """
    tokens = _tokenize(text)
    if not tokens:
        return 0

    # 计算 TF 作为权重
    freq: dict[str, int] = {}
    for t in tokens:
        freq[t] = freq.get(t, 0) + 1

    bits = [0] * 64
    for token, w in freq.items():
        # MurmurHash64，返回一个 64 位整数
        h, _ = mmh3.hash64(token)
        for i in range(64):
            bit = (h >> i) & 1
            if bit == 1:
                bits[i] += w
            else:
                bits[i] -= w

    # 按符号投票生成最终指纹
    simhash = 0
    for i, v in enumerate(bits):
        if v > 0:
            simhash |= (1 << i)
    # SQLite INTEGER 是有符号 64 位，这里限制为 0..2^63-1，避免溢出
    simhash &= (1 << 63) - 1
    return simhash


class FingerprintIndex:
    """
    使用数据库表 paper_fingerprints 存储每篇论文的 SimHash。
    """

    def __init__(
        self,
        db: Session,
        simhash_threshold: Optional[int] = None,
    ):
        self.db = db
        self.simhash_threshold = simhash_threshold or settings.PLAGIARISM_SIMHASH_THRESHOLD

    def _body_text(self, sentences: List[Sentence]) -> str:
        parts = [s.text for s in sentences if s.type == "body"]
        return " ".join(parts) if parts else " ".join(s.text for s in sentences)

    def batch_index(self, paper_id: str, sentences: List[Sentence]) -> None:
        """
        计算并写入/更新某个 paper_id 的 SimHash。
        """
        with layer_timer(logger, "fingerprint_index", {"paper_id": paper_id}):
            text = self._body_text(sentences)
            if not text.strip():
                try:
                    self.delete_paper(paper_id)
                except FingerprintIndexError:
                    pass
                return
            h = _text_to_simhash(text)
            if h == 0:
                try:
                    self.delete_paper(paper_id)
                except FingerprintIndexError:
                    pass
                return
            # SQLite 在高并发写入时可能出现 "database is locked"，这里做一次轻量级重试
            last_err: Optional[Exception] = None
            for attempt in range(3):
                try:
                    fp = self.db.query(PaperFingerprint).filter(
                        PaperFingerprint.paper_id == paper_id
                    ).first()
                    if fp:
                        fp.simhash = h
                    else:
                        fp = PaperFingerprint(paper_id=paper_id, simhash=h)
                        self.db.add(fp)
                    self.db.commit()
                    return
                except OperationalError as e:
                    self.db.rollback()
                    last_err = e
                    # 数据库锁冲突时进行退避重试
                    if "database is locked" in str(e).lower() and attempt < 2:
                        time.sleep(0.2 * (attempt + 1))
                        continue
                    raise FingerprintIndexError(f"更新指纹失败: {e}", cause=e)
                except Exception as e:
                    self.db.rollback()
                    raise FingerprintIndexError(f"更新指纹失败: {e}", cause=e)
            if last_err is not None:
                raise FingerprintIndexError(f"更新指纹失败: {last_err}", cause=last_err)

    def search(
        self,
        doc_simhash: int,
        threshold: Optional[int] = None,
    ) -> List[str]:
        """
        从 paper_fingerprints 表加载所有指纹，在内存中做汉明距离筛选。
        10 万条指纹约 1.6MB，可一次性加载。
        """
        if threshold is None:
            threshold = self.simhash_threshold
        if int(doc_simhash) == 0:
            return []
        with layer_timer(logger, "fingerprint_search", {"threshold": threshold}):
            try:
                rows = self.db.query(PaperFingerprint).all()
            except Exception as e:
                raise FingerprintIndexError(f"查询指纹失败: {e}", cause=e)

            candidates: List[str] = []
            for row in rows:
                if row.simhash is None:
                    continue
                rh = int(row.simhash)
                if rh == 0:
                    continue
                if _hamming(doc_simhash, rh) <= threshold:
                    candidates.append(row.paper_id)
            return candidates

    def find_candidates(
        self,
        doc_simhash: int,
        threshold: Optional[int] = None,
    ) -> List[str]:
        return self.search(doc_simhash, threshold=threshold)

    def delete_paper(self, paper_id: str) -> None:
        """
        删除某个 paper_id 的指纹记录。
        """
        try:
            self.db.query(PaperFingerprint).filter(
                PaperFingerprint.paper_id == paper_id
            ).delete()
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise FingerprintIndexError(f"删除指纹失败: {e}", cause=e)

    def get_simhash_for_doc(self, sentences: List[Sentence]) -> int:
        text = self._body_text(sentences)
        return _text_to_simhash(text)

    def simhash_plain_text(self, text: str) -> int:
        """
        对整段正文做 SimHash，与入库时「单段 body 文本」路径一致，
        便于与快速查重使用的 query_text（与 history.text_content 同源）对齐召回。
        """
        return _text_to_simhash(text or "")

    def get_simhash_by_paper_id(self, paper_id: str) -> Optional[int]:
        """
        获取指定 paper_id 的已存储 SimHash。
        """
        try:
            row = self.db.query(PaperFingerprint).filter(
                PaperFingerprint.paper_id == paper_id
            ).first()
            if row and row.simhash is not None:
                return int(row.simhash)
            return None
        except Exception as e:
            raise FingerprintIndexError(f"查询指纹失败: {e}", cause=e)
