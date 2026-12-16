"""#14562 (Decision 826: A, Call 387): Add 'great' to ck_ranking_grades_grade on ranking_grades.

PILLAR: DISCOVER.
SHIP: a grader marks a card Great in one tap; Great stays in Rodeo and is counted apart.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "ranking_grades_great_826a"
down_revision: Union[str, None] = "ranking_grades_dull_811a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Widen ck_ranking_grades_grade to allow 'great'."""
    with op.batch_alter_table("ranking_grades") as batch_op:
        batch_op.drop_constraint("ck_ranking_grades_grade", type_="check")
        batch_op.create_check_constraint(
            "ck_ranking_grades_grade",
            "grade IN ('shareable', 'interesting', 'neither', 'dull', 'great')",
        )


def downgrade() -> None:
    """Restore ck_ranking_grades_grade to four values without 'great'."""
    with op.batch_alter_table("ranking_grades") as batch_op:
        batch_op.drop_constraint("ck_ranking_grades_grade", type_="check")
        batch_op.create_check_constraint(
            "ck_ranking_grades_grade",
            "grade IN ('shareable', 'interesting', 'neither', 'dull')",
        )
