"""Human incident workflow attestations on an existing case."""

from core.upgrade.revision import run_sql

revision = "0171_incident_workflow"
down_revision = "0170_run_parent_ended"


def upgrade() -> None:
    run_sql(__file__)


def downgrade() -> None:
    raise NotImplementedError(
        "Vigil schema revisions only run forward; restore instead"
    )
