const PARTICLE_SIZE_WARNING_THRESHOLD_UM = 2.0;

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

function loadDimensionFields() {
    const fields = {};
    document.querySelectorAll('[data-dimension-field]').forEach((element) => {
        const field = element.dataset.dimensionField;
        const contractKey = element.dataset.contractKey;
        if (!field || !contractKey) return;
        const mapping = fields[field] || {
            contractKey,
            sliderId: null,
            numberId: null,
        };
        mapping.contractKey = contractKey;
        if (element.type === 'range') {
            mapping.sliderId = element.id;
        } else if (element.type === 'number') {
            mapping.numberId = element.id;
        }
        fields[field] = mapping;
    });
    return fields;
}

function collectValidationLabels(root, labels) {
    root.querySelectorAll('label[data-validation-field]').forEach((label) => {
        const field = label.dataset.validationField;
        const text = label.textContent.trim();
        if (field && text) {
            labels[field] = text;
        }
    });
    root.querySelectorAll('template').forEach((template) => {
        collectValidationLabels(template.content, labels);
    });
}

function loadValidationLabels() {
    const labels = {};
    collectValidationLabels(document, labels);
    return labels;
}

function boundValidationSpecs(contract, dimensionFields, validationLabels = {}) {
    const columnFieldsByContractKey = {};
    for (const [field, mapping] of Object.entries(dimensionFields)) {
        columnFieldsByContractKey[mapping.contractKey] = field;
    }
    const specs = [];
    for (const [group, groupBounds] of Object.entries(contract.bounds)) {
        for (const boundKey of Object.keys(groupBounds)) {
            const field = group === 'column'
                ? columnFieldsByContractKey[boundKey]
                : contract.field_names[group][boundKey];
            if (!field) continue;
            specs.push({
                field,
                group,
                boundKey,
                label: validationLabels[field] || field,
            });
        }
    }
    return specs;
}

function buildContractParams(contract, availableColumns) {
    const { defaults, field_names: fieldNames } = contract;
    const usableColumns = filterSupportedColumns(
        availableColumns,
        contract.chemistries,
    );
    const defaultChemistry = defaults.column.chemistry;
    const chemistry = usableColumns.includes(defaultChemistry)
        ? defaultChemistry
        : usableColumns[0] || defaultChemistry;

    const params = {};
    for (const [group, groupDefaults] of Object.entries(defaults)) {
        for (const [contractKey, value] of Object.entries(groupDefaults)) {
            params[fieldNames[group][contractKey]] = value;
        }
    }
    params[fieldNames.column.chemistry] = chemistry;
    return params;
}

function parseFiniteNumber(rawValue) {
    if (rawValue === '') return null;
    const numeric = Number(rawValue);
    return isFiniteNumber(numeric) ? numeric : null;
}

function formatContractMessage(template, values) {
    return template.replace(/\{(\w+)\}/g, (match, key) => (
        Object.prototype.hasOwnProperty.call(values, key)
            ? String(values[key])
            : match
    ));
}

function isFiniteNumber(value) {
    return typeof value === 'number' && Number.isFinite(value);
}

function ruleError(rule, messages, fieldKey, messageKeyField, values = {}) {
    return {
        [rule[fieldKey]]: formatContractMessage(
            messages[rule[messageKeyField]],
            values,
        ),
    };
}

// Browser rule evaluation mirrors the server rules in
// apps/hplc_simulator/parameter_contract.py; keep both sides in lockstep.
// Field names and message keys are resolved from the exported rule metadata
// so browser errors stay aligned with the server contract.
function orderingRuleError(rule, params, messages) {
    const start = params[rule.start_field];
    const end = params[rule.end_field];
    if (
        !isFiniteNumber(start)
        || !isFiniteNumber(end)
        || end >= start
    ) {
        return {};
    }
    return ruleError(rule, messages, 'end_field', 'message_key');
}

function chemistryRuleError(rule, params, messages, supported, available) {
    const chemistry = params[rule.field];
    const isSupported = Array.isArray(supported) && supported.includes(chemistry);
    if (!isSupported) {
        return ruleError(
            rule,
            messages,
            'field',
            'unsupported_message_key',
            { chemistry },
        );
    }
    const isAvailable = Array.isArray(available) && available.includes(chemistry);
    if (!isAvailable) {
        return ruleError(
            rule,
            messages,
            'field',
            'unavailable_message_key',
            { chemistry },
        );
    }
    return {};
}

function isSilicaPhAboveLimit(rule, params) {
    const chemistry = params[rule.chemistry_field];
    const ph = params[rule.ph_field];
    return (
        Array.isArray(rule.chemistries)
        && rule.chemistries.includes(chemistry)
        && isFiniteNumber(ph)
        && ph > rule.ph_max
    );
}

function silicaPhRuleError(rule, params, messages) {
    if (!isSilicaPhAboveLimit(rule, params)) {
        return {};
    }
    return ruleError(rule, messages, 'ph_field', 'message_key', {
        ph: params[rule.ph_field],
        chemistry: params[rule.chemistry_field],
    });
}

function hplcSimulator() {
    const parameterContract = loadBrowserContract();
    const dimensionFields = loadDimensionFields();
    const validationLabels = loadValidationLabels();
    return {
        parameterContract,
        level: {},
        availableColumns: parameterContract.chemistries.slice(),
        snapToStandard: true,
        dimensionFields,
        boundValidationSpecs: boundValidationSpecs(
            parameterContract,
            dimensionFields,
            validationLabels,
        ),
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
                const supported = this.parameterContract.chemistries;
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
            this.snapAllDimensions();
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
                slider: document.getElementById(mapping.sliderId),
                number: document.getElementById(mapping.numberId),
            };
        },

        setDimensionSlider(field, controls, value, clamp = false) {
            if (
                !controls.slider ||
                typeof value !== 'number' ||
                !Number.isFinite(value)
            ) {
                return;
            }
            const nextValue = clamp
                ? this.clampToColumnBounds(field, value)
                : value;
            controls.slider.value = String(nextValue);
            this.updateSliderFill(controls.slider);
        },

        applyDimensionValue(field, value) {
            const controls = this.getDimensionElements(field);
            if (!controls) return;
            this.params[field] = value;
            this.setDimensionSlider(field, controls, value);
            if (controls.number && value !== undefined) {
                controls.number.value =
                    typeof value === 'number' ? String(value) : value;
            }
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

        clampToColumnBounds(field, value) {
            const mapping = this.dimensionFields[field];
            const bounds = this.parameterContract.bounds.column[
                mapping.contractKey
            ];
            return Math.min(bounds.max, Math.max(bounds.min, value));
        },

        syncDimensionSlider(field, event) {
            const controls = this.getDimensionElements(field);
            if (!controls || !controls.slider) return;
            const raw =
                event && event.target ? event.target.value : this.params[field];
            const numeric = parseFiniteNumber(raw);
            if (numeric === null) return;
            this.setDimensionSlider(field, controls, numeric, true);
        },

        onDimensionNumberCommit(field, event) {
            const rawValue = event.target.value;
            const numeric = parseFiniteNumber(rawValue);
            if (numeric === null) {
                this.params[field] = rawValue;
                return;
            }
            this.commitDimensionValue(field, numeric);
        },

        snapAllDimensions() {
            Object.keys(this.dimensionFields).forEach((field) => {
                let value = this.params[field];
                if (typeof value === 'number' && Number.isFinite(value)) {
                    value = this.snapDimension(field, value);
                }
                this.applyDimensionValue(field, value);
            });
        },

        onSnapToggle(event) {
            this.snapToStandard = Boolean(event.target.checked);
            if (!this.snapToStandard) return;
            this.snapAllDimensions();
        },

        async estimatePressure() {
            const p = this.params;
            const response = await fetch('/hplc/api/pressure-estimate/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this.getCookie('csrftoken'),
                },
                body: JSON.stringify({
                    column: {
                        length_mm: parseFloat(p.column_length_mm),
                        id_mm: parseFloat(p.column_id_mm),
                        particle_size_um: parseFloat(
                            p.particle_size_um,
                        ),
                    },
                    operation: {
                        flow_rate_ml_min: parseFloat(
                            p.flow_rate_ml_min,
                        ),
                        temperature_c: parseFloat(p.temperature_c),
                    },
                }),
            });
            if (!response.ok) {
                throw new Error('Pressure estimate unavailable');
            }
            const data = await response.json();
            return data.pressure_bar;
        },

        async validateParams() {
            const errors = {};
            const p = this.params;
            const contract = this.parameterContract;
            const bounds = contract.bounds;
            const rules = contract.rules;
            const messages = rules.messages;

            const validateBound = (key, group, boundKey, label) => {
                const { min, max } = bounds[group][boundKey];
                const value = p[key];
                if (!isFiniteNumber(value)) {
                    errors[key] = messages.invalid_number;
                    return;
                }
                if (value < min || value > max) {
                    errors[key] = formatContractMessage(
                        messages.bound_range,
                        { label, min, max },
                    );
                }
            };

            for (const { field, group, boundKey, label } of (
                this.boundValidationSpecs
            )) {
                validateBound(field, group, boundKey, label);
            }

            Object.assign(
                errors,
                orderingRuleError(rules.ordering, p, messages),
                chemistryRuleError(
                    rules.chemistry,
                    p,
                    messages,
                    contract.chemistries,
                    this.availableColumns,
                ),
                silicaPhRuleError(rules.silica_ph, p, messages),
            );

            if (p.particle_size_um < PARTICLE_SIZE_WARNING_THRESHOLD_UM) {
                let estPressure = null;
                try {
                    estPressure = await this.estimatePressure();
                } catch (error) {
                    console.error('Pressure estimate unavailable:', error);
                }
                const limit = this.level.max_pressure_bar || 400;
                if (estPressure !== null && estPressure > limit) {
                    errors.pressure_warning = 'Estimated pressure '
                        + estPressure.toFixed(0) + ' bar exceeds '
                        + limit + ' bar limit';
                }
            }

            return errors;
        },

        async runSimulation() {
            this.fieldErrors = {};
            const errors = await this.validateParams();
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

        silicaPhWarningVisible() {
            return isSilicaPhAboveLimit(
                this.parameterContract.rules.silica_ph,
                this.params,
            );
        },

        silicaPhWarningText() {
            const { rules } = this.parameterContract;
            const rule = rules.silica_ph;
            return formatContractMessage(
                rules.messages.silica_ph_warning,
                { threshold: rule.ph_max },
            );
        },

        particleSizeWarningVisible() {
            return this.params.particle_size_um
                < PARTICLE_SIZE_WARNING_THRESHOLD_UM;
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
