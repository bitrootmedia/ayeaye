"""Application settings, loaded from the environment.

Single source of truth for configuration — nothing else in the codebase reads
os.environ directly. Alembic pulls the DB URL from here too, so the connection
string isn't duplicated in alembic.ini.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    database_url: str = "postgresql://app:app@localhost:5432/app"
    redis_url: str = "redis://localhost:6379/0"
    supertokens_connection_uri: str = "http://localhost:3567"

    # The product name, in one place on this side. The frontend twin of this is
    # apps/web/src/lib/brand.ts.
    brand_name: str = "AyeAyeCaptain"

    # --- where we are ------------------------------------------------------
    # ONE origin for everything: the SPA, the API, the auth routes and object
    # storage all live behind it. That is what keeps the session cookie,
    # CORS and (later) S3 presigning simple, and it's why there is no second
    # hostname anywhere in this product. Caddy is what makes it true — see
    # infra/caddy/Caddyfile.
    #
    # Include the scheme: `http://localhost` in dev, `https://tasks.example.com`
    # in production. Compose passes the same SITE_URL to Caddy as its site
    # address, so one variable configures the whole deployment.
    site_url: str = "http://localhost"

    # Shared secret so only our API can talk to the SuperTokens core. Empty in
    # local dev (the core then allows unauthenticated callers); set in production.
    supertokens_api_key: str = ""

    # --- object storage (RustFS, S3-compatible) ---------------------------
    # `s3_endpoint` is what the API calls; `s3_public_endpoint` is what
    # presigned URLs are SIGNED AGAINST, because SigV4 covers the Host header.
    # Sign with the internal name and the browser's request fails the signature
    # check with an error that mentions nothing about hostnames.
    #
    # Both default to the site origin: Caddy fronts /media/*, so in dev and in
    # production alike the browser reaches storage on the same host as
    # everything else — which is why uploads need no CORS at all.
    s3_endpoint: str = "http://rustfs:9000"
    s3_public_endpoint: str = ""
    s3_access_key: str = "rustfsadmin"
    s3_secret_key: str = "rustfsadmin"
    s3_region: str = "us-east-1"
    # Named `media` on purpose: with path-style addressing the object URL is
    # literally /media/<key>, so Caddy forwards it untouched. Stripping the
    # prefix would invalidate every signature.
    s3_bucket: str = "media"
    # `path` is right for the bundled RustFS and most S3-compatible providers.
    # DigitalOcean Spaces is the confirmed exception — see storage/s3.py.
    s3_addressing_style: str = "path"

    # Presigned URL lifetimes. Short for reading — the URL is a bearer token
    # until it expires — and longer for upload, so a big file on a slow
    # connection can finish.
    s3_view_url_ttl: int = 300
    s3_upload_url_ttl: int = 3600

    # Enforced in step 3, against the object that actually landed.
    attachment_max_bytes: int = 50 * 1024 * 1024

    # --- email -------------------------------------------------------------
    # Empty SMTP_HOST disables sending: the app logs what it would have sent
    # and carries on. That is a SUPPORTED deployment, not a broken one — see
    # the invite-link escape hatch in PLAN.md §2.4. Dev points at Mailpit.
    smtp_host: str = ""
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_start_tls: bool = False
    # Falls back to a brand-derived address when unset — see mailer.from_address().
    mail_from: str = ""

    # Whether a new account must confirm its address before it can use the
    # app: "auto", "required" or "off".
    #
    # **"auto" means required only where SMTP is configured**, which is the
    # whole reason this setting isn't a plain boolean. Enforcing it with no
    # mail server would mean a fresh self-hoster signs up and is immediately
    # locked out, recoverable only by reading the link out of
    # `docker compose logs api` — and "two commands to a working install" is
    # a bar this project actually holds itself to (PLAN.md §8). Password
    # reset degrades that way because it is an exceptional path; signing up
    # is *the* path.
    #
    # "required" forces it on regardless, for an operator who knows their
    # mail works. "off" turns the gate off while leaving the recipe in
    # place, so addresses can still be confirmed voluntarily.
    email_verification: str = "auto"

    @property
    def email_verification_required(self) -> bool:
        """The one place that rule is written down."""
        if self.email_verification == "required":
            return True
        if self.email_verification == "off":
            return False
        return bool(self.smtp_host)

    # --- notification channels: Telegram --------------------------------
    # Empty disables the feature entirely, the identical "optional
    # infrastructure" contract SMTP_HOST already holds — nothing hard-depends
    # on a bot existing. Get a token from @BotFather; the username (without
    # the leading @) is what builds the `t.me/{username}?start=...` deep
    # link. See services/notification_channels.py and CLAUDE.md.
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""

    # --- recall: embeddings ------------------------------------------------
    # Any OpenAI-compatible `POST {url}/embeddings` — the bundled Ollama
    # (`http://ollama:11434/v1`), OpenAI, Voyage. URL or model empty disables
    # semantic search entirely and recall is the text search it always was:
    # the identical "optional infrastructure" contract SMTP_HOST holds. See
    # services/embeddings.py.
    embeddings_url: str = ""
    embeddings_api_key: str = ""
    embeddings_model: str = ""
    # Some models are trained with a different instruction on each side of
    # the comparison — a query is a question, a document is an answer — and
    # score noticeably worse without it. Model-specific, so configuration;
    # .env.example carries the values for the bundled model.
    embeddings_query_prefix: str = ""
    embeddings_document_prefix: str = ""
    # Below this cosine similarity a meaning match is noise. Model-specific
    # like the prefixes: 0.35 was measured against the bundled embeddinggemma,
    # and another model spreads its scores differently. See recall.md.
    embeddings_min_similarity: float = 0.35

    @property
    def embeddings_enabled(self) -> bool:
        """The one place that rule is written down."""
        return bool(self.embeddings_url and self.embeddings_model)

    # --- intake: a language model ----------------------------------------
    # Any OpenAI-compatible `POST {url}/chat/completions` — a hosted model
    # (OpenAI, Anthropic's compatibility endpoint, OpenRouter) or a local one
    # through Ollama. URL or model empty disables it, and intake sorts a
    # pasted list by similarity to existing tasks alone: the identical
    # "optional infrastructure" contract SMTP_HOST holds. See
    # services/llm.py and services/intake.py.
    llm_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    # A local model on a CPU takes tens of seconds over a long list; a hosted
    # one a few. Past this, intake answers without it rather than not at all.
    llm_timeout_seconds: float = 90.0

    @property
    def llm_enabled(self) -> bool:
        """The one place that rule is written down."""
        return bool(self.llm_url and self.llm_model)

    @property
    def api_domain(self) -> str:
        """What SuperTokens is told the API's origin is. Same as the site: the
        API is not on a host of its own and never will be."""
        return self.site_url

    @property
    def website_domain(self) -> str:
        """What SuperTokens is told the frontend's origin is."""
        return self.site_url

    @property
    def s3_public_url(self) -> str:
        """Where the browser reaches storage. Defaults to the site origin,
        because Caddy routes /media/* to RustFS on the same host."""
        return self.s3_public_endpoint or self.site_url

    @property
    def cors_origins(self) -> list[str]:
        """Single origin, so this list has exactly one entry and CORS is a
        formality. It exists so a dev setup that bypasses Caddy (talking to
        the API on :8000 directly) still works."""
        return sorted({self.site_url})

    @property
    def database_url_async(self) -> str:
        """
        DATABASE_URL is stored in the plain libpq form (postgresql://...) so it
        works with psql and other tools. SQLAlchemy's async engine and Alembic
        need the asyncpg driver spelled out.
        """
        return self.database_url.replace("postgresql://", "postgresql+asyncpg://", 1)


settings = Settings()
