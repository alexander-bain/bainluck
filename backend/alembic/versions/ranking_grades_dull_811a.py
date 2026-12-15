"""#14562 (Decision 811: A): Add 'dull' to ck_ranking_grades_grade on ranking_grades.

PILLAR: DISCOVER.
SHIP: labeling readers and storage accept the fourth 'dull' button value.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "ranking_grades_dull_811a"
down_revision: Union[str, None] = "guess_non_restorable_809b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Widen ck_ranking_grades_grade to allow 'dull'."""
    with op.batch_alter_table("ranking_grades") as batch_op:
        batch_op.drop_constraint("ck_ranking_grades_grade", type_="check")
        batch_op.create_check_constraint(
            "ck_ranking_grades_grade",
            "grade IN ('shareable', 'interesting', 'neither', 'dull')",
        )


def downgrade() -> None:
    """Restore ck_ranking_grades_grade to the original three values."""
    with op.batch_alter_table("ranking_grades") as batch_op:
        batch_op.drop_constraint("ck_ranking_grades_grade", type_="check")
        batch_op.create_check_constraint(
            "ck_ranking_grades_grade",
            "grade IN ('shareable', 'interesting', 'neither')",
        )
