frappe.provide("naseco_fieldopsbackend");
naseco_fieldopsbackend.workAnalysisView = function (
	root,
	onLoaded = () => {},
	onNavigate = () => {}
) {
	let map,
		timer,
		request = 0;
	const api = "naseco_fieldopsbackend.naseco_fieldopsbackend.page.work_analysis.work_analysis.";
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

	return {
		run,
		resize: () => map?.invalidateSize(),
		destroy() {
			request++;
			clearInterval(timer);
			map?.remove();
			map = null;
		},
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
						.on("click", () => onNavigate())
						.text(v)
						.appendTo(cell);
				else cell.text(fmt(v));
			});
		}
	}
	async function run(f) {
		const id = ++request;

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
			onLoaded(f);
			root.empty();
			if (d.invalid.length)
				$("<p class='text-danger'>")
					.text(
						"Incomplete coverage. Missing or invalid boundaries for " +
							d.invalid.join(", ")
					)
					.appendTo(root);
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
			console.error(e);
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
