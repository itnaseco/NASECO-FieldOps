frappe.pages["work-analysis"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Work & Resource Analysis"),
		single_column: true,
	});
	const api = "naseco_fieldopsbackend.naseco_fieldopsbackend.page.work_analysis.work_analysis.";
	const root = $('<div class="wa"></div>').appendTo($(wrapper).find(".layout-main-section"));
	const controls = {};
	let map,
		request = 0,
		timer,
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
	page.add_inner_button(__("Print / PDF"), () => window.print());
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
		else map?.invalidateSize();
	};
	function table(title, heads, rows, links = false) {
		const section = $("<section>").appendTo(root);
		$("<h4>").text(title).appendTo(section);
		if (!rows.length) {
			section.append("<p>No matching entries</p>");
			return;
		}
		const grid = $("<table class='table table-bordered'>").appendTo(
			$("<div class='wa-scroll'>").appendTo(section)
		);
		grid.append(
			"<thead><tr>" +
				heads
					.split("|")
					.map((h) => "<th>" + esc(h) + "</th>")
					.join("") +
				"</tr></thead>"
		);
		const body = $("<tbody>").appendTo(grid);
		for (const row of rows) {
			const tr = $("<tr>").appendTo(body);
			row.forEach((v, i) => {
				const cell = $("<td>").appendTo(tr);
				if (links && !i)
					$("<a>")
						.attr("href", frappe.utils.get_form_link("Reported Work", v))
						.text(v)
						.appendTo(cell);
				else cell.text(fmt(v));
			});
		}
	}
	async function run() {
		const id = ++request,
			f = filters();
		displayed = null;
		clearInterval(timer);
		map?.remove();
		map = null;
		root.text("Loading work reports…");
		try {
			const d = await frappe.xcall(api + "analyse", { filters: f });
			if (id !== request) return;
			if (!d?.rows?.length) {
				root.text("No accessible work reports match these filters.");
				return;
			}
			displayed = f;
			root.empty();
			$("<p>")
				.text(
					fields
						.filter(([k]) => f[k])
						.map(([k, label]) => label + " " + f[k])
						.join(" · ")
				)
				.appendTo(root);
			const verified = d.resources.filter((r) => r[4] === "Accepted");
			const days = verified.filter((r) => r[0] === "Labour").reduce((s, r) => s + r[5], 0);
			const cost = verified.reduce((s, r) => s + r[6], 0);
			const metrics = $('<div class="wa-metrics">').appendTo(root);
			for (const [label, val] of [
				["Reports", d.rows.length],
				["Awaiting review", d.rows.filter((r) => r.review_status === "Reported").length],
				["Mapped plots · ha", d.full],
				["Verified footprint · ha", d.worked],
				["Uncovered · ha", Math.max(0, d.full - d.worked)],
				["Coverage · %", d.full ? (100 * d.worked) / d.full : null],
				["Verified person-days", days],
				["Recorded labour + provisions", cost],
				["ha / person-day", days ? d.worked / days : null],
				["Labour + provisions / ha", d.worked ? cost / d.worked : null],
			]) {
				metrics.append(
					"<div>" + esc(label) + "<strong>" + esc(fmt(val)) + "</strong></div>"
				);
			}
			if (d.invalid.length)
				$("<p class='text-danger'>")
					.text(
						"Incomplete coverage. Missing or invalid boundaries for " +
							d.invalid.join(", ")
					)
					.appendTo(root);
			root.append(
				"<p>Coverage counts accepted land once per plot across selected activities. Costs use recorded amounts and exclude crop inputs. Productivity uses unique hectares.</p>"
			);
			const panel = $(
				"<section class='wa-panel'><h4>Worked portions</h4></section>"
			).appendTo(root);
			table(
				"Activity coverage · accepted",
				"Cycle|Stage|Activity reference|Gross ha|Unique ha|Remaining ha|Coverage %",
				d.activities
			);
			root.append(
				"<p>Plan and posted issues cover the full stage. Usage follows the filters. The difference is not warehouse stock. Expected use assumes the stage rate applies to the verified footprint.</p>"
			);
			table(
				"Stage inputs",
				"Cycle|Stage|Item|Unit|Plan|Issued|Accepted|Pending|Issued less accepted|Expected|Variance",
				d.inputs
			);
			for (const kind of ["Labour", "Provision"])
				table(
					kind === "Labour" ? kind : "Provisions",
					"Item|Unit|Cost bearer|Status|Quantity|Amount|Worker attendances",
					d.resources.filter((x) => x[0] === kind).map((x) => x.slice(1))
				);
			table(
				"Work register",
				"Report|Date|Grower|Plot|Cycle|Stage|Activity|Status|Mapped ha",
				d.rows.map((r) => [
					r.name,
					r.work_date,
					r.outgrower,
					r.plot_label,
					r.crop_cycle,
					r.stage_label,
					r.activity,
					r.review_status,
					r.mapped_area_ha,
				]),
				true
			);
			try {
				if (!window.L?.map)
					await Promise.all([
						frappe.require("leaflet.bundle.js"),
						frappe.require("leaflet.bundle.css"),
					]);
				if (id === request) draw(panel, d, window.L);
			} catch (e) {
				panel.append(
					"<p>Map unavailable. The register and totals are still available.</p>"
				);
				console.error(e);
			}
		} catch (e) {
			if (id === request)
				root.text("Could not load this report. Check the filters and permissions.");
			throw e;
		}
	}
	function draw(panel, d, L) {
		const toolbar = $("<div class='wa-controls'>").appendTo(panel);
		const box = $("<div class='wa-map'>").appendTo(panel)[0];
		const tile = (url, attribution, maxNativeZoom) =>
			L.tileLayer(url, { attribution, maxNativeZoom, maxZoom: 23 });
		const satellite = tile(
			"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
			"Esri World Imagery",
			19
		);
		const street = tile(
			"https://tile.openstreetmap.org/{z}/{x}/{y}.png",
			"© OpenStreetMap contributors",
			19
		);
		map = L.map(box, { layers: [satellite], scrollWheelZoom: false }).setView([1, 32], 7);
		const layers = {},
			bounds = L.latLngBounds([]);
		for (const label of ["Plot boundaries", ...Object.keys(colors), "Repeated coverage"])
			layers[label] = L.layerGroup().addTo(map);
		for (const [pid, geo] of Object.entries(d.plots)) {
			const outline = L.geoJSON(geo, { style: { color: "#164ccc", weight: 3, fill: false } })
				.bindTooltip(esc(pid))
				.addTo(layers["Plot boundaries"]);
			bounds.extend(outline.getBounds());
		}
		const events = d.rows
			.filter((r) => r.geometry && colors[r.review_status])
			.map((r) => {
				const layer = L.geoJSON(r.geometry, {
					style: { color: colors[r.review_status], weight: 2, fillOpacity: 0.38 },
				}).bindPopup(
					"<b>" +
						esc(r.activity) +
						"</b><br>" +
						[
							r.plot_label,
							r.work_date,
							fmt(r.mapped_area_ha) + " ha",
							r.review_status,
							...r.resources,
						]
							.map(esc)
							.join(" · ") +
						"<br><a href='" +
						esc(frappe.utils.get_form_link("Reported Work", r.name)) +
						"'>Open report</a>"
				);
				if (!d.plots[r.plot]) bounds.extend(layer.getBounds());
				return { layer, r };
			});
		L.control.layers({ Satellite: satellite, Street: street }, layers).addTo(map);
		const fit = () => {
			map.invalidateSize();
			if (bounds.isValid()) map.fitBounds(bounds, { padding: [20, 20] });
		};
		fit();
		const button = (s, fn) =>
			$("<button class='btn btn-default btn-sm'>").text(s).on("click", fn).appendTo(toolbar);
		button("Fit plots", fit);
		button("Fullscreen", () =>
			document.fullscreenElement ? document.exitFullscreen() : panel[0].requestFullscreen()
		);
		const dates = [...new Set(d.rows.map((r) => r.work_date))];
		const slider = $('<input type="range" aria-label="Map through work date" min="0">')
			.attr("max", dates.length - 1)
			.val(dates.length - 1)
			.appendTo(toolbar);
		const label = $("<span>").appendTo(toolbar);
		function show() {
			const date = dates[+slider.val()];
			label.text("Map through " + date);
			for (const status of Object.keys(colors)) layers[status].clearLayers();
			for (const { layer, r } of events)
				if (r.work_date <= date) layer.addTo(layers[r.review_status]);
			layers["Repeated coverage"].clearLayers();
			if (date === dates.at(-1))
				for (const geo of d.overlaps)
					L.geoJSON(geo, {
						interactive: false,
						style: { color: "#913fd9", fillOpacity: 0.55 },
					}).addTo(layers["Repeated coverage"]);
		}
		slider.on("input", show);
		show();
		button("Replay", () => {
			clearInterval(timer);
			slider.val(0);
			show();
			timer = setInterval(() => {
				if (+slider.val() >= dates.length - 1 || !panel.is(":visible"))
					return clearInterval(timer);
				slider.val(+slider.val() + 1);
				show();
			}, 1000);
		});
		for (const [status, color] of Object.entries({
			...colors,
			"Repeated coverage (final date)": "#913fd9",
		}))
			$("<span>")
				.css("border-left", "5px solid " + color)
				.text(" " + status)
				.appendTo(toolbar);
	}
};
frappe.pages["work-analysis"].on_page_show = (wrapper) => wrapper.loadWork();
