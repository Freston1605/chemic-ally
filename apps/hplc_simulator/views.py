import logging

from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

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
    LevelListSerializer,
    LevelDetailSerializer,
    SimulationRequestSerializer,
    SimulationResponseSerializer,
    UserScoreSerializer,
    LevelProgressSerializer,
)
from .simulation.engine import (
    AnalyteProperties,
    ColumnConfig,
    MobilePhaseConfig,
    OperationConfig,
    generate_chromatogram,
    calculate_score,
)
from .tokens import sign_result_token

logger = logging.getLogger(__name__)


def _session_key_source_for_write(request: Request) -> SessionKeySource:
    """Return the existing writing session key or a deferred key provider.

    Returning a provider lets the recording module create the session key at
    the historical persistence point -- after Result token verification,
    level resolution, validation, and score calculation -- keeping early
    rejections session-write-free and database-free. Production uses Django's
    signed-cookie session engine (D006), whose ``create()``/``save()`` only
    mark the session for cookie writing and perform no database access.

    Args:
        request: DRF request whose Django session should be resolved.

    Returns:
        The existing session key, or a zero-argument provider that creates a
        session and returns its key.

    Raises:
        ValueError: From the provider if the session backend fails to produce
            a key.
    """
    session_key = request.session.session_key
    if session_key:
        return session_key

    def create_session_key() -> str:
        """Create the writing session and return its key.

        Raises:
            ValueError: If the session backend fails to produce a key.
        """
        request.session.create()
        created_key = request.session.session_key
        if not created_key:
            # Signed-cookie sessions only mint their key when saved; this is a
            # cookie-only operation and performs no database access.
            request.session.save()
            created_key = request.session.session_key
        if not created_key:
            raise ValueError('session backend did not create a session key')
        return created_key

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


class SimulateView(APIView):
    permission_classes = [AllowAny]
    # M006/S02 (R028): the simulation is the CPU-bound endpoint -- it runs the
    # full LSS/gradient engine for every request -- so it gets its OWN
    # throttle scope and its own budget. A flood here must not consume the
    # scores endpoint's allowance (separate scopes, separate limits).
    throttle_scope = 'simulate'

    def post(self, request):
        serializer = SimulationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {'errors': serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = serializer.validated_data
        level_id = data['level_id']
        level = get_object_or_404(Level, id=level_id, is_active=True)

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

        mobile_config = MobilePhaseConfig(
            start_b=data['mobile_phase']['start_b'],
            end_b=data['mobile_phase']['end_b'],
            ramp_time=data['mobile_phase']['ramp_time'],
            ph=data['mobile_phase']['ph'],
            buffer_concentration_mm=data['mobile_phase']['buffer_concentration_mm'],
            is_gradient=data['mobile_phase'].get('is_gradient', True),
        )

        column_config = ColumnConfig(
            chemistry=data['column']['chemistry'],
            length_mm=data['column']['length_mm'],
            id_mm=data['column']['id_mm'],
            particle_size_um=data['column']['particle_size_um'],
        )

        operation_config = OperationConfig(
            flow_rate_ml_min=data['operation']['flow_rate_ml_min'],
            temperature_c=data['operation']['temperature_c'],
            injection_volume_ul=data['operation']['injection_volume_ul'],
            dwell_time_min=data['operation'].get('dwell_time_min', 1.0),
        )

        try:
            result = generate_chromatogram(
                analytes=analytes,
                column=column_config,
                mobile=mobile_config,
                operation=operation_config,
                max_pressure_bar=level.max_pressure_bar,
            )
        except Exception:
            logger.exception("Simulation error")
            return Response(
                {'error': 'Simulation failed'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        score, is_successful = calculate_score(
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
            'score': score,
            'success': is_successful,
            'overpressure': result.overpressure,
            'message': (
                'Run complete' if not result.overpressure
                else 'System overpressure!'
            ),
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
            'overpressure': result.overpressure,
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
        return context
