"""
Assignment management API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.assignment import Assignment
from app.schemas.assignment import AssignmentCreate, AssignmentResponse, AssignmentUpdate

router = APIRouter(prefix="/api/assignments", tags=["assignments"])


@router.get("", response_model=List[AssignmentResponse])
async def get_assignments(
    db: Session = Depends(get_db)
):
    """Get assignments"""
    assignments = db.query(Assignment).all()
    
    for assignment in assignments:
        assignment.total_students = 0
        assignment.submission_count = len(assignment.submissions)
    
    return assignments


@router.post("", response_model=AssignmentResponse)
async def create_assignment(
    assignment_data: AssignmentCreate,
    db: Session = Depends(get_db)
):
    """Create a new assignment"""
    assignment_dict = assignment_data.dict(exclude={'class_ids', 'template_file'})
    
    new_assignment = Assignment(
        **assignment_dict,
        created_by=1
    )
    db.add(new_assignment)
    db.commit()
    db.refresh(new_assignment)
    
    new_assignment.total_students = 0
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
    
    assignment.total_students = 0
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
            "student_name": "学生",
            "student_number": "",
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
    from app.utils.path_validator import validate_file_path
    from app.utils.exceptions import FileProcessingException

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
    
    try:
        template_path = validate_file_path(assignment.template_file_path)
    except FileProcessingException as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e.message)
        )
    if not template_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template file not found on server"
        )
    
    return FileResponse(
        path=str(template_path),
        filename=template_path.name,
        media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    )