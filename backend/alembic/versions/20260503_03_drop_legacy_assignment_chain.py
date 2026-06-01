"""移除未使用的学生作业链表及 teacher_documents.assignment_id。"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260503_03"
down_revision: Union[str, None] = "20260502_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    insp = sa.inspect(bind)

    if dialect == "mysql":
        op.execute(sa.text("SET FOREIGN_KEY_CHECKS=0"))

    if insp.has_table("teacher_documents"):
        cols = {c["name"] for c in insp.get_columns("teacher_documents")}
        if "assignment_id" in cols:
            if dialect == "sqlite":
                # SQLite 外键常无 name；先删 assignment_id 索引再 batch 删列，否则重建表时会 CREATE INDEX assignment_id 失败
                idx_names = {
                    ix["name"]
                    for ix in insp.get_indexes("teacher_documents") or []
                    if ix.get("name")
                }
                if "ix_teacher_documents_assignment_id" in idx_names:
                    op.drop_index(
                        "ix_teacher_documents_assignment_id",
                        table_name="teacher_documents",
                    )
                with op.batch_alter_table("teacher_documents") as batch_op:
                    batch_op.drop_column("assignment_id")
            else:
                for fk in insp.get_foreign_keys("teacher_documents") or []:
                    if fk.get("referred_table") == "assignments" and fk.get("name"):
                        op.drop_constraint(
                            fk["name"], "teacher_documents", type_="foreignkey"
                        )
                op.drop_column("teacher_documents", "assignment_id")

    insp = sa.inspect(bind)
    for tname in (
        "grading_history",
        "grading_results",
        "submission_versions",
        "submissions",
        "assignments",
    ):
        if insp.has_table(tname):
            op.drop_table(tname)

    if dialect == "mysql":
        op.execute(sa.text("SET FOREIGN_KEY_CHECKS=1"))


def downgrade() -> None:
    pass
