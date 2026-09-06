"""batch_grading_tasks 增加 vote_config_json 列（多轮投票批改配置）。"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260802_05"
down_revision: Union[str, None] = "20260510_04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("batch_grading_tasks"):
        return
    cols = {c["name"] for c in insp.get_columns("batch_grading_tasks")}
    if "vote_config_json" not in cols:
        op.add_column(
            "batch_grading_tasks",
            sa.Column("vote_config_json", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("batch_grading_tasks"):
        return
    cols = {c["name"] for c in insp.get_columns("batch_grading_tasks")}
    if "vote_config_json" in cols:
        op.drop_column("batch_grading_tasks", "vote_config_json")
