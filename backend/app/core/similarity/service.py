"""
Similarity checking service for comparing student submissions
"""
import re
from typing import Dict, List, Optional, Any
from sqlalchemy.orm import Session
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
        
        # Method 3: Word sequence similarity (最长公共子串)
        # 使用动态规划找到最长公共子串
        max_match = 0
        dp = [[0] * (len(words2) + 1) for _ in range(len(words1) + 1)]
        
        for i in range(1, len(words1) + 1):
            for j in range(1, len(words2) + 1):
                if words1[i - 1] == words2[j - 1]:
                    dp[i][j] = dp[i - 1][j - 1] + 1
                    max_match = max(max_match, dp[i][j])
                else:
                    dp[i][j] = 0
        
        sequence_similarity = max_match / max(len(words1), len(words2)) if max(len(words1), len(words2)) > 0 else 0.0
        
        # Weighted average
        final_similarity = (char_overlap * 0.3 + jaccard_similarity * 0.4 + sequence_similarity * 0.3)
        
        # Length ratio adjustment
        length_ratio = min_len / max_len if max_len > 0 else 0.0
        final_similarity *= length_ratio
        
        # Cap similarity
        if final_similarity >= 0.9999:
            final_similarity = 0.9999
        
        # Adjust similarity curve
        final_similarity = final_similarity ** 1.3
        
        return final_similarity
    
    def find_similar_segments(self, text1: str, text2: str, window_size: int = 150, threshold: float = 0.3) -> List[Dict]:
        """Find similar segments between two texts"""
        if not text1.strip() or not text2.strip():
            return []
        
        # Normalize texts
        text1 = re.sub(r'\s+', ' ', text1.strip())
        text2 = re.sub(r'\s+', ' ', text2.strip())
        
        # Calculate overall similarity
        overall_similarity = self.calculate_similarity(text1, text2)
        
        similar_segments = []
        
        # Only find segments if overall similarity is high enough
        if overall_similarity < 0.15:
            sample_text1 = text1[:150] + "..." if len(text1) > 150 else text1
            sample_text2 = text2[:150] + "..." if len(text2) > 150 else text2
            
            return [{
                "text1_segment": sample_text1,
                "text2_segment": sample_text2,
                "similarity": round(overall_similarity * 100, 2),
                "position1": 0,
                "position2": 0
            }]
        
        # Split into segments
        segments1 = self._split_into_segments(text1, window_size)
        segments2 = self._split_into_segments(text2, window_size)
        
        # Limit segments for performance
        max_segments = 15
        segments1 = segments1[:max_segments]
        segments2 = segments2[:max_segments]
        
        # Compare segments
        compare_count = 5
        compare_segments1 = segments1[:compare_count] + (segments1[-compare_count:] if len(segments1) > compare_count else [])
        compare_segments2 = segments2[:compare_count] + (segments2[-compare_count:] if len(segments2) > compare_count else [])
        
        # Adjust threshold based on overall similarity
        adjusted_threshold = max(threshold, min(overall_similarity * 0.5, 0.6))
        
        # Find similar segments
        for i, seg1 in enumerate(compare_segments1):
            if not seg1.strip():
                continue
            
            for j in range(min(compare_count * 2, len(compare_segments2))):
                seg2 = compare_segments2[j]
                if not seg2.strip():
                    continue
                
                seg_similarity = self.calculate_similarity(seg1, seg2)
                
                if seg_similarity >= adjusted_threshold:
                    pos1 = i * window_size
                    pos2 = j * window_size
                    
                    similar_segments.append({
                        "text1_segment": seg1,
                        "text2_segment": seg2,
                        "similarity": round(seg_similarity * 100, 2),
                        "position1": pos1,
                        "position2": pos2
                    })
        
        # Limit results
        if len(similar_segments) > 5:
            similar_segments = similar_segments[:5]
        
        # If no segments found, return sample
        if not similar_segments:
            sample_text1 = text1[:150] + "..." if len(text1) > 150 else text1
            sample_text2 = text2[:150] + "..." if len(text2) > 150 else text2
            
            return [{
                "text1_segment": sample_text1,
                "text2_segment": sample_text2,
                "similarity": round(overall_similarity * 100, 2),
                "position1": 0,
                "position2": 0
            }]
        
        # Sort by similarity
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

