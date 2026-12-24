import logging
from typing import Optional, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from . import parameter_contract as contract
from .models import Level, UserScore, LevelProgress
from .run_recording import (
    InvalidInput,
    LevelNotFound,
    Recorded,
    Rejected,
    SCORE_REJECTION_ERROR,
    SessionKeySource,
    record_run,
)
from .serializers import (
    SIMULATION_VALIDATION_CONTEXT_KEY,
    LevelListSerializer,
    LevelDetailSerializer,
    SimulationRequestSerializer,
    SimulationResponseSerializer,
    SimulationValidationContext,
    UserScoreSerializer,
    LevelProgressSerializer,
)
from .simulation.engine import (
    AnalyteProperties,
    generate_chromatogram,
)
from .simulation.pressure import calculate_column_pressure
from .simulation.scoring import evaluate_run
from .tokens import sign_result_token

logger = logging.getLogger(__name__)


def _session_key_source_for_write(request: Request) -> SessionKeySource:
    """Return the existing writing session key or a deferred key provider.

    Returning a provider lets the recording module create the session key at
    the historical persistence point -- after Result token verification,
    level resolution, validation, and score calculation -- keeping early
    rejections session-write-free.

    Under the production signed-cookie session engine, ``create()`` only marks
    the session for cookie writing and leaves ``session_key`` as ``None``.
    That key cannot be stored in the existing 40-character session key
    columns, so signed-cookie Run recording keeps its pre-existing
    validation-error behavior; schema support is outside this change's scope.

    Args:
        request: DRF request whose Django session should be resolved.

    Returns:
        The existing session key, or a zero-argument provider that creates a
        session and returns its key (possibly ``None`` for signed-cookie
        sessions).
    """
    session_key = request.session.session_key
    if session_key:
        return session_key

    def create_session_key() -> Optional[str]:
        """Create the writing session and return its key.

        Returns:
            The created session key, or ``None`` when the session backend
            cannot mint a key.
        """
        request.session.create()
        return request.session.session_key

    return create_session_key


class LevelListView(APIView):
    permission_classes = [AllowAny]
    # No throttle_scope on purpose (M006/S02): listing the levels is a cheap
    # read and stays available to every visitor.

    def get(self, request):
        levels = Level.objects.filter(is_active=True)
        serializer = LevelListSerializer(levels, many=True)
        return Response(serializer.data)


class LevelDetailView(APIView):
    permission_classes = [AllowAny]
    # No throttle_scope on purpose (M006/S02): a cheap read.

    def get(self, request, slug):
        level = get_object_or_404(Level, slug=slug, is_active=True)
        serializer = LevelDetailSerializer(level)
        return Response(serializer.data)


def _resolve_active_level(level_id):
    """Resolve an active Level for a simulate request, raising 404 if absent."""
    return get_object_or_404(Level, id=level_id, is_active=True)


class SimulateView(APIView):
    permission_classes = [AllowAny]
    # M006/S02 (R028): the simulation is the CPU-bound endpoint -- it runs the
    # full LSS/gradient engine for every request -- so it gets its OWN
    # throttle scope and its own budget. A flood here must not consume the
    # scores endpoint's allowance (separate scopes, separate limits).
    throttle_scope = 'simulate'

    def post(self, request):
        validation_context = SimulationValidationContext(
            resolve_level=_resolve_active_level,
        )
        serializer = SimulationRequestSerializer(
            data=request.data,
            context={
                SIMULATION_VALIDATION_CONTEXT_KEY: validation_context,
            },
        )
        if not serializer.is_valid():
            return Response(
                {'errors': serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        level = cast(Level, validation_context.resolved_level)
        data = serializer.validated_data

        analytes = []
        for analyte in level.analytes.all():
            analytes.append(AnalyteProperties(
                name=analyte.name,
                log_kw=analyte.log_kw,
                s_parameter=analyte.s_parameter,
                pka=analyte.pka,
                neutral_charge=analyte.neutral_charge,
                concentration_mm=analyte.concentration_mm,
                extinction_coefficient=analyte.extinction_coefficient,
            ))

        mobile_config = contract.build_mobile_phase_config(
            data['mobile_phase']
        )
        column_config = contract.build_column_config(data['column'])
        operation_config = contract.build_operation_config(
            data['operation']
        )

        try:
            result = generate_chromatogram(
                analytes=analytes,
                column=column_config,
                mobile=mobile_config,
                operation=operation_config,
            )
        except Exception:
            logger.exception("Simulation error")
            return Response(
                {'error': 'Simulation failed'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        score_result = evaluate_run(
            total_run_time=result.total_run_time,
            min_resolution=result.min_resolution,
            max_pressure_bar=result.max_pressure_bar,
            pressure_limit=level.max_pressure_bar,
            base_points=level.base_points,
        )

        critical_pair = None
        if result.critical_pair:
            critical_pair = list(result.critical_pair)

        response_data = {
            'chromatogram': {
                'time': result.time.tolist(),
                'signal': result.signal.tolist(),
            },
            'peaks': [
                {
                    'analyte': p.analyte,
                    'retention_time': p.retention_time,
                    'width': p.width,
                    'height': p.height,
                    'area': p.area,
                }
                for p in result.peaks
            ],
            'metrics': {
                'total_run_time': result.total_run_time,
                'max_pressure_bar': result.max_pressure_bar,
                'min_resolution': result.min_resolution,
                'critical_pair': critical_pair,
            },
            'score': score_result.score,
            'success': score_result.is_successful,
            'overpressure': score_result.overpressure,
            'message': score_result.message,
        }

        # R013/D021: hand the client a server-signed summary of the run the
        # server just computed. The token is built from the values this view
        # produced -- notably ``level.id`` (the resolved, active level) rather
        # than the raw request input -- so the scores endpoint later verifies
        # numbers it can trust. The score is deliberately NOT signed: the
        # server recomputes it from these metrics, and signing it would create
        # a second source of truth.
        response_data['result_token'] = sign_result_token({
            'level_id': level.id,
            'total_run_time': result.total_run_time,
            'max_pressure_bar': result.max_pressure_bar,
            'min_resolution': result.min_resolution,
            'critical_pair': critical_pair,
            'overpressure': score_result.overpressure,
        })

        # The serializer validates exactly what it will return, so the token is
        # passed through it (and therefore appears in ``.data`` in declared
        # field order) rather than bolted onto the response afterwards.
        response_serializer = SimulationResponseSerializer(data=response_data)
        response_serializer.is_valid(raise_exception=True)

        return Response(response_serializer.data)


class ScoreSubmissionView(APIView):
    permission_classes = [AllowAny]
    # M006/S02 (R028): the write-heavy endpoint (one row per recorded Run)
    # gets its own scope and the tighter of the two limits.
    throttle_scope = 'scores'

    def post(self, request):
        """Record a Run whose numbers came from a server-signed Result token.

        The recording module owns verification, validation, scoring,
        persistence and progress aggregation. This view supplies the existing
        writing session key or a deferred key provider, then maps each closed
        outcome to the existing HTTP response.
        """
        outcome = record_run(
            request.data, _session_key_source_for_write(request)
        )

        if isinstance(outcome, Recorded):
            return Response(
                {'status': 'score recorded', 'score_id': outcome.score_id},
                status=status.HTTP_201_CREATED,
            )
        if isinstance(outcome, Rejected):
            return Response(
                {'error': SCORE_REJECTION_ERROR},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if isinstance(outcome, InvalidInput):
            return Response(
                {'errors': outcome.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if isinstance(outcome, LevelNotFound):
            raise Http404('No Level matches the given query.')
        raise AssertionError(
            f'unexpected run recording outcome: {outcome!r}'
        )


class PressureEstimateView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        try:
            pressure = calculate_column_pressure(
                length_mm=float(data['column_length_mm']),
                id_mm=float(data['column_id_mm']),
                particle_size_um=float(data['particle_size_um']),
                flow_rate_ml_min=float(data['flow_rate_ml_min']),
                temperature_c=float(data['temperature_c']),
            )
        except Exception:
            return Response(
                {'error': 'Invalid pressure estimate input'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({'pressure_bar': pressure})


class UserScoresView(APIView):
    permission_classes = [AllowAny]
    # No throttle_scope on purpose (M006/S02): a cheap read of the caller's
    # own rows.

    def get(self, request):
        session_key = request.session.session_key
        if not session_key:
            return Response([])

        scores = UserScore.objects.filter(
            session_key=session_key,
        ).order_by('-created_at')
        serializer = UserScoreSerializer(scores, many=True)
        return Response(serializer.data)


class LevelProgressView(APIView):
    permission_classes = [AllowAny]
    # No throttle_scope on purpose (M006/S02, R007): the progress endpoint is
    # read-only and must keep answering 200 for the caller's own rows.

    def get(self, request):
        session_key = request.session.session_key
        if not session_key:
            return Response([])

        progress = LevelProgress.objects.filter(session_key=session_key)
        serializer = LevelProgressSerializer(progress, many=True)
        return Response(serializer.data)


class SimulatorIndexView(TemplateView):
    template_name = 'hplc_simulator/index.html'


class SimulatorDetailView(TemplateView):
    template_name = 'hplc_simulator/simulator.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['level_slug'] = kwargs.get('slug', '')
        context['parameter_contract'] = contract.get_browser_contract()
        return context
