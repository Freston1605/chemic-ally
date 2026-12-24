"""Portable container, Compose, and environment-template guards.

Ticket #121 made the image and single-service Compose deployment portable and
provider-neutral. These guards pin the Dockerfile (pinned uv multi-stage,
locked production sync, build-time collectstatic, production runtime
settings), Compose service shape, and generic environment template, with
mutation-negative tests proving the guards bite.
"""

import re
from typing import NamedTuple

import yaml
from django.test import SimpleTestCase

from tests.portable_guard_shared import (
    CI_WORKFLOW,
    COMPOSE_FILE,
    DOCKERFILE,
    ENTRYPOINT_SCRIPT,
    ENV_EXAMPLE,
    PORTABLE_BASE_IMAGE,
    UV_SOURCE_IMAGE_REPO,
)
from tests.uv_guard_shared import (
    PIP_INSTALL_RE,
    UV_VERSION,
    canonical_workflow_uv_version as _canonical_workflow_uv_version,
)


class DockerStage(NamedTuple):
    """One parsed Dockerfile FROM stage."""

    position: int
    image: str
    alias: str | None


class DockerStageResult(NamedTuple):
    """Validated Dockerfile stage boundary and uv source stage."""

    errors: list[str]
    final_pos: int | None
    uv_stage: DockerStage | None


def _docker_instructions(dockerfile_text):
    """Return Dockerfile instructions joined across line continuations."""
    instructions = []
    current = ""
    for raw in dockerfile_text.splitlines():
        line = raw.strip()
        if not current and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            current = f"{current} {line[:-1].strip()}".strip()
            continue
        if current:
            current = f"{current} {line}".strip()
            instructions.append(current)
            current = ""
        else:
            instructions.append(line)
    if current:
        instructions.append(current)
    return instructions


def _dockerfile_stage_errors(dockerfile_text, instructions, canonical_uv):
    """Validate Dockerfile base stages, uv pinning, and tag hygiene."""
    errors = []
    from_entries = []
    for position, line in enumerate(instructions):
        match = re.match(
            r"(?i)^FROM[ \t]+(\S+)(?:[ \t]+AS[ \t]+(\S+))?[ \t]*$",
            line,
        )
        if match:
            from_entries.append(
                DockerStage(position, match.group(1), match.group(2))
            )
    if not from_entries:
        return DockerStageResult(errors, None, None)

    final_stage = from_entries[-1]
    final_pos = final_stage.position
    final_image = final_stage.image
    if final_image != PORTABLE_BASE_IMAGE:
        errors.append(
            "Dockerfile final runtime image must be the portable Python "
            f"3.14 slim base image {PORTABLE_BASE_IMAGE!r} (found "
            f"{final_image!r})"
        )

    uv_stages = [
        entry
        for entry in from_entries
        if entry.image == UV_SOURCE_IMAGE_REPO
        or entry.image.startswith(UV_SOURCE_IMAGE_REPO + ":")
        or entry.image.startswith(UV_SOURCE_IMAGE_REPO + "@")
    ]
    if len(uv_stages) != 1:
        errors.append(
            "Dockerfile must define exactly one multi-stage source from "
            "the pinned ghcr.io/astral-sh/uv image"
        )
    uv_stage = uv_stages[0] if len(uv_stages) == 1 else None
    if uv_stage is not None:
        uv_pos = uv_stage.position
        uv_image = uv_stage.image
        uv_alias = uv_stage.alias
        if uv_pos >= final_pos:
            errors.append(
                "the pinned uv source must be a multi-stage build stage "
                "before the final runtime stage"
            )
        if not uv_alias:
            errors.append(
                "the pinned uv FROM stage must be aliased (e.g. AS uv) so "
                "the final stage can copy the uv binary from it"
            )
        if re.search(r"(?i):latest\b", uv_image):
            errors.append(
                "the uv source image must be pinned to an exact release "
                "tag, never a floating :latest tag"
            )
        else:
            last_segment = uv_image.rsplit("/", 1)[-1]
            tag = (
                last_segment.split(":", 1)[1]
                if ":" in last_segment
                else ""
            )
            if not re.fullmatch(r"\d+\.\d+\.\d+", tag):
                errors.append(
                    "the uv source image must use an exact x.y.z release "
                    f"tag (found {uv_image!r})"
                )
            elif canonical_uv is not None and tag != canonical_uv:
                errors.append(
                    "Dockerfile uv source image must match the workflow "
                    f"canonical UV_VERSION "
                    f"({UV_SOURCE_IMAGE_REPO}:{canonical_uv}); found "
                    f"{uv_image!r}"
                )
    if re.search(r"(?i):latest\b", dockerfile_text):
        errors.append("Dockerfile must not use a floating :latest tag")

    return DockerStageResult(errors, final_pos, uv_stage)


def _dockerfile_runtime_env_errors(final_lines, uv_stage):
    """Validate runtime env, copied uv binary, PATH, and workdir rules."""
    errors = []
    settings_env_lines = [
        line
        for line in final_lines
        if re.match(
            r"(?i)^ENV[ \t]+DJANGO_SETTINGS_MODULE[ \t=]", line
        )
    ]
    if not settings_env_lines:
        errors.append(
            "Dockerfile must set ENV DJANGO_SETTINGS_MODULE="
            "config.settings.production so the runtime image defaults to "
            "production settings"
        )
    for line in settings_env_lines:
        match = re.match(
            r"(?i)^ENV[ \t]+DJANGO_SETTINGS_MODULE[ \t=]+(\S+)[ \t]*$",
            line,
        )
        if match is None or match.group(1) != "config.settings.production":
            errors.append(
                "Dockerfile ENV DJANGO_SETTINGS_MODULE must be "
                f"config.settings.production (found {line!r})"
            )

    if uv_stage is not None and uv_stage.alias:
        alias = re.escape(uv_stage.alias)
        copy_uv_pattern = re.compile(
            r"(?i)^COPY[ \t]+--from="
            + alias
            + r"[ \t]+/uv[ \t]+/\S+[ \t]*$"
        )
        if not any(copy_uv_pattern.match(line) for line in final_lines):
            errors.append(
                "the final stage must copy the pinned /uv binary from the "
                "uv stage (e.g. COPY --from=uv /uv /usr/local/bin/uv)"
            )

    if not any(
        re.match(
            r"(?i)^ENV[ \t]+UV_PROJECT_ENVIRONMENT[ \t=]+/opt/venv[ \t]*$",
            line,
        )
        for line in final_lines
    ):
        errors.append(
            "Dockerfile must configure ENV UV_PROJECT_ENVIRONMENT=/opt/venv "
            "so the locked runtime environment lives outside the app tree"
        )
    if not any(
        re.match(r"(?i)^ENV[ \t]+PATH[ \t=]+", line)
        and "/opt/venv/bin" in line
        for line in final_lines
    ):
        errors.append(
            "Dockerfile must put /opt/venv/bin on PATH so entrypoint "
            "python and gunicorn resolve to the locked runtime"
        )

    if not any(
        re.match(r"(?i)^WORKDIR[ \t]+/app[ \t]*$", line)
        for line in final_lines
    ):
        errors.append("Dockerfile must keep WORKDIR /app")

    return errors


def _dockerfile_install_errors(final_lines):
    """Validate locked dependency install, layer order, and collectstatic."""
    errors = []
    metadata_requirements = ("pyproject.toml", "uv.lock")
    metadata_positions = {name: [] for name in metadata_requirements}
    app_copy_positions = []
    sync_positions = []
    collectstatic_positions = []
    for pos, line in enumerate(final_lines):
        if re.match(r"(?i)^COPY[ \t]", line):
            if re.search(r"(?i)--from=", line):
                continue
            copied = [
                name
                for name in metadata_requirements
                if re.search(
                    r"(?<![\w.-])"
                    + re.escape(name)
                    + r"(?![\w.-])",
                    line,
                )
            ]
            if copied:
                for name in copied:
                    metadata_positions[name].append(pos)
            elif re.match(r"(?i)^COPY[ \t]+\.(?:/)?[ \t]+", line):
                app_copy_positions.append(pos)
        if re.match(r"(?i)^RUN[ \t]", line) and re.search(
            r"\buv sync\b", line
        ):
            sync_positions.append((pos, line))
        if re.match(r"(?i)^RUN[ \t]", line) and "collectstatic" in line:
            collectstatic_positions.append((pos, line))

    for name, positions in metadata_positions.items():
        if not positions:
            errors.append(
                f"the final stage must COPY {name} before installing "
                "dependencies and before application source for layer "
                "caching"
            )
    if not app_copy_positions:
        errors.append(
            "the final stage must COPY the application source (e.g. "
            "COPY . .) after the dependency install"
        )
    if not sync_positions:
        errors.append(
            "the final stage must install dependencies with 'uv sync'"
        )
    if len(sync_positions) > 1:
        errors.append(
            "the final stage must run a single locked 'uv sync' install"
        )
    metadata_all = [
        pos
        for positions in metadata_positions.values()
        for pos in positions
    ]
    first_app = min(app_copy_positions) if app_copy_positions else None
    first_sync = (
        min(pos for pos, _line in sync_positions)
        if sync_positions
        else None
    )
    last_sync = (
        max(pos for pos, _line in sync_positions)
        if sync_positions
        else None
    )
    if metadata_all and first_sync is not None:
        if max(metadata_all) > first_sync:
            errors.append(
                "the final stage must COPY pyproject.toml and uv.lock "
                "before running uv sync"
            )
    if metadata_all and first_app is not None:
        if max(metadata_all) > first_app:
            errors.append(
                "the final stage must COPY pyproject.toml and uv.lock "
                "before application source for layer caching"
            )
    if last_sync is not None and first_app is not None:
        if last_sync > first_app:
            errors.append(
                "the final stage must install dependencies before copying "
                "application source for layer caching"
            )

    for _pos, line in sync_positions:
        tokens = line.replace("=", " ").split()
        if "--locked" not in tokens:
            errors.append(
                "the container dependency install must use "
                "'uv sync --locked'"
            )
        if "--no-dev" not in tokens:
            errors.append(
                "the container dependency install must exclude development "
                "tools with '--no-dev'"
            )
        if "--inexact" in tokens:
            errors.append(
                "the portable container must not use the Lambda-era "
                "'--inexact' sync flag"
            )
        extras = re.findall(r"--extra[ \t=]+([A-Za-z0-9_.-]+)", line)
        if extras != ["production"]:
            errors.append(
                "the container dependency install must include exactly the "
                f"'--extra production' ship set (found extras: {extras!r})"
            )
        if re.search(r"--all-extras\b", line):
            errors.append(
                "the container dependency install must not use "
                "--all-extras"
            )
        if re.search(r"--no-locked\b", line):
            errors.append(
                "the container dependency install must not disable locked "
                "mode"
            )

    if len(collectstatic_positions) != 1:
        errors.append(
            "Dockerfile must run exactly one build-time collectstatic step"
        )
    else:
        collectstatic_pos, collectstatic_run = collectstatic_positions[0]
        if not re.search(
            r"manage\.py[ \t]+collectstatic[ \t]+--noinput(?:\s|$)",
            collectstatic_run,
        ):
            errors.append(
                "build-time static collection must run "
                "'manage.py collectstatic --noinput'"
            )
        if "DJANGO_SETTINGS_MODULE=config.settings.production" not in (
            collectstatic_run
        ):
            errors.append(
                "build-time collectstatic must use the production settings "
                "module"
            )
        if not re.search(r"(?:^|\s)SECRET_KEY=[^\s]+", collectstatic_run):
            errors.append(
                "build-time collectstatic must supply a build-only "
                "placeholder SECRET_KEY"
            )
        if not re.search(r"(?:^|\s)DATABASE_URL=[^\s]+", collectstatic_run):
            errors.append(
                "build-time collectstatic must supply a build-only "
                "placeholder DATABASE_URL"
            )
        if re.search(r"(?i)\b(?:AWS|RDS)_[A-Z0-9_]+", collectstatic_run):
            errors.append(
                "build-time collectstatic must use only placeholder values, "
                "not cloud credentials"
            )
        if first_app is not None and collectstatic_pos < first_app:
            errors.append(
                "build-time collectstatic must run after COPY . . so the "
                "application static assets are present"
            )

    return errors


def _dockerfile_hygiene_errors(dockerfile_text, instructions, final_lines):
    """Validate no secrets, pip/requirements, Lambda remnants, entrypoint."""
    errors = []
    if any(
        re.match(
            r"(?i)^ENV[ \t]+(?:SECRET_KEY|DATABASE_URL)[ \t=]",
            line,
        )
        for line in instructions
    ):
        errors.append(
            "Dockerfile must not bake SECRET_KEY or DATABASE_URL into ENV; "
            "use inline build-only placeholders for collectstatic"
        )

    if PIP_INSTALL_RE.search(dockerfile_text) or re.search(
        r"(?i)\bpip(?:3)?\b", dockerfile_text
    ):
        errors.append(
            "Dockerfile must not install or reference pip; dependencies "
            "come from locked uv sync"
        )
    if re.search(r"(?i)requirements", dockerfile_text):
        errors.append(
            "Dockerfile must not reference legacy requirements files"
        )
    if re.search(
        r"(?i)public\.ecr\.aws/lambda|\bconfig\.asgi\b|\bmangum\b|"
        r"--extra[ \t=]+lambda\b",
        dockerfile_text,
    ):
        errors.append(
            "Dockerfile must not retain the Lambda runtime, handler, or "
            "lambda extra"
        )

    entrypoint_lines = [
        line
        for line in final_lines
        if re.match(r"(?i)^ENTRYPOINT[ \t]", line)
    ]
    if len(entrypoint_lines) != 1:
        errors.append("Dockerfile must define exactly one ENTRYPOINT")
    elif not re.match(
        r'(?i)^ENTRYPOINT[ \t]+\[[ \t]*"/app/entrypoint\.sh"[ \t]*\]$',
        entrypoint_lines[0],
    ):
        errors.append(
            "Dockerfile ENTRYPOINT must exec /app/entrypoint.sh"
        )
    cmd_lines = [
        line for line in final_lines if re.match(r"(?i)^CMD[ \t]", line)
    ]
    if cmd_lines:
        errors.append(
            "Dockerfile must not define a CMD; the entrypoint execs gunicorn "
            "using the runtime PORT"
        )
    return errors




def _dockerfile_errors(dockerfile_text, workflow_text):
    """Return violations of the #121 portable container contract."""
    errors = []
    canonical_uv = _canonical_workflow_uv_version(workflow_text)
    if canonical_uv is None:
        errors.append(
            "ci.yml must pin the canonical UV_VERSION consumed by the "
            "container's uv source check"
        )

    instructions = _docker_instructions(dockerfile_text)
    if not instructions:
        return errors + ["Dockerfile must define container instructions"]

    stage = _dockerfile_stage_errors(
        dockerfile_text, instructions, canonical_uv
    )
    errors.extend(stage.errors)
    if stage.final_pos is None:
        return errors
    final_lines = instructions[stage.final_pos + 1:]
    errors.extend(_dockerfile_runtime_env_errors(final_lines, stage.uv_stage))
    errors.extend(_dockerfile_install_errors(final_lines))
    errors.extend(
        _dockerfile_hygiene_errors(dockerfile_text, instructions, final_lines)
    )
    return errors


def _compose_errors(compose_text):
    """Return violations of the #121 single-service Compose contract."""
    errors = []
    try:
        data = yaml.safe_load(compose_text)
    except yaml.YAMLError as exc:
        return [f"compose.yaml is not valid YAML: {exc}"]
    if not isinstance(data, dict):
        return ["compose.yaml must be a YAML mapping"]
    services = data.get("services")
    if not isinstance(services, dict):
        return ["compose.yaml must define a services mapping"]
    if len(services) != 1:
        errors.append(
            "compose.yaml must define exactly one service "
            f"(found {len(services)})"
        )
    service = next(iter(services.values())) if services else None
    if not isinstance(service, dict):
        return errors + ["compose.yaml service must be a mapping"]

    build = service.get("build")
    if build != "." and not (
        isinstance(build, dict) and build.get("context") == "."
    ):
        errors.append(
            "compose.yaml service must build the local image from the "
            "repository root context '.'"
        )

    env_file = service.get("env_file")
    env_entries = []
    if isinstance(env_file, str):
        env_entries.append(env_file)
    elif isinstance(env_file, list):
        for entry in env_file:
            if isinstance(entry, str):
                env_entries.append(entry)
            elif isinstance(entry, dict) and isinstance(entry.get("path"), str):
                env_entries.append(entry["path"])
    if ".env" not in env_entries:
        errors.append(
            "compose.yaml service must load runtime configuration from the "
            ".env environment file"
        )

    ports = service.get("ports")
    normalized_ports = []
    if isinstance(ports, list):
        for entry in ports:
            if isinstance(entry, str):
                normalized_ports.append(entry.strip())
            elif isinstance(entry, dict):
                normalized_ports.append(
                    f"{entry.get('published')}:{entry.get('target')}"
                )
    if "${PORT:-8000}:${PORT:-8000}" not in normalized_ports:
        errors.append(
            "compose.yaml must publish '${PORT:-8000}:${PORT:-8000}' so a "
            "custom PORT is honored on both sides of the container boundary"
        )

    environment = service.get("environment")
    port_set = False
    settings_set = False
    if isinstance(environment, dict):
        port_set = environment.get("PORT") == "${PORT:-8000}"
        settings_set = (
            environment.get("DJANGO_SETTINGS_MODULE")
            == "config.settings.production"
        )
    elif isinstance(environment, list):
        entries = [
            entry.strip() for entry in environment if isinstance(entry, str)
        ]
        port_set = "PORT=${PORT:-8000}" in entries
        settings_set = (
            "DJANGO_SETTINGS_MODULE=config.settings.production" in entries
        )
    if not port_set:
        errors.append(
            "compose.yaml service must pass PORT=${PORT:-8000} to the "
            "container"
        )
    if not settings_set:
        errors.append(
            "compose.yaml service must pass "
            "DJANGO_SETTINGS_MODULE=config.settings.production to the "
            "container so it defaults to production settings"
        )
    if "config.settings.development" in compose_text:
        errors.append(
            "compose.yaml must not select development settings for the "
            "production container"
        )

    if re.search(
        r"(?i)(?<![a-z0-9])(?:aws|lambda|cloudfront|rds|s3|ecr|sam|cloudformation)(?![a-z0-9])",
        compose_text,
    ):
        errors.append(
            "compose.yaml must stay host-agnostic with no AWS-specific "
            "references"
        )
    if "seed_hplc_data" not in compose_text:
        errors.append(
            "compose.yaml must document the manual one-time "
            "seed_hplc_data command"
        )
    for forbidden_key in ("command", "entrypoint"):
        value = service.get(forbidden_key)
        if value is not None and "seed_hplc_data" in str(value):
            errors.append(
                f"compose.yaml must not run seed_hplc_data automatically "
                f"through service {forbidden_key}"
            )
    return errors


def _env_example_errors(text):
    """Return violations of the #121 generic environment template contract."""
    errors = []
    required_keys = (
        "SECRET_KEY",
        "DEBUG",
        "ALLOWED_HOSTS",
        "CSRF_TRUSTED_ORIGINS",
        "DATABASE_URL",
        "PORT",
        "THROTTLE_RATE_SIMULATE",
        "THROTTLE_RATE_SCORES",
    )
    for key in required_keys:
        if not re.search(rf"(?m)^{re.escape(key)}=.+$", text):
            errors.append(
                f".env.example must define generic variable {key}"
            )
    if not re.search(r"(?m)^DEBUG=False$", text):
        errors.append(
            ".env.example must default DEBUG=False (production honors the "
            "boolean DEBUG knob; never advertise debug on by default)"
        )
    if not re.search(r"(?m)^PORT=8000$", text):
        errors.append(".env.example must default PORT=8000")
    if not re.search(r"(?m)^DATABASE_URL=postgres(?:ql)?://\S+$", text):
        errors.append(
            ".env.example must document a PostgreSQL DATABASE_URL placeholder"
        )
    forbidden = re.search(
        r"(?i)(?<![a-z0-9])(?:aws|s3|rds|lambda|cloudfront|ecr|sam|cloudformation)(?![a-z0-9])",
        text,
    )
    if forbidden is not None:
        errors.append(
            ".env.example must not mention provider-specific variable or "
            f"service names (found {forbidden.group(0)!r})"
        )
    return errors



class PortableContainerContractTests(SimpleTestCase):
    """Ticket #121: portable Python slim image, Compose, and env template."""

    def _dockerfile_text(self):
        return DOCKERFILE.read_text(encoding="utf-8")

    def test_dockerfile_exists_and_passes_all_guards(self):
        self.assertTrue(
            DOCKERFILE.is_file(),
            "Dockerfile must exist at the repository root.",
        )
        text = self._dockerfile_text()
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_dockerfile_errors(text, workflow), [])

    def test_final_stage_uses_portable_python_314_slim_base(self):
        text = self._dockerfile_text()
        from_lines = [
            line.strip()
            for line in _docker_instructions(text)
            if re.match(r"(?i)^FROM[ \t]", line)
        ]
        self.assertTrue(from_lines, "Dockerfile must define FROM stages.")
        final_image = from_lines[-1].split()[1]
        self.assertEqual(
            final_image,
            PORTABLE_BASE_IMAGE,
            "the final runtime stage must use the portable Python 3.14 "
            "slim base image.",
        )
        self.assertNotRegex(
            text,
            r"(?i)public\.ecr\.aws/lambda|\bconfig\.asgi\b|\bmangum\b",
            "the portable image must not retain the Lambda runtime.",
        )

    def test_uv_source_is_pinned_to_canonical_workflow_version(self):
        text = self._dockerfile_text()
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        canonical = _canonical_workflow_uv_version(workflow)
        self.assertEqual(canonical, UV_VERSION)
        self.assertIn(
            f"FROM {UV_SOURCE_IMAGE_REPO}:{canonical} AS uv",
            text,
            "the multi-stage uv source must match the workflow canonical "
            "UV_VERSION exactly.",
        )
        self.assertNotRegex(
            text,
            r"(?i):latest\b",
            "the container build must not use a floating :latest tag.",
        )

    def test_locked_sync_installs_only_production_extra_without_pip(self):
        text = self._dockerfile_text()
        self.assertIn(
            "RUN uv sync --locked --no-dev --extra production",
            text,
            "the image must install only the locked production extra with "
            "uv sync --locked --no-dev --extra production.",
        )
        self.assertNotRegex(
            text,
            r"(?i)\bpip(?:3)?\b",
            "the container build must not install or reference pip.",
        )
        self.assertNotRegex(
            text,
            r"(?i)requirements",
            "the container build must not reference legacy requirements "
            "files.",
        )
        self.assertNotRegex(
            text,
            r"(?i)--extra[ \t=]+lambda\b|--inexact\b",
            "the container build must exclude the Lambda extra and flag.",
        )

    def test_metadata_and_lockfile_are_copied_before_app_source(self):
        text = self._dockerfile_text()
        metadata = text.index("COPY pyproject.toml uv.lock ./")
        sync = text.index("RUN uv sync --locked --no-dev --extra production")
        app_copy = text.index("COPY . .")
        self.assertLess(
            metadata,
            sync,
            "pyproject.toml and uv.lock must be copied before uv sync for "
            "dependency-layer caching.",
        )
        self.assertLess(
            sync,
            app_copy,
            "application source must be copied after the dependency install "
            "for dependency-layer caching.",
        )

    def test_runtime_defaults_to_production_settings(self):
        text = self._dockerfile_text()
        instructions = _docker_instructions(text)
        self.assertTrue(
            any(
                re.match(
                    r"(?i)^ENV[ \t]+DJANGO_SETTINGS_MODULE[ \t=]+"
                    r"config\.settings\.production[ \t]*$",
                    line,
                )
                for line in instructions
            ),
            "Dockerfile must ENV DJANGO_SETTINGS_MODULE="
            "config.settings.production so the runtime defaults to "
            "production settings.",
        )

    def test_collectstatic_uses_build_only_placeholder_env(self):
        text = self._dockerfile_text()
        instructions = _docker_instructions(text)
        collectstatic = [
            line for line in instructions if "collectstatic" in line
        ]
        self.assertEqual(len(collectstatic), 1)
        run = collectstatic[0]
        self.assertIn(
            "DJANGO_SETTINGS_MODULE=config.settings.production", run
        )
        self.assertIn(
            "SECRET_KEY=build-only-placeholder-key-0123456789-abcdefghij",
            run,
        )
        self.assertIn(
            "DATABASE_URL=postgres://build:build@localhost:5432/build",
            run,
        )
        self.assertIn("python manage.py collectstatic --noinput", run)
        self.assertNotRegex(
            run,
            r"(?i)\b(?:AWS|RDS)_[A-Z0-9_]+",
            "build-time static collection must not require cloud credentials.",
        )
        self.assertLess(
            text.index("COPY . ."),
            text.index("collectstatic --noinput"),
            "static collection must happen after the application source is "
            "copied into the image.",
        )

    def test_entrypoint_execs_gunicorn_without_lambda_handler(self):
        text = self._dockerfile_text()
        self.assertRegex(
            text,
            r'(?m)^ENTRYPOINT \["/app/entrypoint\.sh"\]$',
            "the container must start through entrypoint.sh.",
        )
        self.assertNotRegex(
            text,
            r"(?m)^CMD[ \t]",
            "the portable image must not keep a CMD handler command.",
        )
        entrypoint_text = ENTRYPOINT_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            "exec gunicorn config.wsgi:application",
            entrypoint_text,
            "the entrypoint must exec gunicorn against the WSGI application.",
        )
        command_lines = [
            line.strip()
            for line in entrypoint_text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertFalse(
            any("seed_hplc_data" in line for line in command_lines),
            "the entrypoint must not run seed_hplc_data automatically.",
        )

    def test_compose_is_single_service_from_env_file_with_port(self):
        self.assertTrue(COMPOSE_FILE.is_file(), "compose.yaml must exist")
        text = COMPOSE_FILE.read_text(encoding="utf-8")
        self.assertEqual(_compose_errors(text), [])
        data = yaml.safe_load(text)
        self.assertEqual(list(data["services"]), ["web"])
        service = data["services"]["web"]
        self.assertEqual(service["build"], ".")
        self.assertIn(".env", service["env_file"])
        self.assertEqual(service["environment"]["PORT"], "${PORT:-8000}")
        self.assertEqual(
            service["environment"]["DJANGO_SETTINGS_MODULE"],
            "config.settings.production",
        )
        self.assertIn(
            "${PORT:-8000}:${PORT:-8000}", service["ports"]
        )

    def test_env_example_documents_only_generic_variables(self):
        self.assertTrue(ENV_EXAMPLE.is_file(), ".env.example must exist")
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        self.assertEqual(_env_example_errors(text), [])
        for key in (
            "SECRET_KEY",
            "DEBUG",
            "ALLOWED_HOSTS",
            "CSRF_TRUSTED_ORIGINS",
            "DATABASE_URL",
            "PORT",
            "THROTTLE_RATE_SIMULATE",
            "THROTTLE_RATE_SCORES",
        ):
            with self.subTest(variable=key):
                self.assertRegex(text, rf"(?m)^{key}=.+$")
        self.assertRegex(
            text,
            r"(?m)^DEBUG=False$",
            ".env.example must default DEBUG=False.",
        )


class PortableContainerContractNegativeTests(SimpleTestCase):
    """Mutation negatives prove the #121 container guards are not vacuous."""

    def _assert_dockerfile_mutations_rejected(self, mutations):
        text = DOCKERFILE.read_text(encoding="utf-8")
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _dockerfile_errors(mutated, workflow),
                    f"container guard missed Dockerfile mutation: {label}",
                )

    def test_legacy_pip_requirements_dockerfile_is_rejected(self):
        legacy = (
            "FROM public.ecr.aws/lambda/python:3.14\n\n"
            "COPY requirements/ /tmp/requirements/\n"
            "RUN pip install --no-cache-dir -r "
            "/tmp/requirements/requirements-production.txt\n\n"
            "COPY . .\n\n"
            'CMD ["config.asgi.handler"]\n'
        )
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        errors = _dockerfile_errors(legacy, workflow)
        self.assertTrue(errors)
        self.assertTrue(any("uv" in error for error in errors))
        self.assertTrue(
            any("pip" in error or "requirements" in error for error in errors)
        )

    def test_base_image_mutations_are_detected(self):
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "final-base-python-drift",
                    "FROM python:3.14-slim",
                    "FROM python:3.14",
                ),
                (
                    "final-base-image-swapped-to-lambda",
                    "FROM python:3.14-slim",
                    "FROM public.ecr.aws/lambda/python:3.14",
                ),
                (
                    "final-base-stage-missing",
                    "FROM python:3.14-slim",
                    "# final stage removed",
                ),
            )
        )

    def test_uv_source_pin_mutations_are_detected(self):
        uv_from = "FROM ghcr.io/astral-sh/uv:0.14.0 AS uv"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "uv-source-version-drift",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:0.13.7 AS uv",
                ),
                (
                    "uv-source-latest",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:latest AS uv",
                ),
                (
                    "uv-source-floating-minor",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:0.14 AS uv",
                ),
                (
                    "uv-source-untagged",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv AS uv",
                ),
                (
                    "uv-source-unaliased",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:0.14.0",
                ),
                (
                    "uv-source-stage-removed",
                    uv_from,
                    "# multi-stage uv source removed",
                ),
                (
                    "uv-source-duplicated-floating",
                    uv_from,
                    uv_from + "\nFROM ghcr.io/astral-sh/uv:latest AS uv2",
                ),
            )
        )

    def test_workflow_uv_version_drift_or_removal_is_detected(self):
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        old = '  UV_VERSION: "0.14.0"'
        self.assertIn(old, workflow)
        drifted = workflow.replace(
            old, '  UV_VERSION: "0.13.7"', 1
        )
        self.assertNotEqual(drifted, workflow)
        self.assertTrue(_dockerfile_errors(dockerfile, drifted))
        removed = workflow.replace(old + "\n", "", 1)
        self.assertNotEqual(removed, workflow)
        self.assertTrue(_dockerfile_errors(dockerfile, removed))

    def test_uv_binary_copy_mutations_are_detected(self):
        copy_line = "COPY --from=uv /uv /usr/local/bin/uv"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "uv-binary-not-copied",
                    copy_line,
                    "RUN true",
                ),
                (
                    "uv-copy-wrong-binary",
                    copy_line,
                    "COPY --from=uv /uvx /usr/local/bin/uv",
                ),
                (
                    "uv-copy-drops-from",
                    copy_line,
                    "COPY /uv /usr/local/bin/uv",
                ),
                (
                    "uv-copy-wrong-source-alias",
                    copy_line,
                    "COPY --from=other /uv /usr/local/bin/uv",
                ),
            )
        )

    def test_metadata_lockfile_ordering_mutations_are_detected(self):
        metadata = "COPY pyproject.toml uv.lock ./"
        sync = "RUN uv sync --locked --no-dev --extra production"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "metadata-copy-removed",
                    metadata,
                    "# metadata copy removed",
                ),
                (
                    "lockfile-dropped",
                    metadata,
                    "COPY pyproject.toml ./",
                ),
                (
                    "pyproject-dropped",
                    metadata,
                    "COPY uv.lock ./",
                ),
                (
                    "sync-before-metadata",
                    metadata + "\n" + sync,
                    sync + "\n" + metadata,
                ),
                (
                    "app-source-copy-removed",
                    "COPY . .",
                    "RUN true",
                ),
            )
        )

    def test_locked_production_sync_mutations_are_detected(self):
        sync = "RUN uv sync --locked --no-dev --extra production"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "sync-unlocked",
                    sync,
                    "RUN uv sync --no-dev --extra production",
                ),
                (
                    "sync-includes-dev",
                    sync,
                    "RUN uv sync --locked --extra production",
                ),
                (
                    "sync-drops-production",
                    sync,
                    "RUN uv sync --locked --no-dev",
                ),
                (
                    "sync-lambda-extra",
                    sync,
                    "RUN uv sync --locked --no-dev --extra lambda",
                ),
                (
                    "sync-adds-all-extras",
                    sync,
                    "RUN uv sync --locked --no-dev --all-extras "
                    "--extra production",
                ),
                (
                    "sync-drops-locked",
                    sync,
                    "RUN uv sync --locked --no-locked --no-dev "
                    "--extra production",
                ),
                (
                    "sync-adds-inexact",
                    sync,
                    "RUN uv sync --locked --no-dev --extra production "
                    "--inexact",
                ),
                (
                    "sync-removed",
                    sync,
                    "RUN echo skipped",
                ),
                (
                    "sync-duplicated",
                    sync,
                    sync + "\n" + sync,
                ),
            )
        )

    def test_pip_requirements_and_lambda_mutations_are_detected(self):
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "pip-install-restored",
                    "COPY . .",
                    "RUN pip install --no-cache-dir -r "
                    "/tmp/requirements/requirements-production.txt",
                ),
                (
                    "python-m-pip-restored",
                    "COPY . .",
                    "RUN python -m pip install boto3\n\nCOPY . .",
                ),
                (
                    "bare-pip-reference-added",
                    "COPY . .",
                    "RUN pip --version\n\nCOPY . .",
                ),
                (
                    "legacy-requirements-reference-added",
                    "COPY . .",
                    "COPY requirements/ /tmp/requirements/\n\nCOPY . .",
                ),
                (
                    "lambda-handler-cmd-added",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    'ENTRYPOINT ["/app/entrypoint.sh"]\n'
                    'CMD ["config.asgi.handler"]',
                ),
                (
                    "lambda-reference-added",
                    "COPY . .",
                    "# mangum lambda handler\n\nCOPY . .",
                ),
            )
        )

    def test_collectstatic_placeholder_mutations_are_detected(self):
        secret = "SECRET_KEY=build-only-placeholder-key-0123456789-abcdefghij"
        database = "DATABASE_URL=postgres://build:build@localhost:5432/build"
        settings = "DJANGO_SETTINGS_MODULE=config.settings.production"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "collectstatic-skipped",
                    "python manage.py collectstatic --noinput",
                    "python manage.py check",
                ),
                (
                    "collectstatic-secret-missing",
                    secret,
                    "# secret missing",
                ),
                (
                    "collectstatic-database-missing",
                    database,
                    "# database missing",
                ),
                (
                    "collectstatic-development-settings",
                    settings,
                    "DJANGO_SETTINGS_MODULE=config.settings.development",
                ),
                (
                    "collectstatic-aws-placeholder",
                    database,
                    "AWS_ACCESS_KEY_ID=build-only",
                ),
                (
                    "collectstatic-env-baked-into-image",
                    "COPY . .",
                    "ENV SECRET_KEY=build-only\n\nCOPY . .",
                ),
            )
        )

    def test_environment_path_and_entrypoint_mutations_are_detected(self):
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "uv-project-environment-wrong",
                    "ENV UV_PROJECT_ENVIRONMENT=/opt/venv",
                    "ENV UV_PROJECT_ENVIRONMENT=/tmp/venv",
                ),
                (
                    "uv-project-environment-removed",
                    "ENV UV_PROJECT_ENVIRONMENT=/opt/venv",
                    "# UV_PROJECT_ENVIRONMENT removed",
                ),
                (
                    "venv-path-removed",
                    'ENV PATH="/opt/venv/bin:$PATH"',
                    'ENV PATH="$PATH"',
                ),
                (
                    "workdir-changed",
                    "WORKDIR /app",
                    "WORKDIR /var/task",
                ),
                (
                    "runtime-settings-env-removed",
                    "ENV DJANGO_SETTINGS_MODULE=config.settings.production\n",
                    "",
                ),
                (
                    "runtime-settings-env-development",
                    "ENV DJANGO_SETTINGS_MODULE=config.settings.production",
                    "ENV DJANGO_SETTINGS_MODULE=config.settings.development",
                ),
                (
                    "entrypoint-changed",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    'ENTRYPOINT ["/app/other.sh"]',
                ),
                (
                    "entrypoint-removed",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    "RUN echo no entrypoint",
                ),
                (
                    "entrypoint-duplicated",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    'ENTRYPOINT ["/app/entrypoint.sh"]\n'
                    'ENTRYPOINT ["/app/other.sh"]',
                ),
            )
        )

    def test_compose_mutations_are_detected(self):
        text = COMPOSE_FILE.read_text(encoding="utf-8")
        self.assertEqual(_compose_errors(text), [])

        mutations = (
            (
                "multi-service-added",
                "services:\n  web:\n",
                "services:\n  db:\n    image: postgres:17\n  web:\n",
            ),
            (
                "env-file-removed",
                "    env_file:\n      - .env\n",
                "    # env file removed\n",
            ),
            (
                "build-context-changed",
                "    build: .\n",
                "    build: ./other\n",
            ),
            (
                "port-mapping-static",
                '      - "${PORT:-8000}:${PORT:-8000}"\n',
                '      - "8000:8000"\n',
            ),
            (
                "container-port-env-removed",
                "      PORT: ${PORT:-8000}\n",
                "",
            ),
            (
                "container-settings-env-removed",
                "      DJANGO_SETTINGS_MODULE: config.settings.production\n",
                "",
            ),
            (
                "container-settings-env-development",
                "      DJANGO_SETTINGS_MODULE: config.settings.production",
                "      DJANGO_SETTINGS_MODULE: config.settings.development",
            ),
            (
                "cloud-reference-injected",
                "    restart: unless-stopped\n",
                "    restart: unless-stopped\n    # AWS ECS reference\n",
            ),
            (
                "manual-seed-doc-removed",
                "# After the first start, seed HPLC data once manually:\n"
                "#   docker compose exec web python manage.py "
                "seed_hplc_data\n",
                "",
            ),
            (
                "seed-made-automatic",
                "    restart: unless-stopped\n",
                "    restart: unless-stopped\n"
                "    command: python manage.py seed_hplc_data\n",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _compose_errors(mutated),
                    f"compose guard missed mutation: {label}",
                )
        self.assertTrue(_compose_errors("services: [\n"))

    def test_env_example_mutations_are_detected(self):
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        self.assertEqual(_env_example_errors(text), [])
        for key in (
            "SECRET_KEY",
            "ALLOWED_HOSTS",
            "CSRF_TRUSTED_ORIGINS",
            "DATABASE_URL",
            "PORT",
            "THROTTLE_RATE_SIMULATE",
            "THROTTLE_RATE_SCORES",
        ):
            with self.subTest(mutation=f"missing-{key}"):
                mutated = re.sub(
                    rf"(?m)^{re.escape(key)}=.*\n?",
                    "",
                    text,
                    count=1,
                )
                self.assertNotEqual(mutated, text)
                self.assertTrue(_env_example_errors(mutated))
        database_url_line = next(
            line for line in text.splitlines() if line.startswith("DATABASE_URL=")
        )
        mutations = (
            (
                "non-postgres-database-url",
                database_url_line,
                "DATABASE_URL=sqlite:///db.sqlite3",
            ),
            (
                "port-default-changed",
                "PORT=8000",
                "PORT=9000",
            ),
            (
                "debug-enabled-by-default",
                "DEBUG=False",
                "DEBUG=True",
            ),
            (
                "aws-variable-added",
                "PORT=8000",
                "PORT=8000\nAWS_ACCESS_KEY_ID=example",
            ),
            (
                "rds-variable-added",
                "PORT=8000",
                "PORT=8000\nRDS_HOSTNAME=db.internal",
            ),
            (
                "lambda-comment-added",
                "PORT=8000",
                "PORT=8000\n# Lambda runtime",
            ),
            (
                "s3-comment-added",
                "PORT=8000",
                "PORT=8000\n# S3 static storage",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _env_example_errors(mutated),
                    f"env example guard missed mutation: {label}",
                )


