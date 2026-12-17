frappe.pages["work-analysis"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Work & Resource Analysis"),
		single_column: true,
	});
	const api = "naseco_fieldopsbackend.naseco_fieldopsbackend.page.work_analysis.work_analysis.";
	const root = $('<div class="wa"></div>').appendTo($(wrapper).find(".layout-main-section"));
	const summary = $("<div class='wa-filter-summary'>").insertBefore(root);
	const ready = frappe
		.require([
			"/assets/naseco_fieldopsbackend/js/work_analysis_view.js",
			"/assets/naseco_fieldopsbackend/js/work_analysis_view.css",
		])
		.then(() => {
			view = naseco_fieldopsbackend.workAnalysisView(root, (f) => (displayed = f));
		});
	const controls = {};
	let view,
		request = 0,
		initializing = false,
		displayed = null;
	const read = (key) => controls[key]?.get_value() || "";
	const colors = {
		Accepted: "#16804a",
		Reported: "#2489df",
		Returned: "#df8700",
		Rejected: "#ce3838",
	};
	const esc = (x) => frappe.utils.escape_html(String(x ?? "—"));
	const fmt = (x) =>
		typeof x === "number"
			? x.toLocaleString(undefined, { maximumFractionDigits: 3 })
			: x ?? "—";
	const fields = [
		["season", "Season", "Season"],
		["outgrower", "Outgrower", "Outgrower"],
		["plot", "Plot", "Farm Plot"],
		["crop_cycle", "Crop cycle", "Crop Cycle"],
		["stage", "Stage", "Crop Cycle Stage"],
		["stage_activity", "Scheduled activity", "Stage Activity"],
		["activity", "Activity contains"],
		["review_status", "Review status", Object.keys(colors)],
		["start", "From work date", "Date"],
		["end", "To work date", "Date"],
		["crop", "Crop", "Crop"],
		["variety", "Variety", "Crop Variety"],
		["region", "Region", "Region"],
		["assigned_supervisor", "Supervisor", "User"],
		["item", "Item", "Item"],
		["cost_bearer", "Cost borne by", ["Farmer", "NASECO", "Recoverable from Farmer"]],
	];
	const linked = {
		plot: ["outgrower"],
		crop_cycle: ["season", "plot", "crop", "variety"],
		stage: ["crop_cycle"],
		stage_activity: ["crop_cycle", "stage"],
		outgrower: ["region", "assigned_supervisor"],
	};
	for (const [key, label, type] of fields) {
		controls[key] = page.add_field({
			fieldname: key,
			label: __(label),
			fieldtype: Array.isArray(type)
				? "Select"
				: type === "Date"
				? "Date"
				: type
				? "Link"
				: "Data",
			options: Array.isArray(type) ? ["", ...type].join("\n") : type,
			get_query: () => ({
				filters: Object.fromEntries(
					(linked[key] || []).filter(read).map((k) => [k, read(k)])
				),
			}),
			change() {
				if (!initializing)
					for (const [child, parents] of Object.entries(linked))
						if (parents.includes(key) && read(child)) controls[child].set_value("");
			},
		});
	}
	const filters = () =>
		Object.fromEntries(fields.filter(([k]) => read(k)).map(([k]) => [k, read(k)]));
	page.set_primary_action(__("Run report"), run, "refresh");
	page.add_inner_button(__("Reset"), () => open({}));
	page.add_inner_button(__("Print / PDF"), () => {
		if (!displayed) return frappe.msgprint(__("Run the report first."));
		return view.print(summary.text());
	});
	page.add_inner_button(__("Excel"), () => {
		if (!displayed) return frappe.msgprint(__("Run the report first."));
		open_url_post("/api/method/" + api + "export_excel", {
			filters: JSON.stringify(displayed),
		});
	});
	async function open(opts) {
		initializing = true;
		try {
			if (!opts.season && !opts.crop_cycle)
				opts.season = (await frappe.xcall(api + "ongoing"))[0];
			await Promise.all(fields.map(([k]) => controls[k].set_value(opts[k] || "")));
		} finally {
			initializing = false;
		}
		if (read("season") || read("crop_cycle") || read("plot")) run();
		else root.text("Choose a season, plot, cycle or date range and run the report.");
	}
	wrapper.loadWork = () => {
		const opts = frappe.route_options;
		frappe.route_options = null;
		if (opts || !root.children().length) open({ ...opts });
		else view?.resize();
	};
	async function run() {
		const id = ++request;
		displayed = null;
		const f = filters();
		await ready;
		if (id !== request) return;
		summary.text(
			fields
				.filter(([k]) => f[k])
				.map(([k, label]) => label + " " + f[k])
				.join(" ? ")
		);
		await view.run(f);
	}
};
frappe.pages["work-analysis"].on_page_show = (wrapper) => wrapper.loadWork();
