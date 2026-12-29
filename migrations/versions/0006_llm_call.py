"""A record of each paid language model call."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE llm_call (
            llm_call_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT now(),
            purpose text NOT NULL,
            model text NOT NULL,
            prompt text NOT NULL,
            outcome text NOT NULL CHECK (outcome IN ('ok', 'refused', 'incomplete', 'invalid')),
            input_tokens integer NOT NULL,
            output_tokens integer NOT NULL,
            cost_usd numeric(12, 8) NOT NULL,
            latency_ms integer NOT NULL
        );
        COMMENT ON COLUMN llm_call.cost_usd IS
            'Estimated from the configured prices, ignoring cache discounts and surcharges';
    """)


def downgrade() -> None:
    op.execute("DROP TABLE llm_call;")
