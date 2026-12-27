"""Page-render seam tests for the HPLC simulator detail page (ticket #116)."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

from django.test import Client, SimpleTestCase
from django.urls import reverse

from tests.hplc_simulator.contract_expectations import (
    expected_browser_contract,
)


class _PageElements(HTMLParser):
    """Collect inputs and label text from rendered HTML with stdlib only."""

    def __init__(self):
        super().__init__()
        self.inputs = []
        self.labels = {}
        self.label_fields = {}
        self._label_for = None
        self._label_field = None
        self._label_parts = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'input':
            self.inputs.append(attributes)
        elif tag == 'label':
            self._label_for = attributes.get('for')
            self._label_field = attributes.get('data-validation-field')
            self._label_parts = []

    def handle_data(self, data):
        if self._label_for is not None:
            self._label_parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'label' and self._label_for is not None:
            text = ' '.join(''.join(self._label_parts).split())
            self.labels[self._label_for] = text
            self.label_fields[self._label_for] = self._label_field
            self._label_for = None
            self._label_field = None
            self._label_parts = []


def _page_elements(response):
    parser = _PageElements()
    parser.feed(response.content.decode())
    return parser


def _simulator_url(slug='api-level'):
    return reverse('hplc_simulator:simulator', kwargs={'slug': slug})


def _simulator_js():
    return (
        Path(__file__).resolve().parents[2]
        / 'static' / 'hplc_simulator' / 'js' / 'simulator.js'
    ).read_text(encoding='utf-8')


def _rendered_contract(response):
    html = response.content.decode()
    match = re.search(
        r'<script[^>]*\bid="hplc-parameter-contract"[^>]*>'
        r'(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert match is not None, (
        'Expected the browser parameter contract to be rendered via '
        'json_script with id "hplc-parameter-contract".'
    )
    return json.loads(match.group(1))


class TestSimulatorPageParameterContract(SimpleTestCase):
    """The simulator page delivers the contract without an extra request."""

    def test_page_renders_browser_contract_through_json_script(self):
        response = Client().get(_simulator_url())

        assert response.status_code == 200
        contract = _rendered_contract(response)

        assert contract == expected_browser_contract()
        assert 'chemistries' not in contract['rules']
        assert 'supported_chemistries' not in contract['rules']

    def test_snap_checkbox_is_labelled_and_checked_by_default(self):
        response = Client().get(_simulator_url())

        assert response.status_code == 200
        page = _page_elements(response)
        snap = next(
            (
                control
                for control in page.inputs
                if control.get('id') == 'snap-column-sizes'
            ),
            None,
        )
        assert snap is not None
        assert snap.get('type') == 'checkbox'
        assert 'checked' in snap
        assert page.labels.get('snap-column-sizes') == (
            'Snap dimensions to standard column sizes'
        )

    def test_column_dimensions_have_contract_bound_slider_and_number_field(self):
        response = Client().get(_simulator_url())

        assert response.status_code == 200
        controls = {
            control['id']: control
            for control in _page_elements(response).inputs
            if 'id' in control
        }
        dimensions = (
            ('column-length-mm', 50, 250),
            ('column-id-mm', 2.1, 4.6),
            ('column-particle-size-um', 1.8, 5.0),
        )
        for prefix, minimum, maximum in dimensions:
            slider = controls[f'{prefix}-slider']
            number = controls[f'{prefix}-number']
            assert slider['type'] == 'range'
            assert number['type'] == 'number'
            assert float(slider['min']) == minimum
            assert float(slider['max']) == maximum
            assert float(number['min']) == minimum
            assert float(number['max']) == maximum

    def test_dimension_controls_expose_field_and_contract_key_mappings(self):
        response = Client().get(_simulator_url())

        assert response.status_code == 200
        controls = {
            control['id']: control
            for control in _page_elements(response).inputs
            if 'id' in control
        }
        mappings = {
            'column-length-mm': ('column_length_mm', 'length_mm'),
            'column-id-mm': ('column_id_mm', 'id_mm'),
            'column-particle-size-um': (
                'particle_size_um', 'particle_size_um',
            ),
        }
        for prefix, (field, contract_key) in mappings.items():
            for suffix in ('slider', 'number'):
                control = controls[f'{prefix}-{suffix}']
                assert control['data-dimension-field'] == field
                assert control['data-contract-key'] == contract_key

    def test_bound_controls_expose_validation_labels_for_js(self):
        response = Client().get(_simulator_url())

        assert response.status_code == 200
        page = _page_elements(response)
        controls = {
            control['id']: control
            for control in page.inputs
            if 'id' in control
        }
        mobile_and_operation = (
            ('mobile-phase-start-b', 'start_b', 'Start B%'),
            ('mobile-phase-end-b', 'end_b', 'End B%'),
            ('mobile-phase-ramp-time', 'ramp_time', 'Ramp Time'),
            ('mobile-phase-ph', 'ph', 'pH'),
            ('operation-flow-rate-ml-min', 'flow_rate_ml_min', 'Flow Rate'),
            ('operation-temperature-c', 'temperature_c', 'Temperature'),
            ('operation-injection-volume-ul', 'injection_volume_ul',
             'Injection Volume'),
            ('operation-dwell-time-min', 'dwell_time_min', 'Dwell Time'),
        )
        for control_id, field, label in mobile_and_operation:
            with self.subTest(control_id=control_id):
                assert controls[control_id]['type'] == 'range'
                assert page.labels.get(control_id) == label
                assert page.label_fields.get(control_id) == field

        dimensions = (
            ('column-length-mm-number', 'column_length_mm', 'Length'),
            ('column-id-mm-number', 'column_id_mm', 'Inner diameter'),
            ('column-particle-size-um-number', 'particle_size_um',
             'Particle size'),
        )
        for control_id, field, label in dimensions:
            with self.subTest(control_id=control_id):
                assert page.labels.get(control_id) == label
                assert page.label_fields.get(control_id) == field


class TestSimulatorPageScriptLockstep(SimpleTestCase):
    """Lightweight checks that browser JS stays aligned with the contract."""

    def test_particle_size_warning_threshold_is_defined_once(self):
        js = _simulator_js()
        match = re.search(
            r'\bconst\s+([A-Z0-9_]*PARTICLE[A-Z0-9_]*)\s*=\s*2\.0\s*;',
            js,
        )
        assert match is not None
        threshold_name = match.group(1)
        assert not re.search(r'particle_size_um\s*<\s*2\.0\b', js)
        assert len(re.findall(
            rf'particle_size_um\s*<\s*{threshold_name}\b',
            js,
        )) == 2

    def test_js_rule_evaluator_reads_only_exported_contract_metadata(self):
        response = Client().get(_simulator_url())
        assert response.status_code == 200
        contract = _rendered_contract(response)
        js = _simulator_js()

        exported_rule_keys = {
            key
            for name, rule in contract['rules'].items()
            if name != 'messages'
            for key in rule
        }
        referenced_rule_keys = set(re.findall(r'\brule\.([a-z_]+)', js))
        assert referenced_rule_keys
        assert referenced_rule_keys <= exported_rule_keys

        referenced_message_keys = set(
            re.findall(r'\bmessages\.([a-z]+_[a-z_]+)', js)
        )
        assert referenced_message_keys
        assert referenced_message_keys <= set(contract['rules']['messages'])

    def test_pressure_estimate_request_uses_contract_shaped_groups(self):
        js = _simulator_js()
        match = re.search(
            r'async\s+estimatePressure\s*\(\)\s*\{(?P<body>.*?)\n        \},',
            js,
            re.DOTALL,
        )
        assert match is not None
        body = match.group('body')
        assert re.search(r'\bcolumn\s*:\s*\{', body)
        assert re.search(r'\boperation\s*:\s*\{', body)
        for field in (
            'length_mm',
            'id_mm',
            'particle_size_um',
            'flow_rate_ml_min',
            'temperature_c',
        ):
            with self.subTest(field=field):
                assert re.search(rf'\b{field}\s*:', body)
        for flat_field in (
            'column_length_mm',
            'column_id_mm',
        ):
            with self.subTest(flat_field=flat_field):
                assert not re.search(rf'\b{flat_field}\s*:', body)

    def test_async_validation_path_awaits_pressure_estimate(self):
        js = _simulator_js()
        validate_match = re.search(
            r'async\s+validateParams\s*\(\)\s*\{(?P<body>.*?)\n        \},',
            js,
            re.DOTALL,
        )
        assert validate_match is not None
        assert re.search(
            r'await\s+this\.estimatePressure\s*\(\s*\)',
            validate_match.group('body'),
        )

        run_match = re.search(
            r'async\s+runSimulation\s*\(\)\s*\{(?P<body>.*?)\n        \},',
            js,
            re.DOTALL,
        )
        assert run_match is not None
        assert re.search(
            r'await\s+this\.validateParams\s*\(\s*\)',
            run_match.group('body'),
        )
