"""batch_grading_results 增加 teacher_document_id，关联教师文档表。"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260510_04"
down_revision: Union[str, None] = "20260503_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    insp = sa.inspect(bind)
    if not insp.has_table("batch_grading_results"):
        return
    cols = {c["name"] for c in insp.get_columns("batch_grading_results")}
    idx_names = {
        ix["name"]
        for ix in insp.get_indexes("batch_grading_results") or []
        if ix.get("name")
    }

    if "teacher_document_id" not in cols:
        op.add_column(
            "batch_grading_results",
            sa.Column("teacher_document_id", sa.Integer(), nullable=True),
        )
    if "ix_batch_grading_results_teacher_document_id" not in idx_names:
        op.create_index(
            "ix_batch_grading_results_teacher_document_id",
            "batch_grading_results",
            ["teacher_document_id"],
            unique=False,
        )

    # SQLite 不支持 ALTER 添加外键；ORM 仍可正常使用该列
    if dialect == "sqlite":
        return

    fk_names = {fk.get("name") for fk in insp.get_foreign_keys("batch_grading_results") or []}
    if "fk_batch_grading_results_teacher_document_id" in fk_names:
        return
    op.create_foreign_key(
        "fk_batch_grading_results_teacher_document_id",
        "batch_grading_results",
        "teacher_documents",
        ["teacher_document_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("batch_grading_results"):
        return
    cols = {c["name"] for c in insp.get_columns("batch_grading_results")}
    if "teacher_document_id" not in cols:
        return

    fk_name = "fk_batch_grading_results_teacher_document_id"
    for fk in insp.get_foreign_keys("batch_grading_results") or []:
        if fk.get("name") == fk_name or fk.get("constrained_columns") == ["teacher_document_id"]:
            op.drop_constraint(fk["name"], "batch_grading_results", type_="foreignkey")
            break
    else:
        try:
            op.drop_constraint(fk_name, "batch_grading_results", type_="foreignkey")
        except Exception:
            pass

    try:
        op.drop_index("ix_batch_grading_results_teacher_document_id", "batch_grading_results")
    except Exception:
        pass
    op.drop_column("batch_grading_results", "teacher_document_id")
