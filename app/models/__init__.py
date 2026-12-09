"""Modeles SQLAlchemy - branches a la Base a l'import.

WARNING: Ces imports sont intentionnels et ne doivent pas etre supprimes meme s'ils
semblent inutilises. SQLAlchemy ne connait que les modeles importes au moins
une fois : sans eux, Base.metadata est vide et create_all() / Alembic ne
generent aucune table.
"""

from app.models.auth_session import AuthSession  # noqa: F401
from app.models.chat_conversation import ChatConversation  # noqa: F401
from app.models.chat_conversation import ChatMessage as ChatMessageModel  # noqa: F401
from app.models.database import DatabaseFile  # noqa: F401
from app.models.dataset_descriptor import DatasetDescriptor  # noqa: F401
from app.models.encrypted_draft import EncryptedDraft  # noqa: F401
from app.models.generated_sql import GeneratedSqlQuery  # noqa: F401
from app.models.workbook import WorkbookFile  # noqa: F401
