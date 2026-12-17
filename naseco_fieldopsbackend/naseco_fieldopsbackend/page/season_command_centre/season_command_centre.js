frappe.pages['season-command-centre'].on_page_load = function(wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __('Season Command Centre'),
		single_column: true
	});
	const state = {
		page,
		wrapper,
		plan: frappe.route_options?.plan || null,
		season: null,
		activeTab: 'progress',
		request: 0
	};
	frappe.route_options = null;
        if (frappe.user_roles.some(role => ['System Manager','Outgrower Manager','Outgrower Supervisor'].includes(role))) {
            page.add_inner_button(__('Work Analysis'), () => {
                frappe.route_options = {season: state.season || state.activeSeason};
                frappe.set_route('work-analysis');
            });
        }
	page.add_field({
		fieldname: 'season',
		label: __('Season'),
		fieldtype: 'Link',
		options: 'Season',
		change() {
			state.plan = null;
			state.season = this.get_value() || null;
			load_command_centre(state);
		}
	});
	page.set_primary_action(__('Refresh'), () => load_command_centre(state), 'refresh');
	$(wrapper).find('.layout-main-section').html('<div class="season-command-centre"></div>');
	load_command_centre(state);
};

function load_command_centre(state) {
	const request = ++state.request;
	const root = $(state.wrapper).find('.season-command-centre');
	root.attr('aria-busy', 'true');
	frappe.call({
		method: 'naseco_fieldopsbackend.naseco_fieldopsbackend.page.season_command_centre.season_command_centre.get_command_centre',
		args: { plan: state.plan, season: state.season },
		callback(r) {
			if (request !== state.request) return;
			root.attr('aria-busy', 'false');
			const data = r.message || {};
			state.plan = data.plan?.name || null;
            state.activeSeason = data.plan?.season;
			render_command_centre(state, data);
		},
		error() {
			if (request !== state.request) return;
			root.attr('aria-busy', 'false');
			root.html(`<div class="cc-empty">${__('Unable to load season data. Use Refresh to try again.')}</div>`);
		}
	});
}

function render_command_centre(state, data) {
	const root = $(state.wrapper).find('.season-command-centre');
	if (!data.plan) {
		root.html(`<div class="cc-empty">${escape_html(data.message || __('No production plan found.'))}</div>`);
		return;
	}
	const p = data.plan;
	state.page.set_title_sub(`${p.season} · ${p.company}`);
	state.page.clear_inner_toolbar();
	state.page.add_inner_button(__('Open Production Plan'), () => {
		frappe.set_route('Form', 'Season Production Plan', p.name);
	});
	const work = data.reported_work || {};
	root.html(`
		<header class="cc-hero">
			<div class="cc-hero-copy">
				<div class="cc-eyebrow">${__('SEASON OVERVIEW')} · ${escape_html(p.season)}</div>
				<h2>${escape_html(p.plan_title || p.name)}</h2>
				<div class="cc-meta">${escape_html(p.company)} · ${escape_html(p.calendar_status || '')}</div>
			</div>
			<div class="cc-hero-actions">
				<span class="cc-status cc-status-${status_color(p.status)}">${escape_html(p.status)}</span>
				${data.insights_url ? `<a class="btn btn-primary btn-sm cc-insights" href="${escape_html(data.insights_url)}" target="_blank" rel="noopener">${data.insights_url.endsWith('/dashboards') ? __('Explore Insights') : __('Open Season Insights')} ↗</a>` : ''}
			</div>
		</header>
		<nav class="cc-jump" role="tablist" aria-label="${__('Season sections')}">
			${tab_button('progress', __('Progress'), state.activeTab)}
			${tab_button('fieldwork', __('Fieldwork'), state.activeTab)}
			${tab_button('quality', __('Quality'), state.activeTab)}
			${tab_button('finance', __('Inputs & Finance'), state.activeTab)}
			${tab_button('actions', __('Reports'), state.activeTab)}
		</nav>
		<section id="cc-progress" class="cc-section cc-tab-panel" role="tabpanel" aria-labelledby="cc-tab-progress" ${state.activeTab === 'progress' ? '' : 'hidden'}>
			${section_heading(__('Production progress'), __('Targets and current execution for this season.'))}
			<div class="cc-metrics">
				${metric(__('Readiness'), p.readiness_score, '%')}
				${metric(__('Contracted hectares'), p.contracted_hectares, '', p.target_hectares)}
				${metric(__('Planted hectares'), p.planted_hectares, '', p.target_hectares)}
				${metric(__('Forecast production'), p.forecast_production_qty, ' kg', p.planned_production_qty)}
			</div>
			<div class="cc-grid">
				${panel(__('Crop stage distribution'), stage_bars(data.stages || []), 'cc-panel-wide')}
				${panel(__('Production targets'), table(
					[__('Region'), __('Crop'), __('Variety'), __('Growers'), __('Hectares'), __('Production kg')],
					(data.targets || []).map(row => [row.region, row.crop, row.variety, format_number(row.target_outgrowers), number(row.target_hectares), number(row.planned_production_qty)])
				), 'cc-panel-wide')}
				${panel(__('Season milestones'), table(
					[__('Milestone'), __('Planned end'), __('Status')],
					(data.milestones || []).map(row => [row.milestone, row.planned_end_date ? frappe.datetime.str_to_user(row.planned_end_date) : '-', row.status])
				))}
			</div>
		</section>
		<section id="cc-fieldwork" class="cc-section cc-tab-panel" role="tabpanel" aria-labelledby="cc-tab-fieldwork" ${state.activeTab === 'fieldwork' ? '' : 'hidden'}>
			${section_heading(__('Fieldwork'), __('Supervisor decisions on farmer reports; only accepted work should count as actual consumption.'))}
			<div class="cc-metrics cc-metrics-compact">
				${count_metric(__('Awaiting review'), work.Reported || 0, 'orange')}
				${count_metric(__('Accepted'), work.Accepted || 0, 'green')}
				${count_metric(__('Returned'), work.Returned || 0, 'orange')}
				${count_metric(__('Rejected'), work.Rejected || 0, 'red')}
			</div>
			<div class="cc-inline-actions"><button class="btn btn-default btn-sm cc-open-list" data-doctype="Reported Work">${__('Review Reported Work')} →</button><button class="btn btn-default btn-sm cc-open-list" data-doctype="Crop Cycle">${__('Open Crop Cycles')} →</button></div>
		</section>
		<section id="cc-quality" class="cc-section cc-tab-panel" role="tabpanel" aria-labelledby="cc-tab-quality" ${state.activeTab === 'quality' ? '' : 'hidden'}>
			${section_heading(__('Quality and readiness'), __('Coverage, review state and outstanding controls.'))}
			<div class="cc-metrics cc-metrics-single">${metric(__('QA coverage'), p.qa_coverage_percent, '%')}</div>
			<div class="cc-grid">
				${panel(__('Inspection status'), table(
					[__('Status'), __('Inspections'), __('Farmer %'), __('Supervisor %'), __('Spacing %'), __('GPS m')],
					(data.quality || []).map(row => [row.status, format_number(row.inspection_count), number(row.farmer_compliance), number(row.supervisor_compliance), number(row.spacing_compliance), number(row.gps_accuracy)])
				))}
				${panel(__('Readiness controls'), table(
					[__('Area'), __('Owner'), __('Status')],
					(data.readiness || []).map(row => [row.readiness_area, row.responsible_user || '-', row.status])
				))}
			</div>
		</section>
		<section id="cc-finance" class="cc-section cc-tab-panel" role="tabpanel" aria-labelledby="cc-tab-finance" ${state.activeTab === 'finance' ? '' : 'hidden'}>
			${section_heading(__('Inputs and settlement'), __('Exposure and assessed farmer payments.'))}
			<div class="cc-metrics cc-metrics-three">
				${currency_metric(__('Current exposure'), p.current_exposure_value)}
				${currency_metric(__('Assessed harvest'), p.assessed_harvest_value)}
				${currency_metric(__('Settled payable'), p.settled_net_payable)}
			</div>
			${panel(__('Input quantities by item'), table(
				[__('Item'), __('UOM'), __('Planned'), __('Issued'), __('Reported'), __('Verified')],
				(data.input_summary || []).map(row => [row.item, row.uom, number(row.planned_qty), number(row.issued_qty), number(row.reported_qty), number(row.verified_qty)])
			), 'cc-finance-inputs')}
			<p class="cc-note">${__('Reported quantities may still await supervisor review. Verified quantities are shown separately. Values with different units are never combined.')}</p>
			${panel(__('Exposure by region'), table(
				[__('Region'), __('Cycles'), __('Stock inputs'), __('Cash advances'), __('Exposure')],
				(data.exposure || []).map(row => [row.region, format_number(row.crop_cycles), money(row.stock_inputs), money(row.cash_advances), money(row.total_exposure)])
			))}
		</section>
		<section id="cc-actions" class="cc-section cc-tab-panel" role="tabpanel" aria-labelledby="cc-tab-actions" ${state.activeTab === 'actions' ? '' : 'hidden'}>
			${section_heading(__('Management reports'), __('Open a detailed report with the current season and company.'))}
			${panel(__('Reports'), `<div class="cc-report-list">${(data.reports || []).map(report => `<button class="btn btn-default btn-sm cc-report" data-report="${escape_html(report)}">${escape_html(report)} →</button>`).join('')}</div>`)}
		</section>
	`);
	root.find('.cc-report').on('click', function() {
		frappe.set_route('query-report', $(this).data('report'), { season: p.season, company: p.company });
	});
	root.find('.cc-open-list').on('click', function() {
		frappe.set_route('List', $(this).data('doctype'));
	});
	root.find('[role="tab"]').on('click', function() {
		activate_tab(state, $(this).data('tab'));
	});
	root.find('[role="tab"]').on('keydown', function(event) {
		if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
		event.preventDefault();
		const tabs = root.find('[role="tab"]');
		const current = tabs.index(this);
		const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
			: (current + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
		activate_tab(state, $(tabs[next]).data('tab'));
		tabs[next].focus();
	});
}

function tab_button(key, label, active) {
	const selected = key === active;
	return `<button type="button" class="cc-tab ${selected ? 'is-active' : ''}" id="cc-tab-${key}" role="tab" data-tab="${key}" aria-controls="cc-${key}" aria-selected="${selected}" tabindex="${selected ? 0 : -1}">${escape_html(label)}</button>`;
}

function activate_tab(state, key) {
	state.activeTab = key;
	const root = $(state.wrapper).find('.season-command-centre');
	root.find('[role="tab"]').each(function() {
		const selected = $(this).data('tab') === key;
		$(this).toggleClass('is-active', selected).attr('aria-selected', String(selected)).attr('tabindex', selected ? 0 : -1);
	});
	root.find('.cc-tab-panel').each(function() {
		this.hidden = this.id !== `cc-${key}`;
	});
}

function section_heading(title, subtitle) {
	return `<div class="cc-section-heading"><h3>${escape_html(title)}</h3><p>${escape_html(subtitle)}</p></div>`;
}

function metric(label, value, suffix = '', target = null) {
	const target_text = target == null ? '' : `<div class="cc-target">${__('Target')} ${number(target)}</div>`;
	const progress = target > 0 ? `<div class="cc-progress" role="progressbar" aria-label="${escape_html(label)}" aria-valuenow="${Math.min(100, Math.round(100 * (value || 0) / target))}" aria-valuemin="0" aria-valuemax="100"><span style="width:${Math.min(100, Math.max(0, 100 * (value || 0) / target))}%"></span></div>` : '';
	return `<div class="cc-metric"><div class="cc-label">${escape_html(label)}</div><div class="cc-value">${number(value)}${escape_html(suffix)}</div>${target_text}${progress}</div>`;
}

function count_metric(label, value, tone) {
	return `<div class="cc-metric cc-count-${tone}"><div class="cc-label">${escape_html(label)}</div><div class="cc-value">${format_number(value)}</div></div>`;
}

function currency_metric(label, value) {
	return `<div class="cc-metric"><div class="cc-label">${escape_html(label)}</div><div class="cc-value cc-currency">${escape_html(money(value))}</div></div>`;
}

function stage_bars(rows) {
	if (!rows.length) return `<div class="cc-no-records">${__('No crop cycles yet')}</div>`;
	const max = Math.max(...rows.map(row => Number(row.crop_cycles) || 0), 1);
	return `<div class="cc-bars">${rows.map(row => `<div class="cc-bar-row"><div class="cc-bar-label">${escape_html(row.stage)}</div><div class="cc-bar-track"><span style="width:${100 * (Number(row.crop_cycles) || 0) / max}%"></span></div><strong>${format_number(row.crop_cycles)}</strong><small>${number(row.hectares)} ha</small></div>`).join('')}</div>`;
}

function panel(title, content, extra = '') {
	return `<section class="cc-panel ${extra}"><h4>${escape_html(title)}</h4>${content}</section>`;
}

function table(headers, rows) {
	return `<div class="table-responsive"><table class="table table-hover"><thead><tr>${headers.map(h => `<th>${escape_html(h)}</th>`).join('')}</tr></thead><tbody>${rows.length ? rows.map(row => `<tr>${row.map(value => `<td>${escape_html(value ?? '-')}</td>`).join('')}</tr>`).join('') : `<tr><td colspan="${headers.length}" class="cc-no-records">${__('No records')}</td></tr>`}</tbody></table></div>`;
}

function number(value) { return format_number(value || 0, null, 1); }
function money(value) { return format_currency(value || 0); }
function status_color(status) {
	if (['Active', 'Approved', 'Closed'].includes(status)) return 'green';
	if (['Awaiting Approval', 'Under Review', 'Closing'].includes(status)) return 'orange';
	if (status === 'Cancelled') return 'red';
	return 'gray';
}
function escape_html(value) { return frappe.utils.escape_html(String(value ?? '')); }
