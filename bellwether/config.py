"""Configuration, read from the environment.

Two database URLs, deliberately. The pipeline writes; the API reads. If they
resolve to the same role then the API can write to tables the project's claims
rest on, and the append-only guarantee is decoration — so
:meth:`Settings.assert_roles_distinct` says so out loud rather than letting it
pass.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# An environment label is a short word. Anything else — most importantly a
# connection string pasted into the wrong variable — must never reach a
# response body.
ENV_LABEL = re.compile(r"^[a-z0-9][a-z0-9_-]{0,19}$")

# The checkpoints at which a previously ingested edit is re-checked for the
# mw-reverted tag (M0-T4).
#
# These are not a guess at the maturity window. They are the sampling grid from
# which M2 estimates it: a Kaplan-Meier curve needs observations spread across
# the range where the event of interest actually happens, and reverts are
# heavily front-loaded, hence the log-ish spacing. The 7-day point exists to
# bound the tail, not because anything is expected to be learned at day six.
LABEL_CHECKPOINTS_SECONDS: tuple[int, ...] = (
    3_600,  # 1 hour
    21_600,  # 6 hours
    86_400,  # 24 hours
    172_800,  # 48 hours
    604_800,  # 7 days
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BELLWETHER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = ""
    readonly_database_url: str = ""

    # The application's own credential (M6-FR-7). Distinct from both: the
    # pipeline writes evidence, the public API only reads, and this one may
    # append human labels and audit rows and nothing else.
    #
    # Empty is a valid state — the public endpoints work without it, and an
    # unconfigured deployment should serve the read-only pages rather than fail
    # to start.
    app_database_url: str = ""

    # Where the browser app is served from. Needed by name rather than as a
    # wildcard: a cookie-bearing cross-origin request requires
    # Access-Control-Allow-Credentials, and every browser rejects that
    # alongside Access-Control-Allow-Origin: *.
    frontend_origin: str = "https://bellwether-phi.vercel.app"
    env: str = "local"

    # Left empty so the hosting platform's own build identifier can fill it in;
    # see build_id. Defaulting to "local" would mean a production deployment
    # quietly reporting itself as local.
    commit: str = ""

    # Wikimedia's User-Agent policy: an unauthenticated client sending a
    # meaningful UA with contact details gets 200 req/min. Without one it gets
    # 10 req/min, which is not enough to run this project. The contact address
    # is a requirement of the policy, not politeness.
    contact_email: str = "hariskhokhar975@gmail.com"
    repo_url: str = "https://github.com/Muhammad-Haris-3/Bellwether"

    # Self-imposed ceiling, well under the 200/min allowance (NFR-2).
    max_requests_per_minute: int = 40

    # How far back a first-ever run reaches when no cursor exists. Short on
    # purpose: a cold start should begin producing rows immediately and let
    # gap-filling extend the history, rather than spend its first run on a
    # backfill that may time out and leave no cursor at all.
    cold_start_lookback_minutes: int = 60

    # Bounds one ingestion run so it finishes inside the workflow's 10-minute
    # budget (NFR-5). A run that hits the cap is not an error: it advances the
    # cursor as far as it got and the next run continues.
    #
    # 120, up from 40. GitHub fires this */10 cron about six times a day, not
    # 144, and 40 pages is ~5 hours of the feed — barely keeping pace, so the
    # September outage left a three-week backlog that grew instead of shrinking.
    # 120 is three minutes at the request ceiling and ~24 hours a run. The cap
    # only binds while behind; a caught-up run stops at now.
    max_pages_per_run: int = 120

    # Bounds one labelling run the same way. 6,000 (revid, checkpoint) pairs
    # collapse to at most 6,000 distinct revisions, so at 50 revids per request
    # that is at most 120 requests — about three minutes at the self-imposed
    # rate ceiling, inside the ten-minute workflow budget with room to spare.
    #
    # At a 30-minute cadence that is 288k checks/day against a grid that wants
    # ~450k while M0 ingests 100% of edits unsampled. The shortfall is
    # deliberate and temporary: M1 applies the sampling frame, which removes
    # most of the registered stratum, and switches to the recentchanges
    # re-poll path VER-5 found, which fetches 500 revisions per request rather
    # than 50. M0 is measuring, not keeping up.
    max_label_checks_per_run: int = 6_000

    # --- M1: retention and gap healing ------------------------------------
    #
    # Raw events age out at 30 days. Not 120, as SRS 6.5 assumed: measured at
    # 372 bytes a row against Neon Free's 0.5 GB, 120 days permits about 9,000
    # events a day, and the SRS's own frame kept 14,000. See M1 section 2.1.
    raw_retention_days: int = 30

    # A gap is a silence longer than this. At the M1 frame the pipeline keeps
    # ~6.4 events a minute — a mean spacing near nine seconds, and 5/minute even
    # in the quietest measured hour. Ten minutes of silence is absence, not
    # thinning. Checked against the frame rather than carried over from before
    # it cut volume by an order of magnitude.
    gap_threshold_seconds: int = 600

    # Attempts before a gap that yields nothing is called permanent and
    # excluded from coverage claims (M1-FR-14).
    gap_max_attempts: int = 3

    # Evidence — labels now, predictions from M3 — outlives the raw material,
    # but not indefinitely as SRS 6.5 assumed. It is sealed monthly into git
    # first, so the proof survives the rows (M1 section 6).
    #
    # 30, the floor prune_expired enforces, and down from 90. Measured on
    # 2026-09-10, predictions and labels grow ~7 MB a day between them, so 90
    # days of evidence alone is ~600 MB against a 512 MB project — the database
    # filled and refused every write before the first evidence row was old
    # enough to prune. Metrics join predictions to rc_events, so evidence kept
    # past the raw window was never graded again anyway; only the seal needs it,
    # and the seal is already in git.
    evidence_retention_days: int = 30

    # The maturity cohort's checkpoint grid is the survival study M2 estimates
    # from. It is a tenth of the volume, so it can afford six months.
    cohort_retention_days: int = 180

    # Neon refuses writes past a per-project size limit. It was 512 MB when it
    # stopped this project on 2026-09-10; it is 1024 MB now, by the error a
    # sister project hit on 2026-12-20 ("project size limit (1024 MB) has been
    # exceeded"), and this one has written past 512 MB since November. 900 MB is
    # the same ~88 percent as before. Expressed in bytes so the retention job can
    # report against it rather than against a number in a document nobody re-reads.
    storage_budget_bytes: int = 900_000_000

    # Where a job may keep what it computed from the database, so the next run
    # need not read it out again. Set by workflows that persist it with
    # actions/cache; unset, nothing is kept and every run reads afresh.
    cache_dir: str | None = None

    # Neon Free also meters DATA TRANSFER — bytes read out of the database —
    # and that allowance is a separate one from storage with a separate failure
    # mode. Storage running out refuses writes; transfer running out refuses
    # CONNECTIONS, which stops the pipeline and the API together.
    #
    # This is not a hypothetical here. GridCast, a sibling project of this one
    # on the same plan and the same architecture, exhausted its transfer
    # allowance on 2026-08-17 and stopped completely: the API returned 500s, the
    # pages went blank, and the pipeline could not read either, so its
    # append-only register stopped growing. It could not even be backed up,
    # because exporting it means reading it.
    #
    # Bellwether runs roughly 227 scheduled jobs a day against a plan with the
    # same ceiling, and until now nothing counted its reads. Zero means fall
    # back to the published free-tier figure in bellwether.usage.
    transfer_budget_bytes: int = 0

    # The day of the month the transfer allowance resets. It follows the
    # provider's billing period rather than the calendar, and measuring over a
    # calendar month when the reset falls mid-month is wrong in both directions
    # at once: it counts bytes already forgiven and misses bytes that are not.
    billing_period_day: int = 1

    # Beyond this age the wiki's own recentchanges table no longer holds the
    # window, so no number of retries can recover it. Conservative: Wikimedia
    # retains longer, and claiming a gap is permanent too early would hide a
    # hole that was still fixable.
    recentchanges_horizon_days: int = 25

    # How far back the secondary label path re-derives on each run. It costs no
    # API calls at all — it reads tags already ingested — so the window is
    # generous, and overlapping runs are absorbed by the unique constraint.
    secondary_lookback_hours: int = 48

    @field_validator("env")
    @classmethod
    def _reject_anything_that_is_not_a_label(cls, value: str) -> str:
        """Never echo an unexpected value in the env field.

        Health and status endpoints are public and unauthenticated, and they
        report `env` verbatim. A connection string pasted into the wrong
        environment variable would therefore be published to the internet with
        its password intact. That happened once on a previous project; this
        validator is why it cannot happen here.

        Anything that is not a short lowercase label becomes "misconfigured".
        Refusing to boot would be worse — it would take the service down over a
        cosmetic field and remove the very status page that explains why.
        """
        value = value.strip()
        return value if ENV_LABEL.match(value) else "misconfigured"

    @property
    def env_is_valid(self) -> bool:
        return self.env != "misconfigured"

    @property
    def user_agent(self) -> str:
        """The User-Agent every outbound request carries.

        Format follows the example in Wikimedia's policy: name/version, then
        a URL and an email in parentheses.
        """
        from bellwether import __version__

        return f"Bellwether/{__version__} ({self.repo_url}; {self.contact_email})"

    @property
    def build_id(self) -> str:
        """The commit this instance is running, whoever deployed it."""
        return (
            self.commit
            or os.environ.get("RENDER_GIT_COMMIT")
            or os.environ.get("VERCEL_GIT_COMMIT_SHA")
            or os.environ.get("GITHUB_SHA")
            or "local"
        )

    @property
    def serving_url(self) -> str:
        """The URL the API should read from, falling back to the writer URL.

        The fallback is convenient locally and dangerous in production, which
        is why :attr:`readonly_role_in_use` is reported by the status endpoint
        rather than assumed.
        """
        return self.readonly_database_url or self.database_url

    @property
    def serving_host(self) -> str:
        """The host actually being read from, credentials stripped.

        An endpoint answering from the wrong database looks exactly like an
        endpoint answering.
        """
        url = self.serving_url
        if not url:
            return "NOT CONFIGURED"
        return url.split("@")[-1].split("?")[0]

    @property
    def app_role_configured(self) -> bool:
        """Reported rather than assumed, like readonly_role_in_use.

        An application credential that silently fell back to the writer would
        hand the serving container write access to every evidential table,
        which is the one thing NFR-8 forbids. So there is no fallback: if this
        is unset, authenticated features are unavailable and say so.
        """
        return bool(self.app_database_url)

    @property
    def readonly_role_in_use(self) -> bool:
        return bool(self.readonly_database_url) and (
            self.readonly_database_url != self.database_url
        )

    def assert_roles_distinct(self) -> None:
        if self.readonly_database_url and self.readonly_database_url == self.database_url:
            raise ValueError(
                "BELLWETHER_READONLY_DATABASE_URL is identical to "
                "BELLWETHER_DATABASE_URL. The serving role must be a distinct "
                "read-only role, or the API can write to the evidence tables."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
