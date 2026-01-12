"""
Comment library API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.comment_library import CommentLibrary
from pydantic import BaseModel

router = APIRouter(prefix="/api/comment-library", tags=["comment-library"])


class CommentCreate(BaseModel):
    """Comment creation schema"""
    category: str
    content: str
    is_public: bool = False


class CommentUpdate(BaseModel):
    """Comment update schema"""
    category: Optional[str] = None
    content: Optional[str] = None
    is_public: Optional[bool] = None


class CommentResponse(BaseModel):
    """Comment response schema"""
    id: int
    user_id: int
    category: str
    content: str
    is_public: bool
    usage_count: int
    created_at: str
    updated_at: Optional[str] = None
    
    class Config:
        from_attributes = True


@router.get("", response_model=List[CommentResponse])
async def get_comments(
    category: Optional[str] = None,
    search: Optional[str] = None,
    include_public: bool = True,
    db: Session = Depends(get_db)
):
    """Get comment library"""
    query = db.query(CommentLibrary).filter(
        (CommentLibrary.user_id == 1) | (CommentLibrary.is_public == True)
    )
    
    if category:
        query = query.filter(CommentLibrary.category == category)
    
    if search:
        query = query.filter(CommentLibrary.content.contains(search))
    
    if not include_public:
        query = query.filter(CommentLibrary.user_id == 1)
    
    comments = query.order_by(CommentLibrary.usage_count.desc(), CommentLibrary.created_at.desc()).all()
    
    result = []
    for comment in comments:
        result.append({
            "id": comment.id,
            "user_id": comment.user_id,
            "category": comment.category,
            "content": comment.content,
            "is_public": comment.is_public,
            "usage_count": comment.usage_count,
            "created_at": comment.created_at.isoformat() if comment.created_at else None,
            "updated_at": comment.updated_at.isoformat() if comment.updated_at else None
        })
    
    return result


@router.post("", response_model=CommentResponse)
async def create_comment(
    comment_data: CommentCreate,
    db: Session = Depends(get_db)
):
    """Create a new comment"""
    new_comment = CommentLibrary(
        user_id=1,
        category=comment_data.category,
        content=comment_data.content,
        is_public=comment_data.is_public
    )
    db.add(new_comment)
    db.commit()
    db.refresh(new_comment)
    
    return {
        "id": new_comment.id,
        "user_id": new_comment.user_id,
        "category": new_comment.category,
        "content": new_comment.content,
        "is_public": new_comment.is_public,
        "usage_count": new_comment.usage_count,
        "created_at": new_comment.created_at.isoformat() if new_comment.created_at else None,
        "updated_at": new_comment.updated_at.isoformat() if new_comment.updated_at else None
    }


@router.put("/{comment_id}", response_model=CommentResponse)
async def update_comment(
    comment_id: int,
    comment_update: CommentUpdate,
    db: Session = Depends(get_db)
):
    """Update a comment"""
    comment = db.query(CommentLibrary).filter(CommentLibrary.id == comment_id).first()
    if not comment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comment not found"
        )
    
    # 只能修改自己的评语
    if comment.user_id != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Can only update your own comments"
        )
    
    update_data = comment_update.dict(exclude_unset=True)
    for key, value in update_data.items():
        setattr(comment, key, value)
    
    db.commit()
    db.refresh(comment)
    
    return {
        "id": comment.id,
        "user_id": comment.user_id,
        "category": comment.category,
        "content": comment.content,
        "is_public": comment.is_public,
        "usage_count": comment.usage_count,
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
        "updated_at": comment.updated_at.isoformat() if comment.updated_at else None
    }


@router.delete("/{comment_id}")
async def delete_comment(
    comment_id: int,
    db: Session = Depends(get_db)
):
    """Delete a comment"""
    comment = db.query(CommentLibrary).filter(CommentLibrary.id == comment_id).first()
    if not comment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comment not found"
        )
    
    # 只能删除自己的评语
    if comment.user_id != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Can only delete your own comments"
        )
    
    db.delete(comment)
    db.commit()
    return {"message": "Comment deleted successfully"}


@router.post("/{comment_id}/use")
async def use_comment(
    comment_id: int,
    db: Session = Depends(get_db)
):
    """记录评语使用（增加使用次数）"""
    comment = db.query(CommentLibrary).filter(CommentLibrary.id == comment_id).first()
    if not comment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comment not found"
        )
    
    comment.usage_count += 1
    db.commit()
    db.refresh(comment)
    
    return {
        "id": comment.id,
        "usage_count": comment.usage_count
    }

