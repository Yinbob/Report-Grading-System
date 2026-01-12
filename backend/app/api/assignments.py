"""
Assignment management API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.assignment import Assignment
# 已删除 Class, ClassStudent, AssignmentClass 相关导入
from app.schemas.assignment import AssignmentCreate, AssignmentResponse, AssignmentUpdate

router = APIRouter(prefix="/api/assignments", tags=["assignments"])


@router.get("", response_model=List[AssignmentResponse])
async def get_assignments(
    db: Session = Depends(get_db)
):
    """Get assignments"""
    # 已删除班级相关功能，直接返回所有作业
    assignments = db.query(Assignment).all()
    
    # Add counts
    for assignment in assignments:
        assignment.total_students = 0  # 已删除班级功能，设为0
        assignment.submission_count = len(assignment.submissions)
    
    return assignments


@router.get("/my-assignments", response_model=List[AssignmentResponse])
async def get_my_assignments(
    db: Session = Depends(get_db)
):
    """Get current user's assignments (student endpoint)"""
    # 已删除班级功能，直接返回所有已发布的作业
    from app.models.submission import Submission
    
    # Only return published assignments
    assignments = db.query(Assignment).filter(
        Assignment.is_published == True
    ).all()
    
    # Get student's submissions (使用固定 student_id=1)
    student_submissions = db.query(Submission).filter(
        Submission.student_id == 1,
        Submission.assignment_id.in_([a.id for a in assignments])
    ).all()
    submissions_dict = {s.assignment_id: s for s in student_submissions}
    
    for assignment in assignments:
        assignment.total_students = 0  # 已删除班级功能
        assignment.submission_count = len(assignment.submissions)
        
        # Add student's submission if exists (convert to dict for response)
        if assignment.id in submissions_dict:
            submission = submissions_dict[assignment.id]
            # Convert submission to dict format
            status_value = submission.status.value if hasattr(submission.status, 'value') else str(submission.status)
            assignment.submission = {
                "id": submission.id,
                "status": status_value,
                "current_version": submission.current_version,
                "grading_result": {
                    "total_score": submission.grading_result.total_score
                } if submission.grading_result else None
            }
        else:
            assignment.submission = None
    
    return assignments


@router.post("", response_model=AssignmentResponse)
async def create_assignment(
    assignment_data: AssignmentCreate,
    db: Session = Depends(get_db)
):
    """Create a new assignment"""
    # 已删除班级功能，不再需要 class_ids
    assignment_dict = assignment_data.dict(exclude={'class_ids', 'template_file'})
    
    new_assignment = Assignment(
        **assignment_dict,
        created_by=1
    )
    db.add(new_assignment)
    db.commit()
    db.refresh(new_assignment)
    
    new_assignment.total_students = 0  # 已删除班级功能
    new_assignment.submission_count = 0
    
    return new_assignment


@router.get("/{assignment_id}", response_model=AssignmentResponse)
async def get_assignment(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """Get assignment details"""
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    # 已移除认证，直接返回作业详情
    assignment.total_students = 0  # 已删除班级功能
    assignment.submission_count = len(assignment.submissions)
    
    return assignment


@router.put("/{assignment_id}", response_model=AssignmentResponse)
async def update_assignment(
    assignment_id: int,
    assignment_update: AssignmentUpdate,
    db: Session = Depends(get_db)
):
    """Update assignment"""
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    update_data = assignment_update.dict(exclude_unset=True)
    for key, value in update_data.items():
        setattr(assignment, key, value)
    
    db.commit()
    db.refresh(assignment)
    
    assignment.total_students = 0
    assignment.submission_count = len(assignment.submissions)
    
    return assignment


@router.post("/{assignment_id}/publish")
async def publish_assignment(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """Publish assignment"""
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    assignment.is_published = True
    db.commit()
    
    return {"message": "Assignment published successfully"}


@router.get("/{assignment_id}/submissions")
async def get_assignment_submissions(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """Get assignment submissions for teacher"""
    from app.models.submission import Submission
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    from sqlalchemy.orm import selectinload
    submissions = db.query(Submission).options(
        selectinload(Submission.versions),
        selectinload(Submission.grading_result)
    ).filter(
        Submission.assignment_id == assignment_id
    ).all()
    
    # Format response
    result = []
    for submission in submissions:
        latest_version = submission.versions[-1] if submission.versions and len(submission.versions) > 0 else None
        # Handle status enum - convert to string
        status_value = submission.status.value if hasattr(submission.status, 'value') else str(submission.status)
        result.append({
            "id": submission.id,
            "student_id": submission.student_id,
            "student_name": "学生",  # 已移除学生关系
            "student_number": "",  # 已移除学生关系
            "status": status_value,
            "current_version": submission.current_version,
            "submitted_at": latest_version.submitted_at if latest_version else None,
            "has_grading": submission.grading_result is not None,
            "total_score": submission.grading_result.total_score if submission.grading_result else None
        })
    
    return result


@router.get("/{assignment_id}/template")
async def download_assignment_template(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """下载作业模板"""
    from fastapi.responses import FileResponse
    from pathlib import Path
    
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    if not assignment.template_file_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template file not found"
        )
    
    template_path = Path(assignment.template_file_path)
    if not template_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template file not found on server"
        )
    
    # 已移除认证，直接允许下载
    
    return FileResponse(
        path=str(template_path),
        filename=template_path.name,
        media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    )