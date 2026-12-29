"""Record how each page's text was obtained."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Pages read before this version may be scrambled, so their documents are parsed again.
    op.execute("""
        DELETE FROM document_page;
        UPDATE document SET parsed_at = NULL, page_count = NULL;
        ALTER TABLE document_page
            ADD method text NOT NULL CHECK (method IN ('embedded', 'ocr'));
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE document_page DROP COLUMN method;")
