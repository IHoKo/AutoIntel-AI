"""PDF documents and their page text."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The loader replaces a changed communication by deleting and inserting it in one
    # transaction. The deferred key lets its document survive that.
    op.execute("""
        CREATE TABLE document (
            document_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            nhtsa_id bigint NOT NULL UNIQUE
                REFERENCES communication DEFERRABLE INITIALLY DEFERRED,
            status text NOT NULL CHECK (status IN ('downloaded', 'not_found', 'unusable')),
            url text,
            file_name text,
            sha256 text,
            byte_size integer,
            page_count integer,
            error text,
            fetched_at timestamptz NOT NULL DEFAULT now(),
            parsed_at timestamptz,
            CHECK (status <> 'downloaded' OR (url, file_name, sha256, byte_size) IS NOT NULL)
        );
        CREATE INDEX document_sha256 ON document (sha256);

        CREATE TABLE document_page (
            document_id bigint NOT NULL REFERENCES document ON DELETE CASCADE,
            page_number integer NOT NULL CHECK (page_number > 0),
            text text NOT NULL,
            PRIMARY KEY (document_id, page_number)
        );
    """)


def downgrade() -> None:
    op.execute("DROP TABLE document_page, document;")
