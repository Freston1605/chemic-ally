import logging

from django.shortcuts import get_object_or_404
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Level, LevelProgress, UserScore
from .recording import Invalid, NotFound, Recorded, Rejected, record_verified_run
from .serializers import (
    LevelDetailSerializer,
    LevelListSerializer,
    LevelProgressSerializer,
    SimulationRequestSerializer,
    SimulationResponseSerializer,
    UserScoreSerializer,
)
from .simulation.engine import (
    AnalyteProperties,
    generate_chromatogram,
)
from .simulation.pressure import calculate_column_pressure
from .simulation.parameters import (
    build_column_config,
    build_mobile_phase_config,
    build_operation_config,
)
from .simulation.scoring import calculate_score
from .tokens import sign_result_token

logger = logging.getLogger(__name__)

# One response body for EVERY rejection in ScoreSubmissionView (D022).
#
# Tamper, expiry, replay, level mismatch and out-of-range metrics are all
# indistinguishable to the client: a caller who can tell "bad signature" from
# "good signature, impossible numbers" learns which part of a forgery to fix
# next. The real reason is logged server-side instead (see ``_reject_token``),
# so CloudWatch operators keep full diagnostic detail while the response
# discloses nothing -- no field name, no expected value, no stack trace.
SCORE_REJECTION_ERROR = 'Invalid or expired result token'


def _reject_token(reason):
    """Log a structured rejection and return the uniform 400 response.

    The ``reason`` is for the server log only. The response body is always the
    same fixed message so the client (and an attacker) cannot distinguish a
    bad signature from a range failure from a replay.
    """
    logger.warning('score_submission_rejected reason=%s', reason)
    return Response(
        {'error': SCORE_REJECTION_ERROR},
        status=status.HTTP_400_BAD_REQUEST,
    )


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

        mobile_config = build_mobile_phase_config(data['mobile_phase'])
        column_config = build_column_config(data['column'])
        operation_config = build_operation_config(data['operation'])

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
    # M006/S02 (R028): the write-heavy endpoint (one row per accepted
    # submission) gets its own scope and the tighter of the two limits.
    throttle_scope = 'scores'

    def post(self, request):
        """Record a run whose numbers came from a server-signed result token.

        The recording sequence (token verification, range checks, replay guard,
        score recompute, persistence, progress upsert) lives in the recording
        module; this view translates its outcome to HTTP.
        """
        request_data = request.data if isinstance(request.data, dict) else None

        def get_session_key():
            session_key = request.session.session_key
            if not session_key:
                request.session.create()
                session_key = request.session.session_key
            return session_key

        result = record_verified_run(
            request_data=request_data,
            get_session_key=get_session_key,
        )

        if isinstance(result, Rejected):
            return _reject_token(result.reason)
        if isinstance(result, NotFound):
            return Response(
                {'detail': 'Not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if isinstance(result, Invalid):
            return Response(
                {'errors': result.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if isinstance(result, Recorded):
            return Response(
                {'status': 'score recorded', 'score_id': result.score_id},
                status=status.HTTP_201_CREATED,
            )

        raise TypeError(f'Unhandled recording result: {result!r}')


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
        return context
