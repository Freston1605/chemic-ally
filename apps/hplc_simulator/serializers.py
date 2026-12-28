from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from rest_framework import serializers

from . import parameter_contract as contract
from .models import Analyte, Level, LevelProgress, UserScore

SIMULATION_VALIDATION_CONTEXT_KEY = 'simulation_validation_context'


class ContractFloatField(serializers.FloatField):
    """Numeric field that rejects booleans before float coercion."""

    def to_internal_value(self, data):
        if isinstance(data, bool):
            raise serializers.ValidationError(
                contract.INVALID_NUMBER_MESSAGE,
                code='invalid_number',
            )
        return super().to_internal_value(data)


def serializer_errors(
    issues: Iterable[contract.ValidationIssue],
    *,
    non_field_codes: Iterable[contract.IssueCode | str] = (),
    single_leaf_message: bool = False,
) -> dict[str, Any]:
    """Translate contract issues into DRF field/non-field errors."""
    issue_list = list(issues)
    diverted_codes = set(non_field_codes)
    non_field_messages = [
        issue.message for issue in issue_list if issue.code in diverted_codes
    ]
    field_issues = [
        issue for issue in issue_list if issue.code not in diverted_codes
    ]
    errors = contract.errors_from_issues(
        field_issues,
        single_leaf_message=single_leaf_message,
    )
    if non_field_messages:
        errors.setdefault('non_field_errors', []).extend(non_field_messages)
    return errors


def validate_with_contract(
    data,
    validator,
    *,
    non_field_codes: Iterable[contract.IssueCode | str] = (),
    single_leaf_message: bool = False,
):
    """Run a contract validator and raise DRF errors for any issues."""
    issues = validator(data)
    if issues:
        raise serializers.ValidationError(serializer_errors(
            issues,
            non_field_codes=non_field_codes,
            single_leaf_message=single_leaf_message,
        ))
    return data


@dataclass
class SimulationValidationContext:
    """Typed state shared by simulate validation and the simulate view.

    The view supplies a level resolver. Validating ``level_id`` resolves the
    active level and stores it together with its available columns here, so
    nested serializers and the view read explicit typed state instead of
    mutating DRF's raw context dictionary.
    """

    resolve_level: Callable[[int], Level] | None = None
    resolved_level: Level | None = None
    available_columns: contract.AvailableColumnsInput = (
        contract.AVAILABLE_COLUMNS_NOT_PROVIDED
    )

    @classmethod
    def from_context(
        cls,
        context: Mapping[str, Any],
    ) -> SimulationValidationContext:
        """Return the typed context carried by a DRF serializer context."""
        configured = context.get(SIMULATION_VALIDATION_CONTEXT_KEY)
        if isinstance(configured, cls):
            return configured
        if 'available_columns' not in context:
            return cls()
        return cls(available_columns=context['available_columns'])

    def resolve(self, level_id: int) -> None:
        """Resolve ``level_id`` through the configured level lookup."""
        if self.resolve_level is None:
            return
        level = self.resolve_level(level_id)
        self.resolved_level = level
        self.available_columns = level.available_columns

    def validation_kwargs(
        self,
    ) -> dict[str, contract.AvailableColumnsInput]:
        """Return contract validation keyword arguments for column checks."""
        if (
            self.available_columns
            is contract.AVAILABLE_COLUMNS_NOT_PROVIDED
        ):
            return {}
        return {'available_columns': self.available_columns}


class AnalyteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Analyte
        fields = [
            'id', 'name', 'formula', 'pka', 'log_p', 'log_kw',
            's_parameter', 'molecular_weight', 'uv_absorption_max',
            'neutral_charge', 'concentration_mm', 'extinction_coefficient',
        ]


class LevelListSerializer(serializers.ModelSerializer):
    analyte_count = serializers.SerializerMethodField()

    class Meta:
        model = Level
        fields = [
            'id', 'name', 'slug', 'description', 'difficulty',
            'analyte_count', 'max_pressure_bar',
        ]

    def get_analyte_count(self, obj):
        return obj.analytes.count()


class LevelDetailSerializer(serializers.ModelSerializer):
    analytes = AnalyteSerializer(many=True, read_only=True)
    constraints = serializers.SerializerMethodField()

    class Meta:
        model = Level
        fields = [
            'id', 'name', 'slug', 'description', 'difficulty',
            'analytes', 'constraints', 'base_points',
        ]

    def get_constraints(self, obj):
        return {
            'available_columns': list(
                contract.coerce_available_columns(obj.available_columns)
            ),
            'max_pressure_bar': obj.max_pressure_bar,
            'solvent_a': obj.solvent_a,
            'solvent_b': obj.solvent_b,
        }


class ContractSerializer(serializers.Serializer):
    """Serializer that runs a prefix-less parameter-contract validator."""

    contract_validator: Any
    contract_non_field_codes: frozenset[contract.IssueCode] = frozenset()

    def contract_validation_kwargs(self):
        return {}

    def contract_validation(self, data):
        validator = type(self).contract_validator
        validation_kwargs = {
            'prefix': (),
            **self.contract_validation_kwargs(),
        }
        return validator(data, **validation_kwargs)

    def validate(self, attrs):
        data = super().validate(attrs)
        return validate_with_contract(
            data,
            self.contract_validation,
            non_field_codes=self.contract_non_field_codes,
        )


class MobilePhaseSerializer(ContractSerializer):
    contract_validator = contract.validate_mobile_phase
    contract_non_field_codes: frozenset[contract.IssueCode] = frozenset({
        contract.ORDERING_RULE.issue_code,
    })

    start_b = ContractFloatField()
    end_b = ContractFloatField()
    ramp_time = ContractFloatField()
    ph = ContractFloatField()
    buffer_concentration_mm = ContractFloatField()
    is_gradient = serializers.BooleanField(
        required=False,
        default=contract.MOBILE_PHASE_DEFAULTS['is_gradient'],
    )


class ColumnConfigSerializer(ContractSerializer):
    contract_validator = contract.validate_column
    contract_non_field_codes: frozenset[contract.IssueCode] = frozenset({
        contract.CHEMISTRY_RULE.unsupported_issue_code,
    })

    chemistry = serializers.CharField()
    length_mm = ContractFloatField()
    id_mm = ContractFloatField()
    particle_size_um = ContractFloatField()

    def contract_validation_kwargs(self):
        return SimulationValidationContext.from_context(
            self.context
        ).validation_kwargs()


class OperationConfigSerializer(ContractSerializer):
    contract_validator = contract.validate_operation

    flow_rate_ml_min = ContractFloatField()
    temperature_c = ContractFloatField()
    injection_volume_ul = ContractFloatField()
    dwell_time_min = ContractFloatField(
        default=contract.OPERATION_DEFAULTS['dwell_time_min'],
        required=False,
    )


class LevelIdSerializer(serializers.Serializer):
    level_id = serializers.IntegerField(min_value=1)


class SimulationRequestSerializer(LevelIdSerializer):
    mobile_phase = MobilePhaseSerializer()
    column = ColumnConfigSerializer()
    operation = OperationConfigSerializer()

    def validate_level_id(self, value):
        SimulationValidationContext.from_context(self.context).resolve(value)
        return value

    def validate(self, attrs):
        data = super().validate(attrs)
        return validate_with_contract(
            data,
            lambda values: contract.validate_silica_ph(
                values['mobile_phase'], values['column']
            ),
            single_leaf_message=True,
        )


class PeakSerializer(serializers.Serializer):
    analyte = serializers.CharField()
    retention_time = serializers.FloatField()
    width = serializers.FloatField()
    height = serializers.FloatField()
    area = serializers.FloatField()


class MetricsSerializer(serializers.Serializer):
    total_run_time = serializers.FloatField()
    max_pressure_bar = serializers.FloatField()
    min_resolution = serializers.FloatField()
    critical_pair = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
    )


class SimulationResponseSerializer(serializers.Serializer):
    """Response body of ``POST /hplc/api/simulate/``.

    ``simulate_run`` assembles the raw payload and the view validates it
    through this serializer, so the returned key order is the declared field
    order below.

    ``result_token`` (R013, D021) is the server-signed summary of the run the
    server itself computed. Clients MUST echo this value verbatim as the
    ``result_token`` field of ``POST /hplc/api/scores/``: it is the only
    trusted carrier of the run's numbers, and a tampered, expired or replayed
    token is refused there. The field is declared last so the response key
    order stays additive for existing clients.
    """

    chromatogram = serializers.DictField(
        child=serializers.ListField(child=serializers.FloatField())
    )
    peaks = PeakSerializer(many=True)
    metrics = MetricsSerializer()
    score = serializers.FloatField()
    success = serializers.BooleanField()
    overpressure = serializers.BooleanField()
    message = serializers.CharField()
    result_token = serializers.CharField()


class ScoreSubmissionSerializer(serializers.Serializer):
    """Request body of ``POST /hplc/api/scores/`` -- token-authoritative (D022).

    ``result_token`` (R013/R014) is the ONLY trusted carrier of the run's
    numbers: the view verifies it, recomputes the score server-side, and
    stores those numbers. It is declared required, but the view checks the
    token BEFORE consulting this serializer, so a missing token is answered by
    the view's uniform non-disclosing 400 rather than a DRF-shaped field
    error -- both properties (required field, uniform rejection) hold.

    ``score``, ``is_successful`` and ``overpressure`` are accepted for
    backward compatibility with the already-deployed browser client
    (``static/hplc_simulator/js/simulator.js`` ``submitScore``, which predates
    the token) and are **never read**: they are write-only and ignored, so a
    stale tab keeps working while a patched one can no longer influence the
    persisted result. ``overpressure`` is recomputed by Scoring during Run
    recording, not taken from here or trusted from the signed token's copy
    alone.
    """

    level_id = serializers.IntegerField(min_value=1)
    result_token = serializers.CharField(max_length=512)
    # Accepted-and-ignored legacy fields (D022). Never read by the view.
    score = serializers.FloatField(required=False, write_only=True)
    is_successful = serializers.BooleanField(required=False, write_only=True)
    overpressure = serializers.BooleanField(required=False, write_only=True)
    total_run_time = serializers.FloatField(min_value=0)
    min_resolution = serializers.FloatField(min_value=0)
    max_pressure_bar = serializers.FloatField(min_value=0)
    mobile_phase = serializers.JSONField()
    column_config = serializers.JSONField()
    operation_config = serializers.JSONField()


class UserScoreSerializer(serializers.ModelSerializer):
    level_name = serializers.CharField(source='level.name', read_only=True)
    difficulty = serializers.CharField(source='level.difficulty', read_only=True)

    class Meta:
        model = UserScore
        fields = [
            'id', 'level_name', 'difficulty', 'score', 'total_run_time',
            'min_resolution', 'max_pressure_bar', 'is_successful',
            'overpressure', 'created_at',
        ]


class LevelProgressSerializer(serializers.ModelSerializer):
    """Serializes a session's per-level progress records.

    The model must be ``LevelProgress`` — the declared fields
    (``best_score``, ``best_resolution``, ``best_run_time``, ``attempts``,
    ``completed``, ``last_attempt_at``) exist only on that model. Binding
    this serializer to ``UserScore`` made every field lookup invalid and
    turned ``GET /hplc/api/progress/`` into a 500 for returning sessions.
    """

    level_name = serializers.CharField(source='level.name', read_only=True)
    difficulty = serializers.CharField(source='level.difficulty', read_only=True)

    class Meta:
        model = LevelProgress
        fields = [
            'id', 'level_name', 'difficulty', 'best_score',
            'best_resolution', 'best_run_time', 'attempts',
            'completed', 'last_attempt_at',
        ]
