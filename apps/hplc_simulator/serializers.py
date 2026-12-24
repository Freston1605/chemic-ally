from rest_framework import serializers

from .models import Analyte, Level, LevelProgress, UserScore
from .simulation.parameters import (
    BUFFER_CONCENTRATION_MAX_MM,
    BUFFER_CONCENTRATION_MIN_MM,
    COLUMN_IDS_MM,
    COLUMN_LENGTHS_MM,
    DWELL_TIME_MAX,
    DWELL_TIME_MIN,
    END_B_MAX,
    END_B_MIN,
    FLOW_RATE_MAX,
    FLOW_RATE_MIN,
    INJECTION_VOLUME_MAX_UL,
    INJECTION_VOLUME_MIN_UL,
    PARTICLE_SIZES_UM,
    PH_MAX,
    PH_MIN,
    RAMP_TIME_MAX,
    RAMP_TIME_MIN,
    START_B_MAX,
    START_B_MIN,
    TEMPERATURE_MAX_C,
    TEMPERATURE_MIN_C,
    validate_column_config,
    validate_column_mobile_phase_compatibility,
    validate_mobile_phase,
    validate_operation_config,
)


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
            'available_columns': obj.available_columns,
            'max_pressure_bar': obj.max_pressure_bar,
            'solvent_a': obj.solvent_a,
            'solvent_b': obj.solvent_b,
        }


class MobilePhaseSerializer(serializers.Serializer):
    start_b = serializers.FloatField(min_value=START_B_MIN, max_value=START_B_MAX)
    end_b = serializers.FloatField(min_value=END_B_MIN, max_value=END_B_MAX)
    ramp_time = serializers.FloatField(min_value=RAMP_TIME_MIN, max_value=RAMP_TIME_MAX)
    ph = serializers.FloatField(min_value=PH_MIN, max_value=PH_MAX)
    buffer_concentration_mm = serializers.FloatField(
        min_value=BUFFER_CONCENTRATION_MIN_MM,
        max_value=BUFFER_CONCENTRATION_MAX_MM,
    )
    is_gradient = serializers.BooleanField(required=False, default=True)

    def validate(self, attrs):
        errors = validate_mobile_phase(attrs)
        if errors:
            # Preserve existing non-field error shape.
            raise serializers.ValidationError(next(iter(errors.values())))
        return attrs


class ColumnConfigSerializer(serializers.Serializer):
    chemistry = serializers.CharField()
    length_mm = serializers.FloatField()
    id_mm = serializers.FloatField()
    particle_size_um = serializers.FloatField()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        errors = validate_column_config(attrs)
        chemistry_error = errors.get('chemistry')
        if chemistry_error:
            # Preserve existing non-field error shape.
            raise serializers.ValidationError(chemistry_error)
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def validate_length_mm(self, value):
        if not any(float(value) == choice for choice in COLUMN_LENGTHS_MM):
            raise serializers.ValidationError(
                "Invalid column length. Choose from "
                f"{[int(c) for c in COLUMN_LENGTHS_MM]}"
            )
        return value

    def validate_id_mm(self, value):
        if not any(float(value) == choice for choice in COLUMN_IDS_MM):
            raise serializers.ValidationError(
                f"Invalid column ID. Choose from {list(COLUMN_IDS_MM)}"
            )
        return value

    def validate_particle_size_um(self, value):
        if not any(float(value) == choice for choice in PARTICLE_SIZES_UM):
            raise serializers.ValidationError(
                f"Invalid particle size. Choose from {list(PARTICLE_SIZES_UM)}"
            )
        return value


class OperationConfigSerializer(serializers.Serializer):
    flow_rate_ml_min = serializers.FloatField(
        min_value=FLOW_RATE_MIN, max_value=FLOW_RATE_MAX
    )
    temperature_c = serializers.FloatField(
        min_value=TEMPERATURE_MIN_C, max_value=TEMPERATURE_MAX_C
    )
    injection_volume_ul = serializers.FloatField(
        min_value=INJECTION_VOLUME_MIN_UL, max_value=INJECTION_VOLUME_MAX_UL
    )
    dwell_time_min = serializers.FloatField(
        min_value=DWELL_TIME_MIN, max_value=DWELL_TIME_MAX, default=1.0, required=False,
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        errors = validate_operation_config(attrs)
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class SimulationRequestSerializer(serializers.Serializer):
    level_id = serializers.IntegerField(min_value=1)
    mobile_phase = MobilePhaseSerializer()
    column = ColumnConfigSerializer()
    operation = OperationConfigSerializer()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        errors = validate_column_mobile_phase_compatibility(
            chemistry=attrs['column']['chemistry'],
            ph=attrs['mobile_phase']['ph'],
        )
        if errors:
            raise serializers.ValidationError({'mobile_phase': errors})
        return attrs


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

    ``result_token`` (R013, D021) is the server-signed summary of the run the
    server itself computed. Clients MUST echo this value verbatim as the
    ``result_token`` field of ``POST /hplc/api/scores/``: it is the only
    trusted carrier of the run's numbers, and a tampered, expired or replayed
    token is refused there. The field is declared last so the response key
    order stays additive for existing clients.
    """

    chromatogram = serializers.DictField()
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
    persisted result. ``overpressure`` is mirrored from the signed payload in
    the view, not taken from here.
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
