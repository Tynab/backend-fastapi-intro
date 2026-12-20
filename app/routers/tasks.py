from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..dependencies import current_user, get_db
from ..models import Task, TaskStatus, User, now_utc
from ..schemas import TaskCreate, TaskOut, TaskUpdate, UserBrief
from ..task_service import visible_task, visible_tasks_query

router = APIRouter(prefix="/api", tags=["tasks"])


def commit_or_422(db: Session) -> None:
    """Người được giao có thể vừa xóa tài khoản giữa lúc kiểm tra và lúc ghi: báo 422 thay vì 500."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=422, detail="Người được giao không tồn tại") from None


@router.get("/users", response_model=list[UserBrief])
def users(db: Session = Depends(get_db), _: User = Depends(current_user)):
    """Chỉ trả ID và tên để chọn người được giao, không lộ email."""
    return db.scalars(select(User).order_by(User.name, User.id)).all()


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(
    response: Response,
    status: TaskStatus | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Liệt kê việc mới nhất trước. Tổng số việc (trước khi phân trang) nằm ở header X-Total-Count."""
    query = visible_tasks_query(user.id)
    if status is not None:
        query = query.where(Task.status == status.value)
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count()).select_from(query.subquery())))
    return db.scalars(query.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit).offset(offset)).all()


@router.post("/tasks", response_model=TaskOut, status_code=201)
def create_task(payload: TaskCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    assignee_id = payload.assignee_id or user.id
    if db.get(User, assignee_id) is None:
        raise HTTPException(status_code=422, detail="Người được giao không tồn tại")
    task = Task(
        title=payload.title, description=payload.description,
        priority=payload.priority.value, due_date=payload.due_date,
        created_by_id=user.id, assignee_id=assignee_id,
    )
    db.add(task)
    commit_or_422(db)
    db.refresh(task)
    return task


@router.get("/tasks/{task_id}", response_model=TaskOut)
def get_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return visible_task(task_id, db, user)


def assignee_may_change(changes: dict, task: Task) -> bool:
    """Người được giao chỉ được đổi trạng thái, hoặc trả việc lại cho người giao."""
    if set(changes) == {"status"}:
        return True
    return set(changes) == {"assignee_id"} and changes["assignee_id"] == task.created_by_id


@router.patch("/tasks/{task_id}", response_model=TaskOut)
def update_task(task_id: int, payload: TaskUpdate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    task = visible_task(task_id, db, user)
    changes = payload.model_dump(exclude_unset=True)
    if user.id != task.created_by_id and not assignee_may_change(changes, task):
        raise HTTPException(status_code=403, detail="Người được giao chỉ được đổi trạng thái hoặc trả lại việc")
    for field, value in changes.items():
        if field != "due_date" and value is None:
            raise HTTPException(status_code=422, detail=f"{field} không được để trống")
        if field == "assignee_id" and db.get(User, value) is None:
            raise HTTPException(status_code=422, detail="Người được giao không tồn tại")
        if field in ("status", "priority"):
            value = value.value
        setattr(task, field, value)
    task.updated_at = now_utc()
    commit_or_422(db)
    db.refresh(task)
    return task


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    task = visible_task(task_id, db, user)
    if task.created_by_id != user.id:
        raise HTTPException(status_code=403, detail="Chỉ người tạo được xóa công việc")
    db.delete(task)
    db.commit()
