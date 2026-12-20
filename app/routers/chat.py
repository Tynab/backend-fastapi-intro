import logging
import threading
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAIError
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session, selectinload

from ..dependencies import current_user, get_db
from ..models import ChatMessage, ChatUsage, Task, TaskPriority, TaskStatus, User, now_utc
from ..schemas import ChatIn, ChatMessageOut, ChatOut
from ..task_service import visible_tasks_query

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger("taskflow.chat")

CONTEXT_TASK_LIMIT = 50
HISTORY_LIMIT = 6
# Câu hỏi chưa có trả lời quá lâu (ví dụ server bị tắt giữa chừng) không còn chặn câu hỏi mới.
PENDING_TIMEOUT = timedelta(minutes=2)
# SQLite bỏ qua FOR UPDATE, nên trong cùng một tiến trình ta khóa thêm đoạn "kiểm tra rồi ghi".
_admission_lock = threading.Lock()


@router.get("/history", response_model=list[ChatMessageOut])
def chat_history(db: Session = Depends(get_db), user: User = Depends(current_user)):
    messages = db.scalars(select(ChatMessage).where(ChatMessage.user_id == user.id)
                          .order_by(ChatMessage.id.desc()).limit(20)).all()
    return list(reversed(messages))


@router.delete("/history", status_code=204)
def clear_history(db: Session = Depends(get_db), user: User = Depends(current_user)):
    db.execute(delete(ChatMessage).where(ChatMessage.user_id == user.id))
    db.commit()


def context_tasks_query(user_id: int):
    """Việc đưa cho chatbot: việc chưa xong trước, rồi ưu tiên cao, hạn gần, mới tạo."""
    priority_rank = case(
        (Task.priority == TaskPriority.high.value, 0),
        (Task.priority == TaskPriority.medium.value, 1),
        else_=2,
    )
    return (
        visible_tasks_query(user_id)
        .options(selectinload(Task.assignee), selectinload(Task.creator))
        .order_by(
            case((Task.status == TaskStatus.done.value, 1), else_=0),
            priority_rank,
            case((Task.due_date.is_(None), 1), else_=0),
            Task.due_date,
            Task.id.desc(),
        )
    )


def _admit_question(db: Session, user: User, settings):
    """Kiểm tra giới hạn rồi ghi một lượt dùng. Trả về lượt dùng và dữ liệu cần gửi cho AI."""
    # Khóa dòng của người dùng (PostgreSQL: SELECT ... FOR UPDATE) để các bước đếm và ghi
    # dưới đây không chạy chồng lên nhau giữa nhiều yêu cầu, kể cả khi có nhiều worker.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    now = now_utc()
    pending = db.scalar(select(func.count(ChatUsage.id)).where(
        ChatUsage.user_id == user.id,
        ChatUsage.completed_at.is_(None),
        ChatUsage.created_at > now - PENDING_TIMEOUT,
    ))
    if pending:
        db.rollback()
        raise HTTPException(status_code=429, detail="Câu hỏi trước vẫn đang được xử lý")
    calls = db.scalar(select(func.count(ChatUsage.id)).where(
        ChatUsage.user_id == user.id,
        ChatUsage.created_at >= now - timedelta(hours=1),
    ))
    if calls >= settings.ai_max_requests_per_hour:
        db.rollback()
        raise HTTPException(status_code=429, detail="Đã đạt giới hạn chatbot trong một giờ")

    total_tasks = db.scalar(select(func.count()).select_from(visible_tasks_query(user.id).subquery()))
    tasks = db.scalars(context_tasks_query(user.id).limit(CONTEXT_TASK_LIMIT)).all()
    history = list(reversed(db.scalars(select(ChatMessage).where(ChatMessage.user_id == user.id)
                                       .order_by(ChatMessage.id.desc()).limit(HISTORY_LIMIT)).all()))
    usage = ChatUsage(user_id=user.id, created_at=now)
    db.add(usage)
    # Ghi lượt dùng trước khi gọi AI: nó được tính vào giới hạn ngay, và kết nối database
    # được trả về pool trong lúc chờ AI trả lời (có thể tới 20 giây).
    db.commit()
    return usage, history, tasks, total_tasks


def provider_was_not_billed(error: Exception) -> bool:
    """Lỗi mà OpenAI chưa xử lý câu hỏi (bị từ chối, không kết nối được) thì trả lại lượt.

    Hết thời gian chờ hoặc trả lời rỗng (ví dụ hết token) vẫn có thể bị tính tiền, nên vẫn tính lượt.
    """
    if isinstance(error, APITimeoutError):
        return False
    return isinstance(error, APIStatusError | APIConnectionError)


@router.post("", response_model=ChatOut)
def chat(payload: ChatIn, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    settings = request.app.state.settings
    if settings.ai_mode != "demo" and not settings.openai_api_key:
        raise HTTPException(status_code=503, detail="Chưa cấu hình OPENAI_API_KEY")

    with _admission_lock:
        usage, history, tasks, total_tasks = _admit_question(db, user, settings)

    try:
        reply = request.app.state.chat_provider(
            payload.message, history, tasks,
            api_key=settings.openai_api_key, model=settings.openai_model,
            max_output_tokens=settings.openai_max_output_tokens, total_tasks=total_tasks,
        )
    except Exception as error:
        refunded = provider_was_not_billed(error)
        if refunded:
            db.delete(usage)
        else:
            usage.completed_at = now_utc()
            db.add(usage)
        db.commit()
        if isinstance(error, OpenAIError | RuntimeError):
            logger.warning("Chat provider failed for user %s (refunded=%s): %s: %s",
                           user.id, refunded, type(error).__name__, error)
            raise HTTPException(status_code=502, detail="Dịch vụ AI tạm thời không khả dụng") from None
        logger.exception("Unexpected chat provider error for user %s", user.id)
        raise
    usage.completed_at = now_utc()
    db.add(usage)
    db.add_all([
        ChatMessage(user_id=user.id, role="user", content=payload.message),
        ChatMessage(user_id=user.id, role="assistant", content=reply),
    ])
    db.commit()
    return ChatOut(reply=reply)
