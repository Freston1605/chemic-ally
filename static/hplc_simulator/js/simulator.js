function levelIndex() {
    return {
        levels: [],
        loading: true,

        async loadLevels() {
            try {
                const response = await fetch('/hplc/api/levels/');
                this.levels = await response.json();
            } catch (error) {
                console.error('Failed to load levels:', error);
            } finally {
                this.loading = false;
            }
        },

        difficultyBadge(difficulty) {
            const classes = {
                beginner: 'badge-beginner',
                intermediate: 'badge-intermediate',
                advanced: 'badge-advanced',
                expert: 'badge-advanced',
            };
            return classes[difficulty] || 'badge-beginner';
        },
    };
}

function loadBrowserContract() {
    const element = document.getElementById('hplc-parameter-contract');
    if (!element) {
        throw new Error('Missing browser parameter contract');
    }
    return JSON.parse(element.textContent);
}

function filterSupportedColumns(columns, supportedColumns) {
    return columns.filter((col) => supportedColumns.includes(col));
}

function buildContractParams(contract, availableColumns) {
    const defaults = contract.defaults;
    const supportedColumns = contract.rules.supported_chemistries;
    const usableColumns = filterSupportedColumns(
        availableColumns,
        supportedColumns,
    );
    const defaultChemistry = defaults.column.chemistry;
    const chemistry = usableColumns.includes(defaultChemistry)
        ? defaultChemistry
        : usableColumns[0] || defaultChemistry;

    return {
        is_gradient: defaults.mobile_phase.is_gradient,
        start_b: defaults.mobile_phase.start_b,
        end_b: defaults.mobile_phase.end_b,
        ramp_time: defaults.mobile_phase.ramp_time,
        ph: defaults.mobile_phase.ph,
        buffer_concentration_mm: defaults.mobile_phase.buffer_concentration_mm,
        column_chemistry: chemistry,
        column_length_mm: defaults.column.length_mm,
        column_id_mm: defaults.column.id_mm,
        particle_size_um: defaults.column.particle_size_um,
        flow_rate_ml_min: defaults.operation.flow_rate_ml_min,
        temperature_c: defaults.operation.temperature_c,
        injection_volume_ul: defaults.operation.injection_volume_ul,
        dwell_time_min: defaults.operation.dwell_time_min,
    };
}

function hplcSimulator() {
    const parameterContract = loadBrowserContract();
    return {
        parameterContract,
        level: {},
        availableColumns: parameterContract.chemistries.slice(),
        snapToStandard: true,
        dimensionFields: {
            column_length_mm: {
                contractKey: 'length_mm',
                sliderId: 'column-length-mm-slider',
                numberId: 'column-length-mm-number',
            },
            column_id_mm: {
                contractKey: 'id_mm',
                sliderId: 'column-id-mm-slider',
                numberId: 'column-id-mm-number',
            },
            particle_size_um: {
                contractKey: 'particle_size_um',
                sliderId: 'column-particle-size-um-slider',
                numberId: 'column-particle-size-um-number',
            },
        },
        openSections: {
            column: true,
            mobilePhase: false,
            operation: false,
            advanced: false,
        },
        params: buildContractParams(
            parameterContract,
            parameterContract.chemistries,
        ),
        running: false,
        results: {
            chromatogram: { time: [], signal: [] },
            peaks: [],
            metrics: {
                total_run_time: 0,
                max_pressure_bar: 0,
                min_resolution: 0,
                critical_pair: null,
            },
            score: 0,
            success: false,
            overpressure: false,
            message: '',
        },
        hasResults: false,
        viewMode: 'auto',
        plotInstance: null,
        errorMessage: '',
        fieldErrors: {},

        async loadLevel(slug) {
            try {
                const response = await fetch(`/hplc/api/levels/${slug}/`);
                this.level = await response.json();
                const levelColumns =
                    this.level.constraints.available_columns || [];
                const supported =
                    this.parameterContract.rules.supported_chemistries;
                this.availableColumns = filterSupportedColumns(
                    levelColumns,
                    supported,
                );

                this.level.max_pressure_bar =
                    this.level.constraints.max_pressure_bar;

                if (
                    this.availableColumns.length > 0 &&
                    !this.availableColumns.includes(
                        this.params.column_chemistry,
                    )
                ) {
                    this.params.column_chemistry = this.availableColumns[0];
                }
            } catch (error) {
                console.error('Failed to load level:', error);
            }
        },

        resetParams() {
            this.params = buildContractParams(
                this.parameterContract,
                this.availableColumns,
            );
            this.snapToStandard = true;
            this.errorMessage = '';
            this.fieldErrors = {};
            const checkbox = document.getElementById('snap-column-sizes');
            if (checkbox) {
                checkbox.checked = true;
            }
            Object.keys(this.dimensionFields).forEach((field) => {
                this.refreshDimensionControl(field);
            });
        },

        toggleAccordion(section) {
            this.openSections[section] = !this.openSections[section];
        },

        updateSliderFill(source) {
            const el = source && source.target ? source.target : source;
            if (!el) return;
            const min = parseFloat(el.min) || 0;
            const max = parseFloat(el.max) || 100;
            const val = parseFloat(el.value);
            const range = max - min;
            const pct = range ? ((val - min) / range) * 100 : 0;
            el.style.setProperty('--fill', pct + '%');
        },

        snapDimension(field, rawValue) {
            const numeric = Number(rawValue);
            if (!Number.isFinite(numeric)) return rawValue;
            const mapping = this.dimensionFields[field];
            const sizes =
                this.parameterContract.standard_column_sizes[
                    mapping.contractKey
                ];
            if (!Array.isArray(sizes) || sizes.length === 0) return numeric;
            let nearest = sizes[0];
            for (const size of sizes) {
                if (
                    Math.abs(size - numeric) < Math.abs(nearest - numeric)
                ) {
                    nearest = size;
                }
            }
            return nearest;
        },

        getDimensionElements(field) {
            const mapping = this.dimensionFields[field];
            if (!mapping) return null;
            return {
                mapping,
                slider: document.getElementById(mapping.sliderId),
                number: document.getElementById(mapping.numberId),
            };
        },

        applyDimensionValue(field, value) {
            const controls = this.getDimensionElements(field);
            if (!controls) return;
            this.params[field] = value;
            if (
                controls.slider &&
                typeof value === 'number' &&
                Number.isFinite(value)
            ) {
                controls.slider.value = String(value);
                this.updateSliderFill(controls.slider);
            }
            if (controls.number && value !== undefined) {
                controls.number.value =
                    typeof value === 'number' ? String(value) : value;
            }
        },

        refreshDimensionControl(field) {
            this.applyDimensionValue(field, this.params[field]);
        },

        commitDimensionValue(field, value) {
            const committed = this.snapToStandard
                ? this.snapDimension(field, value)
                : value;
            this.applyDimensionValue(field, committed);
        },

        onDimensionSlider(field, event) {
            const raw = parseFloat(event.target.value);
            if (!Number.isFinite(raw)) return;
            this.commitDimensionValue(field, raw);
        },

        syncDimensionSlider(field, event) {
            const controls = this.getDimensionElements(field);
            if (!controls || !controls.slider) return;
            const raw =
                event && event.target ? event.target.value : this.params[field];
            if (raw === '') return;
            const numeric = Number(raw);
            if (!Number.isFinite(numeric)) return;
            const bounds = this.parameterContract.bounds.column[
                controls.mapping.contractKey
            ];
            const clamped = Math.min(bounds.max, Math.max(bounds.min, numeric));
            controls.slider.value = String(clamped);
            this.updateSliderFill(controls.slider);
        },

        onDimensionNumberCommit(field, event) {
            const rawValue = event.target.value;
            const numeric = Number(rawValue);
            if (rawValue === '' || !Number.isFinite(numeric)) {
                this.params[field] = rawValue;
                return;
            }
            this.commitDimensionValue(field, numeric);
        },

        onSnapToggle(event) {
            this.snapToStandard = Boolean(event.target.checked);
            if (!this.snapToStandard) return;
            Object.keys(this.dimensionFields).forEach((field) => {
                let value = this.params[field];
                if (
                    typeof value === 'number' &&
                    Number.isFinite(value)
                ) {
                    value = this.snapDimension(field, value);
                }
                this.applyDimensionValue(field, value);
            });
        },

        estimatePressure() {
            const p = this.params;
            const tempK = p.temperature_c + 273.15;
            const refVisc = 0.001 * Math.exp(1800 * (1 / tempK - 1 / 298.15));
            const refVisc30 = 0.001 * Math.exp(1800 * (1 / 303.15 - 1 / 298.15));
            return 120 * (p.column_length_mm / 150) * (p.flow_rate_ml_min / 1.0)
                * Math.pow(5.0 / p.particle_size_um, 2)
                * Math.pow(4.6 / p.column_id_mm, 2)
                * (refVisc / refVisc30);
        },

        validateParams() {
            const errors = {};
            const p = this.params;
            const contract = this.parameterContract;
            const bounds = contract.bounds;
            const rules = contract.rules;

            const validateBound = (key, group, boundKey, label) => {
                const { min, max } = bounds[group][boundKey];
                const value = p[key];
                if (
                    typeof value !== 'number' ||
                    !Number.isFinite(value)
                ) {
                    errors[key] = 'A valid number is required.';
                    return;
                }
                if (value < min || value > max) {
                    errors[key] = `${label} must be ${min}-${max}`;
                }
            };

            const boundFields = [
                ['start_b', 'mobile_phase', 'start_b', 'Start B%'],
                ['end_b', 'mobile_phase', 'end_b', 'End B%'],
                ['ramp_time', 'mobile_phase', 'ramp_time', 'Ramp time'],
                ['ph', 'mobile_phase', 'ph', 'pH'],
                [
                    'buffer_concentration_mm',
                    'mobile_phase',
                    'buffer_concentration_mm',
                    'Buffer concentration',
                ],
                ['column_length_mm', 'column', 'length_mm', 'Column length'],
                [
                    'column_id_mm',
                    'column',
                    'id_mm',
                    'Column inner diameter',
                ],
                [
                    'particle_size_um',
                    'column',
                    'particle_size_um',
                    'Particle size',
                ],
                [
                    'flow_rate_ml_min',
                    'operation',
                    'flow_rate_ml_min',
                    'Flow rate',
                ],
                ['temperature_c', 'operation', 'temperature_c', 'Temperature'],
                [
                    'injection_volume_ul',
                    'operation',
                    'injection_volume_ul',
                    'Injection volume',
                ],
                ['dwell_time_min', 'operation', 'dwell_time_min', 'Dwell time'],
            ];
            for (const [key, group, boundKey, label] of boundFields) {
                validateBound(key, group, boundKey, label);
            }

            const isFiniteNumber = (value) =>
                typeof value === 'number' && Number.isFinite(value);

            if (
                rules.end_b_min_start_b &&
                isFiniteNumber(p.start_b) &&
                isFiniteNumber(p.end_b) &&
                p.end_b < p.start_b
            ) {
                errors.end_b = 'End B% must be >= Start B%';
            }

            if (!rules.supported_chemistries.includes(p.column_chemistry)) {
                errors.column_chemistry =
                    'Unsupported column chemistry ' + p.column_chemistry;
            } else if (
                !this.availableColumns.includes(p.column_chemistry)
            ) {
                errors.column_chemistry =
                    'Column chemistry ' +
                    p.column_chemistry +
                    ' is not available for this level';
            }

            if (
                isFiniteNumber(p.ph) &&
                rules.silica_chemistries.includes(p.column_chemistry) &&
                p.ph > rules.silica_ph_max
            ) {
                errors.ph =
                    'pH ' +
                    p.ph +
                    ' may damage ' +
                    p.column_chemistry +
                    ' silica columns';
            }

            if (
                isFiniteNumber(p.particle_size_um) &&
                p.particle_size_um < rules.particle_size_warning_below_um
            ) {
                const estPressure = this.estimatePressure();
                const limit = this.level.max_pressure_bar || 400;
                if (
                    Number.isFinite(estPressure) &&
                    estPressure > limit
                ) {
                    errors.pressure_warning =
                        'Estimated pressure ' +
                        estPressure.toFixed(0) +
                        ' bar exceeds ' +
                        limit +
                        ' bar limit';
                }
            }

            return errors;
        },

        async runSimulation() {
            this.fieldErrors = {};
            const errors = this.validateParams();
            if (Object.keys(errors).length > 0) {
                this.fieldErrors = errors;
                this.errorMessage = Object.values(errors).join('; ');
                return;
            }

            this.running = true;
            this.hasResults = false;
            this.errorMessage = '';

            const payload = {
                level_id: this.level.id,
                mobile_phase: {
                    start_b: parseFloat(this.params.start_b),
                    end_b: parseFloat(this.params.end_b),
                    ramp_time: parseFloat(this.params.ramp_time),
                    ph: parseFloat(this.params.ph),
                    buffer_concentration_mm: parseFloat(
                        this.params.buffer_concentration_mm,
                    ),
                    is_gradient: this.params.is_gradient,
                },
                column: {
                    chemistry: this.params.column_chemistry,
                    length_mm: parseFloat(this.params.column_length_mm),
                    id_mm: parseFloat(this.params.column_id_mm),
                    particle_size_um: parseFloat(
                        this.params.particle_size_um,
                    ),
                },
                operation: {
                    flow_rate_ml_min: parseFloat(
                        this.params.flow_rate_ml_min,
                    ),
                    temperature_c: parseFloat(this.params.temperature_c),
                    injection_volume_ul: parseFloat(
                        this.params.injection_volume_ul,
                    ),
                    dwell_time_min: parseFloat(this.params.dwell_time_min),
                },
            };

            try {
                const response = await fetch('/hplc/api/simulate/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this.getCookie('csrftoken'),
                    },
                    body: JSON.stringify(payload),
                });

                const data = await response.json();

                if (response.ok) {
                    this.results = data;
                    this.hasResults = true;
                    this.animateChromatogram(
                        data.chromatogram,
                        data.peaks,
                    );
                } else {
                    this.errorMessage = this.formatErrors(data.errors);
                    console.error('Simulation error:', data);
                }
            } catch (error) {
                this.errorMessage = 'Network error. Please try again.';
                console.error('Failed to run simulation:', error);
            } finally {
                this.running = false;
            }
        },

        formatErrors(errors) {
            if (!errors) return 'An unknown error occurred.';

            if (typeof errors === 'string') return errors;

            const messages = [];
            for (const [field, fieldErrors] of Object.entries(errors)) {
                if (Array.isArray(fieldErrors)) {
                    messages.push(`${field}: ${fieldErrors.join(', ')}`);
                } else if (typeof fieldErrors === 'object') {
                    for (const [subField, subErrors] of Object.entries(
                        fieldErrors,
                    )) {
                        if (Array.isArray(subErrors)) {
                            messages.push(
                                `${field}.${subField}: ${subErrors.join(', ')}`,
                            );
                        }
                    }
                }
            }

            return messages.length > 0
                ? messages.join('; ')
                : 'Validation error occurred.';
        },

        animateChromatogram(chromatogram, peaks) {
            if (!chromatogram || !chromatogram.time || !chromatogram.signal) {
                this.errorMessage = 'No chromatogram data received.';
                return;
            }

            const timeData = chromatogram.time;
            const signalData = chromatogram.signal.map(v => isFinite(v) ? v : 0);
            const totalPoints = timeData.length;

            if (totalPoints === 0) {
                this.errorMessage = 'Empty chromatogram data.';
                return;
            }

            const traceColor = '#14b8a6';
            const gridColor = '#30363d';
            const textColor = '#8b949e';
            const bgColor = '#0d1117';

            const trace = {
                x: [],
                y: [],
                type: 'scatter',
                mode: 'lines',
                line: { color: traceColor, width: 1.5 },
                name: 'Signal',
            };

            const peakAnnotations = peaks.map((peak) => ({
                x: peak.retention_time,
                y: peak.height,
                text: peak.analyte,
                showarrow: true,
                arrowhead: 2,
                arrowsize: 1,
                arrowwidth: 1,
                arrowcolor: textColor,
                font: { size: 10, color: textColor },
                ay: -20,
            }));

            const layout = {
                margin: { t: 30, r: 20, b: 40, l: 60 },
                xaxis: {
                    title: 'Time (min)',
                    gridcolor: gridColor,
                    zerolinecolor: gridColor,
                    color: textColor,
                },
                yaxis: {
                    title: 'Signal (mAU)',
                    gridcolor: gridColor,
                    zerolinecolor: gridColor,
                    color: textColor,
                    fixedrange: this.viewMode === 'manual',
                },
                plot_bgcolor: bgColor,
                paper_bgcolor: bgColor,
                font: { color: textColor },
                annotations: peakAnnotations,
                showlegend: false,
            };

            const config = {
                responsive: true,
                displayModeBar: true,
                modeBarButtonsToRemove: ['lasso2d', 'select2d'],
                displaylogo: false,
            };

            Plotly.newPlot('chromatogram', [trace], layout, config);

            const pointsPerFrame = Math.max(1, Math.floor(totalPoints / 100));
            let currentIndex = 0;

            const animate = () => {
                if (currentIndex >= totalPoints) {
                    return;
                }

                const endIndex = Math.min(
                    currentIndex + pointsPerFrame,
                    totalPoints,
                );
                trace.x = timeData.slice(0, endIndex);
                trace.y = signalData.slice(0, endIndex);

                Plotly.restyle('chromatogram', {
                    x: [trace.x],
                    y: [trace.y],
                });

                currentIndex = endIndex;
                requestAnimationFrame(animate);
            };

            animate();
        },

        setViewMode(mode) {
            this.viewMode = mode;
            if (this.plotInstance && mode === 'manual') {
                Plotly.relayout('chromatogram', {
                    'yaxis.fixedrange': true,
                });
            } else if (this.plotInstance) {
                Plotly.relayout('chromatogram', {
                    'yaxis.fixedrange': false,
                });
            }
        },

        pressurePercent() {
            if (!this.results.metrics.max_pressure_bar) return 0;
            const limit = this.level.max_pressure_bar || 400;
            return Math.min(
                100,
                (this.results.metrics.max_pressure_bar / limit) * 100,
            );
        },

        pressureBarClass() {
            const percent = this.pressurePercent();
            if (percent > 90) return 'bg-danger';
            if (percent > 75) return 'bg-warning';
            return 'bg-success';
        },

        async submitScore() {
            const payload = {
                level_id: this.level.id,
                score: this.results.score,
                total_run_time: this.results.metrics.total_run_time,
                min_resolution: this.results.metrics.min_resolution,
                max_pressure_bar: this.results.metrics.max_pressure_bar,
                is_successful: this.results.success,
                overpressure: this.results.overpressure,
                mobile_phase: {
                    start_b: this.params.start_b,
                    end_b: this.params.end_b,
                    ramp_time: this.params.ramp_time,
                    ph: this.params.ph,
                    is_gradient: this.params.is_gradient,
                },
                column_config: {
                    chemistry: this.params.column_chemistry,
                    length_mm: this.params.column_length_mm,
                    id_mm: this.params.column_id_mm,
                    particle_size_um: this.params.particle_size_um,
                },
                operation_config: {
                    flow_rate_ml_min: this.params.flow_rate_ml_min,
                    temperature_c: this.params.temperature_c,
                    injection_volume_ul: this.params.injection_volume_ul,
                },
            };

            try {
                await fetch('/hplc/api/scores/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this.getCookie('csrftoken'),
                    },
                    body: JSON.stringify(payload),
                });
            } catch (error) {
                console.error('Failed to submit score:', error);
            }
        },

        difficultyBadge(difficulty) {
            const classes = {
                beginner: 'badge-beginner',
                intermediate: 'badge-intermediate',
                advanced: 'badge-advanced',
                expert: 'badge-advanced',
            };
            return classes[difficulty] || 'badge-beginner';
        },

        getCookie(name) {
            let cookieValue = null;
            if (document.cookie && document.cookie !== '') {
                const cookies = document.cookie.split(';');
                for (let i = 0; i < cookies.length; i++) {
                    const cookie = cookies[i].trim();
                    if (
                        cookie.substring(0, name.length + 1) === name + '='
                    ) {
                        cookieValue = decodeURIComponent(
                            cookie.substring(name.length + 1),
                        );
                        break;
                    }
                }
            }
            return cookieValue;
        },
    };
}
