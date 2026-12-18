"""Page-render seam tests for the HPLC simulator detail page (ticket #116)."""

import json
import re
from html.parser import HTMLParser

from django.test import Client, SimpleTestCase
from django.urls import reverse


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

        assert contract['chemistries'] == ['C18', 'C8', 'C4', 'Phenyl']
        assert contract['bounds']['column'] == {
            'length_mm': {'min': 50, 'max': 250},
            'id_mm': {'min': 2.1, 'max': 4.6},
            'particle_size_um': {'min': 1.8, 'max': 5.0},
        }
        assert contract['bounds']['mobile_phase'] == {
            'start_b': {'min': 0, 'max': 100},
            'end_b': {'min': 0, 'max': 100},
            'ramp_time': {'min': 0.5, 'max': 60},
            'ph': {'min': 2.0, 'max': 8.0},
            'buffer_concentration_mm': {'min': 1, 'max': 100},
        }
        assert contract['bounds']['operation'] == {
            'flow_rate_ml_min': {'min': 0.1, 'max': 5.0},
            'temperature_c': {'min': 20, 'max': 80},
            'injection_volume_ul': {'min': 1, 'max': 100},
            'dwell_time_min': {'min': 0.1, 'max': 10.0},
        }
        assert contract['standard_column_sizes'] == {
            'length_mm': [50, 100, 150, 250],
            'id_mm': [2.1, 3.0, 4.6],
            'particle_size_um': [1.8, 3.0, 5.0],
        }
        assert contract['defaults']['column'] == {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        assert contract['defaults']['mobile_phase']['start_b'] == 5
        assert contract['defaults']['mobile_phase']['end_b'] == 95
        assert contract['defaults']['operation']['flow_rate_ml_min'] == 1.0
        rules = contract['rules']
        assert 'chemistries' not in rules
        assert 'supported_chemistries' not in rules
        assert rules['ordering'] == {
            'kind': 'compare',
            'left_field': 'end_b',
            'operator': '<',
            'right_field': 'start_b',
            'error_field': 'end_b',
            'message_key': 'end_b_before_start_b',
        }
        assert rules['chemistry'] == {
            'kind': 'chemistry',
            'field': 'column_chemistry',
            'operator': 'not_in',
            'whitelist_key': 'chemistries',
            'availability_key': 'available_columns',
            'error_field': 'column_chemistry',
            'unsupported_message_key': 'unsupported_chemistry',
            'unavailable_message_key': 'unavailable_chemistry',
            'message_values': {'chemistry': 'column_chemistry'},
        }
        assert rules['silica_ph'] == {
            'kind': 'threshold',
            'field': 'ph',
            'operator': '>',
            'threshold': 7.5,
            'guard_field': 'column_chemistry',
            'guard_operator': 'in',
            'guard_values': ['C18', 'C8', 'C4'],
            'error_field': 'ph',
            'message_key': 'silica_ph_exceeded',
            'message_values': {
                'ph': 'ph',
                'chemistry': 'column_chemistry',
            },
        }
        assert rules['pressure_warning'] == {
            'kind': 'pressure_warning',
            'field': 'particle_size_um',
            'operator': '<',
            'threshold': 2.0,
            'limit_field': 'max_pressure_bar',
            'default_limit': 400,
            'error_field': 'pressure_warning',
            'message_key': 'pressure_warning',
            'message_values': {
                'pressure': 'pressure',
                'limit': 'limit',
            },
        }
        assert rules['messages'] == {
            'invalid_number': 'A valid number is required.',
            'bound_range': '{label} must be {min}-{max}',
            'end_b_before_start_b': 'End B% must be >= Start B%',
            'unsupported_chemistry': (
                'Unsupported column chemistry {chemistry}'
            ),
            'unavailable_chemistry': (
                'Column chemistry {chemistry} is not available for this level'
            ),
            'silica_ph_exceeded': (
                'pH {ph} may damage {chemistry} silica columns'
            ),
            'pressure_warning': (
                'Estimated pressure {pressure} bar exceeds {limit} bar limit'
            ),
        }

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
