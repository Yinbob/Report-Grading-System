"""
Similarity checking service for comparing student submissions
"""
import difflib
import re
from typing import Dict, List, Optional, Any, Tuple
from sqlalchemy.orm import Session
from app.config import settings
from app.models.submission import Submission, SubmissionVersion
from app.core.file_processor.processor import FileProcessor
from app.utils.logger import get_logger
from app.utils.path_validator import safe_read_file
from app.utils.exceptions import FileProcessingException

logger = get_logger("similarity")


class SimilarityService:
    """Service for checking similarity between student submissions"""
    
    def __init__(self, db: Session):
        self.db = db
        self.file_processor = FileProcessor()
        self.progress_callback = None  # 进度回调函数

    def _sequence_similarity_fast(self, text1: str, text2: str) -> float:
        """
        轻量级序列相似度（用于长文本兜底）：
        - 取开头与结尾拼接，避免只看开头漏掉后文抄袭
        - 使用 SequenceMatcher（在截断后文本上），避免 O(n*m) DP 爆炸
        """
        max_chars = int(getattr(settings, "PLAGIARISM_TEXTSIM_MAX_CHARS", 8000) or 8000)
        max_chars = max(1000, min(max_chars, 20000))

        def _head_tail(s: str) -> str:
            s = (s or "").strip()
            if len(s) <= max_chars:
                return s
            half = max_chars // 2
            return s[:half] + "\n...\n" + s[-half:]

        a = _head_tail(text1)
        b = _head_tail(text2)
        if not a or not b:
            return 0.0
        return difflib.SequenceMatcher(None, a, b).ratio()
    
    def texts_near_duplicate(self, text1: str, text2: str) -> bool:
        """
        判定两篇正文是否为「同稿」或仅排版/空格/解析边界不同。
        calculate_similarity 对长文会偏保守；此处在去空白后做序列比例，供流水线同稿短路。
        """
        thr = float(
            getattr(settings, "PLAGIARISM_SELF_CHECK_SEQUENCE_RATIO", 0.985) or 0.985
        )
        a = re.sub(r"\s+", " ", (text1 or "").strip())
        b = re.sub(r"\s+", " ", (text2 or "").strip())
        if not a or not b:
            return False
        if a == b:
            return True
        na = re.sub(r"\s+", "", a)
        nb = re.sub(r"\s+", "", b)
        if na == nb:
            return True
        mx = max(len(na), len(nb), 1)
        if min(len(na), len(nb)) / mx < 0.92:
            return False
        n = 8000
        if len(na) <= n * 2:
            return difflib.SequenceMatcher(None, na, nb).ratio() >= thr
        r_head = difflib.SequenceMatcher(None, na[:n], nb[:n]).ratio()
        r_tail = difflib.SequenceMatcher(None, na[-n:], nb[-n:]).ratio()
        if r_head >= thr and r_tail >= thr:
            return True
        cap = 20000
        sa, sb = na[:cap], nb[:cap]
        return difflib.SequenceMatcher(None, sa, sb).ratio() >= thr

    def calculate_similarity(self, text1: str, text2: str) -> float:
        """
        Calculate similarity between two texts (0.0 to 1.0)
        
        Uses multiple similarity metrics:
        - Character-level overlap (30%)
        - Word-level Jaccard similarity (40%)
        - Word sequence similarity (30%)
        """
        # Ensure texts are not empty
        if not text1.strip() or not text2.strip():
            return 0.0
        
        # Normalize texts
        text1 = re.sub(r'\s+', ' ', text1.strip())
        text2 = re.sub(r'\s+', ' ', text2.strip())
        
        # Handle parsing failures
        if "DOC文件解析失败" in text1 and "DOC文件解析失败" in text2:
            id1 = re.search(r'唯一ID: ([0-9a-f]+)', text1)
            id2 = re.search(r'唯一ID: ([0-9a-f]+)', text2)
            if id1 and id2:
                if id1.group(1) == id2.group(1):
                    return 0.9999
                else:
                    return 0.1
            else:
                return 0.2
        
        if "DOC文件解析失败" in text1 or "DOC文件解析失败" in text2:
            return 0.1
        
        # Method 1: Character-level overlap
        min_len = min(len(text1), len(text2))
        max_len = max(len(text1), len(text2))
        
        if min_len < 10:
            return 0.1
        
        chars1 = set(text1)
        chars2 = set(text2)
        char_overlap = len(chars1.intersection(chars2)) / len(chars1.union(chars2)) if len(chars1.union(chars2)) > 0 else 0.0
        
        # Method 2: Word-level Jaccard similarity
        words1 = text1.split()
        words2 = text2.split()
        
        if not words1 or not words2:
            return char_overlap
        
        set1 = set(words1)
        set2 = set(words2)
        intersection = len(set1.intersection(set2))
        union = len(set1.union(set2))
        jaccard_similarity = intersection / union if union > 0 else 0.0
        
        # Method 3: Word sequence similarity
        # 注意：原实现对 words 做“最长公共子串”的 O(n*m) DP，长文会导致严重性能问题（快检历史库对比易超时）。
        # 策略：短文本保留 DP；长文本降级为截断版 SequenceMatcher。
        n1 = len(words1)
        n2 = len(words2)
        max_n = max(n1, n2, 1)
        # 控制 DP 的上限，避免内存/时间爆炸
        max_dp_cells = int(getattr(settings, "PLAGIARISM_TEXTSIM_MAX_DP_CELLS", 200_000) or 200_000)
        max_dp_cells = max(10_000, min(max_dp_cells, 5_000_000))
        use_dp = (n1 + 1) * (n2 + 1) <= max_dp_cells

        if use_dp:
            max_match = 0
            dp = [[0] * (n2 + 1) for _ in range(n1 + 1)]
            for i in range(1, n1 + 1):
                wi = words1[i - 1]
                row = dp[i]
                prev_row = dp[i - 1]
                for j in range(1, n2 + 1):
                    if wi == words2[j - 1]:
                        v = prev_row[j - 1] + 1
                        row[j] = v
                        if v > max_match:
                            max_match = v
                    else:
                        row[j] = 0
            sequence_similarity = max_match / max_n
        else:
            sequence_similarity = self._sequence_similarity_fast(text1, text2)
        
        # Weighted average
        final_similarity = (char_overlap * 0.3 + jaccard_similarity * 0.4 + sequence_similarity * 0.3)
        
        # Length ratio adjustment
        length_ratio = min_len / max_len if max_len > 0 else 0.0
        final_similarity *= length_ratio
        
        # Cap similarity
        if final_similarity >= 0.9999:
            final_similarity = 0.9999
        
        # Adjust similarity curve（长文同稿时 pow 会过度压低；高重合时减弱曲线）
        if length_ratio >= 0.97 and jaccard_similarity >= 0.9 and sequence_similarity >= 0.85:
            raw_blend = char_overlap * 0.3 + jaccard_similarity * 0.4 + sequence_similarity * 0.3
            return min(0.9999, float(raw_blend * length_ratio))
        final_similarity = final_similarity ** 1.3

        return final_similarity
    
    def find_similar_segments(
        self,
        text1: str,
        text2: str,
        window_size: int = 150,
        threshold: float = 0.2,
        min_length: int = 20,
        overall_min_sim: Optional[float] = None,
    ) -> List[Dict]:
        """Find similar segments between two texts"""
        if not text1.strip() or not text2.strip():
            return []
        
        # Normalize texts
        text1 = re.sub(r'\s+', ' ', text1.strip())
        text2 = re.sub(r'\s+', ' ', text2.strip())
        
        # Calculate overall similarity
        # 如果调用方显式传了参数，就以调用方为准；
        # 只有当调用方使用默认值时，才采用 settings 的调参值。
        default_window_size = 150
        default_threshold = 0.2
        default_min_length = 20

        # 如果调用方显式传入了 threshold（不等于默认值），
        # 则视为“明确的放松意图”，不再用 adj_floor 强行抬高阈值。
        threshold_is_explicit = threshold != default_threshold

        if window_size == default_window_size:
            window_size = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_WINDOW_SIZE", window_size)
        if threshold == default_threshold:
            threshold = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_THRESHOLD_DEFAULT", threshold)
        if min_length == default_min_length:
            min_length = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_MIN_LENGTH", min_length)

        overall_similarity = self.calculate_similarity(text1, text2)
        
        similar_segments = []
        
        min_overall_sim = (
            overall_min_sim
            if overall_min_sim is not None
            else getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15)
        )
        if overall_similarity < min_overall_sim:
            return []
        
        def _sample_evenly_with_index(items: List[str], max_items: int) -> List[Tuple[str, int]]:
            """Evenly sample segments across the whole text (keep original index)."""
            if len(items) <= max_items:
                return [(items[i], i) for i in range(len(items))]
            if max_items <= 1:
                return [(items[0], 0)]
            # indices in [0, len(items)-1]
            indices = [
                int(round(i * (len(items) - 1) / (max_items - 1)))
                for i in range(max_items)
            ]
            sampled: List[Tuple[str, int]] = []
            last_idx = None
            for idx in indices:
                if last_idx is None or idx != last_idx:
                    sampled.append((items[idx], idx))
                    last_idx = idx
            return sampled

        # Split into segments
        segs1_full = self._split_into_segments(text1, window_size)
        segs2_full = self._split_into_segments(text2, window_size)

        # Evenly sample segments for performance; avoid only checking the beginning/end
        # (拼接两份来源时，中间段也必须覆盖到)
        max_items = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_MAX_ITEMS", 20)
        sampled1 = _sample_evenly_with_index(segs1_full, max_items=max_items)
        sampled2 = _sample_evenly_with_index(segs2_full, max_items=max_items)

        # Final pairwise compare caps (<= 10*10)
        max_compare = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_MAX_COMPARE_SEGMENTS", 10)
        compare_segments1 = sampled1[:max_compare]
        compare_segments2 = sampled2[:max_compare]
        
        adj_floor = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_ADJUST_FLOOR", 0.3)
        adj_factor = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_ADJUST_FACTOR", 0.7)
        adj_cap = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_ADJUST_CAP", 0.8)
        adjusted_candidates = [
            threshold,
            min(overall_similarity * adj_factor, adj_cap),
        ]
        if not threshold_is_explicit:
            adjusted_candidates.append(adj_floor)
        adjusted_threshold = max(adjusted_candidates)
        # 显式传入低于默认的 threshold（如证据链 0.08）时，不得再用 overall*adj_factor 抬高门限，
        # 否则「放松」形同虚设，易出现 rerank 极高但对比片段为空。
        if threshold_is_explicit and threshold < default_threshold:
            adjusted_threshold = float(threshold)
        max_segments = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_MAX_OUTPUT", 10)
        min_pair_quality_pct = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_MIN_PAIR_QUALITY_PCT", 20.0)
        min_seg_chars = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_MIN_SEGMENT_CHARS", 30)
        # 当调用方明确传入了更小的 threshold（例如证据兜底时的 0.08），
        # 需要同步放松 min_pair_quality_pct 否则会出现：前面已经允许低相似度进入，
        # 但后面的质量百分比过滤又把它们全部清空（导致 segments 为空）。
        if threshold_is_explicit and threshold < default_threshold:
            min_pair_quality_pct = min(min_pair_quality_pct, float(threshold) * 100.0)

        for i, (seg1, orig_i) in enumerate(compare_segments1):
            if not seg1.strip() or len(seg1.strip()) < min_length:
                continue
            for j, (seg2, orig_j) in enumerate(compare_segments2):
                if not seg2.strip() or len(seg2.strip()) < min_length:
                    continue

                seg_similarity = self.calculate_similarity(seg1, seg2)

                if seg_similarity >= adjusted_threshold:
                    pos1 = orig_i * window_size
                    pos2 = orig_j * window_size
                    
                    similar_segments.append({
                        "text1_segment": seg1,
                        "text2_segment": seg2,
                        "similarity": round(seg_similarity * 100, 2),
                        "position1": pos1,
                        "position2": pos2
                    })
        
        filtered_segments = []
        for s in similar_segments:
            pct = float(s.get("similarity", 0) or 0)
            if pct < min_pair_quality_pct:
                continue
            t1 = (s.get("text1_segment") or "").strip()
            t2 = (s.get("text2_segment") or "").strip()
            if min(len(t1), len(t2)) < min_seg_chars:
                continue
            filtered_segments.append(s)
        similar_segments = filtered_segments

        if len(similar_segments) > max_segments:
            similar_segments = similar_segments[:max_segments]

        if not similar_segments:
            return []

        similar_segments.sort(key=lambda x: x['similarity'], reverse=True)

        return similar_segments
    
    def _split_into_segments(self, text: str, segment_size: int) -> List[str]:
        """Split text into segments of specified size"""
        text = re.sub(r'\s+', ' ', text.strip())
        
        if not text:
            return []
        
        if len(text) <= segment_size:
            return [text]
        
        segments = []
        for i in range(0, len(text), segment_size):
            segment = text[i:i+segment_size]
            segments.append(segment)
        
        return segments
    
    def check_submission_similarity(
        self,
        submission_version_id: int,
        check_scope: str = "assignment"
    ) -> Dict[str, Any]:
        """
        Check similarity of a submission against other submissions

        Args:
            submission_version_id: ID of the submission version to check
            check_scope: Scope of checking - "assignment" (same assignment),
                        "course" (same course), or "all" (all submissions)

        Returns:
            Dictionary containing similarity results
        """
        # Report progress: Starting initialization
        if self.progress_callback:
            self.progress_callback(0, "初始化查重任务...")

        # Get the submission version
        version = self.db.query(SubmissionVersion).filter(
            SubmissionVersion.id == submission_version_id
        ).first()

        if not version:
            raise ValueError(f"Submission version {submission_version_id} not found")

        submission = version.submission
        if not submission:
            raise ValueError(f"Submission not found for version {submission_version_id}")

        # Report progress: File parsing
        if self.progress_callback:
            self.progress_callback(15, "解析当前提交文件...")

        # Extract text from current submission
        try:
            # 使用安全的文件读取方法，包含路径验证和存在性检查
            content = safe_read_file(version.file_path)

            current_text = self.file_processor.parse_file_content(content, version.file_name, start_from_page=5)
        except FileProcessingException as e:
            logger.error(f"文件处理失败 - 提交版本ID: {submission_version_id}, 错误: {str(e)}")
            raise ValueError(f"文件读取失败: {str(e)}")
        except ValueError as e:
            # 重新抛出ValueError（文件格式错误）
            raise
        except Exception as e:
            logger.error(f"解析提交文件失败 - 提交版本ID: {submission_version_id}, 错误: {str(e)}", exc_info=True)
            raise ValueError(f"解析文件失败: {str(e)}")

        # Get comparison submissions based on scope
        comparison_versions = self._get_comparison_versions(submission, check_scope)

        if not comparison_versions:
            if self.progress_callback:
                self.progress_callback(100, "查重完成，没有可对比的文档")
            return {
                "submission_version_id": submission_version_id,
                "check_scope": check_scope,
                "total_compared": 0,
                "results": []
            }

        # Calculate similarity with each comparison submission
        results = []
        total_comparisons = len(comparison_versions)

        # Progress tracking for comparison phase (20-90%)
        progress_base = 20
        progress_range = 70

        for i, comp_version in enumerate(comparison_versions):
            # Skip comparing with itself
            if comp_version.id == submission_version_id:
                continue
            
            try:
                # Report progress for each comparison
                progress = progress_base + int((i / total_comparisons) * progress_range)
                if self.progress_callback:
                    self.progress_callback(
                        progress,
                        f"对比文档 {i+1}/{total_comparisons}..."
                    )

                # Extract text from comparison submission - 使用安全的文件读取方法
                comp_content = safe_read_file(comp_version.file_path)

                comp_text = self.file_processor.parse_file_content(comp_content, comp_version.file_name, start_from_page=5)

                # Calculate similarity
                similarity = self.calculate_similarity(current_text, comp_text)

                # Find similar segments
                similar_segments = self.find_similar_segments(current_text, comp_text)
                
                # Get submission info
                comp_submission = comp_version.submission
                comp_student = None
                if comp_submission and comp_submission.student_id:
                    from app.models.user import User
                    comp_student = self.db.query(User).filter(User.id == comp_submission.student_id).first()
                
                results.append({
                    "comparison_submission_id": comp_submission.id if comp_submission else None,
                    "comparison_version_id": comp_version.id,
                    "comparison_student_id": comp_student.id if comp_student else (comp_submission.student_id if comp_submission else None),
                    "comparison_student_name": comp_student.name if comp_student else "未知",
                    "comparison_student_number": comp_student.student_id if comp_student else None,
                    "similarity": round(similarity * 100, 2),
                    "similar_segments": similar_segments
                })
            except Exception as e:
                # Skip if comparison fails
                logger.warning(
                    f"比较失败 - 提交版本ID: {comp_version.id}",
                    extra={"version_id": comp_version.id},
                    exc_info=True
                )
                continue
        
        # Sort by similarity (descending)
        results.sort(key=lambda x: x["similarity"], reverse=True)
        
        return {
            "submission_version_id": submission_version_id,
            "check_scope": check_scope,
            "total_compared": len(results),
            "results": results
        }
    
    def _get_comparison_versions(
        self,
        submission: Submission,
        check_scope: str
    ) -> List[SubmissionVersion]:
        """Get list of submission versions to compare against"""
        if check_scope == "assignment":
            # Compare with other submissions in the same assignment
            other_submissions = self.db.query(Submission).filter(
                Submission.assignment_id == submission.assignment_id,
                Submission.id != submission.id
            ).all()
        elif check_scope == "course":
            # Compare with other submissions in the same course
            assignment = submission.assignment
            if not assignment:
                return []
            
            other_submissions = self.db.query(Submission).join(
                Submission.assignment
            ).filter(
                Submission.assignment.has(course_name=assignment.course_name),
                Submission.id != submission.id
            ).all()
        elif check_scope == "all":
            # Compare with all other submissions
            other_submissions = self.db.query(Submission).filter(
                Submission.id != submission.id
            ).all()
        else:
            return []
        
        # Get latest version of each submission
        comparison_versions = []
        for other_sub in other_submissions:
            if other_sub.versions:
                # Get the latest version
                latest_version = other_sub.versions[-1]
                comparison_versions.append(latest_version)
        
        return comparison_versions

    def check_batch_result_similarity(
        self,
        batch_result_id: int,
        check_scope: str = "course"
    ) -> Dict[str, Any]:
        """
        Check similarity of a batch result against other documents

        Args:
            batch_result_id: ID of the batch result to check
            check_scope: Scope of checking - "course" (same course), or "all" (all documents)

        Returns:
            Dictionary containing similarity results
        """
        from app.models.grading import BatchGradingResult
        from app.models.teacher_document import TeacherDocument
        from datetime import datetime

        # Get the batch result
        batch_result = self.db.query(BatchGradingResult).filter(
            BatchGradingResult.id == batch_result_id
        ).first()

        if not batch_result:
            return {"error": "Batch result not found"}

        # Extract text from batch result file
        try:
            text1 = self.file_processor.extract_text_from_document(batch_result.file_path, start_from_page=1)
        except Exception as e:
            logger.error(f"Failed to extract text from batch result {batch_result_id}: {e}")
            # For now, return a mock result if file extraction fails
            return {
                "total_compared": 0,
                "total_docs_checked": 0,
                "results": [],
                "checked_at": datetime.now().isoformat(),
                "check_scope": check_scope,
                "note": f"File extraction failed: {str(e)}"
            }

        results = []
        total_docs_checked = 0

        # Get documents to compare against based on scope
        if check_scope == "course":
            # Compare with other batch results and teacher documents in same course
            other_batch_results = self.db.query(BatchGradingResult).filter(
                BatchGradingResult.id != batch_result_id,
                BatchGradingResult.course_name == batch_result.course_name
            ).all()

            teacher_docs = self.db.query(TeacherDocument).filter(
                TeacherDocument.course_name == batch_result.course_name
            ).all()
        else:  # "all"
            # Compare with all other documents
            other_batch_results = self.db.query(BatchGradingResult).filter(
                BatchGradingResult.id != batch_result_id
            ).all()

            teacher_docs = self.db.query(TeacherDocument).all()

        # Check against other batch results
        total_batch_results = len(other_batch_results)
        for i, other_result in enumerate(other_batch_results):
            try:
                # Report progress for batch results comparison
                progress = 20 + int((i / (total_batch_results + len(teacher_docs))) * 70)
                if self.progress_callback:
                    self.progress_callback(
                        progress,
                        f"对比批量结果 {i+1}/{total_batch_results}..."
                    )

                text2 = self.file_processor.extract_text_from_document(other_result.file_path, start_from_page=1)
                similarity = self.calculate_similarity(text1, text2)

                if similarity > 0.1:  # Only include results above threshold
                    results.append({
                        "doc_id": f"batch_{other_result.id}",
                        "filename": other_result.filename,
                        "student_name": other_result.student_name,
                        "student_id": other_result.student_id,
                        "similarity": round(similarity, 4),
                        "doc_type": "batch_result",
                        "similar_segments": self.find_similar_segments(text1, text2, threshold=similarity)
                    })
            except Exception as e:
                logger.warning(f"Failed to compare with batch result {other_result.id}: {e}")
                continue
            finally:
                total_docs_checked += 1

        # Check against teacher documents
        total_teacher_docs = len(teacher_docs)
        for i, teacher_doc in enumerate(teacher_docs):
            try:
                # Report progress for teacher documents comparison
                progress = 20 + int(((total_batch_results + i) / (total_batch_results + total_teacher_docs)) * 70)
                if self.progress_callback:
                    self.progress_callback(
                        progress,
                        f"对比教师文档 {i+1}/{total_teacher_docs}..."
                    )

                text2 = self.file_processor.extract_text_from_document(teacher_doc.file_path, start_from_page=1)
                similarity = self.calculate_similarity(text1, text2)

                if similarity > 0.1:  # Only include results above threshold
                    results.append({
                        "doc_id": f"teacher_{teacher_doc.id}",
                        "filename": teacher_doc.filename,
                        "student_name": teacher_doc.student_name or teacher_doc.author,
                        "student_id": teacher_doc.student_id,
                        "similarity": round(similarity, 4),
                        "doc_type": "teacher_document",
                        "similar_segments": self.find_similar_segments(text1, text2, threshold=similarity)
                    })
            except Exception as e:
                logger.warning(f"Failed to compare with teacher document {teacher_doc.id}: {e}")
                continue
            finally:
                total_docs_checked += 1

        # Sort results by similarity (highest first)
        results.sort(key=lambda x: x["similarity"], reverse=True)

        return {
            "total_compared": len(results),
            "total_docs_checked": total_docs_checked,
            "results": results,
            "checked_at": datetime.now().isoformat(),
            "check_scope": check_scope
        }

