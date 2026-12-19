from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Record(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class Organization(Record):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    github_installation_id = models.PositiveBigIntegerField(null=True, blank=True, unique=True)
    github_account = models.CharField(max_length=100, blank=True)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, through="Membership")


class Role(models.TextChoices):
    ADMIN = "ADMIN", "Admin"
    MEMBER = "MEMBER", "Member"


class Membership(Record):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=10, choices=Role, default=Role.MEMBER)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "user"], name="one_membership"),
            models.CheckConstraint(condition=Q(role__in=Role.values), name="valid_member_role"),
        ]


class Invite(Record):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    email = models.EmailField(blank=True)
    token_digest = models.CharField(max_length=64, unique=True)
    role = models.CharField(max_length=10, choices=Role, default=Role.MEMBER)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)


class Project(Record):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        BUILDING = "BUILDING"
        READY = "READY"
        FAILED = "FAILED"

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    repository = models.CharField(max_length=200, help_text="owner/repository")
    github_repo_id = models.PositiveBigIntegerField(null=True, blank=True)
    encrypted_env = models.BinaryField(blank=True, default=bytes)
    default_branch = models.CharField(max_length=255, default="main")
    instructions = models.TextField(blank=True)
    startup_commands = models.JSONField(default=list)
    migration_commands = models.JSONField(default=list)
    required_services = models.JSONField(default=list)
    allowed_file_patterns = models.JSONField(default=list)
    dev_server_port = models.PositiveIntegerField(default=3000)
    template_id = models.CharField(max_length=255, blank=True)
    template_status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    build_log = models.TextField(blank=True)
    setup_revision = models.UUIDField(default=uuid4, editable=False)
    setup_started = models.DateTimeField(null=True, blank=True)
    setup_report = models.JSONField(default=dict, blank=True)
    setup_chat = models.JSONField(default=list, blank=True)
    install_commands = models.JSONField(default=list, blank=True)
    max_minutes = models.PositiveIntegerField(default=60)
    budget_usd = models.DecimalField(max_digits=8, decimal_places=2, default=5)

    def invalidate_setup(self):
        self.setup_revision = uuid4()
        self.template_status = self.Status.PENDING
        self.setup_started = None
        self.template_id = self.build_log = ""

    @property
    def local_snapshot(self):
        return bool(self.github_repo_id and self.template_id == "local:index.html")

    @property
    def uses_cloud(self):
        return bool(self.github_repo_id and not self.local_snapshot)

    @property
    def offers_snapshot(self):
        return (
            settings.PERSONAL
            and self.uses_cloud
            and "index.html" in self.setup_report.get("files", [])
            and (not self.allowed_file_patterns or "index.html" in self.allowed_file_patterns)
        )

    @property
    def can_launch(self):
        return bool(
            self.template_status == self.Status.READY
            and self.template_id
            and self.github_repo_id
            and self.setup_report.get("sha")
        )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "repository"], name="one_repo_per_org"),
            models.CheckConstraint(condition=Q(dev_server_port__range=(1, 65535)), name="valid_port"),
            models.CheckConstraint(
                condition=Q(budget_usd__gt=0, max_minutes__gt=0), name="positive_limits"
            ),
        ]


class PersonalKey(Record):
    provider = models.CharField(max_length=20, default="openai")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    ciphertext = models.BinaryField()
    updated_at = models.DateTimeField(auto_now=True)


class PersonalConnection(models.Model):
    """Local, single-account profile. Never used on a shared server."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True)
    repository = models.CharField(max_length=200, blank=True)
    repository_id = models.PositiveBigIntegerField(null=True)
    branch = models.CharField(max_length=255, blank=True)
    github_token = models.BinaryField(default=bytes, blank=True)
    allow_publish = models.BooleanField(default=False)
    sandbox_key = models.BinaryField(default=bytes, blank=True)

    @classmethod
    def current(cls):
        from django.contrib.auth import get_user_model

        if not settings.PERSONAL or not settings.EXTERNAL or get_user_model().objects.count() != 1:
            return None
        return cls.objects.first()

    @classmethod
    def e2b_key(cls):
        from .vault import unseal

        if not settings.EXTERNAL:
            return ""
        if not settings.PERSONAL:
            return settings.E2B_API_KEY
        link = cls.current()
        return unseal(link.sandbox_key) if link and link.sandbox_key else ""

    @classmethod
    def has_sandbox(cls):
        if not settings.ALLOW_E2B:
            return False
        if not settings.PERSONAL:
            return bool(settings.EXTERNAL and settings.E2B_API_KEY)
        link = cls.current()
        return bool(link and link.sandbox_key)


OUTCOMES = {"PR_CREATED": "PR opened", "COMMITTED_TO_MAIN": "Merged", "DISCARDED": "Discarded"}


class CodingSession(Record):
    """A unit of engineering work, independent of the browser's login session."""

    class Status(models.TextChoices):
        STARTING = "STARTING"
        RUNNING = "RUNNING"
        STOPPING = "STOPPING"
        COMPLETED = "COMPLETED"
        ERRORED = "ERRORED"
        TIMED_OUT = "TIMED_OUT"

    class Outcome(models.TextChoices):
        PR_CREATED = "PR_CREATED"
        COMMITTED_TO_MAIN = "COMMITTED_TO_MAIN"
        DISCARDED = "DISCARDED"

    project = models.ForeignKey(Project, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    branch_name = models.CharField(max_length=255)
    base_commit = models.CharField(max_length=40, blank=True)
    request_id = models.UUIDField(null=True, unique=True, editable=False)
    local_snapshot = models.BooleanField(default=False)

    @property
    def uses_cloud(self):
        return bool(self.project.github_repo_id and not self.local_snapshot)

    @property
    def project_tests(self):
        return self.uses_cloud and self.project.setup_report.get("kind") != "Static site"

    allocating = models.BooleanField(default=False)
    title = models.CharField(max_length=160, default="Untitled session")
    revision = models.UUIDField(null=True)
    deadline = models.DateTimeField(null=True)
    lease_until = models.DateTimeField(null=True)
    lease = models.UUIDField(null=True)
    detail = models.CharField(max_length=220, blank=True)
    close_as = models.CharField(max_length=16, default="COMPLETED")
    status = models.CharField(max_length=16, choices=Status, default=Status.STARTING)
    sandbox_id = models.CharField(max_length=255, blank=True)
    preview_url = models.URLField(blank=True)
    tokens_in = models.PositiveBigIntegerField(default=0)
    tokens_out = models.PositiveBigIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    outcome = models.CharField(max_length=24, choices=Outcome, blank=True)
    pr_url = models.URLField(blank=True)
    commit_sha = models.CharField(max_length=64, blank=True)
    agent_status = models.CharField(max_length=120, blank=True)
    agent_draft = models.TextField(blank=True)
    agent_cancel = models.BooleanField(default=False)
    agent_run_id = models.UUIDField(null=True, blank=True)
    agent_run_started_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "branch_name"], name="one_session_per_branch"),
        ]


class ChatMessage(Record):
    class Role(models.TextChoices):
        USER = "USER"
        ASSISTANT = "ASSISTANT"
        SYSTEM = "SYSTEM"

    session = models.ForeignKey(CodingSession, related_name="messages", on_delete=models.CASCADE)
    role = models.CharField(max_length=10, choices=Role)
    content = models.TextField()
    metadata = models.JSONField(default=dict)

    @property
    def engine(self):
        """Display only the routing choice. Never serialize the model configuration."""
        if self.role != self.Role.USER or "config" not in self.metadata:
            return ""
        config = self.metadata["config"]
        return config["provider"] if config else "local"

    class Meta:
        order_with_respect_to = "session"
        indexes = [models.Index(fields=["session", "_order"], name="session_log_order")]


class Review(Record):
    """The last review and one explicitly requested operation per session."""

    session = models.OneToOneField(CodingSession, on_delete=models.CASCADE, related_name="review")
    job = models.CharField(max_length=12, blank=True)
    ticket = models.UUIDField(default=uuid4)
    started_at = models.DateTimeField(null=True)
    error = models.CharField(max_length=220, blank=True)
    suite = models.CharField(max_length=12, default="heading")
    checked_at = models.DateTimeField(null=True)
    passed = models.BooleanField(default=False)
    tree = models.CharField(max_length=40, blank=True)
    patch = models.TextField(blank=True)
    approved_at = models.DateTimeField(null=True)
    candidate = models.CharField(max_length=40, blank=True)
    pr_number = models.PositiveIntegerField(null=True)
    pr_recorded_at = models.DateTimeField(null=True)
    merged_at = models.DateTimeField(null=True)
    merge_sha = models.CharField(max_length=40, blank=True)


class RateWindow(models.Model):
    # Only pseudonymous bucket IDs are retained. Expired rows are swept by the worker.
    bucket = models.CharField(max_length=64, primary_key=True)
    minute = models.BigIntegerField(db_index=True)
    count = models.PositiveIntegerField(default=0)


class WorkerPulse(models.Model):
    observed_at = models.DateTimeField()
