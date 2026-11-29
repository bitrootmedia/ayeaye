# Import every model here so `import app.models` populates Base.metadata.
# Alembic's env.py imports this module for autogenerate to see the tables.
from app.models.bookmark import Bookmark
from app.models.changelog import ChangelogEntry
from app.models.checklist import TaskChecklist, TaskChecklistItem
from app.models.conversation import (
    Attachment,
    Conversation,
    ConversationMember,
    Message,
    MessageRead,
)
from app.models.embedding import Embedding
from app.models.export import Export
from app.models.idempotency import IdempotencyKey
from app.models.instance_admin import InstanceAdmin
from app.models.instance_settings import InstanceSettings
from app.models.intake import IntakeMention
from app.models.knowledge_base import Article, ArticleRevision, Book, BookMember, Fact
from app.models.login_event import LoginEvent
from app.models.mfa import MfaBackupCode, MfaTotpDevice
from app.models.note import TaskNote
from app.models.notification import Notification
from app.models.notification_channel import NotificationChannel
from app.models.oauth import OAuthAccessToken, OAuthAuthorizationCode, OAuthClient, OAuthGrant
from app.models.organisation import Organisation, OrganisationMember
from app.models.personal_note import PersonalNote
from app.models.pin import TaskPin
from app.models.planner import PlannerEntry
from app.models.presence import Announcement, OutOfOffice
from app.models.reminder import Reminder
from app.models.sheet import TaskSheet, TaskSheetCell, TaskSheetColumn, TaskSheetRow
from app.models.spark import Spark
from app.models.structure import (
    Project,
    ProjectGroup,
    ProjectMember,
    Team,
    TeamMember,
)
from app.models.tag import ArticleTag, FactTag, Tag, TaskTag
from app.models.task import Task, TaskEvent, TaskGrant
from app.models.task_dependency import TaskDependency
from app.models.task_revision import TaskRevision
from app.models.task_series import TaskSeries
from app.models.time_entry import TimeEntry
from app.models.token import PersonalAccessToken
from app.models.user import User
from app.models.working_hours import WorkingHour

__all__ = [
    "Announcement",
    "Article",
    "ArticleRevision",
    "ArticleTag",
    "Book",
    "BookMember",
    "Bookmark",
    "ChangelogEntry",
    "Embedding",
    "Conversation",
    "ConversationMember",
    "Attachment",
    "Message",
    "MessageRead",
    "Export",
    "Fact",
    "FactTag",
    "IdempotencyKey",
    "InstanceAdmin",
    "InstanceSettings",
    "LoginEvent",
    "MfaBackupCode",
    "MfaTotpDevice",
    "Notification",
    "NotificationChannel",
    "OAuthAccessToken",
    "OAuthAuthorizationCode",
    "OAuthClient",
    "OAuthGrant",
    "IntakeMention",
    "Organisation",
    "PersonalAccessToken",
    "OutOfOffice",
    "OrganisationMember",
    "PersonalNote",
    "PlannerEntry",
    "Project",
    "ProjectGroup",
    "ProjectMember",
    "Reminder",
    "Spark",
    "Tag",
    "Task",
    "TaskChecklist",
    "TaskChecklistItem",
    "TaskDependency",
    "TaskEvent",
    "TaskGrant",
    "TaskNote",
    "TaskPin",
    "TaskRevision",
    "TaskSeries",
    "TaskSheet",
    "TaskSheetCell",
    "TaskSheetColumn",
    "TaskSheetRow",
    "TaskTag",
    "TimeEntry",
    "Team",
    "TeamMember",
    "User",
    "WorkingHour",
]
