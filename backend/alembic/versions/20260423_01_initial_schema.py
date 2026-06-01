from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260423_01"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS comment_library"))
    bind = op.get_bind()
    import app.models  # noqa: F401
    import app.models.paper_fingerprint  # noqa: F401
    from app.database import Base

    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    import app.models  # noqa: F401
    import app.models.paper_fingerprint  # noqa: F401
    from app.database import Base

    Base.metadata.drop_all(bind=bind)
