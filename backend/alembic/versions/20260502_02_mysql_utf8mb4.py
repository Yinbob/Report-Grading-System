"""MySQL：将各表中 Text 列改为 utf8mb4，修复 metadata_json 等写入 µ 等字符时的 1366。

全表 CONVERT 会在旧 InnoDB（767 字节索引前缀）下触发 1071，故仅 MODIFY 大文本列。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260502_02"
down_revision: Union[str, None] = "20260423_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "mysql":
        return
    import app.models  # noqa: F401
    import app.models.paper_fingerprint  # noqa: F401
    from app.database import Base

    for table in Base.metadata.sorted_tables:
        for col in table.columns:
            if not isinstance(col.type, sa.Text):
                continue
            tname = table.name.replace("`", "")
            cname = col.name.replace("`", "")
            null_sql = " NULL" if col.nullable else " NOT NULL"
            op.execute(
                sa.text(
                    "ALTER TABLE `%s` MODIFY COLUMN `%s` LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci%s"
                    % (tname, cname, null_sql)
                )
            )


def downgrade() -> None:
    pass
